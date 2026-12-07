# Security architecture

This document describes the security architecture of ForgeOS as it is implemented in `forge-api` and `forge-control`.
It covers authentication, roles, CSRF, rate limits, client-IP handling, secrets, tenant isolation, audit logging,
human approval gates, generated-code safety, outbound network restrictions and production start-up checks. It ends
with a table of **implemented controls** and a table of **missing or not yet implemented controls**. `SECURITY.md`
keeps the per-phase control inventory. This document gives the cross-cutting view and links to the detailed docs
instead of repeating them.

> Everything here comes from the source code (`app/security/*`, `app/core/config.py`, `app/main.py`,
> `app/services/*`, `forge_control/providers/*`, `forge_control/execution/*`, `forge_control/appbuilder/preview.py`)
> and from the tests. It describes controls that exist, not planned ones, unless a statement says otherwise.

---

## 1. Authentication

| Aspect | Implementation | Source |
|---|---|---|
| Password hashing | **Argon2id** through `argon2-cffi` `PasswordHasher()` defaults. Hashes are upgraded on login when `check_needs_rehash` says so. Unknown emails are checked against a dummy hash so timing does not reveal whether an account exists. | `app/security/passwords.py`, `services/auth.py` |
| Password policy | 10–128 characters on registration (the upper bound protects the hasher). Emails are normalised to lower case and length-checked. | `schemas/auth.py` |
| Session token | `secrets.token_urlsafe(32)` (256 bits). Only its **SHA-256** hash is stored (`user_sessions.token_hash`, unique). The raw token exists only in the browser cookie. | `app/security/tokens.py`, `models/identity.py` |
| Cookie | Name `forge_session`, or **`__Host-forge_session`** in production (the `__Host-` prefix makes browsers enforce `Secure`, `Path=/` and no `Domain`). `HttpOnly`, `SameSite=Lax`, `Path=/`, `Secure` when `FORGE_ENV=production`. | `core/config.py` `session_cookie_name` / `cookie_secure`, `routes/auth.py` |
| Session TTL | `FORGE_SESSION_TTL_HOURS` (default **168 h** = 7 days). `production_problems()` rejects values above **720 h** in production. `expires_at` is fixed at creation (there is no sliding expiry). `last_seen_at` is updated at most every 5 minutes. | `core/config.py`, `services/auth.py` |
| Session resolution | Cookie values longer than 128 characters are rejected. The session must be unexpired, not revoked, and belong to an active user (`repo.get_active_session`). | `security/deps.py`, `services/auth.py` |
| Logout | `POST /auth/logout` revokes the current session (`revoked_at`). `POST /auth/logout-all` revokes every session of the user. | `services/auth.py` |
| Account states | `users.is_active = false` blocks login. There is no API to deactivate a user. | `services/auth.py` |

Not implemented: email verification, password reset, MFA, session-listing UI (see `SECURITY.md` "Known limitations").

---

## 2. Authorization and roles

Roles live on `workspace_members.role` (CHECK `owner|editor|viewer`) and are ranked by
`ROLE_RANK = {viewer: 1, editor: 2, owner: 3}`.

| Role | Can |
|---|---|
| **viewer** | Read workspaces, members, projects, runs, snapshots, analyses, tasks, patches, App Builder versions; download ZIPs; see the activity feed (filtered) |
| **editor** | + create and update projects (including archiving), start/approve/reject/retry/cancel runs, link repositories and request snapshots, start analyses, create engineering tasks and request plans/patches/reviews, approve or reject patches, create working copies and request application/rollback/execution, generate/modify/restore/approve App Builder versions, start/stop previews |
| **owner** | + rename the workspace, add/remove members and change their roles, connect/disconnect GitHub, set the project execution policy, delete projects, read the **audit log** |

How roles are enforced:

- Every service that touches tenant data calls `tenancy.workspace_access(db, user, id, minimum)` or
  `tenancy.project_access(db, user, id, minimum)`, or a resource-specific equivalent: `runs.run_access`,
  `github.snapshot_access`, `intelligence.analysis_access`, `engineering.task_access`. Each one joins through
  `workspace_members` with `user_id = caller` and then applies `_require(role, minimum)`.
- **Non-member → 404** (`NotFound`), so a resource the caller cannot see looks the same as one that does not exist.
  **Member below the minimum role → 403** (`Forbidden`).
- Ownership can never be granted through the API. `MemberAdd.role` and `MemberRoleUpdate.role` are
  `Literal["editor","viewer"]`. The workspace's owner (`workspaces.owner_id`) cannot be demoted or removed, and the
  last owner cannot be demoted (`services/team.py` locks the owner rows to prevent races).
- Request bodies derive from `InputModel` (`extra="forbid"`), so a smuggled field such as `owner_id` is rejected with
  422. The App Builder request models (`schemas/appbuilder.py`) derive from plain pydantic `BaseModel` instead, so
  this rule does not apply to them.

---

## 3. CSRF and browser protections

`app/security/csrf.py` (`CSRFMiddleware`) handles every non-safe method under `/api/`:

1. **`X-Forge-Request: 1`** must be present. Browsers cannot attach custom headers cross-site without a CORS
   preflight, and **forge-api enables no CORS**.
2. If `Origin` (or else `Referer`) is present, it must be in `FORGE_ALLOWED_ORIGINS`.

A refusal is a 403. The request body is drained up to 64 KiB before the 403 is sent, so clients do not see a
connection reset. The only exemption is `POST /api/v1/github/webhook`, which never reads the session cookie and is
authenticated by HMAC (`X-Hub-Signature-256`, compared with `hmac.compare_digest`). The UI's CSP, HSTS and other
headers are documented in `SECURITY.md` ("Security headers (forge-ui)").

---

## 4. Rate limits and abuse controls

| Mechanism | Used for | Storage | Notes |
|---|---|---|---|
| `LoginRateLimiter` (`security/rate_limit.py`) | Failed logins, keyed by `email:` and `ip:` | In-process sliding window | Per-email limit `FORGE_LOGIN_MAX_FAILURES` (10); per-IP limit `FORGE_LOGIN_MAX_FAILURES_PER_IP` (50); window 300 s. Resets on restart and is not shared between processes. Tracked keys capped at 50 000. |
| `RequestRateLimiter` | GitHub-calling requests per user per minute (30); `explain` per user per minute (60) | In-process | |
| `attempt_limits.retry_after` (`security/attempt_limits.py`) | Registration (per IP and global), failed member lookups, snapshot, analysis, engineering, execution, App Builder and provider-test requests | **`audit_logs`** counts by action (+ IP or actor) within a window | Shared across processes and restarts. An advisory lock (`core/locks.py`) serialises registration and member-lookup checks. Attempts refused *by the limit itself* are not recorded, so a client cannot extend its own lockout. |
| Quotas | Active workflow runs per project/workspace/user/global; engineering jobs per workspace; execution jobs per project/workspace; App Builder builds per workspace | DB counts | 429 with `Retry-After`. |
| Partial unique indexes | At most one active engineering job per task, execution job per working copy, App Builder build per project | DB | See `DATABASE_ARCHITECTURE.md`. |
| Input bounds | Field lengths, list sizes, `limit` query caps, webhook body cap (`FORGE_GITHUB_WEBHOOK_MAX_BODY_BYTES`), ingestion limits (`FORGE_INGEST_MAX_*`), intelligence read limits | Schemas, settings | |

`API_REFERENCE.md` §1.5 has the full list of limit settings.

---

## 5. Client IP and trusted proxies

`app/security/client_ip.py` `resolve_client_ip` feeds the login and registration throttles and `audit_logs.ip`:

- `X-Forwarded-For` is **ignored** unless the TCP peer is in `FORGE_TRUSTED_PROXIES`, which is empty by default.
- When the peer is trusted, the header is walked **right to left**, skipping trusted proxies. The first untrusted
  address is the client. A malformed entry makes the code fall back to the peer address. At most 20 entries are read.
- IPv4-mapped IPv6 addresses are normalised to IPv4.
- `production_problems()` refuses `0.0.0.0/0` or `::/0` as a trusted proxy.
- The local Next.js proxy is deliberately not trusted, because it forwards a browser-supplied `X-Forwarded-For`. The
  dev server is started with `--no-proxy-headers`. See `SECURITY.md` "Client IP and trusted proxies".

---

## 6. Secret management

| Secret | Handling |
|---|---|
| Settings | Every secret setting is a pydantic **`SecretStr`**: `FORGE_DATABASE_URL`, `FORGE_TEST_DATABASE_URL`, `FORGE_LLM_API_KEY`, `FORGE_GROQ_API_KEY`, `FORGE_GEMINI_API_KEY`, `FORGE_OPENROUTER_API_KEY`, `FORGE_JEV_API_KEY`, `FORGE_CREDENTIAL_ENCRYPTION_KEY`, `FORGE_CREDENTIAL_DECRYPTION_KEYS`, `FORGE_GITHUB_CLIENT_SECRET`, `FORGE_GITHUB_PRIVATE_KEY`, `FORGE_GITHUB_WEBHOOK_SECRET`. They are masked in reprs and logs. `env_ignore_empty=True` makes a blank value count as unset, never as an empty secret. |
| Startup errors | `production_problems()`, `github_problems()` and `UnsafeConfiguration` messages name settings, **never values**. |
| GitHub installation tokens | Encrypted at rest with **AES-256-GCM** (`app/security/credentials.py` `CredentialCipher`). Format `v1.<key id>.<base64url(nonce‖ciphertext‖tag)>` with a 12-byte random nonce. The ciphertext is bound to a **context string** (associated data, e.g. `github_installation_token:<id>`), so a ciphertext copied to another row fails to decrypt. Key rotation uses `FORGE_CREDENTIAL_DECRYPTION_KEYS` and `needs_reencryption`. There is **no default key**: when GitHub is enabled without one, the app refuses to start in every environment. Errors (`CredentialError`) never contain plaintext. |
| OAuth state | Only the SHA-256 hash is stored. The state is single use and expires after `FORGE_GITHUB_STATE_TTL_SECONDS`. |
| AI provider keys | `Settings.provider_credentials()` passes keys straight into the forge-control `ProviderPool`, and **a disabled provider never receives its key**. Keys stay inside the adapter object: `__repr__` hides them, and they are never put into errors, results or logs (`providers/pool.py`, `providers/openai_compat.py`). |
| Key scrubbing | Provider error bodies have the API key replaced with `[REDACTED]` before they are surfaced (`openai_compat.py`). Pool messages are capped at 300 characters in `services/ai_providers.py`. Outbound prompt text passes through `forge_control.intelligence.redaction.redact` (secret redaction) in the OpenAI-compatible and Anthropic adapters. Execution logs are stored redacted. Activity-feed details are allow-listed and never include IPs, prompts, notes or error text. |
| API responses | No schema returns tokens, hashes, keys or IPs. `password_hash` is never serialised. `AuditEntryOut` omits `ip`. |

---

## 7. Tenant isolation

See `DATABASE_ARCHITECTURE.md` §5. In summary:

- The workspace is the tenant. Every tenant row reaches a workspace through foreign keys (`project_id`, or
  `workspace_id` directly).
- Every data-access path takes the acting user's id and joins `workspace_members`. There is no "get by id" without a
  user (`repositories/tenancy.py`).
- Non-members get 404, not 403.
- Cross-workspace views (run feed, agent activity, App Builder app list) filter by the caller's memberships. The
  workspace activity feed filters each source by that workspace.
- Per-workspace caps on runs, jobs and builds stop one tenant from starving another.
- **Limitation:** isolation is enforced in the application layer only. There is no PostgreSQL row-level security, and
  all processes use one database role.

---

## 8. Audit logging

`services/audit.py` `record()` adds an `audit_logs` row **in the same transaction** as the change it describes. A row
holds `actor_id`, `workspace_id`, `action`, `target_type`, `target_id`, `ip` and `details` (JSONB).

Recorded actions (from the source):

| Area | Actions |
|---|---|
| Auth | `auth.register`, `auth.register_refused`, `auth.login`, `auth.login_failed`, `auth.logout`, `auth.logout_all` |
| Workspace/team | `workspace.create`, `workspace.update`, `workspace.member_add`, `workspace.member_remove`, `workspace.member_role_change`, `workspace.member_lookup_failed` |
| Projects | `project.create`, `project.update`, `project.delete` |
| Runs | `run.start`, `run.approve`, `run.reject`, `run.retry`, `run.cancel` |
| GitHub/repositories | `github.connect_start`, `github.connect`, `github.connect_failed`, `github.disconnect`, `github.installation_revoked`, `repository.relink`, `repository.unlink`, `repository.update`, `repository.snapshot_request`, `repository.snapshot_webhook`, `repository.analysis_request` |
| Engineering | `engineering.task_create`, `engineering.task_update`, `engineering.{plan\|patch\|review}_request`, `engineering.patch_revise`, `engineering.approve`, `engineering.reject`, `engineering.cancel`, `engineering.job_retry` |
| Execution | `execution.policy_update`, `execution.working_copy_create`, `execution.working_copy_discard`, `execution.apply_request`, `execution.rollback_request`, `execution.run_request`, `execution.cancel`, `execution.retry`, `execution.blocked` |
| App Builder | `appbuilder.generate`, `appbuilder.modify` (via `appbuilder.{kind}`), `appbuilder.restore`, `appbuilder.cancel`, `appbuilder.export`, `appbuilder.approval`, `appbuilder.preview_start`, `appbuilder.preview_stop` |
| AI providers | `ai.provider_test` |

Who can read the log:

- **Owner only**: `GET /workspaces/{id}/audit` (`workspace_access(…, "owner")`) returns the latest 100 rows, without
  IPs.
- **Activity feed** (`GET /workspaces/{id}/activity`, any member, `services/team.py`): owners see every audit action
  except `workspace.member_lookup_failed`. **Editors and viewers see only the allow-list `MEMBER_AUDIT_ACTIONS`**:
  `workspace.create`, `workspace.update`, `workspace.member_add`, `workspace.member_remove`,
  `workspace.member_role_change`, `project.create`, `project.update`, `project.delete`, `appbuilder.approval`. Any
  action added later stays owner-only by default. For everyone, details pass through the `SAFE_DETAILS` key allow-list
  and are truncated to 120 characters.
- Workflow-run approvals are also stored in `approvals`. Engineering decisions are also stored in `approval_records`
  and `engineering_task_events`.

Limitation: the log is append-only by convention. Database permissions do not enforce it.

---

## 9. Human approval gates (nothing is auto-applied)

| Gate | Enforcement |
|---|---|
| Workflow-run approval steps | A run pauses at `waiting_for_approval`. `POST /runs/{id}/approve\|reject` needs editor and the exact `step_key` that is awaiting approval. `approvals.user_id` is NOT NULL with FK RESTRICT ("only people approve"). Resuming re-checks quotas, and archived projects cannot resume. |
| Engineering patches | `POST /engineering-tasks/{id}/approve` requires: task in `awaiting_approval`; matching current `plan_version`/`patch_version`; no active job; validation present with `patch_integrity` and `path_policy` = `passed`; patch not stale. The decision binds (plan version, patch version, **patch digest**). Later changes set `invalidated_at` (`services/engineering.py`, `approval-workflow.md`). |
| Patch application | A separate step: `POST …/applications` with `confirm: "apply"` and the `patch_digest` the person saw. It must equal the approved digest. The patch is applied only to a database **working-copy overlay**. Nothing is written to the host filesystem or pushed to a repository (`models/execution.py`). Rollback needs `confirm: "rollback"`. |
| App Builder versions | `POST /projects/{id}/app/versions/{v}/approval` (editor) records `approved` or `changes_requested` as an `appbuilder.approval` audit row, with optimistic `expected` checking. It is **sign-off only**: approval never runs, previews, installs or deploys code. The ZIP export is the only way generated code leaves ForgeOS. |

Known gap: the creator of a run or task may approve it. There is no four-eyes rule (`SECURITY.md`).

---

## 10. Generated-code safety (no execution)

ForgeOS stores, diffs, validates statically and exports generated code. **It does not execute it**, either in the API
process or in forge-control.

| Control | Evidence |
|---|---|
| Workflow runner | `RunDispatcher` is built with `DisabledRunner()`. The comment in `app/main.py` reads *"nothing ever executes code"*. |
| `execution_mode` | `Literal["disabled","static","docker"]`, default **`disabled`**. `/platform` always reports `execution_mode: "disabled"`, `executes_code: false`. |
| Sandbox provider | `build_sandbox_provider()` returns `DisabledSandboxProvider` (anything other than `docker`) or the detection-only `DockerSandboxProvider`. Both report `available=False, validated=False`, and `run()` returns *blocked*. Execution jobs therefore end `blocked` (audit `execution.blocked`). |
| Database constraints | `patch_validation_results` CK `executed_code = false`; `execution_jobs` CK `executed_code = false OR kind = 'test'`; `execution_policies` CK `network = 'none'` and `dependency_install = false`. |
| App Builder preview | `build_preview_provider()` returns `DisabledPreviewProvider` (default) or the detection-only `ContainerPreviewProvider`. Neither can run code, so `POST …/preview` records an `app_previews` row with status **`blocked`** and the list of missing prerequisites. Even if a provider were validated in future, `safe_preview_url` accepts only `http://` loopback URLs on ports 1024–65535 with no credentials. |
| ZIP export | Paths are re-validated (`files_from_json`). Entries are regular files with mode `0644` (never symlinks or executables), under one root folder. The response sets `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. |
| Snapshots | Ingested repository content is stored as text only. Binary and oversized files keep metadata only, and secret-like files are skipped (`repository_snapshots.skipped`). See `github-integration.md` "Archive safety". |

The detailed threat model is in `execution-security.md`, `execution-threat-model.md` and `sandbox-architecture.md`.

---

## 11. Outbound network restrictions that exist

| Path | Restriction |
|---|---|
| OpenAI-compatible adapters (Groq, Gemini, OpenRouter) | **Fixed `https://` endpoint constants per preset**. The base URL cannot be configured. A custom `urllib` opener **does not follow redirects**, because following one would forward the `Authorization` header to another host. A redirect response becomes a `ProviderError`. Every request has an explicit timeout. Retries are bounded (`FORGE_LLM_MAX_RETRIES` 0–5), and total retry wait is capped. Oversized requests are refused before they are sent. |
| Provider pool connection tests | Fixed https models endpoints, plus OpenRouter `/api/v1/key`, through the same no-redirect opener. 0 tokens. |
| Paid-model block | Groq and Gemini allow only allow-listed models. OpenRouter allows only pinned `:free` variants and must prove $0 pricing before the first call. With `FORGE_LLM_PROVIDER` set to `groq` or `openrouter`, `Settings` refuses a paid `FORGE_LLM_MODEL` at start-up. Disabled providers are refused, never re-routed. |
| GitHub | `FORGE_GITHUB_API_URL` and `FORGE_GITHUB_WEB_URL` are validated (`http(s)`, no query or fragment), and production requires https. Requests have a timeout (`FORGE_GITHUB_HTTP_TIMEOUT_SECONDS`). Requested permissions are read-only. See `github-integration.md`. |
| Callback redirects | `/github/callback` redirects only to fixed UI paths, never to a URL taken from the request. |
| Execution | Policy `network` is constrained to `none` at the database level. No code runs. |

---

## 12. Production start-up checks

`create_app()` raises `UnsafeConfiguration` and refuses to start when there are problems:

`Settings.production_problems()` (only when `FORGE_ENV=production`):

- `FORGE_DATABASE_URL` is not set.
- `FORGE_ALLOWED_ORIGINS` is not set explicitly, is empty, includes a non-`https` origin, or includes a local host
  (`localhost`, `127.0.0.1`, `::1`, `0.0.0.0`, `*.localhost`).
- `FORGE_SESSION_TTL_HOURS` is above 720.
- `FORGE_TRUSTED_PROXIES` contains `0.0.0.0/0` or `::/0`.
- `FORGE_GITHUB_PROVIDER=mock`.
- With the GitHub App provider: `FORGE_GITHUB_API_URL`, `FORGE_GITHUB_WEB_URL` or the callback URL is not https.

Other start-up checks:

- **Any environment:** `github_problems()`. When GitHub is enabled, the encryption key must be present, the callback
  must be `<allowed origin>/api/v1/github/callback`, the App credentials must be complete, and the webhook secret must
  be at least 20 characters. An invalid encryption key spec also stops start-up.
- **Production:** a requested LLM provider that fell back to the mock (`provider_selection.fallback_reason`) stops
  start-up.
- **Any environment:** validators reject malformed origins and proxies, non-positive limits, an unknown
  `FORGE_LLM_PROVIDER`, an unknown entry in `FORGE_AI_ENABLED_PROVIDERS`, and a default provider that is not enabled.
- **Production:** OpenAPI and Swagger docs are disabled.

---

## 13. Implemented controls vs missing controls

### Implemented controls

| Area | Control |
|---|---|
| Authentication | Argon2id hashing with rehash; timing-safe unknown-email path; 256-bit session tokens stored only as hashes; `HttpOnly`/`SameSite=Lax`/`Secure` and `__Host-` cookie in production; session TTL with a 30-day production cap; logout and logout-all |
| Authorization | Owner/editor/viewer ranking enforced in every service; 404 for non-members; ownership never grantable; last-owner protection; `extra="forbid"` request bodies |
| CSRF | Custom header plus Origin/Referer allow-list on all `/api/` mutations; no CORS; only the HMAC-signed webhook is exempt |
| Abuse limits | In-process login and GitHub/explain limiters; database-backed limits for registration, member lookup and per-feature requests; quotas and per-workspace caps; partial unique indexes on active jobs; bounded inputs |
| Client IP | Trusted-proxy policy, rightmost-untrusted parsing, refusal of `0.0.0.0/0` in production |
| Secrets | `SecretStr` settings; AES-256-GCM with context binding and key rotation for GitHub tokens; hashed OAuth state; provider keys confined to the pool and withheld from disabled providers; key scrubbing and outbound secret redaction; no secrets in responses or startup errors |
| Tenant isolation | Membership-joined data access throughout; per-workspace fairness caps |
| Audit | Transactional audit rows for security-relevant and state-changing actions; owner-only audit endpoint without IPs; allow-listed activity feed for non-owners |
| Human approval | Run step approvals by people only; digest-bound engineering approvals invalidated on change; separate confirmed apply/rollback; App Builder sign-off that never executes |
| No code execution | `DisabledRunner`; `execution_mode=disabled`; Disabled/detection-only sandbox and preview providers; DB constraints on `executed_code`, network and dependency install; safe ZIP export |
| Network | Fixed https provider endpoints; no redirect following; timeouts and bounded retries; paid-model block; read-only GitHub permissions; fixed callback redirects |
| Configuration | `production_problems()`, `github_problems()` and fail-fast `UnsafeConfiguration`; docs disabled in production; request correlation IDs |

### Missing or not yet implemented controls

| Area | Gap | Source / note |
|---|---|---|
| Code execution | **No sandboxed execution exists.** No validated container or VM runtime; tests are not run and previews are always `blocked`. | `sandbox.py`, `preview.py`, `execution-security.md` |
| Remote execution (Phase 4 contract, `forge_control/execution/remote.py`) | Not wired into the API. Open items before it could be: **(1)** `PreviewSigner.issue` puts the preview token in the URL query (`?t=<token>`); it should be exchanged for a cookie. **(2)** Owner binding is only verified inside `PreviewSigner.verify`; **per-request owner checks at the API layer** do not exist yet. **(3)** `FakeRemoteProvider` uses a hard-coded test signing key; a **server-managed signing key** (configuration, rotation) is needed. | `remote.py` |
| Login throttling | In-memory, per process: resets on restart and is not shared across instances | `rate_limit.py`, `SECURITY.md` |
| Account lifecycle | No email verification, password reset, MFA, session-listing UI, or user deactivation/deletion API | `SECURITY.md` |
| Account enumeration | Registration reveals whether an email is registered (rate-limited) | `services/auth.py` |
| Four-eyes approval | The creator of a run or task may approve it | `SECURITY.md` |
| Database-level isolation | No row-level security; one DB role for every process | — |
| Audit integrity | Append-only by convention only; no DB permission enforcement or tamper evidence | `SECURITY.md` |
| Spend control | Reserved `SpendGuard` interface only | `SECURITY.md` |
| Retention | Run events kept until project deletion; snapshot retention off by default | `SECURITY.md`, `config.py` |
| Scaling | Workers run inside the API process; a single API process is required | `operations.md` |
| GitHub | Verified only against the mock provider; the real App flow awaits credentials | `github-integration.md` |
| Prompt data exposure | With a real provider, task text and repository excerpts (redacted) are sent to that provider | `SECURITY.md` |

---

## Related docs

- [SECURITY.md](../SECURITY.md): per-phase control inventory, known limitations, reporting
- [security.md](security.md): repository intelligence security
- [execution-security.md](execution-security.md), [execution-threat-model.md](execution-threat-model.md), [sandbox-architecture.md](sandbox-architecture.md)
- [github-integration.md](github-integration.md): GitHub App, token encryption, webhooks, archive safety
- [approval-workflow.md](approval-workflow.md): engineering approval states and invalidation
- [operations.md](operations.md): deployment assumptions, backup, recovery
- [production-readiness.md](production-readiness.md): gap analysis
- [API_REFERENCE.md](API_REFERENCE.md), [DATABASE_ARCHITECTURE.md](DATABASE_ARCHITECTURE.md)
