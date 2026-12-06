# Security

ForgeOS is a **proof of concept**, not a production-hardened system. This document states what is
implemented, what is designed, and the known gaps.

## Reporting

Report suspected vulnerabilities privately to the maintainers; do not open public issues.

## Threat model (summary)

- Multiple independent developers share one deployment: **tenant isolation is mandatory**.
- **Repository code and LLM output are untrusted.**
- Credentials (DB, GitHub tokens, LLM/JEV keys) must never reach the browser, logs or git.

## Implemented controls (Phase 2)

| Area | Control |
|---|---|
| Passwords | Argon2id (argon2-cffi, RFC 9106 defaults); 10–128 chars; rehash on parameter change; dummy-hash verification for unknown emails (timing) |
| Sessions | 256-bit CSPRNG token in cookie; **only SHA-256 hash stored**; absolute expiry (default 7 days); revocation on logout; "log out everywhere" |
| Cookies | `HttpOnly`, `SameSite=Lax`, `Path=/`; in production `Secure` + `__Host-` prefix |
| CSRF | Every non-GET `/api/*` request requires `X-Forge-Request: 1` **and**, when the browser sends `Origin`/`Referer`, it must be in `FORGE_ALLOWED_ORIGINS`. No CORS is enabled. |
| Login abuse | Sliding-window limiter on failed logins per email and per client IP → 429 + `Retry-After` (Phase 3.1: separate, higher per-IP limit; see below) |
| Authorization | Every workspace/project query joins `workspace_members` for the acting user. Non-members get **404** (undiscoverable). Roles: viewer < editor < owner. Ownership cannot be granted or transferred via the API. |
| Input validation | Pydantic models with `extra="forbid"` (smuggled `owner_id`/`workspace_id` → 422), length limits, email normalisation, UUID path params |
| Data exposure | Response schemas never include password hashes, session hashes or credentials |
| Audit | register, login, failed login, logout(-all), workspace create/update, member add/remove, project create/update/delete — written in the same transaction as the change |
| Secrets | `.env` git-ignored; `SecretStr` settings; DB setup sends a SCRAM verifier, never the plaintext password, to PostgreSQL |
| Database | Dedicated least-privilege role `forgeos_app` (no superuser/createdb/createrole); `CONNECT` revoked from `PUBLIC` on ForgeOS databases |
| Control layer | forge-control cannot import API/DB code (test-enforced); decisions cannot carry approval/auth overrides (test-enforced) |
| Execution | Disabled. No repository code runs anywhere. Execution request paths are validated (no absolute, `..`, drive, `\`, `:`, NUL). |
| Headers | `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`; API docs disabled in production; CSP and HSTS since Phase 3.1 |

## Phase 3 controls: workflow runs

| Area | Control |
|---|---|
| Tenant isolation | Every run, step, event and approval query joins the run's project to `workspace_members` for the acting user. Non-members get **404** on every run endpoint. Removing a member revokes access immediately |
| Roles | Viewers read; starting, approving, rejecting, cancelling and retrying need `editor`/`owner` (403 otherwise). Roles are per workspace |
| Approvals | Recorded against a real user (`approvals.user_id`, required) with decision, comment and timestamp. Only a `requires_approval` step pauses a run. Agents cannot request, grant or skip approval (non-terminal agent statuses are invalid output), and `Decision` has no approval/authorization field. Decisions lock the run row (`FOR UPDATE`), so concurrent approve/reject yields exactly one decision |
| Input validation | Run inputs use `extra="forbid"`: smuggled `created_by`, `project_id`, `status`, `user_id` etc. are rejected with 422. Task ≤ 10 000 chars, comment ≤ 2 000, step output JSON ≤ 256 KB |
| CSRF | Run mutations are covered by the same `X-Forge-Request` + Origin middleware (regression-tested per endpoint) |
| Audit | `run.start`, `run.approve`, `run.reject`, `run.cancel`, `run.retry` with actor, workspace and details |
| Resource limits | Active-run quotas per project, workspace, user and globally (Phase 3.1, below). Start, retry and approvals that re-queue a run get 429 above any of them; approving a final step (which completes the run) is not limited |
| Concurrency | Every path that locks both takes the project row before run rows (start, approve/reject, retry, project delete), so concurrent actions can't deadlock (regression-tested) |
| Tool permissions | Agents get only the tools their spec requires, and only with permissions granted by the workflow step |
| Agent isolation | Each step gets private deep copies of earlier results and params. Agent log events are capped at 200 per step, with messages truncated to 2 000 chars and attributed to the agent's own step, so an agent can't flood the log or write events for other steps |
| Secrets | Provider and JEV keys are `SecretStr` server settings; never logged, returned or sent to the UI |
| Execution | Still disabled: agents produce proposals only, no repository or user code runs, Docker runner not enabled |

## Phase 3.1 hardening

### Client IP and trusted proxies

The client IP drives login and registration throttling and is written to the audit log, so it must not be
forgeable. Policy (`forge-api/app/security/client_ip.py`):

- `X-Forwarded-For` is **ignored** unless the TCP peer is listed in `FORGE_TRUSTED_PROXIES` (IPs or CIDRs;
  **empty by default**). Without trusted proxies the client IP is the peer address.
- With a trusted peer, the header is read right to left, skipping trusted proxies; the first untrusted address
  is the client. Entries to its left are client-supplied and never believed. A malformed entry falls back to
  the peer address.
- **Why the local Next.js proxy is not trusted by default:** for `/api/*` rewrites, Next.js keeps an incoming
  `X-Forwarded-For` unchanged and only sets it when absent, so a browser controls it completely. In local
  development every browser request therefore reaches the API from `127.0.0.1`, and all browser clients share
  one per-IP bucket (which is why the per-IP login limit is higher than the per-email one).

**The ASGI server must not rewrite the client address.** uvicorn's default `--proxy-headers` trusts
`X-Forwarded-For` from `127.0.0.1` and replaces the client address before ForgeOS sees the request, which
re-opened the spoofing hole through the Next.js proxy (found in Phase 3.2 live validation; unit tests use an
in-process client and could not see it). Every launch command uses `--no-proxy-headers`; a regression test
checks the documented commands.

**Deployment assumption:** in production, put a TLS-terminating edge proxy in front of the UI that
**overwrites or appends** the real client address (e.g. nginx `proxy_set_header X-Forwarded-For
$proxy_add_x_forwarded_for;`), and only then set `FORGE_TRUSTED_PROXIES` to the addresses of every proxy
between the edge and the API (e.g. `["127.0.0.1"]` for the Next.js server on the same host, plus the edge
proxy's network if it forwards to the API directly). Never trust a proxy that clients can reach without
passing the edge. Trusting `0.0.0.0/0` or `::/0` is refused in production.

### Abuse limits

| Limit | Default | Storage | Behaviour |
|---|---|---|---|
| Failed logins per email | 10 / 5 min | process memory | 429 + `Retry-After`; correct password also refused while limited |
| Failed logins per client IP | 50 / 5 min | process memory | as above |
| Registration attempts per client IP | 20 / hour | **PostgreSQL** (audit log) | 429 + `Retry-After`; successful and refused (email taken) attempts count; attempts blocked by the limit don't, so a client can't extend its own lockout |
| Registration attempts, all clients | 200 / hour | **PostgreSQL** | as above; protects against distributed automated sign-up (note: a determined attacker can use it to block sign-ups for the window) |
| Failed "add member" lookups per user | 20 / hour | **PostgreSQL** | while limited, every add-member request of that user is refused (429) |

Database-backed limits are counted from `audit_logs` (index `ix_audit_logs_action_created_at`, migration 0005)
and checked under a transaction-scoped advisory lock, so simultaneous attempts are serialised and cannot all
slip under a limit (regression-tested with 8 concurrent sign-ups). They hold across restarts and across API
processes. Requests whose client IP is unknown share one bucket. The login limiter remains per process.

### Account enumeration

- **Login** never reveals whether an email exists (same message, dummy-hash timing).
- **Registration** necessarily reveals that an email is already registered (409): without an email
  verification flow there is no usable alternative. The registration limits above bound probing.
- **Adding a member** returns one generic message for an unknown email ("Could not add a member with that
  email…"), records the failure without storing the email, and is limited per user. It still differs from a
  successful add; a proper invitation flow (invite by email, accept by the invitee) is **out of scope** and
  is the real fix.

### Run quotas and fair scheduling

- **Active-run quotas** (queued + running; paused runs don't count): per project (default 5), workspace (10),
  user (10; the run's creator) and global (50). Start, retry and re-queueing approvals all pass the same
  admission check under the `RUN_ADMISSION` advisory lock, held until commit, so concurrent requests can't
  exceed a quota (regression-tested). Exceeding one returns 429 with `Retry-After: 30` and names the quota.
- **Spend control** is not implemented (no billing; the default provider is the free mock).
  `app/services/run_quotas.py` defines the reserved `SpendGuard` interface that a budget check plugs into;
  the default admits everything. Add one before giving untrusted users a paid provider key.
- **Fair scheduling:** the database is the run queue. Workers claim the queued run of the workspace with the
  fewest runs executing, oldest first, and skip workspaces already running
  `FORGE_MAX_RUNNING_RUNS_PER_WORKSPACE` runs (default: workers − 1, at least 1), so one tenant can never
  occupy every worker.

### Workflow reliability

- **Archiving a project** cancels its queued runs, requests cancellation of running runs (they stop before
  their next step and end `cancelled`) and keeps paused runs for a human decision (approve refused, reject and
  cancel allowed). The scheduler never starts a queued run of an archived project.
- **Cancellation during the final step** ends the run `cancelled` (step outputs kept), both in the engine and
  as a database-level backstop when the run is finished. Repeating a cancel is a no-op (no duplicate events or
  audit entries); cancelling a finished run is refused with 409 and changes nothing.
- **Retry limit:** a failed run can be retried at most `FORGE_MAX_RUN_RETRIES` times (default 3); then 409.
- **Event log cap:** at most `FORGE_MAX_EVENTS_PER_RUN` events per run (default 5000) across all retries;
  lifecycle events are always written.
- **Restart recovery:** runs left `running` become `failed`/interrupted, or `cancelled` if cancellation had
  been requested; queued runs are picked up from the database.

### Production configuration

`create_app` refuses to start with `FORGE_ENV=production` when: `FORGE_DATABASE_URL` is missing;
`FORGE_ALLOWED_ORIGINS` is not set explicitly, is empty, or lists a non-HTTPS or local origin; the session
lifetime exceeds 30 days; a trusted proxy covers every address; or a real LLM provider was requested but
can't be built (no silent fallback to the mock in production). Errors name settings, never their values.
Malformed origins and proxy networks and non-positive limits are rejected in every environment.
`FORGE_SECRET_KEY` was removed: nothing used it. A purpose-named key will be added when something needs
one (e.g. encrypting repository tokens).

### Security headers (forge-ui)

- **Content-Security-Policy** on every page, with a fresh nonce per request (`forge-ui/proxy.ts`,
  `forge-ui/lib/csp.ts`): `default-src 'self'`; scripts only `'self'`, the nonce and `'strict-dynamic'`;
  styles `'self'` and the nonce; `connect-src 'self'`; `object-src 'none'`; `base-uri 'self'`;
  `form-action 'self'`; `frame-ancestors 'none'`; `upgrade-insecure-requests` over HTTPS. Pages are rendered
  per request so Next.js can apply the nonce. **No `'unsafe-inline'` scripts in any mode.** `next dev` only
  adds `'unsafe-eval'` (React dev error stacks), inline styles (dev overlay) and websocket connections (hot
  reload). Verified against `next start`: every rendered script carries the request's nonce.
- **HSTS** (`max-age=63072000; includeSubDomains`) only in production and only on HTTPS requests (directly or
  `X-Forwarded-Proto: https` from the TLS-terminating proxy).
- The existing `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` and `Permissions-Policy` stay.

## Phase 4 controls: GitHub integration and repository snapshots

Full detail: [docs/github-integration.md](docs/github-integration.md).

| Area | Control |
|---|---|
| Least privilege | GitHub App with repository **Contents: read** and **Metadata: read** only; installation tokens are minted with exactly those permissions. No write access, no webhooks, no personal access tokens |
| Installation trust | The callback's `installation_id` is never trusted on its own: the OAuth `code` is exchanged for a short-lived user token (revoked immediately, never stored) and the installation must be among that user's installations |
| State | Random, single-use, 10-minute, bound to user and workspace, stored only as SHA-256; consumed atomically before any GitHub call |
| Redirects | The callback always redirects to a fixed UI path with fixed reason codes; nothing from the request is reflected or used as a target. The UI only follows authorization URLs on github.com or its own callback |
| Encryption at rest | Installation tokens: AES-256-GCM, key from `FORGE_CREDENTIAL_ENCRYPTION_KEY` (no default; startup fails if GitHub is enabled without a valid key), key ids for rotation, ciphertext bound to its row (associated data). Tampered or foreign ciphertext is rejected and replaced by a fresh token |
| Token exposure | Never in API responses, logs, audit details, errors or the browser (regression-tested); tokens go only to the configured GitHub API host; tarball redirects must stay on GitHub hosts and drop the Authorization header |
| Authorization | Membership joins on every query (404 for non-members). Viewer: read snapshots. Editor: discover, link, ingest, retry. Owner: connect, disconnect. A repository is linked only after GitHub confirms the connection's installation can read it; names/URLs are never proof |
| Archive safety | Never extracted to disk, never executed. Streamed with a decompression-bomb byte cap; unsafe paths (absolute, `..`, backslash, drive, control characters) reject the archive; symlinks/hard links never followed; size, file-count and total limits; secrets, VCS internals and dependency/build directories are not indexed |
| Abuse limits | 30 GitHub-calling requests per user per minute (in process); 20 snapshot requests per user per hour (database-backed); one ingestion per repository at a time; GitHub rate limits surface as 429 with `Retry-After` |
| Revocation | Disconnect revokes the cached token (best effort) and deletes its ciphertext; GitHub refusing to mint a token marks the connection revoked. Snapshots stay readable |
| Verification | Mock provider: API, UI and live browser tests. Real App provider: mocked-transport tests only — **live GitHub is unverified until credentials exist** |
| Rate limits vs. revocation (4.1) | Primary and secondary GitHub rate limits (403/429 with `retry-after` or `remaining: 0`) are never treated as authorization failures, so a throttle can't revoke a connection |
| Early token rejection (4.1) | A cached installation token GitHub rejects with 401 is discarded and re-minted once; persistent refusal marks the connection revoked |
| Webhooks (4.2) | Optional; disabled without `FORGE_GITHUB_WEBHOOK_SECRET` (≥ 20 chars). HMAC-SHA256 signature checked in constant time before parsing; body size cap; delivery ids stored for idempotency/replay rejection; pushes only *queue* snapshots for opted-in links whose repository **and** installation ids match an active connection; no payload stored. The one exempted CSRF path is `POST /api/v1/github/webhook`, which never uses the session cookie |
| Relink/unlink (4.2) | Editor role, audited, refused during ingestion; previous links and their snapshots are kept as history (never deleted) |
| Retention (4.2) | Disabled by default; operator-run with a dry run by default; deleting requires `--apply` plus `--confirm-database` matching the connected database (PostgreSQL 19, `forgeos_app`); every deletion is audited first |
| GitHub Enterprise (4.2) | Authorization origin and tarball redirect hosts derive from the configured URLs; nothing GitHub.com-specific is hardcoded |

## Phase 5 controls: repository intelligence

Full threat model and test mapping: [docs/security.md](docs/security.md).

- **No execution.** Repository content is never executed, imported, built or installed. Analysis is static:
  Python `ast` parsing, bounded regex, and manifests parsed as data.
- **Repository text is data, never instructions.** Agents are deterministic. Instruction-like text is only
  reported, with line evidence. The optional AI overview keeps a fixed system message, places repository data
  in a delimited untrusted block, and is labelled unverified.
- **Least privilege.** Agents hold `repo:read` only and the single read-only `repo_snapshot` tool, granted
  per step. The default registry's copy of the tool is unbound and refuses everything.
- **Tenant isolation.** Membership-joined queries return 404 to non-members on every analysis endpoint.
  Starting and retrying analyses needs the editor role.
- **Secrets.** All text is redacted before analysis. Audit entries hold counts only. Errors carry type names
  only.
- **Bounds.** There are limits on files listed and read, bytes per file and in total, request page sizes,
  hourly analysis requests (database-backed) and explain requests per minute.
- **Traceability.** Every evidence path and line range is verified against the snapshot before storage.
  Unverifiable items are dropped and counted.

## Phase 6 controls: engineering execution

The full threat model and test mapping are in [docs/execution-security.md](docs/execution-security.md).

- **Nothing is executed or applied.**
  - Planning, patching, review and validation are static.
  - Patches are stored proposals and are never written to a repository, working tree or GitHub.
  - Sandbox and test execution report **BLOCKED**, because no validated isolation exists.
  - The database refuses validation rows claiming code ran.
- **Path policy.** Every proposed path is normalized and checked against the snapshot:
  - no traversal, absolute, drive, backslash or control-character paths;
  - no VCS, dependency or secret locations;
  - no non-portable names;
  - modify only stored files, and add only inside existing directories, so symlinked directories are unreachable.
- **Untrusted inputs.**
  - Requirements come only from the user's request.
  - Model prompts keep a fixed system message, with redacted repository text in a delimited untrusted block.
  - Model edits outside the plan, or not matching exactly once, are refused.
- **Approvals.**
  - Editor-only, and bound to a plan version, patch version and digest.
  - Invalidated by any later change, and refused for stale or integrity-failed patches.
  - No automatic pathway.
- **Isolation and concurrency.**
  - Membership-joined queries (404 for non-members).
  - Optimistic versions; one active job per task.
  - Job results are discarded if the task changed meanwhile.
  - Per-user hourly request limits.

## Phase 7 controls: execution and patch application

The full threat model is in [docs/execution-threat-model.md](docs/execution-threat-model.md).

- **Separate steps.** Approval never applies anything. Application is a separate editor request naming the patch version and fingerprint. It is re-verified by the API and again by the worker under row locks: approval still valid, digest recomputed from stored rows, base commit, freshness, path policy, per-file base hashes, and resulting diffs.
- **Where changes go.** Patches are applied only to ForgeOS copy-on-write working copies in the database, never to a repository, the host filesystem or GitHub. Rollback refuses if anything changed after the application.
- **No host execution.**
  - Repository code never runs on the host.
  - Test jobs require a validated sandbox. None exists, so the API answers 409 BLOCKED.
  - Commands come only from fixed policy templates.
  - Network access and dependency installation are disabled (code, API and database checks).
  - The environment is an allowlist with ForgeOS-chosen values.
- **Bounds.**
  - Execution jobs: per-project and per-workspace limits, a per-workspace running cap (fairness), hourly request limits.
  - Logs: bounded and redacted.
  - Jobs: a timeout reaper, and interrupted-job recovery.
- **Observability.** `X-Request-ID` on every response. Generic 500 bodies carry a reference, never exception text. Platform status shows queue counts only for the caller's workspaces.

## Code execution

- `DisabledRunner` (current default): executes nothing; results report `executed_code=false`.
- `StaticRunner` (planned): parse/validate files without executing them.
- Phase 7: `SandboxProvider` interface; `DisabledSandboxProvider` (default) and a detection-only `DockerSandboxProvider` both report BLOCKED.
- `DockerRunner` (planned): **not validated** — Docker/WSL/virtualization are unavailable on the dev
  machine. It must not be treated as a security boundary until tested and reviewed.

## Known limitations

- The **login** limiter is in-process memory: it resets on restart and is not shared across instances.
  Registration and member-lookup limits are database-backed.
- `X-Forwarded-For` is ignored unless `FORGE_TRUSTED_PROXIES` is set (default: empty). Behind the local
  Next.js proxy all browser clients share the proxy's IP bucket; see "Client IP and trusted proxies".
- No email verification, password reset, MFA, account lockout notifications or session listing UI.
- Registration reveals whether an email is registered (rate-limited); add-member is generic and
  rate-limited but no invitation flow exists.
- The CSP is verified structurally (headers and nonces on rendered pages), not by a browser e2e test.
- Audit logs are append-only by convention, not enforced by DB permissions.
- Workflow runs execute in the API process; a single API process is required (see `docs/operations.md`).
- With a real provider, task text and earlier step outputs are sent to that provider. Don't put secrets in tasks.
- The creator of a run may approve it: approval separates human from agent, not two humans (no four-eyes rule yet).
- Run event logs are kept until the project is deleted; there is no retention policy yet.
- Paused (`waiting_for_approval`) runs don't count toward active-run quotas. Every action that re-queues a
  run (start, retry, an approval that resumes later steps) is checked against every quota.
- Cancellation is checked between steps: a long agent call (up to the provider timeout) finishes first.
- No spend control yet (reserved `SpendGuard` interface only).
- GitHub integration is verified with the mock provider only; the real App provider awaits credentials.
- Repository snapshots are kept until their project is deleted (no retention policy yet).
