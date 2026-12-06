# GitHub integration and repository ingestion (Phase 4)

ForgeOS can connect a workspace to a GitHub App installation, link one authorized repository to a project,
and ingest that repository at an exact commit into a stored, read-only **snapshot** that people (and, from
Phase 5, agents) can browse. This phase is repository understanding only: nothing is written to GitHub,
and nothing from a repository is ever executed.

> **Verification status.** The full flow is tested end to end with the deterministic **mock** provider
> (`FORGE_GITHUB_PROVIDER=mock`): API tests, UI tests and a live browser run against the dev stack. The
> real GitHub App provider is tested only against a mocked HTTP transport (request shapes, JWT signing,
> token scoping, pagination, redirects, size caps, error mapping). **Live GitHub integration is BLOCKED
> until GitHub App credentials are supplied** (see "Verifying against real GitHub").

## Architecture

| Layer | Owns |
|---|---|
| `forge-api/app/integrations/github/` | The GitHub provider port (`base.py`), the real GitHub App provider (`app_provider.py`, `httpx2` + RS256 JWT via `cryptography`) and the labelled mock (`mock.py`) |
| `forge-api/app/security/credentials.py` | AES-256-GCM encryption at rest for installation tokens, with key ids for rotation |
| `forge-api/app/services/github.py` | Connection lifecycle, verified callback, discovery, linking, snapshot requests: authorization, rate limits, audit |
| `forge-api/app/services/github_tokens.py` | Minting, caching (encrypted) and revoking installation tokens |
| `forge-api/app/services/ingestion_archive.py` | Safe in-memory tarball parsing (no filesystem extraction) |
| `forge-api/app/services/ingestion.py` | The ingestion worker (database queue, single process, startup recovery) |
| `forge-api/app/services/snapshot_reader.py` | Database-backed `RepositorySnapshotReader` for agents |
| `forge-control/forge_control/repository.py` | Read-only snapshot contracts (`RepositorySnapshotReader`, `SnapshotInfo`, ...) and the shared path policy |
| `forge-ui/features/github/`, `app/(app)/snapshots/[id]` | Workspace GitHub card, project Repository card, snapshot browser |

The browser never receives a GitHub token: it talks only to forge-api (through the Next.js `/api` proxy),
which holds tokens server-side.

### Connection flow

1. A workspace **owner** clicks *Connect GitHub* → `POST /workspaces/{id}/github/connect`. The API creates a
   random state (stored only as a SHA-256 hash; single use; expires after `FORGE_GITHUB_STATE_TTL_SECONDS`,
   default 10 minutes; bound to that user and workspace) and returns GitHub's App installation URL.
2. The person installs (or reconfigures) the App on GitHub and chooses repositories.
3. GitHub redirects the browser to `FORGE_GITHUB_CALLBACK_URL` (`<UI origin>/api/v1/github/callback`) with
   `installation_id`, an OAuth `code` and the `state`.
4. The API consumes the state atomically, re-checks that the user is still a workspace owner, then **verifies
   the installation instead of trusting `installation_id`**: it exchanges `code` for a short-lived user token,
   lists *that user's* installations, and requires the id to be among them. The user token is revoked at once
   and never stored. Finally it reads the installation as the App (account, repository selection, suspended?).
5. The connection is recorded (or a previously revoked one for the same installation is reactivated) and the
   browser is redirected to `/workspaces/{id}?github=connected`. Failures redirect with a fixed reason code
   (`invalid_state`, `installation_not_accessible`, `authorization_failed`, ...); request input is never
   reflected and the redirect target is never taken from the request.

### Repository discovery, linking and ingestion

* **Discovery** (`editor`+): lists repositories the installation can access, paged (`per_page` ≤ 100).
* **Linking** (`editor`+, active project): the client sends `connection_id` + GitHub's numeric
  `repository_id`. The API re-fetches the repository **with the installation token**; only if GitHub returns it
  is it linked. Names and URLs are never accepted as proof. One repository per project; changing it is not
  supported in this phase.
* **Snapshot request** (`editor`+, active project, active connection): the API resolves the branch (default
  branch if omitted) to a commit SHA *at request time* and queues a snapshot for exactly that commit.
  Idempotent per commit: an existing completed/in-progress snapshot of the same commit is returned (200); a
  failed one is re-queued. One ingestion per repository at a time (409 otherwise).
* **Ingestion worker**: claims queued snapshots from the database, mints/reuses an installation token, downloads
  the tarball for the exact SHA, parses it in memory, and stores all files plus `completed` in **one
  transaction** (a snapshot is either complete or has no files). Failures store a safe error; editors can retry.

## Security properties

| Area | Control |
|---|---|
| GitHub permissions | **Repository: Contents read, Metadata read.** Nothing else; installation tokens are minted with exactly these permissions even if the App was configured with more. No write access of any kind |
| Installation trust | `installation_id` from the callback is verified against the user's own installations (OAuth code exchange); state is single-use, short-lived, user- and workspace-bound, hash-stored |
| Credentials at rest | Installation tokens cached only as AES-256-GCM ciphertext (`v1.<key id>.<nonce‖ciphertext‖tag>`) bound to `github_installation_token:<connection id>`; plaintext only in memory during one GitHub call. OAuth user tokens are never stored |
| Credentials in transit | Tokens go only to the configured GitHub API host; tarball redirects must target a GitHub host and are followed without the Authorization header |
| Exposure | No API response, log line, audit entry or error message contains a token, key, client secret or ciphertext (regression-tested) |
| Authorization | Every query joins workspace membership: non-members get 404 for connections, repositories, snapshots, trees and files; viewers read; editors discover/link/ingest; owners connect/disconnect |
| Revocation | Disconnect marks the connection `revoked`, revokes the cached token at GitHub (best effort) and deletes the ciphertext. If GitHub refuses to mint a token (installation removed/suspended), the connection is marked `revoked` automatically |
| Rate limits | `FORGE_GITHUB_REQUESTS_PER_MINUTE` (default 30) GitHub-calling requests per user (in-process); `FORGE_INGEST_MAX_REQUESTS_PER_HOUR` (default 20) snapshot requests per user (database-backed); GitHub's own 403/429 rate limits become 429 with `Retry-After` |
| CSRF | All mutations use the existing `X-Forge-Request` + Origin checks; the callback is a GET protected by the state |
| Errors | GitHub errors map to generic messages (404 not found/not accessible, 409 reconnect needed, 429 rate limit, 503 unavailable) |

### Archive safety (`ingestion_archive.py`)

The tarball is never extracted to disk and nothing in it is executed, imported, built or installed (no package
managers, `setup.py`, npm scripts, Makefiles or shell scripts are ever run). It is read as a stream:

* the gzip output passes through a byte counter that aborts past the total limit (decompression bombs);
* every member must sit under GitHub's single top-level directory;
* every path must pass `normalize_repo_path`: no absolute paths, `..`, backslashes, drive letters/`:`, control
  characters or over-long paths. **One unsafe path rejects the whole archive**;
* symlinks and hard links are never followed or recreated (counted as `symlink`); devices/FIFOs are skipped;
* duplicate paths reject the archive; malformed or truncated archives fail cleanly;
* never indexed (not even their paths): `.git` and other VCS internals, dependency/build directories
  (`node_modules`, `.venv`, `vendor`, `dist`, `build`, `target`, `.next`, `__pycache__`, ...) and secret-looking
  files (`.env*` except `.env.example/.sample/.template`, `*.pem`, `*.key`, `id_rsa*`, `.npmrc`, `.netrc`,
  `credentials.json`, `*.tfstate`, ...). Counts per reason are stored on the snapshot;
* text is stored only if valid UTF-8 without NUL bytes; other files keep path, size and SHA-256 only (`binary`);
  files above the per-file limit keep metadata and hash only (`too_large`).

### Ingestion limits

| Setting | Default | Behaviour when exceeded |
|---|---|---|
| `FORGE_INGEST_MAX_ARCHIVE_BYTES` | 100 MiB | Download aborted; snapshot fails |
| `FORGE_INGEST_MAX_TOTAL_BYTES` | 200 MiB | Decompressed stream or stored text above it: snapshot fails |
| `FORGE_INGEST_MAX_FILES` | 10 000 | More indexed files: snapshot fails |
| `FORGE_INGEST_MAX_FILE_BYTES` | 1 MiB | That file keeps metadata + hash only (`too_large`) |
| `FORGE_INGEST_WORKERS` | 1 | Ingestion threads in the API process |

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `FORGE_GITHUB_PROVIDER` | `disabled` | `disabled`, `mock` (simulated fixtures; refused in production) or `app` |
| `FORGE_CREDENTIAL_ENCRYPTION_KEY` | unset | **Required whenever GitHub is enabled, in every environment.** `<key id>:<base64url 32 bytes>`. No built-in default: startup fails without it |
| `FORGE_CREDENTIAL_DECRYPTION_KEYS` | `[]` | Retired keys (same format, JSON list) still accepted for decryption during rotation |
| `FORGE_GITHUB_APP_ID` / `FORGE_GITHUB_APP_SLUG` | unset | From the App's settings page (`github.com/apps/<slug>`) |
| `FORGE_GITHUB_CLIENT_ID` / `FORGE_GITHUB_CLIENT_SECRET` | unset | The App's OAuth client credentials (used only to verify installations) |
| `FORGE_GITHUB_PRIVATE_KEY` or `FORGE_GITHUB_PRIVATE_KEY_PATH` | unset | The App's private key (PEM). Prefer the path; `\n` escapes are accepted in the variable |
| `FORGE_GITHUB_CALLBACK_URL` | first allowed origin + `/api/v1/github/callback` | Must be an entry of `FORGE_ALLOWED_ORIGINS` followed by exactly `/api/v1/github/callback`; https in production |
| `FORGE_GITHUB_API_URL` / `FORGE_GITHUB_WEB_URL` | `https://api.github.com` / `https://github.com` | GitHub Enterprise Server: set both (https in production). The UI only follows authorization URLs on `github.com` or its own origin, so GHES also needs a small UI change |
| `FORGE_GITHUB_REQUESTS_PER_MINUTE` | 30 | Per user, per process |
| `FORGE_GITHUB_STATE_TTL_SECONDS` | 600 | Connection-attempt lifetime |
| `FORGE_GITHUB_HTTP_TIMEOUT_SECONDS` | 30 | Per GitHub request |
| `FORGE_INGEST_MAX_REQUESTS_PER_HOUR` | 20 | Snapshot requests (incl. retries) per user |

Startup refuses (in every environment) an enabled provider without a valid encryption key, a callback URL that is
not an allowed origin plus the fixed path, or an `app` provider missing any App setting. Production additionally
refuses `mock` and non-https GitHub URLs. Error messages name settings, never values.

### Generating an encryption key

Generate one per environment, store it in your secret manager (never in git), and set it as
`FORGE_CREDENTIAL_ENCRYPTION_KEY`:

```powershell
.venv\Scripts\python.exe -c "import sys; sys.path.insert(0,'forge-api'); from app.security.credentials import generate_key_spec; print(generate_key_spec('k1'))"
```

**Rotation:** generate `k2`, set it as `FORGE_CREDENTIAL_ENCRYPTION_KEY`, move `k1` into
`FORGE_CREDENTIAL_DECRYPTION_KEYS`, restart. Cached tokens sealed with `k1` still decrypt and are replaced by
`k2` ciphertext as they are re-minted (installation tokens live at most an hour), after which `k1` can be
removed. Losing a key is recoverable: undecryptable cached tokens are ignored and fresh ones are minted.

## GitHub App setup (external, manual: not performed by ForgeOS)

ForgeOS never creates GitHub resources. An administrator creates the App on GitHub
(*Settings → Developer settings → GitHub Apps → New GitHub App*, under a user or organization):

1. **Callback URL** and **Setup URL**: `https://<your ForgeOS UI origin>/api/v1/github/callback`.
2. Enable **Request user authorization (OAuth) during installation** (ForgeOS uses the returned `code` to
   verify the installation belongs to the person connecting). Leave *Redirect on update* enabled.
3. **Webhook**: not used; uncheck *Active*.
4. **Repository permissions**: *Contents: Read-only*, *Metadata: Read-only*. No organization or account
   permissions. No events.
5. *Where can this App be installed?*: as your organization requires.
6. Create a **client secret** and a **private key**; note the **App ID**, **slug** and **Client ID**.
7. Configure ForgeOS with the variables above (`FORGE_GITHUB_PROVIDER=app`) and restart the API.

## Verifying against real GitHub (currently BLOCKED: no credentials)

With an App configured on a test organization:

1. Connect GitHub from a workspace (owner); confirm the account appears and the audit log has `github.connect`.
2. Confirm a forged `installation_id` in the callback URL is refused (`installation_not_accessible`).
3. Link a small test repository, ingest it, browse files; compare the snapshot's commit SHA with GitHub.
4. Disconnect; confirm listing/ingestion return 409 and the snapshot stays readable.
5. Uninstall the App on GitHub; confirm the next GitHub call marks the connection revoked.

## API (all under `/api/v1`, session cookie; mutations need `X-Forge-Request: 1`)

| Method & path | Role | Purpose |
|---|---|---|
| `GET /github/status` | any signed-in user | Mode, enabled, simulated, read-only permissions, limits |
| `GET /workspaces/{id}/github/connections` | viewer | Connections (account, status, simulated) |
| `POST /workspaces/{id}/github/connect` | owner | Start a connection; returns `authorize_url` |
| `GET /github/callback` | (browser) | Verify and record; 303 to the workspace page |
| `DELETE /workspaces/{id}/github/connections/{cid}` | owner | Disconnect (idempotent) |
| `GET /workspaces/{id}/github/connections/{cid}/repositories?page&per_page` | editor | Authorized repositories |
| `GET /projects/{id}/repository` | viewer | Linked repository or `null` |
| `PUT /projects/{id}/repository` | editor | Link `{connection_id, repository_id}` (verified with GitHub) |
| `POST /projects/{id}/repository/snapshots` | editor | `{branch?}` → 202 queued (200 if that commit already has a snapshot) |
| `GET /projects/{id}/repository/snapshots` | viewer | Snapshots, newest first (50) |
| `GET /snapshots/{id}` | viewer | Status, commit, provenance, counts |
| `POST /snapshots/{id}/retry` | editor | Re-queue a failed snapshot |
| `GET /snapshots/{id}/tree?path=` | viewer | One directory level (completed snapshots) |
| `GET /snapshots/{id}/files?prefix&after&limit` | viewer | File metadata, keyset-paged by path (≤ 1000) |
| `GET /snapshots/{id}/file?path=` | viewer | One file: metadata + text content (null for binary/too large) |

Audit actions: `github.connect_start`, `github.connect`, `github.connect_failed`, `github.disconnect`,
`repository.link`, `repository.snapshot_request` (also retries).

## Data model (migration 0006, additive)

| Table | Purpose | Key constraints |
|---|---|---|
| `github_oauth_states` | Pending connection attempts | `state_hash` unique; FK user, workspace (cascade) |
| `github_connections` | Installation ↔ workspace | unique (`workspace_id`, `installation_id`); status `active`/`revoked`; FK workspace (cascade) |
| `github_installation_tokens` | Encrypted token cache | PK = connection (cascade) |
| `project_repositories` | Repository linked to a project | `project_id` unique (cascade); connection FK `SET NULL` |
| `repository_snapshots` | One commit's ingestion (also the job) | unique (`project_repository_id`, `commit_sha`); SHA format check; status check |
| `snapshot_files` | Indexed files | unique (`snapshot_id`, `path`); content status check; FK snapshot (cascade) |

**Retention:** snapshots and files are kept until the project (or workspace) is deleted; disconnecting GitHub keeps
them. There is no automatic expiry yet. Connection-attempt states are pruned when the same user starts another.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| API refuses to start: "GitHub integration is misconfigured" | The message names the missing/invalid setting (usually the encryption key or callback URL) |
| `?github=error&reason=invalid_state` | Link expired (10 min), already used, or opened by another user. Start again |
| `reason=installation_not_accessible` | The signed-in GitHub user cannot access that installation; install the App on an account they can access |
| 409 "reconnect GitHub" | The connection was disconnected or GitHub revoked the installation; an owner reconnects (the same installation reactivates the same connection) |
| 429 on repository listing or snapshots | Per-user rate limit or GitHub's own limit; wait for `Retry-After` |
| Snapshot `failed` | The error says why (unsafe path, too many files, archive too large, malformed archive, GitHub unavailable). Retry after fixing the cause or raising a limit |
| Snapshot stuck `queued` | The ingestion worker runs only when GitHub is enabled; check API logs. On restart, `ingesting` snapshots become `failed` (Interrupted) and can be retried |

## Known limitations

* Live GitHub integration is unverified (no App credentials available): **BLOCKED**.
* Single API process (same as runs); the per-minute GitHub limiter is per process.
* One repository per project, set once; no unlinking or re-linking yet.
* No webhooks: snapshots are taken on request only; no automatic re-ingestion on push.
* Snapshot files are stored in PostgreSQL (TOAST-compressed); very large repositories should raise limits with
  care. No retention policy yet.
* GitHub Enterprise Server needs the UI's authorization-URL allowlist extended.
* Snapshots are not yet given to agents during workflow runs (the read-only contract is ready; wiring is Phase 5).
