# GitHub integration and repository ingestion (Phase 4, 4.1, 4.2)

ForgeOS can connect a workspace to a GitHub App installation, link one authorized repository to a project,
and ingest that repository at an exact commit into a stored, read-only **snapshot** that people (and, from
Phase 5, agents) can browse. This phase is repository understanding only: nothing is written to GitHub,
and nothing from a repository is ever executed.

> **Live GitHub is BLOCKED: no GitHub App credentials exist on this machine** (checked 2026-12-06 with
> `scripts/github_readiness.py`). Nothing below has been exercised against github.com.

## Verification status

| Capability | Mock provider (API/UI/browser tests) | Real App provider vs. mocked HTTP transport | Live GitHub |
|---|---|---|---|
| Connect: state, OAuth code exchange, installation ownership check | Tested | Tested (request shapes) | **Blocked** |
| Read-only installation tokens (Contents + Metadata), refresh, encrypted cache | Tested | Tested (`permissions` body) | **Blocked** |
| Early token rejection (401) → re-mint once; persistent → revoked | Tested | n/a | **Blocked** |
| Primary and secondary rate limits (403/429 + headers) never revoke a connection | Tested | Tested | **Blocked** |
| Repository discovery and pagination | Tested | Tested | **Blocked** |
| Link / relink (`replace`) / unlink with history | Tested | n/a (uses `get_repository`) | **Blocked** |
| Ingestion: tarball at exact SHA, archive safety, filtering, limits, retry | Tested | Tested (redirect host allowlist, Authorization dropped, byte cap) | **Blocked** |
| Webhooks: signature, replay/duplicate, push → queued re-ingestion, uninstall → revoked | Tested (signed requests) | n/a | **Blocked** (needs a public HTTPS URL) |
| Tree pagination (10 621-file repository) | Tested | n/a | **Blocked** |
| Snapshot retention (dry run, confirm-database, audit) | Tested | n/a | n/a (local only) |
| GitHub Enterprise Server URLs | Not applicable | Tested (all calls, `/_codeload` redirect) | **Not tested** (no GHES) |
| Disconnect revokes token at GitHub | Tested (call made) | Tested (request shape) | **Blocked** |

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

### Phase 4.1 readiness review (against GitHub App behaviour)

Checked: authorization URL and `state` round trip, user authorization during installation, one-time code exchange
(`/login/oauth/access_token`), installation ownership via `GET /user/installations`, user-token revocation
(`DELETE /applications/{client_id}/token`), app JWT (RS256, `iat` −60 s, 9-minute expiry), installation tokens
(`POST /app/installations/{id}/access_tokens` with read-only `permissions`), refresh 5 minutes before expiry,
`DELETE /installation/token` on disconnect, paging of `/user/installations` and `/installation/repositories`,
tarball redirect handling. Found and fixed:

1. **Secondary rate limits were treated as authorization failures.** GitHub's secondary limits answer 403 with
   `retry-after` while `x-ratelimit-remaining` is non-zero; during token minting that would have **revoked the
   connection**. Now any 403/429 carrying `retry-after` or `remaining: 0` is a rate limit (429 to the client).
2. **An installation token rejected before its expiry (401) was retried from cache until it expired.** Now the
   cached token is dropped, a fresh one minted and the call retried once (API and ingestion worker); if minting
   fails the connection is marked revoked.
3. **GitHub.com assumptions**: the tarball redirect allowlist always included `codeload.github.com`, and the UI
   only followed authorization URLs on github.com. Both now derive from the configured GitHub URLs.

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
| `FORGE_GITHUB_WEBHOOK_SECRET` | unset | Enables `POST /api/v1/github/webhook`; ≥ 20 random characters, same value as on the App |
| `FORGE_GITHUB_WEBHOOK_MAX_BODY_BYTES` | 5242880 | Larger webhook bodies get 413 |
| `FORGE_SNAPSHOT_RETENTION_KEEP` | 0 | 0 = retention disabled (nothing deleted). N = keep newest N completed and N failed per repository link |
| `FORGE_SNAPSHOT_RETENTION_MIN_AGE_DAYS` | 30 | Never delete snapshots younger than this |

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

ForgeOS never creates GitHub resources or changes GitHub settings; a person with the right GitHub account does
this by hand. **Checklist** (*GitHub → Settings → Developer settings → GitHub Apps → New GitHub App*, under the
user or organization that owns the test repositories; for an organization: *Organization settings → Developer
settings*):

| # | Field on GitHub | Value |
|---|---|---|
| 1 | GitHub App name | Anything unique, e.g. `forgeos-<your-org>-test`. Its URL slug becomes `FORGE_GITHUB_APP_SLUG` |
| 2 | Homepage URL | Your ForgeOS UI origin, e.g. `http://localhost:3000` (any URL is accepted) |
| 3 | Callback URL | `<UI origin>/api/v1/github/callback` (must equal `FORGE_GITHUB_CALLBACK_URL`) |
| 4 | Expire user authorization tokens | Leave on (ForgeOS revokes the user token immediately anyway) |
| 5 | **Request user authorization (OAuth) during installation** | **On** (ForgeOS verifies the installation with the returned code) |
| 6 | Setup URL / Redirect on update | Disabled automatically by #5; leave as is |
| 7 | Webhook → Active | Off, unless you want push re-ingestion (needs a **public HTTPS** URL; see "Webhooks") |
| 8 | Repository permissions | **Contents: Read-only**, **Metadata: Read-only** (mandatory). Nothing else |
| 9 | Organization / account permissions | None |
| 10 | Subscribe to events | None; or **Push** if webhooks are used (installation events are always delivered) |
| 11 | Where can this App be installed? | *Only on this account* for testing |

After creating it:

* **App ID** (*About* section) → `FORGE_GITHUB_APP_ID`.
* **Client ID** → `FORGE_GITHUB_CLIENT_ID`.
* *Generate a new client secret* → `FORGE_GITHUB_CLIENT_SECRET` (shown once).
* *Private keys → Generate a private key* → downloads a `.pem`. Store it **outside the repository** (e.g.
  `%USERPROFILE%\.forgeos\github-app.pem`) and point `FORGE_GITHUB_PRIVATE_KEY_PATH` at it.
* Webhooks only: a random secret (≥ 20 characters) in *Webhook secret* → `FORGE_GITHUB_WEBHOOK_SECRET`.

### Local credential setup

1. Put the values in the repository-root `.env` (git-ignored; `.env.*`, `*.pem` and `*.key` are ignored too) or
   in the API process's environment. Never commit them, paste them into chats or put them in `.env.example`.
2. Generate an encryption key (see "Generating an encryption key") into `FORGE_CREDENTIAL_ENCRYPTION_KEY`.
3. Set `FORGE_GITHUB_PROVIDER=app`.
4. Run `python -m uv run python scripts/github_readiness.py`: it reports only whether each setting is present and
   well-formed (never values) and never contacts GitHub. Fix everything it lists.
5. Restart the API. Startup refuses invalid GitHub settings and names the setting at fault.

## Verifying against real GitHub (BLOCKED: no credentials yet)

Use a GitHub account and a small repository explicitly set aside for testing. With the App installed on it:

1. Workspace owner → *Connect GitHub* → install/authorize on GitHub → back on the workspace with "GitHub
   connected"; audit log shows `github.connect`.
2. Edit the callback URL's `installation_id` (start a fresh connection, stop at GitHub's redirect) → refused with
   `installation_not_accessible`; re-open an already used callback URL → `invalid_state`.
3. Project → link the test repository → ingest → compare the snapshot's commit SHA with
   `git ls-remote <repo> refs/heads/<default branch>` and spot-check files against GitHub's web view.
4. Confirm `.env`-style files, `node_modules/` and `.git/` are not listed.
5. Relink to another repository with *Change repository*; the earlier snapshot stays listed as history.
6. Disconnect → listing and ingestion return 409; the snapshot stays readable; `github_installation_tokens` holds
   no row for the connection.
7. Uninstall the App on GitHub → the next GitHub call (or the `installation` webhook) marks the connection revoked.

Record the results in this section.

## Relinking and unlinking (Phase 4.2)

* A project has at most one **active** link. *Change repository* (`PUT /projects/{id}/repository` with
  `replace: true`) and *Unlink* (`DELETE /projects/{id}/repository`) keep the previous link row with
  `unlinked_at` set, so its snapshots remain readable history (labelled "Previous repository").
* Both need the editor role, are refused while that repository is being ingested (409), are audited
  (`repository.relink`, `repository.unlink`) and never delete snapshots. Without `replace: true`, linking a
  different repository is refused, so a stale form can't silently swap repositories.
* Failed snapshots of a no-longer-linked repository cannot be retried; request a new snapshot instead.

## Webhooks (Phase 4.2, optional)

Push webhooks queue a new snapshot when the linked repository's **default branch** changes. They are off unless
`FORGE_GITHUB_WEBHOOK_SECRET` is set, and each linked repository must opt in (*Ingest automatically on push*,
`PATCH /projects/{id}/repository {"auto_ingest": true}`).

* **URL**: `<public HTTPS origin>/api/v1/github/webhook`. GitHub must reach it from the internet; a
  `localhost` ForgeOS cannot receive webhooks (use a tunnel you trust, or skip webhooks).
* **Authentication**: `X-Hub-Signature-256` (HMAC-SHA256 of the raw body with the secret), checked in constant time
  before the body is parsed. Bad or missing signatures → 401, nothing recorded. This single path (POST only) is
  exempt from the browser CSRF check because it never uses the session cookie.
* **Replay / duplicates**: every `X-GitHub-Delivery` id is stored in `github_webhook_deliveries` in the same
  transaction as its processing; a repeated delivery is acknowledged (200 `duplicate`) and not processed again. A
  new delivery for an already-ingested commit changes nothing (`skipped:1`). No payload content is stored.
* **Ownership**: a push queues work only for active links (opted in, active project, active connection) whose
  repository id **and** installation id match the payload; the download is still authorized by the installation
  token. Nothing is ingested synchronously.
* **Installation events**: `deleted` / `suspend` mark that installation's connections revoked and delete cached tokens.
* **Limits**: body ≤ `FORGE_GITHUB_WEBHOOK_MAX_BODY_BYTES` (5 MB default, 413 above); one ingestion per repository
  at a time (a push arriving meanwhile is skipped; request a snapshot manually afterwards).
* Outcomes are returned as `{"status": ...}` (`queued:N`, `skipped:N`, `no_matching_link`, `ignored_*`, `revoked:N`,
  `pong`, `duplicate`) and stored on the delivery row for troubleshooting.

## Snapshot retention (Phase 4.2)

Off by default: `FORGE_SNAPSHOT_RETENTION_KEEP=0` means snapshots are kept until their project is deleted.

When enabled, per repository link (unlinked history included): keep the newest `KEEP` **completed** and, separately,
the newest `KEEP` **failed** snapshots; never delete anything younger than `FORGE_SNAPSHOT_RETENTION_MIN_AGE_DAYS`
(default 30) and never `queued`/`ingesting` snapshots. Nothing runs automatically; an operator runs:

```powershell
python -m uv run python scripts/snapshot_retention.py                                # dry run: lists candidates
python -m uv run python scripts/snapshot_retention.py --apply --confirm-database forgeos
```

`--apply` also requires the connected server to be PostgreSQL 19 with role `forgeos_app`, and
`--confirm-database` to equal the database actually connected to. Each deletion is recorded first in the audit log
(`repository.snapshot_retention_delete`, with repository, commit, status, file count and policy); audit entries are
never deleted. `--keep` / `--min-age-days` override the settings for one run.

## Large repositories: paginated trees (Phase 4.2)

Each indexed file stores its directory (`parent`) and every directory is recorded in `snapshot_directories`, both
indexed on `(snapshot_id, parent, path)`. `GET /snapshots/{id}/tree?path=&limit=&after=` returns one page
(subdirectories first, then files, by path; `limit` ≤ 1000, default 500) plus `next_after`; it reads only that
page's rows, whatever the repository size (tested with 10 621 files). The UI shows *Load more*.

## GitHub Enterprise Server

Set `FORGE_GITHUB_WEB_URL=https://<host>` and `FORGE_GITHUB_API_URL=https://<host>/api/v3`. Every call (installation
page, OAuth code exchange, REST API) uses those URLs; tarball redirects may stay on the server's own host
(`/_codeload`) and are refused to any other host (`codeload.github.com` is allowed only when the web URL is
github.com). The API reports the authorization origin (`authorize_origin` in `/github/status`) and the UI follows
authorization URLs only on that origin. **Not tested against a real GHES instance.** GitHub Enterprise Cloud with
data residency (`*.ghe.com`) should work the same way with `https://<sub>.ghe.com` and `https://api.<sub>.ghe.com`,
also untested.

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
| `PUT /projects/{id}/repository` | editor | Link `{connection_id, repository_id, replace?, auto_ingest?}` (verified with GitHub; `replace` to swap repositories) |
| `PATCH /projects/{id}/repository` | editor | `{auto_ingest}` |
| `DELETE /projects/{id}/repository` | editor | Unlink (snapshots kept as history) |
| `POST /projects/{id}/repository/snapshots` | editor | `{branch?}` → 202 queued (200 if that commit already has a snapshot) |
| `GET /projects/{id}/repository/snapshots` | viewer | Snapshots of every repository ever linked, newest first (50); `repository_active` false for history |
| `GET /snapshots/{id}` | viewer | Status, commit, provenance, counts |
| `POST /snapshots/{id}/retry` | editor | Re-queue a failed snapshot |
| `GET /snapshots/{id}/tree?path&after&limit` | viewer | One page of one directory level, with `next_after` |
| `GET /snapshots/{id}/files?prefix&after&limit` | viewer | File metadata, keyset-paged by path (≤ 1000) |
| `GET /snapshots/{id}/file?path=` | viewer | One file: metadata + text content (null for binary/too large) |

| `POST /github/webhook` | GitHub (HMAC signature) | Webhook receiver; disabled without a secret |

Audit actions: `github.connect_start`, `github.connect`, `github.connect_failed`, `github.disconnect`,
`github.installation_revoked`, `repository.link`, `repository.relink`, `repository.unlink`, `repository.update`,
`repository.snapshot_request` (also retries), `repository.snapshot_webhook`, `repository.snapshot_retention_delete`.

## Data model (migrations 0006 and 0007, additive)

| Table | Purpose | Key constraints |
|---|---|---|
| `github_oauth_states` | Pending connection attempts | `state_hash` unique; FK user, workspace (cascade) |
| `github_connections` | Installation ↔ workspace | unique (`workspace_id`, `installation_id`); status `active`/`revoked`; FK workspace (cascade) |
| `github_installation_tokens` | Encrypted token cache | PK = connection (cascade) |
| `project_repositories` | Repository links of a project, incl. history | partial unique `project_id` where `unlinked_at IS NULL` (one active link); `auto_ingest`; connection FK `SET NULL` |
| `repository_snapshots` | One commit's ingestion (also the job) | unique (`project_repository_id`, `commit_sha`); SHA format check; status check |
| `snapshot_files` | Indexed files | unique (`snapshot_id`, `path`); `parent` + index (`snapshot_id`, `parent`, `path`); FK snapshot (cascade) |
| `snapshot_directories` | Every directory of a snapshot (0007) | unique (`snapshot_id`, `path`); index (`snapshot_id`, `parent`, `path`) |
| `github_webhook_deliveries` | Received webhook deliveries (0007) | `delivery_id` unique; no payload stored |

0007 backfills `parent` and `snapshot_directories` for existing snapshots. Its downgrade refuses while any project
has link history (it would have to delete those rows).

**Retention:** by default snapshots and files are kept until the project (or workspace) is deleted; disconnecting
GitHub or unlinking keeps them. See "Snapshot retention" for the opt-in policy. Connection-attempt states are pruned
when the same user starts another; webhook delivery rows are kept (small, no payload).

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
| Webhook returns 401 | Signature mismatch: the secret on GitHub differs from `FORGE_GITHUB_WEBHOOK_SECRET`, or a proxy altered the body |
| Webhook returns 404 | Webhooks are disabled (no secret) or GitHub is disabled |
| Push did not ingest | Check the delivery's outcome (GitHub's *Recent deliveries* or `github_webhook_deliveries.outcome`): not the default branch, link not opted in, project archived, connection revoked, or an ingestion already running |
| 409 "replace=true" when linking | A different repository is linked; use *Change repository* |

## Known limitations

* **Live GitHub integration is unverified: BLOCKED** until App credentials exist (see the checklist above).
* Webhooks need a publicly reachable HTTPS URL; a local-only ForgeOS cannot receive them.
* Single API process (same as runs); the per-minute GitHub limiter is per process.
* One active repository per project (history is kept on relink/unlink).
* Webhooks re-ingest only the default branch, and skip a push while an ingestion of that repository is running.
* Snapshot files live in PostgreSQL (TOAST-compressed); retention is opt-in and operator-run, not scheduled.
* `GET /snapshots/{id}/files?prefix=` filters with `LIKE` within one snapshot (keyset-paged by path); directory
  browsing uses the indexed tree endpoint instead.
* GitHub Enterprise Server / ghe.com: configuration supported and transport-tested, never tested live.
* Snapshots are not yet given to agents during workflow runs (the read-only contract is ready; wiring is Phase 5).
