# API reference (`forge-api`)

This document lists every HTTP route of the ForgeOS API, grouped by router (`forge-api/app/api/routes/*.py`). For each
route it gives the method, path, purpose, minimum role, request and response schemas (`forge-api/app/schemas/`) and
the service that implements it. All routes are mounted under **`/api/v1`** (`API_PREFIX` in `app/main.py`). Section 1
describes the conventions that apply everywhere. Section 15 has concrete JSON examples.

> This document was written from the route, schema and service source. Outside production, the OpenAPI document is
> served at `/api/openapi.json` and Swagger UI at `/api/docs`. Both are disabled when `FORGE_ENV=production`.

---

## 1. Conventions

### 1.1 Authentication

| Dependency (`app/security/deps.py`) | Meaning |
|---|---|
| `CurrentUser` | Requires a valid session cookie (`forge_session`, or `__Host-forge_session` in production). Missing, oversized (>128 chars), expired or revoked → **401** (`Not authenticated` / `Session expired or invalid`). |
| `OptionalUser` | The user or `None`. Used only by `GET /github/callback`, which redirects to `/login?github=signin` instead of answering 401. |
| none | `GET /health`, `POST /auth/register`, `POST /auth/login`, `POST /github/webhook` (HMAC-signed). |

### 1.2 Authorization (roles)

Roles are `viewer < editor < owner` (`ROLE_RANK`). Services check them with `tenancy.workspace_access(…, minimum)`,
`tenancy.project_access(…, minimum)`, or the equivalent `run_access`, `snapshot_access`, `analysis_access` and
`task_access` helpers, which all go through `_require`.

- **Not a member → 404** (the resource is undiscoverable).
- **Member below the minimum role → 403** `"This action requires the <role> role"`.

In the tables below, **Role** is the minimum role in the resource's workspace. `—` means authenticated only, with no
workspace check.

### 1.3 CSRF (all mutations)

`app/security/csrf.py` applies to every `POST`/`PUT`/`PATCH`/`DELETE` under `/api/`, including login and register:

1. The header **`X-Forge-Request: 1`** is required. Without it the response is **403** `Missing CSRF header`.
2. If the request carries `Origin` (or else `Referer`), that origin must be in `FORGE_ALLOWED_ORIGINS`. Otherwise
   the response is **403** `Origin not allowed`.

The only exemption is `POST /api/v1/github/webhook`, which is authenticated by HMAC signature. In the tables below,
every non-GET route needs CSRF unless a row says otherwise.

### 1.4 Errors

Every error body is `{"detail": "<message>"}` (`app/main.py` `_domain_error`).

| Status | Source |
|---|---|
| 400 | Webhook header or payload problems |
| 401 | `Unauthorized`: no or invalid session, wrong login credentials |
| 403 | `Forbidden` (role too low) or CSRF refusal |
| 404 | `NotFound`: unknown resource, or you are not a member |
| 409 | `Conflict`: state conflicts, stale versions, archived projects, duplicates. Any database `IntegrityError` also becomes `409 Conflicting data`. |
| 413 | Webhook body over `FORGE_GITHUB_WEBHOOK_MAX_BODY_BYTES` |
| 422 | Pydantic validation, unknown or disabled AI provider, invalid cursor. Request bodies built on `InputModel` reject unknown fields. The App Builder bodies are plain `BaseModel`s, which ignore unknown fields. |
| 429 | `TooManyRequests`, always with a **`Retry-After`** header (seconds) |
| 503 | `UpstreamUnavailable` (GitHub failed or unreachable) or no database configured |

Every response carries an **`X-Request-ID`** header (`app/core/request_id.py`).

### 1.5 Rate limits that can return 429

| Limit | Setting(s) | Storage |
|---|---|---|
| Failed logins per email / per IP | `FORGE_LOGIN_MAX_FAILURES`, `FORGE_LOGIN_MAX_FAILURES_PER_IP`, `FORGE_LOGIN_WINDOW_SECONDS` | in-process |
| Registrations per IP / globally | `FORGE_REGISTER_MAX_PER_IP`, `FORGE_REGISTER_MAX_GLOBAL`, `FORGE_REGISTER_WINDOW_SECONDS` | audit log (DB) |
| Failed member lookups per user | `FORGE_MEMBER_LOOKUP_MAX_FAILURES`, `FORGE_MEMBER_LOOKUP_WINDOW_SECONDS` | audit log |
| Active workflow runs per project / workspace / user / global | `FORGE_MAX_ACTIVE_RUNS_PER_*` | DB counts |
| GitHub-calling requests per user per minute | `FORGE_GITHUB_REQUESTS_PER_MINUTE` | in-process |
| Snapshot requests per user per hour | `FORGE_INGEST_MAX_REQUESTS_PER_HOUR` | audit log |
| Analysis requests per user per hour; explain per minute | `FORGE_INTELLIGENCE_MAX_REQUESTS_PER_HOUR`; `FORGE_INTELLIGENCE_EXPLAIN_PER_MINUTE` | audit log; in-process |
| Engineering tasks and requests per user per hour; active jobs per workspace | `FORGE_ENGINEERING_MAX_TASKS_PER_HOUR`, `FORGE_ENGINEERING_MAX_REQUESTS_PER_HOUR`, `FORGE_ENGINEERING_MAX_ACTIVE_JOBS_PER_WORKSPACE` | audit log; DB counts |
| Execution requests per user per hour; active jobs per project / workspace | `FORGE_EXECUTION_MAX_REQUESTS_PER_HOUR`, `FORGE_EXECUTION_MAX_ACTIVE_PER_PROJECT`, `FORGE_EXECUTION_MAX_ACTIVE_PER_WORKSPACE` | audit log; DB counts |
| App Builder requests per user per hour (builds, restores, previews); active builds per workspace | `FORGE_APP_BUILDER_MAX_REQUESTS_PER_HOUR`, `FORGE_APP_BUILDER_MAX_ACTIVE_PER_WORKSPACE` | audit log; DB counts |
| AI provider connection tests | fixed: 30 per user per hour (`MAX_TESTS_PER_HOUR`) | audit log |

---

## 2. Health (`routes/health.py`)

| Method | Path | Auth | Response | Notes |
|---|---|---|---|---|
| GET | `/health` | none | `HealthResponse` {`status`, `api_version`, `control_version`, `database`: `ok`\|`unavailable`\|`not_configured`} | Runs `SELECT 1`. Never raises and never exposes configuration. |

## 3. Auth (`routes/auth.py` → `services/auth.py`)

| Method | Path | Auth | Request | Response | Errors |
|---|---|---|---|---|---|
| POST | `/auth/register` | none (CSRF) | `RegisterRequest` {`email`, `password` 10–128, `display_name` 1–100} | **201** `UserOut`, plus a session cookie. Also creates a personal workspace with the user as `owner`. | 409 email in use; 429 registration limit |
| POST | `/auth/login` | none (CSRF) | `LoginRequest` {`email`, `password`} | `UserOut`, plus a session cookie | 401 `Invalid email or password`; 429 |
| POST | `/auth/logout` | session | — | **204**; revokes this session and clears the cookie | 401 |
| POST | `/auth/logout-all` | `CurrentUser` | — | **204**; revokes every session of the user | 401 |
| GET | `/auth/me` | `CurrentUser` | — | `UserOut` {`id`, `email`, `display_name`, `created_at`} | 401 |

Cookie attributes: `HttpOnly`, `SameSite=Lax`, `Path=/`, `Max-Age = FORGE_SESSION_TTL_HOURS × 3600`, and `Secure`
in production.

## 4. Workspaces and members (`routes/workspaces.py` → `services/tenancy.py`, `services/team.py`, `services/audit.py`)

| Method | Path | Role | Request | Response | Errors |
|---|---|---|---|---|---|
| GET | `/workspaces` | — (own memberships) | — | `list[WorkspaceOut]` (with `role`, `project_count`) | |
| POST | `/workspaces` | — | `WorkspaceCreate` {`name`, `description`≤500} | **201** `WorkspaceOut` (caller becomes owner) | 422 |
| GET | `/workspaces/{workspace_id}` | viewer | — | `WorkspaceOut` | 404 |
| PATCH | `/workspaces/{workspace_id}` | **owner** | `WorkspaceUpdate` {`name`?, `description`?} | `WorkspaceOut` | 403/404 |
| GET | `/workspaces/{workspace_id}/members` | viewer | — | `list[MemberOut]` {`user_id`, `email`, `display_name`, `role`} | 404 |
| POST | `/workspaces/{workspace_id}/members` | **owner** | `MemberAdd` {`email`, `role`: `editor`\|`viewer` (default viewer)} | **201** `MemberOut` | 404 generic "could not add" (the response never says whether the email is registered); 409 already a member; 429 failed lookups |
| PATCH | `/workspaces/{workspace_id}/members/{member_id}` | **owner** | `MemberRoleUpdate` {`role`: `editor`\|`viewer`} | `MemberOut` | 409 the workspace owner cannot change role / last owner; 404 |
| DELETE | `/workspaces/{workspace_id}/members/{member_id}` | owner, or **self** (any role) | — | **204** | 409 the workspace owner cannot be removed; 404 |
| GET | `/workspaces/{workspace_id}/activity` | viewer | query `limit` 1–100 (50), `cursor`, `source` (repeatable: `audit`\|`run`\|`engineering`\|`app`) | `ActivityPage` {`items[]`, `next_cursor`} | 422 invalid cursor |
| GET | `/workspaces/{workspace_id}/projects` | viewer | — | `list[ProjectOut]` | 404 |
| POST | `/workspaces/{workspace_id}/projects` | **editor** | `ProjectCreate` {`name`, `description`≤2000} | **201** `ProjectOut` | 409 duplicate name |
| GET | `/workspaces/{workspace_id}/audit` | **owner** | — | `list[AuditEntryOut]` (latest 100; `id`, `action`, `actor_id`, `target_type`, `target_id`, `details`, `created_at`; **no IP**) | 403/404 |

What the activity feed shows depends on the role. Owners see every audit action except `workspace.member_lookup_failed`.
Editors and viewers see only the allow-listed `MEMBER_AUDIT_ACTIONS`. Detail keys are filtered through `SAFE_DETAILS`
for everyone (`services/team.py`).

## 5. Projects (`routes/projects.py` → `services/tenancy.py`)

| Method | Path | Role | Request | Response | Errors |
|---|---|---|---|---|---|
| GET | `/projects/{project_id}` | viewer | — | `ProjectOut` | 404 |
| PATCH | `/projects/{project_id}` | **editor** | `ProjectUpdate` {`name`?, `description`?, `status`?: `active`\|`archived`} | `ProjectOut` | 409 duplicate name. Archiving cancels queued runs and asks running runs to stop. |
| DELETE | `/projects/{project_id}?confirm=<project name>` | **owner** | query `confirm` | **204** | 409 confirmation mismatch, or the project has running workflow runs |

## 6. Catalog and platform (`routes/catalog.py` → `services/catalog.py`, `services/status.py`)

| Method | Path | Role | Response |
|---|---|---|---|
| GET | `/agents` | — | `list[AgentOut]` from the forge-control registries |
| GET | `/workflows` | — | `list[WorkflowOut]` |
| GET | `/platform` | — | `PlatformOut` (`llm_provider`, `llm_simulated`, `llm_fallback_reason`, `llm_requested`, `llm_model`, `ai_patch_generation`, `decision_engine`, …, `execution_mode` (always reported `disabled`), `executes_code: false`, `execution_note`) |
| GET | `/platform/status` | — | Untyped `dict`: worker liveness, integrations, sandbox and provider status, queue depth for the caller's workspaces |

## 7. AI providers (`routes/ai_providers.py` → `services/ai_providers.py`)

| Method | Path | Role | Request | Response | Errors |
|---|---|---|---|---|---|
| GET | `/ai/providers` | — | — | `ProvidersOut` {`providers[]`, `default`, `selection_available`} | 401 |
| POST | `/ai/providers/{key}/test` | — (CSRF) | optional `ConnectionTestIn` {`model`?}; `key` matches `^[a-z0-9_-]+$` (≤32) | `ConnectionTestOut` {`provider`, `ok`, `kind`, `message`, `latency_ms`, `model`, `free_tier`} | **422** unknown provider, `mock`, or a provider disabled on this server (`"Provider '<key>' is disabled on this server. Available: …"`); **409** the server has no provider pool; **429** more than 30 tests per user per hour |

- **`GET /ai/providers` lists only enabled providers.** The `EnabledPool` wrapper hides every provider that is not in
  `FORGE_AI_ENABLED_PROVIDERS`. The **default configuration is `("groq",)`**, so only Groq is listed. `mock` is never
  listed. Each entry has `key`, `label`, `configured` (a key is present), `models`, `default_model`, `free_tier`
  (`verified`\|`attested`\|`unverified`) and `note`. API keys are never returned.
- **`POST /ai/providers/{key}/test`** is a **0-token** connection test. The pool only calls the provider's models
  endpoint (plus OpenRouter's key-status endpoint) and runs off the event loop. Each attempt is recorded as an
  `ai.provider_test` audit row **before** the call, so slow or failing tests still count toward the limit of 30 per
  user per hour. A provider without a key answers `200` with `ok: false, kind: "not_configured"`. An exception inside
  the pool answers `ok: false, kind: "error"` with a generic message.
- Builds and jobs that accept a per-request `provider`/`model` (App Builder `AppCreate`, `ChangeRequest`,
  `RebuildRequest`; engineering `PlanRequest`, `PatchRequest`, `ReviewRequest`, `RetryRequest`) are validated the same
  way: disabled or unknown → **422**, no key → **409**, `model` without `provider` → 422.

## 8. Workflow runs (`routes/runs.py` → `services/runs.py`, `services/run_quotas.py`)

| Method | Path | Role | Request | Response | Errors |
|---|---|---|---|---|---|
| POST | `/projects/{project_id}/runs` | **editor** | `RunCreate` {`workflow_key` `^[a-z][a-z0-9_.-]{1,63}$`, `task` 3–10000} | **201** `RunDetailOut` | 404 unknown workflow; 409 archived project; 429 run quota |
| GET | `/projects/{project_id}/runs` | viewer | query `before` (run id), `limit` 1–100 | `list[RunSummaryOut]` | 404 |
| GET | `/runs/{run_id}` | viewer | — | `RunDetailOut` (steps, approvals, `role`, `retry_limit`) | 404 |
| GET | `/runs/{run_id}/steps/{step_key}` | viewer | — | `StepOut` | 404 |
| GET | `/runs/{run_id}/events` | viewer | query `after` ≥0, `limit` 1–500 | `list[RunEventOut]` | 404 |
| POST | `/runs/{run_id}/approve` | **editor** | `ApprovalDecisionIn` {`step_key`, `comment`?} | `RunDetailOut` | 409 not waiting for approval, wrong step, archived project; 429 quota on resume |
| POST | `/runs/{run_id}/reject` | **editor** | `RejectionIn` {`step_key`, `comment` (required)} | `RunDetailOut` | 409 |
| POST | `/runs/{run_id}/retry` | **editor** | — | `RunDetailOut` | 409 not failed or retry limit reached; 429 |
| POST | `/runs/{run_id}/cancel` | **editor** | — | `RunDetailOut` | 409 |

### Cross-project activity (`routes/activity.py` → `services/activity.py`)

| Method | Path | Role | Request | Response |
|---|---|---|---|---|
| GET | `/runs` | — (all member workspaces) | query `status` (comma list of run statuses), `limit` 1–100, `before` | `list[RunFeedItemOut]`; 422 unknown status |
| GET | `/agents/activity` | — (member workspaces) | query `days` 1–30 | `AgentActivityOut` |

## 9. GitHub, repositories, snapshots (`routes/github.py` → `services/github.py`, `services/github_webhooks.py`)

| Method | Path | Role | Request | Response | Errors |
|---|---|---|---|---|---|
| GET | `/github/status` | — | — | `GitHubStatusOut` (`mode`, `enabled`, `simulated`, `permissions` (read-only), `limits`, `authorize_origin`, `webhooks_enabled`) | |
| GET | `/workspaces/{id}/github/connections` | viewer | — | `list[ConnectionOut]` | 404 |
| POST | `/workspaces/{id}/github/connect` | **owner** | — | `ConnectStartOut` {`authorize_url`, `expires_at`} | 409/503 when GitHub is disabled or failing; 429 |
| GET | `/github/callback` | `OptionalUser`; **owner** checked again | query `state`, `code`, `installation_id`, `setup_action` | **303** redirect to a fixed UI path (`/workspaces/{id}?github=connected\|error`) | Not in the schema. Single-use hashed state. |
| DELETE | `/workspaces/{id}/github/connections/{connection_id}` | **owner** | — | `ConnectionOut` (status `revoked`) | 404 |
| GET | `/workspaces/{id}/github/connections/{connection_id}/repositories` | **editor** | query `page`, `per_page` ≤100 | `RepositoryPageOut` | 429, 503 |
| GET | `/projects/{project_id}/repository` | viewer | — | `ProjectRepositoryOut \| null` | |
| PUT | `/projects/{project_id}/repository` | **editor** | `LinkRepositoryIn` {`connection_id`, `repository_id`, `replace`, `auto_ingest`?} | `ProjectRepositoryOut` | 409 already linked without `replace` |
| PATCH | `/projects/{project_id}/repository` | **editor** | `RepositoryUpdateIn` {`auto_ingest`} | `ProjectRepositoryOut` | |
| DELETE | `/projects/{project_id}/repository` | **editor** | — | **204** (the link is kept as history) | |
| POST | `/projects/{project_id}/repository/snapshots` | **editor** | `SnapshotRequestIn` {`branch`?} | **202** new / **200** existing `SnapshotOut` | 429, 503 |
| GET | `/projects/{project_id}/repository/snapshots` | viewer | — | `list[SnapshotOut]` | |
| GET | `/snapshots/{snapshot_id}` | viewer | — | `SnapshotOut` | 404 |
| POST | `/snapshots/{snapshot_id}/retry` | **editor** | — | **202** `SnapshotOut` | 409 |
| GET | `/snapshots/{snapshot_id}/tree` | viewer | query `path`, `after` (`^[df]:.+$`), `limit` ≤1000 | `TreeOut` | 409 snapshot not completed; 404 |
| GET | `/snapshots/{snapshot_id}/files` | viewer | query `prefix`, `after`, `limit` ≤1000 | `list[SnapshotFileOut]` | 409 |
| GET | `/snapshots/{snapshot_id}/file` | viewer | query `path` | `FileContentOut` (`content` null for binary or too large) | 404, 409 |
| POST | `/github/webhook` | **no session; CSRF-exempt**; HMAC `X-Hub-Signature-256` | raw GitHub payload | **202** processed / **200** already seen `{"status": outcome}` | 404 when no webhook secret is set; 413; 401 bad signature; 400 bad headers or JSON |

## 10. Repository intelligence (`routes/intelligence.py` → `services/intelligence.py`)

| Method | Path | Role | Request | Response | Errors |
|---|---|---|---|---|---|
| POST | `/snapshots/{snapshot_id}/analyses` | **editor** | — | **202** new / **200** existing `AnalysisOut` | 409 snapshot not ready; 429 |
| GET | `/projects/{project_id}/analyses` | viewer | query `before`, `limit` ≤100 | `list[AnalysisOut]` | |
| GET | `/analyses/{analysis_id}` | viewer | — | `AnalysisOut` | 404 |
| POST | `/analyses/{analysis_id}/retry` | **editor** | — | **202** `AnalysisOut` | 409, 429 |
| GET | `/analyses/{analysis_id}/findings` | viewer | query `section` (`overview`\|`architecture`\|`dependencies`\|`code`\|`tests`\|`documentation`\|`security`), `category`, `after`, `limit` ≤200 | `FindingPageOut` | |
| GET | `/analyses/{analysis_id}/evidence` | viewer | query `path`, `after`, `limit` ≤500 | `EvidencePageOut` | |
| GET | `/snapshots/{snapshot_id}/explain` | viewer | query `path` | `ExplainOut` | 429 (in-process, per minute) |

## 11. Engineering tasks (`routes/engineering.py` → `services/engineering.py`)

`T = /engineering-tasks/{task_id}`. Every mutation needs **editor**, and `_editable` refuses with 409 when the project is
archived or the task is cancelled.

| Method | Path | Role | Request | Response | Errors |
|---|---|---|---|---|---|
| POST | `/projects/{project_id}/engineering-tasks` | editor | `TaskCreate` {`title` 1–200, `description` 1–10000, `client_request_id`?} | **201** new / **200** idempotent `TaskOut` | 409 archived; 429 |
| GET | `/projects/{project_id}/engineering-tasks` | viewer | query `before`, `limit` ≤100 | `list[TaskSummaryOut]` | |
| GET | `T` | viewer | — | `TaskOut` (with `active_job`, `latest_job`, `decision`, `snapshot_available`) | 404 |
| PATCH | `T` | editor | `TaskUpdate` {`title`?, `description`?, `expected_version`} | `TaskOut` | 409 stale version |
| POST | `T/plans` | editor | `PlanRequest` {`expected_version`?, `client_request_id`?, `provider`?, `model`?} | **202** / **200** `JobOut` | 409 no completed snapshot, job already running, stale; 422/409 provider; 429 |
| GET | `T/plans` · `T/plans/{version}` | viewer | query `limit` | `list[PlanSummaryOut]` · `PlanOut` | 404 |
| POST | `T/patches` | editor | `PatchRequest` {`plan_version`, `client_request_id`?, `provider`?, `model`?} | **202** / **200** `JobOut` | 409 plan not current |
| GET | `T/patches` · `T/patches/{version}` | viewer | — | `list[PatchSummaryOut]` · `PatchOut` | 404 |
| GET | `T/patches/{version}/diff` | viewer | query `path` | `DiffOut` (`diff` truncated to `DIFF_MAX_CHARS`) | 404 |
| POST | `T/patches/{version}/revisions` | editor | `PatchRevision` {`files`: 1–20 × {`path`, `change_type` `add`\|`modify`\|`delete`\|`revert`, `content`? ≤512 KiB}} | **201** `RevisionOut` {`patch_version`, `job`} | 409, 429 |
| GET | `T/patches/{version}/review` | viewer | query `after`, `limit` ≤200 | `FindingPageOut` | |
| POST | `T/patches/{version}/review` | editor | optional `ReviewRequest` | **202** / **200** `JobOut` | 409, 429 |
| GET | `T/patches/{version}/validation` | viewer | — | `list[ValidationOut]` | |
| POST | `T/approve` | editor | `Decision` {`plan_version`, `patch_version`, `comment`?} | `ApprovalOut` | 409: nothing awaiting approval, proposal changed, not validated, `patch_integrity`/`path_policy` not passed, patch stale, job running |
| POST | `T/reject` | editor | `Rejection` {`plan_version`, `patch_version`, `comment` required} | `ApprovalOut` | 409 |
| POST | `T/cancel` | editor | — | `TaskOut` | 409 already cancelled |
| POST | `T/jobs/{job_id}/retry` | editor | optional `RetryRequest` {`provider`?, `model`?} | **202** `JobOut` | 409, 429 |
| GET | `T/history` | viewer | query `before`, `limit` ≤200 | `HistoryOut` | |

## 12. Execution and patch application (`routes/execution.py` → `services/execution.py`)

| Method | Path | Role | Request | Response | Errors |
|---|---|---|---|---|---|
| GET | `/execution/capabilities` | — | — | `CapabilitiesOut` (`provider`, `available`, `validated`, `can_execute`, `reason`, `isolation`, `required_isolation`, `static_validation_only`) | |
| GET | `/projects/{project_id}/execution-policy` | viewer | — | `PolicyOut` (`network` is always `none`) | |
| PUT | `/projects/{project_id}/execution-policy` | **owner** | `PolicyIn` {`expected_version`, `commands` 1–10, `limits` {`timeout_s` 1–1800, `memory_mb` 64–8192, `cpus` 0.1–4, `pids` 16–4096}, `disk_mb`, `max_log_bytes`, `env` ≤20} | `PolicyOut` | 409 stale version; 422 |
| GET | `T/working-copy` | viewer | — | `WorkingCopyOut \| null` | |
| POST | `T/working-copy` | editor | — | **201** new / **200** existing `{id, commit_sha, status, version}` | 409 |
| POST | `T/working-copy/discard` | editor | — | **204** | 409 |
| GET | `T/working-copy/file` | viewer | query `path` | `WorkingCopyFileContentOut` | 404 |
| POST | `T/applications` | editor | `ApplicationRequest` {`patch_version`, `patch_digest`, `confirm`: `"apply"`, `client_request_id`?} | **202** / **200** `ApplicationCreatedOut` {`application`, `job`} | 409: task not `approved`, no valid approval, digest mismatch, stale patch, validation not passed, a job is active, a patch is already applied; 429 |
| GET | `T/applications` · `T/applications/{application_id}` | viewer | — | `list[ApplicationOut]` · `ApplicationDetailOut` | 404 |
| POST | `T/applications/{application_id}/rollback` | editor | `RollbackRequest` {`confirm`: `"rollback"`} | **202** `RollbackCreatedOut` | 409, 429 |
| POST | `T/executions` | editor | `ExecutionRequest` {`command` ≤32, `client_request_id`?} | **202** / **200** `ExecutionJobOut`. Without a validated sandbox the job ends `blocked`. | 409, 429 |
| GET | `T/executions` · `T/executions/{job_id}` · `T/executions/{job_id}/logs` | viewer | query `before`/`after`, `limit` | `list[ExecutionJobOut]` · `ExecutionJobOut` · `LogPageOut` | 404 |
| POST | `T/executions/{job_id}/cancel` | editor | — | `ExecutionJobOut` | 409 |
| POST | `T/executions/{job_id}/retry` | editor | — | **202** `ExecutionJobOut` | 409, 429 |

## 13. App Builder (`routes/appbuilder.py` → `services/appbuilder.py`, `services/appbuilder_preview.py`)

`P = /projects/{project_id}/app`. `{version}` is an integer from 1 to 2147483647 (422 outside that range). Every
mutation refuses with 409 on archived projects.

| Method | Path | Role | Request | Response | Errors |
|---|---|---|---|---|---|
| GET | `/app-builder/status` | — | — | `StatusOut` (`mode` `ai`\|`demo`, `provider`, `model`, `stack`, `preview_available`, `agent`, `preview`, …) | |
| GET | `/app-builder/apps` | — (member workspaces) | — | `list[AppListItem]` | |
| POST | `/app-builder/apps` | **editor** of `workspace_id` | `AppCreate` {`workspace_id`, `name` 1–100, `prompt` ≥10, `provider`?, `model`?} | **201** `AppCreated` {`project`, `version`} | 409 duplicate project name; 422/409 provider; 429 |
| GET | `P` | viewer | — | `AppOut` {`project`, `current_version`, `active_version`, `versions[]`} | 404 |
| POST | `P/versions` | editor | `ChangeRequest` {`prompt` ≥3, `base_version`?, `from_version`?, `provider`?, `model`?} | **202** `VersionSummaryOut` | 409 stale `base_version` or a build already active; 404 `from_version`; 429 |
| POST | `P/versions/{version}/rebuild` | editor | optional `RebuildRequest` {`provider`?, `model`?} | **202** `VersionSummaryOut` (a new version) | 409 not failed/cancelled or not latest |
| GET | `P/versions/{version}` | viewer | — | `VersionOut` (files, requirements, plan, inspection, review, `approval`) | 404 |
| POST | `P/versions/{version}/approval` | **editor** | `ApprovalRequest` {`decision`: `approved`\|`changes_requested`, `note`? ≤2000, `expected`?} | `ApprovalOut` {`version`, `decision`, `note`, `by`, `at`} | 409 not succeeded, or `expected` mismatch; 422 |
| POST | `P/versions/{version}/restore` | editor | `RestoreRequest` {`base_version`} | **201** `VersionSummaryOut` (new `restore` version) | 409 stale or already current; 404 |
| GET | `P/versions/{version}/download` | viewer | — | `application/zip` (`Cache-Control: no-store`, `nosniff`); audited as `appbuilder.export` | 409 not succeeded; 422 files failed validation |
| GET | `P/versions/{version}/events` | viewer | query `after`, `limit` ≤500 | `EventPage` {`events`, `next_after`, `done`} | |
| POST | `P/versions/{version}/cancel` | editor | — | `VersionSummaryOut` | 409 not being built |
| POST | `P/versions/{version}/preview` | editor | — | **201** `PreviewOut`. With no validated runtime its `status` is **`blocked`** with a `reason`. | 404, 409, 429 |
| GET | `P/preview` | viewer | — | `PreviewOut \| null` | |
| DELETE | `P/preview` | editor | — | `PreviewOut` | |

---

## 14. Route count by router

| Router file | Routes |
|---|---|
| health.py | 1 |
| auth.py | 5 |
| workspaces.py | 12 |
| projects.py | 3 |
| catalog.py | 4 |
| activity.py | 2 |
| ai_providers.py | 2 |
| runs.py | 9 |
| github.py | 18 |
| intelligence.py | 7 |
| engineering.py | 20 |
| execution.py | 17 |
| appbuilder.py | 15 |

---

## 15. Examples

Field values below are placeholders. Every mutation needs the session cookie and `X-Forge-Request: 1`.

### 15.1 Register

```http
POST /api/v1/auth/register
Content-Type: application/json
X-Forge-Request: 1

{"email": "dev@example.com", "password": "correct-horse-battery", "display_name": "Dev"}
```

```json
HTTP/1.1 201 Created
Set-Cookie: forge_session=<opaque>; HttpOnly; Max-Age=604800; Path=/; SameSite=lax

{"id": "3f0c…", "email": "dev@example.com", "display_name": "Dev", "created_at": "2026-12-08T10:00:00Z"}
```

### 15.2 Add a workspace member (owner)

```json
POST /api/v1/workspaces/9b1e…/members
{"email": "teammate@example.com", "role": "editor"}

201 → {"user_id": "a7d2…", "email": "teammate@example.com", "display_name": "Teammate", "role": "editor"}
```

`"role": "owner"` is rejected with **422** because `MemberAdd.role` is `Literal["editor","viewer"]`.

### 15.3 List AI providers (default configuration: Groq only)

```json
GET /api/v1/ai/providers

200 → {
  "providers": [
    {"key": "groq", "label": "Groq", "configured": true, "models": ["openai/gpt-oss-20b", "…"],
     "default_model": "…", "free_tier": "verified", "note": null}
  ],
  "default": {"mode": "real", "provider": "groq", "model": "…"},
  "selection_available": true
}
```

`default` describes the server default provider (`FORGE_LLM_PROVIDER`). Its own default is `mock`, which shows as
`{"mode": "mock", "provider": "mock", "model": null}`. The example above assumes `FORGE_LLM_PROVIDER=groq`.

### 15.4 Test a provider connection (0 tokens)

```json
POST /api/v1/ai/providers/groq/test
{"model": "openai/gpt-oss-20b"}

200 → {"provider": "groq", "ok": true, "kind": "ok", "message": "Reachable", "latency_ms": 12,
       "model": "openai/gpt-oss-20b", "free_tier": "verified"}
```

The response shape above matches `tests/test_ai_providers_api.py`. With `FORGE_AI_ENABLED_PROVIDERS` left at its
default, `POST /ai/providers/openrouter/test` returns:

```json
422 → {"detail": "Provider 'openrouter' is disabled on this server. Available: groq."}
```

### 15.5 Approve an engineering patch

```json
POST /api/v1/engineering-tasks/5c41…/approve
{"plan_version": 2, "patch_version": 3, "comment": "Looks good"}

200 → {"id": "e1f0…", "decision": "approved", "plan_version": 2, "patch_version": 3,
       "patch_digest": "<64 hex>", "comment": "Looks good", "decided_by": "3f0c…",
       "decided_at": "2026-12-08T10:05:00Z", "invalidated_at": null, "invalidated_reason": null}
```

Approval does not apply anything. Applying is a separate `POST …/applications` with `"confirm": "apply"` and the
approved `patch_digest`.

### 15.6 Rate-limited response

```http
HTTP/1.1 429 Too Many Requests
Retry-After: 1734
Content-Type: application/json

{"detail": "Too many connection tests. Try again later."}
```

---

## Related docs

- [SECURITY_ARCHITECTURE.md](SECURITY_ARCHITECTURE.md): authentication, CSRF, roles and limits in depth
- [DATABASE_ARCHITECTURE.md](DATABASE_ARCHITECTURE.md): tables behind these routes
- [github-integration.md](github-integration.md): GitHub flow, webhooks and snapshot API details
- [approval-workflow.md](approval-workflow.md): engineering approval states
- [execution-security.md](execution-security.md), [execution-threat-model.md](execution-threat-model.md)
- [app-builder.md](app-builder.md), [app-builder-preview.md](app-builder-preview.md)
- [operations.md](operations.md)
- [SECURITY.md](../SECURITY.md)
