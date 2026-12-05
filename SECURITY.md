# Security

ForgeOS is a **proof of concept**. It is not production-hardened. This document states what is
designed, what is implemented, and what is not.

## Reporting

Report suspected vulnerabilities privately to the maintainers; do not open public issues.

## Threat model (summary)

- Multiple independent developers share one deployment: **tenant isolation is mandatory**.
- **Repository code is untrusted.** It may be malicious.
- LLM output is untrusted. It may propose harmful changes or attempt prompt injection via repo content.
- Credentials (GitHub tokens, LLM keys, JEV keys) must never reach the browser or logs.

## Controls

| Control | Status |
|---|---|
| Module boundary: control layer has no auth/DB access (test-enforced) | Implemented (Phase 1) |
| Secrets typed `SecretStr`, masked in reprs; safe defaults (mock, execution disabled) | Implemented (Phase 1) |
| Execution request path validation (no absolute, `..`, drive, `\`, `:` or NUL paths) | Implemented (Phase 1) |
| Tool least privilege (agents get only declared tools; permission-checked resolve) | Implemented (Phase 1) |
| Decisions cannot carry approval/auth overrides (test-enforced) | Implemented (Phase 1) |
| Argon2id password hashing, server-side sessions (hashed IDs), httpOnly cookies | Phase 2 |
| CSRF: Origin check + required `X-Forge-Request` header on mutations | Phase 2 |
| Membership-scoped queries; 404 for non-members; audit log | Phase 2 |
| GitHub tokens encrypted at rest (Fernet), never returned to client | Phase 4 |
| Repo access via GitHub API (no host `git clone`, no hooks) | Phase 4 |
| Changes applied only after explicit approval, to a new branch, never the default branch | Phase 4 |

## Code execution

- **No mode executes repository code on the host.**
- `DisabledRunner` (default): executes nothing.
- `StaticRunner` (Phase 4): parses/validates proposed files without executing them.
- `DockerRunner` (later): designed with `--network none`, read-only root FS, non-root user, CPU/memory/PIDs
  limits and timeouts. **Not validated**: Docker is unavailable on the current development machine.
  Do not treat it as a security boundary until it has been tested and reviewed.

## Known limitations

- No rate limiting beyond a basic login limiter (Phase 2), no WAF, no secret rotation, no SSO.
- Background runs execute in-process; a restart loses in-flight runs.
