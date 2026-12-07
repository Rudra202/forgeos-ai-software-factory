# How ForgeOS works internally

> **Summary.** This document follows a request through ForgeOS step by step: how the Next.js frontend calls the API,
> how forge-api authenticates and authorises it, how work is queued in PostgreSQL and picked up by background worker
> threads, how an AI call travels from an agent to Groq (or another provider) and back, and how the reply is parsed,
> validated, retried and persisted. Each section marks what is **implemented**, **disabled/blocked**, or
> **library only / conceptual**. File paths are given so every statement can be checked in the source.

Status legend used below: **[Implemented]** runs in the app today · **[Disabled]** code exists but is switched off
by configuration · **[Blocked]** cannot run on this host by design (no validated sandbox) · **[Library only]** in
forge-control with tests, not wired into forge-api/forge-ui.

---

## 1. Frontend → backend calls [Implemented]

### 1.1 The fetch wrapper (`forge-ui/lib/api.ts`)

All UI data access goes through `apiRequest<T>(path, opts)`:

| Concern | What the code does |
|---|---|
| Base URL | `API_BASE = '/api/v1'`, always same-origin. Paths must start with `/` and may not contain `//` or `://` (else `ApiError('Invalid API path', 0)`) |
| Cookies | `credentials: 'same-origin'`: the browser sends the httpOnly session cookie automatically. The UI never reads or stores tokens or API keys |
| CSRF header | For every non-GET method it adds `X-Forge-Request: 1` (required by forge-api's `CSRFMiddleware`) |
| Body | JSON (`Content-Type: application/json`) when `opts.body` is given; `opts.query` becomes a query string |
| Errors | Non-2xx → `ApiError(message, status, fieldErrors, retryAfterSeconds)`. `parseErrorDetail` turns FastAPI's 422 list into per-field messages; `parseRetryAfter` reads `Retry-After` (seconds or HTTP date) for 429s. Network failure → `ApiError('Cannot reach the ForgeOS API', 0)`. Aborts are re-thrown |
| 204 | Returns `undefined` |

Feature modules (`forge-ui/features/*/api.ts`) wrap `apiRequest` per area (auth, workspaces, projects, runs, github,
intelligence, engineering, execution, appbuilder, agents, dashboard, catalog). Types mirroring the API schemas live
in `lib/api.ts` and `lib/*.ts`.

### 1.2 How the request reaches forge-api

- `forge-ui/next.config.ts` **rewrites** `/api/:path*` to `${FORGE_API_URL}/api/:path*` (server-side env var, default
  `http://127.0.0.1:8000`). Because the browser only sees the Next.js origin, there is no CORS and the cookie is
  first-party.
- `forge-ui/proxy.ts` (Next.js 16 request proxy) runs for **pages only** (its matcher excludes `/api`, `_next/static`,
  images, prefetches) and sets a per-request nonce-based Content-Security-Policy and, in production over HTTPS, HSTS
  (`lib/csp.ts`). `next.config.ts` adds `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`,
  `Permissions-Policy` to every response.

### 1.3 Data hooks and polling

- `hooks/useApiData.ts`: loads data with `loading/ready/error` states and `reload()`; on **401** it calls
  `useAuth().handleUnauthorized()` which redirects to `/login`.
- `features/auth/AuthProvider.tsx`: resolves the current user (`GET /auth/me`) and exposes `status`, `logout`.
  `app/(app)/layout.tsx` redirects anonymous users to login; the code comment states this is UX only, not security.
- Polling, not websockets: e.g. `lib/runs.ts` (`RUN_POLL_MS = 1500`, `APPROVAL_POLL_MS = 5000`, run list 3 s/10 s),
  `features/runs/useRunEvents.ts` and `features/appbuilder/useBuildEvents.ts` (every second while a build is active,
  keyset paging with `after=`).
- AI selection: `lib/aiSelection.ts` stores the user's chosen `{provider, model}` in `localStorage`
  (`forgeos.ai.selection.v1`), validates it against `GET /ai/providers`, and `selectionBody()` adds it to App Builder
  and engineering requests. No key is ever stored in the browser.

## 2. API request processing [Implemented]

The app is built by `create_app()` in `forge-api/app/main.py` and served by uvicorn (`--no-proxy-headers`, custom
selector event loop from `app/core/loop.py` because psycopg async cannot use Windows' Proactor loop).

Processing order for one request:

1. **`RequestIdMiddleware`** (outermost, `app/core/request_id.py`): accepts a safe `X-Request-ID`
   (`[A-Za-z0-9._-]{8,64}`) or generates a UUID hex; stores it in a `ContextVar` so every log record carries
   `request_id`; adds it to the response; turns any unhandled exception into a generic
   `500 {"detail": "Internal server error", "reference": <id>}` without internals.
2. **`CSRFMiddleware`** (`app/security/csrf.py`): for non-safe methods under `/api/`: `Origin` (or `Referer`) must be
   in `FORGE_ALLOWED_ORIGINS` and `X-Forge-Request` must equal `1`; otherwise `403` (body drained up to 64 KiB first).
   Exempt: `POST /api/v1/github/webhook` (HMAC-verified in `app/services/github_webhooks.py`).
3. **Router** (`app/api/routes/*.py`, all under `/api/v1`): Pydantic validation of path/query/body (422 on failure).
4. **Dependencies** (`app/security/deps.py`): `DB` (`get_db`, per-request `AsyncSession`, 503 if the database is not
   configured), `CurrentUser` (session cookie → user, else 401), `Client` (IP + user agent), `AppSettings`.
5. **Service** (`app/services/*.py`): authorization, locks, quotas, writes, audit, commit; then `worker.wake()` if a
   job was queued.
6. **Exception mapping** (`app/main.py`): `DomainError` → `{"detail": ...}` with its status (and `Retry-After` for
   `TooManyRequests`); SQLAlchemy `IntegrityError` → `409 Conflicting data`.

Domain errors (`app/core/errors.py`): `NotFound` 404, `Forbidden` 403, `Conflict` 409, `Unauthorized` 401,
`TooManyRequests` 429, `UpstreamUnavailable` 503; `InvalidSelection` 422 (`app/services/ai_providers.py`).

## 3. Authentication and sessions [Implemented]

| Step | Implementation |
|---|---|
| Register `POST /auth/register` | `services/auth.register`: DB-backed throttling per IP and globally (counted from `audit_logs`, under an advisory lock), Argon2id hash (`argon2-cffi`, `security/passwords.py`), creates the user **and a personal workspace** where the user is `owner`, creates a session, audits |
| Login `POST /auth/login` | In-memory sliding-window limiter per email and per IP (`security/rate_limit.py`, resets on restart); constant-time-ish verification against a dummy hash for unknown emails; rehash if parameters changed; audits success/failure |
| Session token | `secrets.token_urlsafe(32)` (256 bits). Only its **SHA-256 hash** is stored in `user_sessions.token_hash`; the raw token lives only in the cookie |
| Cookie | `forge_session` (dev) or `__Host-forge_session` (production); `HttpOnly`, `SameSite=Lax`, `Secure` in production, `Path=/`, `max_age = FORGE_SESSION_TTL_HOURS` (default 168 h) |
| Resolution per request | `resolve_session`: look up an active (unexpired, unrevoked) session by hash; `last_seen_at` updated at most every 5 minutes |
| Logout | `POST /auth/logout` revokes the current session; `POST /auth/logout-all` revokes all of the user's sessions |
| Client IP | `security/client_ip.py`: `X-Forwarded-For` is honoured only from `FORGE_TRUSTED_PROXIES` (empty by default) |

## 4. Workspaces, roles and projects [Implemented]

- **Tenancy model** (`app/models/tenancy.py`): `workspaces` → `workspace_members` (role `owner`/`editor`/`viewer`) →
  `projects` (status `active`/`archived`). Every other resource (runs, repositories, snapshots, analyses, engineering
  tasks, working copies, apps) hangs off a project.
- **Authorization rule** (`app/services/tenancy.py`): not a member → **404** (the resource is undiscoverable);
  member without the needed role → **403**. viewer = read; editor = create/update projects and start work, approve,
  cancel, retry; owner = workspace settings, members, delete projects. `project_access(db, user, project_id, minimum)`
  is the shared check used by runs, GitHub, intelligence, engineering, execution and App Builder services.
- **Archived projects** are read-only (409 on mutations); archiving cancels queued runs.
- **Audit**: `app/services/audit.py` writes `audit_logs` rows (actor, IP, action, target, details) for security- and
  state-relevant actions; `GET /workspaces/{id}/audit` and `/activity` expose them to members.
- **App Builder apps are projects**: `POST /app-builder/apps` creates a project in the chosen workspace plus version 1.

## 5. Background workers

### 5.1 Common pattern [Implemented]

Every worker in `forge-api/app/services/` follows the same design:

1. **Database as queue.** An API request inserts a row with `status='queued'` and calls the worker's `wake()` (a
   `threading.Condition` signal). Idle threads also poll every ~2 s.
2. **Atomic claim.** `SELECT … FOR UPDATE SKIP LOCKED` (ingestion, analysis, engineering, App Builder, execution) or,
   for workflow runs, a claim under the `SCHEDULER` PostgreSQL advisory lock followed by a conditional
   `UPDATE … WHERE status='queued'`. Two threads can never run the same job.
3. **Synchronous SQLAlchemy.** Workers are plain threads using a separate sync engine (`create_engine`, pool size
   `run_workers + 1`), because forge-control code is synchronous.
4. **Progress commits.** Each step/stage commits immediately so the UI sees progress; final results are written in
   **one transaction**, often after re-checking that the parent object did not change (stale guard).
5. **Startup recovery.** `start()` first calls `recover()`: rows left `running` by a previous process become
   `failed` (or `cancelled`/`interrupted`/`timed_out` depending on the worker) with an explanatory message;
   `queued` rows are simply claimed again. Nothing is silently resumed mid-step.
6. **Single process.** Threads live inside the one API process; run only one API process (see
   [production-readiness.md](production-readiness.md)).

### 5.2 Worker by worker

| Worker (file) | Claims | What it does | AI provider |
|---|---|---|---|
| `RunDispatcher` (`run_dispatcher.py`) | `workflow_runs` | Fair scheduling across workspaces; runs `WorkflowEngine` from `current_step_index`; persists `step_runs`, `run_events` (capped by `FORGE_MAX_EVENTS_PER_RUN`), approvals pause the run | Server default (`provider_selection.provider`) |
| `IngestionWorker` (`ingestion.py`) | `repository_snapshots` (`queued → ingesting`) | Gets an installation token, downloads the tarball at the exact commit SHA (size-capped), parses it **in memory** (`ingestion_archive.py`), stores all files in one transaction | None. Only created when a GitHub provider and `FORGE_CREDENTIAL_ENCRYPTION_KEY` exist |
| `AnalysisWorker` (`analysis_worker.py`) | `repository_analyses` | Runs the six-agent `repository_intelligence` workflow over `BoundedSnapshotAccess`; verifies every evidence item; optional AI narrative | Server default, only if `FORGE_INTELLIGENCE_USE_LLM=true` (default false) |
| `EngineeringWorker` (`engineering_worker.py`) | `engineering_jobs` (fair round-robin per workspace) | Runs `engineering_plan` / `engineering_patch` / `engineering_review`; binds `repo_snapshot` + proposal tools per job; stores results all-or-nothing, discarded if the task version changed; model failure → pause at `awaiting_provider` with `_checkpoint` | `steps["_selection"]` via pool, else server default. Model reasoning/AI patches only when `FORGE_ENGINEERING_USE_LLM=true` (default false → labelled placeholder patches) |
| `AppBuilderWorker` (`appbuilder_worker.py`) | `app_versions` | Calls `forge_control.appbuilder.run_app_agent`; every agent event becomes an `app_build_events` row; honours `cancel_requested`; stale guard on `base_version`; expires previews | `usage["selection"]` via pool, else server default; simulated default → labelled **demo template** |
| `ExecutionWorker` (`execution_worker.py`) | `execution_jobs` | Apply / rollback patches on working-copy overlays after re-verifying approval + fingerprint under row locks; `test` jobs only if the sandbox is validated | None. Sandbox = `DisabledSandboxProvider` → test jobs end **[Blocked]**, `executed_code = false` |

## 6. How AI requests reach providers

### 6.1 Two ways to get a provider

```mermaid
flowchart TD
    A[Worker needs an LLMProvider] --> B{Job/version has a selection?}
    B -- no --> C["Server default<br/>build_provider(FORGE_LLM_PROVIDER)<br/>built once in create_app()"]
    B -- yes --> D["EnabledPool.get(provider, model)<br/>(app/services/ai_providers.py)"]
    D -->|provider disabled| X1[ProviderDisabled → job fails with clear message]
    D --> E["ProviderPool.get<br/>(forge_control/providers/pool.py)"]
    E -->|no key / Gemini not attested| X2[ProviderUnavailable]
    E -->|model not free| X3[PaidModelBlocked]
    E --> F["OpenAICompatProvider (Groq)<br/>or _VerifiedProvider wrapper<br/>(OpenRouter, Gemini)"]
    C --> G[MockProvider / AnthropicProvider /<br/>OpenAICompatProvider groq / openrouter]
```

**Server default [Implemented]** (`forge_control/providers/factory.py`, `build_provider`):

| `FORGE_LLM_PROVIDER` | Result |
|---|---|
| `mock` (code default) | `MockProvider`: never calls a model, every text starts with `[MOCK]`, `simulated=True` |
| `anthropic` | `AnthropicProvider` if `FORGE_LLM_API_KEY` is set and the SDK is installed; otherwise mock with `fallback_reason` |
| `groq` | `OpenAICompatProvider("groq", key, model)`; the model must be on the free allowlist (else `PaidModelBlocked`, a config error) |
| `openrouter` | Built through `ProviderPool` so the live $0-pricing proof applies |
| anything else | mock with `fallback_reason` |

Configuration-time fallback to the mock is labelled (`ProviderSelection.simulated`, `fallback_reason`), and in
production `create_app()` refuses to start rather than fall back. **Runtime** provider errors are never replaced by mock
output. The dev environment used by the project lead runs with Groq as the server default (the code default is `mock`).

**Per-request selection [Implemented for App Builder and engineering jobs]**:

1. The UI sends `{"selection": {"provider": "groq", "model": "openai/gpt-oss-120b"}}` (schema
   `app/schemas/ai_providers.py: ProviderSelection`).
2. The route calls `ai_providers.validate_selection(pool, selection)` → `resolve()`: disabled provider → **422**;
   unknown provider → **422**; no key / Gemini not attested → **409**; paid model → **422**.
3. The validated `{provider, model}` is stored with the job (`engineering_jobs.steps["_selection"]`) or version
   (`app_versions.usage["selection"]`), so the record shows what was actually used.
4. The worker calls `pool.get(provider, model)` when it processes the job.

`EnabledPool` wraps forge-control's `ProviderPool` with `FORGE_AI_ENABLED_PROVIDERS` (default `["groq"]`): disabled
providers are not listed by `GET /ai/providers`, are refused, and `Settings.provider_credentials()` never passes them a
key. Workflow runs and repository analyses have no selection field and always use the server default.

`POST /ai/providers/{key}/test` runs `ProviderPool.test_connection` (models-list endpoint only, 0 tokens), limited to
30 tests per user per hour and audited.

### 6.2 What `complete()` does (`forge_control/providers/openai_compat.py`) [Implemented]

1. Every message passes **secret redaction** (`intelligence/redaction.py`); redaction count goes into `usage`.
2. For structured output (`json_schema`), instructions from `schema_instructions()` are appended to the system prompt
   (no `response_format` is sent).
3. Size checks before sending: input ≤ 400 000 characters; for Groq an estimated `input/4 + max_tokens ≤ 7 500`
   tokens and `max_tokens ≤ 3 000` (free-tier limits) → `ProviderError(kind="too_large")`.
4. `POST` to the **fixed** endpoint with `Authorization: Bearer <key>`, explicit timeout, redirects **not followed**
   (prevents leaking the key to another host), response capped at 8 MiB.
5. `_parse`: HTTP status → `ProviderError` kinds (`auth`, `permission`, `not_found`, `rate_limit`, `server`,
   `too_large`, `invalid_request`); `finish_reason == "length"` → `truncated`; content filter/refusal → `refusal`;
   only `message.content` is used (never a reasoning field). Returns `Completion(text, provider, model, usage, simulated=False)`.

For OpenRouter and Gemini, the pool wraps the adapter in `_VerifiedProvider`, which before the first call (and again
after 1 hour) proves through the provider's `/models` list that the model exists and, for OpenRouter, that **every**
price field is zero. A failed proof raises `ProviderError` (`paid_blocked`, `not_found`, …).

### 6.3 Who calls `complete()`

| Caller | File | Output contract |
|---|---|---|
| Prompted workflow agents (`feature_development`, `security_review`) | `forge_control/agents/prompted.py` | `output_schema` (string / string_list fields) parsed by `parse_structured` |
| Deterministic agents with model reasoning (`use_llm`) | `forge_control/agents/reasoning.py` | Validated `data["reasoning"]` trace beside the deterministic result |
| Engineering patch generator (AI mode) | `forge_control/engineering/generation.py` | Search/replace edits only for planned files; each search text must occur exactly once |
| App Builder agent | `forge_control/appbuilder/agent.py`, `planning.py`, `generation.py`, `review.py` | Strict JSON: requirements/plan, `{summary, files[], delete[]}`, evidence-checked review findings |
| Intelligence narrative (optional) | `forge_control/intelligence/narrative.py` | Stored as a separate `ai` finding |

## 7. Response parsing and validation [Implemented]

`forge_control/providers/structured.py`:

- `schema_instructions(schema)` tells the model to return exactly one JSON object with the required fields.
- `parse_structured(text, schema)` → `_extract_object` tries, in order: the whole reply as JSON; a reply wrapped in a
  ```` ```json ```` fence; any fenced block inside prose; the first balanced `{…}` that decodes (using
  `json.JSONDecoder.raw_decode`, so braces inside strings are handled). A non-object raises `ValueError`.
- Each schema field must be present and typed: `string` (truncated to 20 000 chars) or `string_list` (all strings,
  at most 100 items, each truncated). Extra fields are dropped.
- In `PromptedAgent.run`, a `ValueError` becomes a FAILED step with `error_kind="invalid_output"` (not retryable by the
  provider), and a `ProviderError` a FAILED step carrying its `kind`/`retryable`.

Further validation layers after parsing: App Builder `files.validate_files` (relative POSIX paths, allowed
extensions, no `.env*`, size/count caps), `inspection.inspect_app` (static checks, never execution), and review
findings kept only if their evidence really occurs in the files; engineering `paths.check_change_path`,
`diffs` round-trip checks, `validation.py` (syntax parse-only, tests **not run**).

## 8. Errors and retries

| Level | Mechanism | Where |
|---|---|---|
| HTTP call to provider | Up to `FORGE_LLM_MAX_RETRIES` (default 2, max 5) retries on 429, 5xx, timeouts and connection errors; exponential backoff `0.5·2^n` s or the `Retry-After` header; total wait capped at 10 s; then `ProviderError` | `openai_compat.py: _send` (Anthropic: SDK retries with the same bound) |
| Workflow step | `StepDef.max_retries` attempts; agent exceptions/invalid output become FAILED results, not crashes; `on_error="continue"` lets independent steps go on | `forge_control/workflows/engine.py` |
| Workflow run | `POST /runs/{id}/retry` resumes a failed run at the failed step, at most `FORGE_MAX_RUN_RETRIES` (3) | `services/runs.py` |
| Engineering job | On a model failure the job pauses (`failed`, stage `awaiting_provider`, `_checkpoint` with earlier step results, max 2 MB). `POST …/jobs/{id}/retry` resumes at the failed step, optionally with another provider; attempts capped by `FORGE_ENGINEERING_MAX_JOB_ATTEMPTS` (3). Checkpoints are validated strictly (`_validate_resume`, `forge_control/checkpoint.py`) | `engineering_worker.py` |
| App Builder build | A failed or cancelled build stores a safe message and no files; the user can **rebuild** (`POST …/versions/{n}/rebuild`), optionally with another provider | `appbuilder_worker.py`, `appbuilder.py` |
| Snapshot / analysis / execution | Failed rows can be retried by an editor through their `/retry` endpoints | respective services |
| Quotas and rate limits | 429 with `Retry-After`: active-run quotas, per-user hourly limits (DB-backed via `audit_logs`), GitHub calls per minute (in-process) | `run_quotas.py`, `security/attempt_limits.py`, `security/rate_limit.py` |

User-facing errors are generic and length-capped; keys, request content and repository text are never included.

## 9. Persistence

- **ORM:** SQLAlchemy 2 models in `forge-api/app/models/` (44 tables across identity, tenancy, audit, runs, GitHub,
  intelligence, engineering, execution and App Builder).
- **Schema changes:** Alembic migrations `forge-api/migrations/versions/0001…0012`; `scripts/migrate.ps1` applies them;
  CI runs `alembic check` to detect drift. `migrations/env.py` reads `FORGE_DATABASE_URL` (or a URL injected by tests).
- **Sessions:** async `AsyncSession` per request (`app/core/db.py`, pool 5 + 5 overflow); services commit explicitly
  and any exception rolls back. Workers use sync sessions.
- **Concurrency:** row locks (`with_for_update`), PostgreSQL transaction-scoped advisory locks (`app/core/locks.py`:
  registration, run admission, scheduler) and partial unique indexes (e.g. one active build per app).
- **What is stored where:** snapshot files as rows (`snapshot_files`), generated App Builder files as JSON on
  `app_versions.files`, patches in `proposed_patches`/`patch_files`, working copies as overlay rows
  (`working_copy_files`). Nothing is written to the host filesystem or pushed to GitHub.
- **Secrets at rest:** GitHub installation tokens are encrypted with AES-256-GCM (`security/credentials.py`, key IDs
  for rotation). AI keys are only in server settings and never stored in the database.

## 10. Implemented vs conceptual (quick reference)

| Area | Status |
|---|---|
| Auth, sessions, CSRF, tenancy, audit, quotas | **[Implemented]** |
| Workers + DB queues + startup recovery | **[Implemented]** (single process only) |
| Groq calls (server default and per-request) | **[Implemented]**, verified with real calls |
| OpenRouter / Gemini adapters | **[Disabled]** by `FORGE_AI_ENABLED_PROVIDERS`; OpenRouter calls returned 429; Gemini never called |
| Anthropic adapter | Implemented in code; not verified with a real call |
| GitHub `app` provider | Implemented; unverified live. Dev uses `mock` (simulated repositories) |
| Test execution, app compile/run, live preview | **[Blocked]**: `DisabledSandboxProvider`, `DisabledPreviewProvider`, `execution_mode="disabled"` |
| `forge_control/taskgraph` (Phase 5), `forge_control/execution/remote.py` (Phase 4) | **[Library only, not integrated]** |
| JEV decision engine | Adapter shell; rules engine always answers |
| Worker leases, metrics, multi-process deployment | Conceptual / future work |

## Related docs

- [architecture.md](architecture.md) (ARCHITECTURE): big picture and diagrams
- [REPOSITORY_STRUCTURE.md](REPOSITORY_STRUCTURE.md) · [TECH_STACK.md](TECH_STACK.md)
- [operations.md](operations.md) · [engineering-execution.md](engineering-execution.md) · [app-builder.md](app-builder.md) · [github-integration.md](github-integration.md)
- [execution-engine.md](execution-engine.md) · [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md) · [../SECURITY.md](../SECURITY.md)
