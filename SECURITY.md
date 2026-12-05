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
