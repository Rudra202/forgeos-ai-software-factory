# ForgeOS architecture

> **Summary.** ForgeOS is a multi-user "AI software factory" proof of concept: developers sign in, organise work
> in workspaces and projects, and let AI agents analyse repositories, plan and propose code changes, and generate
> small Next.js apps, always behind human approval and without ever executing generated or repository code.
> It is a **modular monolith**: a Next.js UI (`forge-ui`) talks to one FastAPI process (`forge-api`), which
> persists everything in PostgreSQL and calls a framework-free Python library (`forge-control`) for agents,
> workflows and AI providers. Background work runs on in-process worker threads that use PostgreSQL tables as queues.

Everything below is taken from the source code (`forge-api/app/main.py`, `forge-api/app/core/config.py`,
`forge-control/forge_control/**`, `forge-ui/lib/api.ts`, `forge-ui/next.config.ts`). Where something exists only as a
library or is disabled, it is labelled as such.

---

## 1. What ForgeOS is and the problem it solves

Using AI to change software raises three practical problems: (1) the model's output can be wrong or malicious,
(2) repository content can contain secrets or prompt injections, and (3) teams need to know *who* approved
*what*. ForgeOS addresses these by:

- treating every model output as **untrusted data** that is parsed against a strict schema and validated
  (`forge_control/providers/structured.py`, `appbuilder/files.py`, `engineering/paths.py`);
- redacting secrets from everything sent to a model (`forge_control/intelligence/redaction.py`);
- keeping **humans in the loop**: approvals are API actions by a real user, never by an agent;
- **never executing** generated or repository code (execution mode `disabled`, `DisabledRunner`,
  `DisabledSandboxProvider`, `DisabledPreviewProvider`);
- isolating tenants: every query is scoped through workspace membership; non-members get 404.

## 2. Main capabilities (status as implemented)

| Capability | Where | Status |
|---|---|---|
| Registration, login, server-side sessions, CSRF defence, rate limits | `forge-api/app/services/auth.py`, `app/security/*` | Implemented |
| Workspaces, members (owner/editor/viewer), projects, audit log, activity feed | `app/services/tenancy.py`, `team.py`, `audit.py`, `activity.py` | Implemented |
| Agent and workflow catalog (`feature_development`, `security_review`) | `forge_control/registry/bootstrap.py`, `workflows/builtin.py` | Implemented |
| Persistent workflow runs with approval/reject/cancel/retry | `app/services/runs.py`, `run_dispatcher.py` | Implemented (uses server default provider only) |
| GitHub connection + read-only repository snapshots | `app/integrations/github/*`, `app/services/ingestion.py` | Implemented; dev uses the **mock** provider (simulated repos). Real GitHub App path is unverified live |
| Repository intelligence (6 deterministic agents, evidence-linked findings) | `forge_control/intelligence/*`, `app/services/analysis_worker.py` | Implemented; optional AI narrative off by default |
| Engineering tasks: plan → patch → review → validation → human approval | `forge_control/engineering/*`, `app/services/engineering*.py` | Implemented; AI generation only if `FORGE_ENGINEERING_USE_LLM=true` |
| Patch application to copy-on-write working copies + rollback | `forge_control/engineering/application.py`, `app/services/execution*.py` | Implemented (data only; nothing written to disk or GitHub) |
| Test execution in a sandbox | `forge_control/execution/sandbox.py` | **Blocked**: no validated sandbox; jobs end `blocked` |
| App Builder (prompt → Next.js project, versions, diff, ZIP) | `forge_control/appbuilder/*`, `app/services/appbuilder*.py` | Implemented; generated apps are **never compiled, run or previewed** |
| Per-request AI provider/model selection | `forge_control/providers/pool.py`, `app/services/ai_providers.py` | Implemented for App Builder and engineering jobs |
| Task graphs (`forge_control/taskgraph`) | forge-control only | **Library only, not integrated** (tested, not imported by forge-api or forge-ui) |
| Remote execution contract (`forge_control/execution/remote.py`) | forge-control only | **Library only, not integrated** (contract + fake provider, tested) |
| JEV decision engine | `forge_control/decisions/jev.py` | Adapter shell; always falls back to the rules engine |

## 3. Overall architecture

### 3.1 Shape: modular monolith

Three modules with strict responsibilities and a one-way dependency. No microservices.

- **forge-ui** (Next.js) renders. It never holds credentials and never makes access decisions.
- **forge-api** (FastAPI) authenticates, authorises (workspace membership), persists, integrates (GitHub, AI keys),
  audits, runs background workers, and calls forge-control with an `ExecutionContext` built from server-side adapters.
- **forge-control** (pure Python, zero required dependencies) orchestrates agents and workflows against abstract
  ports. It has no notion of users, sessions, HTTP or SQL. `scripts/check_boundaries.py` (run in CI) rejects
  forbidden imports.

### 3.2 Component diagram

```mermaid
flowchart LR
    subgraph Browser
        B[React pages<br/>forge-ui client components]
    end

    subgraph UI["forge-ui (Next.js 16, :3000)"]
        P[proxy.ts<br/>per-request CSP nonce]
        RW["next.config.ts rewrite<br/>/api/* → FORGE_API_URL"]
    end

    subgraph API["forge-api (FastAPI, uvicorn :8000) — one process"]
        MW[RequestIdMiddleware → CSRFMiddleware]
        R[Routers /api/v1/*<br/>auth, workspaces, projects, runs,<br/>github, intelligence, engineering,<br/>execution, app-builder, ai/providers]
        S[Services + repositories<br/>authorization, quotas, audit]
        W[Worker threads<br/>RunDispatcher, IngestionWorker,<br/>AnalysisWorker, EngineeringWorker,<br/>AppBuilderWorker, ExecutionWorker]
        GH[GitHub integration<br/>mock / app / disabled]
    end

    subgraph FC["forge-control (Python library)"]
        WE[WorkflowEngine + registries<br/>agents, tools, workflows]
        AG[Agents: builtin, intelligence,<br/>engineering, appbuilder agent]
        PR[Providers: build_provider,<br/>ProviderPool, OpenAICompat,<br/>Anthropic, Mock]
        SB[Sandbox / preview providers<br/>Disabled]
    end

    DB[(PostgreSQL<br/>forgeos / forgeos_test)]
    LLM[[Groq / Gemini / OpenRouter<br/>HTTPS chat APIs]]
    GHAPI[[GitHub REST API]]

    B -->|same-origin fetch, cookie + X-Forge-Request| P
    P --> RW --> MW --> R --> S
    S -->|async SQLAlchemy + psycopg| DB
    S -->|wake()| W
    W -->|sync SQLAlchemy| DB
    W --> WE --> AG --> PR
    W --> SB
    PR -->|urllib HTTPS| LLM
    GH -->|httpx2, only when provider=app| GHAPI
    S --> GH
    W --> GH
```

### 3.3 Layers inside forge-api

| Layer | Package | Responsibility |
|---|---|---|
| Middleware | `app/core/request_id.py`, `app/security/csrf.py` | Correlation ID on every response; CSRF/Origin check on state-changing `/api/` requests |
| Routing / HTTP | `app/api/routes/*.py` | Parse and validate input (Pydantic schemas in `app/schemas`), resolve dependencies (session, DB, client IP), call a service, map to output models |
| Dependencies | `app/security/deps.py`, `app/core/db.py` | `CurrentUser` from the session cookie, per-request `AsyncSession`, `Client` (IP via trusted-proxy policy), settings |
| Services | `app/services/*.py` | Use cases: authorization (membership + role), row/advisory locks, quotas, audit, queueing jobs and waking workers |
| Repositories | `app/repositories/*.py` | Reusable SQL queries (identity, tenancy, runs, GitHub) |
| Models | `app/models/*.py` | SQLAlchemy 2 ORM tables (44 tables; see [REPOSITORY_STRUCTURE.md](REPOSITORY_STRUCTURE.md)) |
| Workers | `app/services/*_worker.py`, `run_dispatcher.py`, `ingestion.py` | Background threads that claim queued rows and run forge-control |
| Integrations | `app/integrations/github/*` | GitHub provider port, real App provider, labelled mock |

### 3.4 Ports and adapters

forge-control defines interfaces; forge-api wires concrete implementations in `create_app()`:

| Port (forge_control) | Adapter wired by forge-api (`app/main.py`) |
|---|---|
| `RepositorySnapshotReader` (`repository.py`) | `DbSnapshotReader` (`app/services/snapshot_reader.py`): read-only view of a stored snapshot |
| `EventSink` (`contracts.py`) | DB-backed sinks writing `run_events` (runs) or job progress rows |
| `LLMProvider` (`providers/base.py`) | **Server default**: `build_provider(FORGE_LLM_PROVIDER, …)` → `MockProvider` (code default), `AnthropicProvider`, or `OpenAICompatProvider` for `groq`/`openrouter`. **Per-request**: `EnabledPool(ProviderPool(...), FORGE_AI_ENABLED_PROVIDERS)` |
| `DecisionEngine` (`decisions/base.py`) | `build_decision_engine`: `rules` (default), `mock`, or `jev` (adapter + timeout + rules fallback) |
| `ExecutionRunner` (`execution/base.py`) | Always `DisabledRunner()` for workflow runs (comment in `main.py`: "nothing ever executes code") |
| Sandbox provider (`execution/sandbox.py`) | `build_sandbox_provider(FORGE_EXECUTION_MODE)`; default `disabled`; `docker` is detection only. Both report blocked |
| Preview provider (`appbuilder/preview.py`) | `build_preview_provider(FORGE_APP_BUILDER_PREVIEW_PROVIDER)`; `disabled` (default) or `container` (detection only). Never runs anything |

All extension points (agents, tools, workflows) are strict keyed registries (`forge_control.registry.base.Registry`);
duplicate keys are rejected unless `replace=True`. See [extending.md](extending.md).

## 4. External dependencies

| Dependency | How it is reached | Configured by | Current state |
|---|---|---|---|
| **PostgreSQL** | Async engine (`create_async_engine`, psycopg 3) for requests; a separate **sync** engine for worker threads | `FORGE_DATABASE_URL`; tests use `FORGE_TEST_DATABASE_URL` (name must end in `_test`) | Required for everything except `/health`. Local dev expects PostgreSQL 19 (`scripts/db_setup.py` checks this); CI uses the `postgres:17` image |
| **Groq** | `OpenAICompatProvider`, stdlib `urllib`, `https://api.groq.com/openai/v1/chat/completions` | `FORGE_GROQ_API_KEY` (or `FORGE_LLM_API_KEY` when `FORGE_LLM_PROVIDER=groq`) | **Enabled** (only entry of the default `FORGE_AI_ENABLED_PROVIDERS`). Free-tier allowlist: `openai/gpt-oss-120b` (default), `openai/gpt-oss-20b`. Verified real calls (plan + patch run, App Builder build, text and JSON) |
| **OpenRouter** | Same adapter, `https://openrouter.ai/api/v1/chat/completions`, plus live `$0` pricing proof on `/api/v1/models` | `FORGE_OPENROUTER_API_KEY` | Adapter present but **disabled** by default. Only `vendor/model:free` models. Key and $0 pricing verified; all real generation calls returned 429 (rate limit) |
| **Gemini** | Same adapter, Google's OpenAI-compatible endpoint | `FORGE_GEMINI_API_KEY` + `FORGE_GEMINI_FREE_TIER_ATTESTED=true` | Adapter present but **disabled**; never called (blocked by the missing billing-off attestation) |
| **Anthropic** | Official `anthropic` SDK (optional extra `forge-control[anthropic]`) | `FORGE_LLM_PROVIDER=anthropic` + `FORGE_LLM_API_KEY` | Adapter present; only as a server default, not selectable per request. No real call recorded |
| **GitHub** | `app/integrations/github/app_provider.py` (httpx2, RS256 App JWTs) or `mock.py` | `FORGE_GITHUB_PROVIDER` = `disabled` (code default) / `mock` / `app` | Dev uses **mock** (simulated, labelled repositories). `app` is built but unverified live. `mock` is refused in production |

Disabled AI providers are hidden from `GET /api/v1/ai/providers`, receive no key (`Settings.provider_credentials`)
and selecting one is refused with **422**; the server never re-routes to another provider.

## 5. Data flow

1. The browser only talks to the Next.js origin. `forge-ui/next.config.ts` rewrites `/api/:path*` to
   `FORGE_API_URL` (default `http://127.0.0.1:8000`), so the session cookie stays same-origin and no CORS is enabled.
2. forge-api resolves the session from the httpOnly cookie, checks workspace membership and role, and reads/writes
   PostgreSQL through an `AsyncSession`.
3. Long-running work (runs, ingestion, analyses, engineering jobs, App Builder builds, execution jobs) is written as
   a `queued` row; the route calls the matching worker's `wake()`.
4. A worker thread claims the row, builds an `ExecutionContext`, runs forge-control code (agents call
   `ctx.provider.complete(...)`), and commits progress/events step by step and final results in one transaction.
5. The UI polls (e.g. `useRunEvents`, `useBuildEvents` with `after=` keyset paging) to show live progress.

Repository content flows only one way: GitHub → tarball → validated in memory → `snapshot_files` rows →
`BoundedSnapshotAccess` (budgeted, redacted) → agents. It is never executed or imported.

## 6. HTTP request lifecycle

Middleware order is defined in `create_app()`: `CSRFMiddleware` is added first and `RequestIdMiddleware` last, so
the request-ID middleware is outermost.

1. **Next.js**: page requests pass `proxy.ts` (CSP nonce, security headers); `/api/*` requests are excluded from it
   and rewritten to forge-api.
2. **RequestIdMiddleware**: keeps a safe incoming `X-Request-ID` or creates one; adds it to the response and to every
   log record; converts unhandled exceptions into `500 {"detail": "Internal server error", "reference": <id>}`.
3. **CSRFMiddleware**: for non-GET/HEAD/OPTIONS under `/api/`, requires `X-Forge-Request: 1` and, if `Origin`/`Referer`
   is present, that it is in `FORGE_ALLOWED_ORIGINS`; otherwise 403. Only `POST /api/v1/github/webhook` (HMAC-signed)
   is exempt.
4. **Routing**: FastAPI matches the router (`/api/v1` prefix) and validates the body with Pydantic.
5. **Dependencies**: `get_db` opens an `AsyncSession` (503 if no database is configured); `current_user` reads the
   session cookie (`forge_session`, or `__Host-forge_session` in production), hashes it (SHA-256) and loads an active
   `user_sessions` row, else 401; `client_info` resolves the client IP.
6. **Service**: checks membership (non-member → 404) and role (→ 403), takes row/advisory locks, applies quotas and
   rate limits (429 + `Retry-After`), writes audit rows, commits, and wakes a worker if a job was queued.
7. **Errors**: `DomainError` subclasses map to their status code (400/401/403/404/409/422/429/503); `IntegrityError`
   maps to `409 Conflicting data`.

### 6.1 Sequence: a typical request (start a workflow run)

```mermaid
sequenceDiagram
    autonumber
    participant U as Browser (forge-ui)
    participant N as Next.js rewrite
    participant RID as RequestIdMiddleware
    participant CSRF as CSRFMiddleware
    participant RT as runs router
    participant DEP as deps (session, DB)
    participant SV as services.runs + run_quotas
    participant DB as PostgreSQL
    participant D as RunDispatcher

    U->>N: POST /api/v1/projects/{id}/runs<br/>cookie, X-Forge-Request: 1, JSON body
    N->>RID: proxied request
    RID->>CSRF: request + X-Request-ID bound
    CSRF->>CSRF: header present? Origin allowed?
    CSRF->>RT: pass (else 403)
    RT->>DEP: get_db, current_user
    DEP->>DB: SELECT user_sessions WHERE token_hash=sha256(cookie)
    DB-->>DEP: session + user (else 401)
    RT->>SV: start_run(user, project, workflow_key, task)
    SV->>DB: membership + editor role, lock project row
    SV->>DB: advisory lock, count active runs (quotas → 429)
    SV->>DB: INSERT workflow_runs (queued) + step_runs, audit run.start, COMMIT
    SV->>D: wake()
    RT-->>U: 201 RunDetail (+ X-Request-ID)
```

### 6.2 Sequence: a background job (engineering patch job with a selected provider)

```mermaid
sequenceDiagram
    autonumber
    participant API as engineering router/service
    participant DB as PostgreSQL
    participant W as EngineeringWorker thread
    participant WE as forge-control WorkflowEngine
    participant AG as engineering agent
    participant P as EnabledPool → ProviderPool
    participant G as Groq HTTPS API

    API->>API: validate_selection(pool, {provider, model}) (422/409 on bad choice)
    API->>DB: INSERT engineering_jobs (queued, steps._selection), COMMIT
    API->>W: wake()
    W->>DB: SELECT … FOR UPDATE SKIP LOCKED (fair per workspace)
    W->>DB: UPDATE status=running, attempts+1, COMMIT
    W->>P: get(provider, model)
    P-->>W: OpenAICompatProvider (cached)
    W->>WE: run(workflow, ExecutionContext, hooks)
    loop each step
        WE->>AG: run(ctx, inputs)
        AG->>P: complete(CompletionRequest)
        P->>G: POST /chat/completions (redacted, timeout, bounded retries)
        G-->>P: JSON reply
        P-->>AG: Completion
        AG->>AG: parse + validate output
        WE->>DB: hooks.step_finished → UPDATE job.steps, COMMIT
    end
    alt model failure in a step
        W->>DB: status=failed, stage=awaiting_provider, _checkpoint saved
    else success
        W->>DB: one transaction: re-check task version, store plan/patch/review/validation
    end
```

## 7. Background workers

All workers are created in `create_app()` only when `FORGE_DATABASE_URL` is set, are started in the FastAPI lifespan
(each start runs **startup recovery** first: rows left `running` become `failed`/`interrupted`), and stopped on
shutdown. They are threads inside the single API process; the database is the queue. Details:
[INTERNAL_WORKING.md](INTERNAL_WORKING.md#5-background-workers).

| Worker | Queue table | Uses AI provider | Threads (setting, default) |
|---|---|---|---|
| `RunDispatcher` | `workflow_runs` | Server default only | `FORGE_RUN_WORKERS`, 2 |
| `IngestionWorker` | `repository_snapshots` | No | `FORGE_INGEST_WORKERS`, 1 (only built when GitHub is enabled and a credential key is set) |
| `AnalysisWorker` | `repository_analyses` | Server default, only if `FORGE_INTELLIGENCE_USE_LLM=true` | `FORGE_INTELLIGENCE_WORKERS`, 1 |
| `EngineeringWorker` | `engineering_jobs` | Selected (pool) or server default | `FORGE_ENGINEERING_WORKERS`, 1 |
| `AppBuilderWorker` | `app_versions` | Selected (pool) or server default; demo template when simulated | `FORGE_APP_BUILDER_WORKERS`, 1 |
| `ExecutionWorker` | `execution_jobs` | No (sandbox provider) | `FORGE_EXECUTION_WORKERS`, 1 |

**Limitation (POC):** run exactly one API process. Several processes would each run startup recovery and could mark
another process's live jobs as failed. Leases/heartbeats are future work ([production-readiness.md](production-readiness.md)).

## 8. Workflow runs (Phase 3)

Tables (migrations 0002–0004): `workflow_runs`, `step_runs`, `run_events`, `approvals`.

1. `POST /api/v1/projects/{id}/runs`: session + editor membership, project lock, active-run quotas
   (`app/services/run_quotas.py`: project, workspace, user, global, under an advisory lock), then the run and its
   steps are created `queued`/`pending`, `run.start` is audited and the `RunDispatcher` is woken.
2. A dispatcher thread claims the fairest queued run under the `SCHEDULER` advisory lock (workspace with fewest
   running runs first, oldest first, never more than `FORGE_MAX_RUNNING_RUNS_PER_WORKSPACE`, never an archived
   project) with a conditional `UPDATE … WHERE status='queued'`, builds an `ExecutionContext` (event sink, server
   default provider, decision engine, `DisabledRunner`) and calls `WorkflowEngine.run` from `current_step_index`.
3. Steps run in order; inputs/outputs are validated; tools are limited to the agent's declared tools and the step's
   granted permissions; failed steps retry up to `StepDef.max_retries`. Cancellation is checked between steps.
4. A `requires_approval` step pauses the run (`waiting_for_approval`). An editor approves (re-queues at the next step)
   or rejects (comment required → `rejected`). Agents can never approve.

```
queued → running → waiting_for_approval → (approve) queued … → completed
                 ↘ completed | failed | cancelled      ↘ (reject) rejected | (cancel) cancelled
failed → (retry) queued      # resumes at the failed step; at most FORGE_MAX_RUN_RETRIES (3) times
```

Workflow runs always use the server default provider (the runs API has no provider-selection field).
Full status/action matrix: [operations.md](operations.md#workflow-run-states).

## 9. Feature areas (Phases 4–7 and App Builder)

- **GitHub and snapshots (Phase 4):** forge-api owns GitHub auth, metadata and ingestion; forge-control owns the
  read-only snapshot contracts and path policy. Connections belong to workspaces, a linked repository to a project,
  snapshots to the linked repository. Details: [github-integration.md](github-integration.md).
- **Repository intelligence (Phase 5):** six deterministic agents read through `BoundedSnapshotAccess` via the
  `repo_snapshot` tool (`repo:read`); every finding is a fact/inference/unknown with verified path/line evidence
  (migration 0008). Details: [repository-intelligence.md](repository-intelligence.md), [evidence-model.md](evidence-model.md).
- **Engineering execution (Phase 6):** workflows `engineering_plan`, `engineering_patch`, `engineering_review`;
  least-privilege tools (`repo_snapshot`, `proposal_store` for the patch step only, `proposal_reader`); results
  stored all-or-nothing and discarded if the task changed meanwhile (migration 0009). Model failures pause the job
  at stage `awaiting_provider` with a resumable checkpoint (`forge_control/checkpoint.py`).
  Details: [engineering-execution.md](engineering-execution.md).
- **Patch application (Phase 7):** approved patches are applied, by a separate confirmed request, to copy-on-write
  working copies stored in PostgreSQL (migration 0010), with fingerprint re-verification and rollback. Test
  execution is **blocked**. Details: [execution-engine.md](execution-engine.md), [sandbox-architecture.md](sandbox-architecture.md).
- **App Builder:** staged agent `understand → plan → generate → inspect → review → improve → ready`
  (`forge_control/appbuilder/agent.py`), at most `3 + FORGE_APP_BUILDER_MAX_IMPROVE_ROUNDS` model calls per build,
  events in `app_build_events` (migrations 0011–0012). Generated files are validated and stored; never written to
  disk, compiled, run or previewed. With a simulated provider the labelled demo template is used.
  Details: [app-builder.md](app-builder.md), [app-builder-preview.md](app-builder-preview.md).

## 10. Configuration and startup safety

`Settings` (`app/core/config.py`, pydantic-settings, `FORGE_*` variables, repo-root `.env`) validates values in every
environment. In `FORGE_ENV=production`, `create_app()` refuses to start (`UnsafeConfiguration`) if, for example, the
database URL is missing, origins are not explicit https non-local, the GitHub provider is `mock`, or a requested
real LLM provider would fall back to the mock. API docs (`/api/docs`) are disabled in production.

## Related docs

- [INTERNAL_WORKING.md](INTERNAL_WORKING.md): step-by-step internals (auth, workers, providers, parsing, retries)
- [REPOSITORY_STRUCTURE.md](REPOSITORY_STRUCTURE.md): folder trees and important files
- [TECH_STACK.md](TECH_STACK.md): technologies and exact versions
- [operations.md](operations.md) · [extending.md](extending.md) · [production-readiness.md](production-readiness.md) · [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md)
- [../SECURITY.md](../SECURITY.md) · [../README.md](../README.md)
