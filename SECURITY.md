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
| Login abuse | Sliding-window limiter on failed logins per email and per IP → 429 + `Retry-After` |
| Authorization | Every workspace/project query joins `workspace_members` for the acting user. Non-members get **404** (undiscoverable). Roles: viewer < editor < owner. Ownership cannot be granted or transferred via the API. |
| Input validation | Pydantic models with `extra="forbid"` (smuggled `owner_id`/`workspace_id` → 422), length limits, email normalisation, UUID path params |
| Data exposure | Response schemas never include password hashes, session hashes or credentials |
| Audit | register, login, failed login, logout(-all), workspace create/update, member add/remove, project create/update/delete — written in the same transaction as the change |
| Secrets | `.env` git-ignored; `SecretStr` settings; DB setup sends a SCRAM verifier, never the plaintext password, to PostgreSQL |
| Database | Dedicated least-privilege role `forgeos_app` (no superuser/createdb/createrole); `CONNECT` revoked from `PUBLIC` on ForgeOS databases |
| Control layer | forge-control cannot import API/DB code (test-enforced); decisions cannot carry approval/auth overrides (test-enforced) |
| Execution | Disabled. No repository code runs anywhere. Execution request paths are validated (no absolute, `..`, drive, `\`, `:`, NUL). |
| Headers | `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`; API docs disabled in production |

## Phase 3 controls: workflow runs

| Area | Control |
|---|---|
| Tenant isolation | Every run, step, event and approval query joins the run's project to `workspace_members` for the acting user. Non-members get **404** on every run endpoint. Removing a member revokes access immediately |
| Roles | Viewers read; starting, approving, rejecting, cancelling and retrying need `editor`/`owner` (403 otherwise). Roles are per workspace |
| Approvals | Recorded against a real user (`approvals.user_id`, required) with decision, comment and timestamp. Only a `requires_approval` step pauses a run. Agents cannot request, grant or skip approval (non-terminal agent statuses are invalid output), and `Decision` has no approval/authorization field. Decisions lock the run row (`FOR UPDATE`), so concurrent approve/reject yields exactly one decision |
| Input validation | Run inputs use `extra="forbid"`: smuggled `created_by`, `project_id`, `status`, `user_id` etc. are rejected with 422. Task ≤ 10 000 chars, comment ≤ 2 000, step output JSON ≤ 256 KB |
| CSRF | Run mutations are covered by the same `X-Forge-Request` + Origin middleware (regression-tested per endpoint) |
| Audit | `run.start`, `run.approve`, `run.reject`, `run.cancel`, `run.retry` with actor, workspace and details |
| Resource limits | At most `FORGE_MAX_ACTIVE_RUNS_PER_PROJECT` (default 5) runs queued or running per project, enforced under a project row lock; more starts or retries get 429 |
| Tool permissions | Agents get only the tools their spec requires, and only with permissions granted by the workflow step |
| Agent isolation | Each step gets private deep copies of earlier results and params. Agent log events are capped at 200 per step, with messages truncated to 2 000 chars and attributed to the agent's own step, so an agent can't flood the log or write events for other steps |
| Secrets | Provider and JEV keys are `SecretStr` server settings; never logged, returned or sent to the UI |
| Execution | Still disabled: agents produce proposals only, no repository or user code runs, Docker runner not enabled |

## Code execution

- `DisabledRunner` (current default): executes nothing; results report `executed_code=false`.
- `StaticRunner` (planned): parse/validate files without executing them.
- `DockerRunner` (planned): **not validated** — Docker/WSL/virtualization are unavailable on the dev
  machine. It must not be treated as a security boundary until tested and reviewed.

## Known limitations

- Rate-limit state is in-process memory: resets on restart, not shared across instances.
- `X-Forwarded-For` is trusted only from `FORGE_TRUSTED_PROXIES` (default: localhost, for the Next.js proxy).
  In production behind other proxies this must be configured correctly.
- No email verification, password reset, MFA, account lockout notifications or session listing UI.
- Adding a member by email reveals to a workspace **owner** whether that email has an account.
- No Content-Security-Policy yet.
- Audit logs are append-only by convention, not enforced by DB permissions.
- Workflow runs execute in the API process; a single API process is required (see `docs/operations.md`).
- With a real provider, task text and earlier step outputs are sent to that provider. Don't put secrets in tasks.
- The creator of a run may approve it: approval separates human from agent, not two humans (no four-eyes rule yet).
- Run event logs are kept until the project is deleted; there is no retention policy yet.
- The active-run cap limits queued + running runs created by start and retry. Approving a paused run re-queues it
  without the cap check, so the queue can exceed the cap by the number of runs a person approves (execution stays
  limited to the dispatcher's 2 worker threads).
- Open (low): a simultaneous retry and project delete on the same project can deadlock; Postgres aborts one
  request (an error response, no data corruption). A fix with consistent project → run lock ordering is planned.
