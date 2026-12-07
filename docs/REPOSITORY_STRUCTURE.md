# Repository structure

> **Summary.** ForgeOS is one Git repository with three modules: `forge-api` (FastAPI backend), `forge-control`
> (framework-free Python library for agents, workflows and AI providers) and `forge-ui` (Next.js frontend), plus
> shared `docs/`, `scripts/`, `infra/` and CI configuration. Python modules share one `uv` workspace and lockfile
> (`pyproject.toml`, `uv.lock`); the UI is a pnpm workspace package (`pnpm-workspace.yaml`, `pnpm-lock.yaml`).
> This document shows the folder trees and explains the important files and how they depend on each other.

Generated folders are omitted: `node_modules/`, `.next/`, `.venv/`, `__pycache__/`, `.pytest_cache/`, and the
git-ignored `.env` (never committed; holds local secrets).

---

## 1. Repository root

```
ForgeOS/
├── .github/workflows/ci.yml      CI: Python job (uv sync, boundary check, pytest, alembic check) + UI job (test, typecheck, build)
├── docs/                         Documentation (this file and the feature docs)
├── forge-api/                    FastAPI backend (Python package "app")
├── forge-control/                Control-layer library (Python package "forge_control")
├── forge-ui/                     Next.js frontend
├── infra/README.md               Placeholder: planned infra (nothing provisioned)
├── scripts/                      Setup, dev, migration, test, readiness and retention scripts
├── pyproject.toml                uv workspace root (members forge-api, forge-control; dev deps pytest, httpx2; pytest config)
├── uv.lock                       Locked Python dependency versions (Python ==3.12.*)
├── package.json                  pnpm root (packageManager pnpm@12.26.0, node >=24, ui:* scripts)
├── pnpm-workspace.yaml           Workspace = forge-ui; dependency build scripts blocked (allowBuilds: {})
├── pnpm-lock.yaml                Locked JS dependency versions
├── .env.example                  Template of FORGE_* settings (copy to .env)
├── .gitattributes / .gitignore
├── README.md · CONTRIBUTING.md · SECURITY.md
└── *_COORDINATION.md, PHASE3_*.md   Sprint coordination notes and Phase 3 reports (historical)
```

## 2. forge-api (backend)

```
forge-api/
├── pyproject.toml                Dependencies (fastapi, uvicorn, sqlalchemy, alembic, psycopg, pydantic, argon2-cffi, cryptography, httpx2, forge-control[anthropic])
├── alembic.ini                   Alembic config (script_location = migrations)
├── README.md
├── app/
│   ├── __init__.py               __version__ = "0.1.0"
│   ├── main.py                   create_app(): settings checks, provider/decision/GitHub wiring, workers, middleware, routers
│   ├── core/
│   │   ├── config.py             Settings (FORGE_* env, pydantic-settings), validators, production_problems()
│   │   ├── db.py                 Async engine, sessionmaker, get_db dependency
│   │   ├── errors.py             DomainError hierarchy (404/403/409/401/429/503)
│   │   ├── locks.py              PostgreSQL advisory-lock keys + helpers
│   │   ├── loop.py               Selector event-loop factory for uvicorn on Windows (psycopg async)
│   │   └── request_id.py         RequestIdMiddleware + log record factory
│   ├── security/
│   │   ├── csrf.py               CSRFMiddleware (X-Forge-Request + Origin check)
│   │   ├── deps.py               FastAPI dependencies: DB, CurrentUser, Client, AppSettings
│   │   ├── passwords.py          Argon2id hashing
│   │   ├── tokens.py             Session token creation + SHA-256 hashing
│   │   ├── rate_limit.py         In-memory LoginRateLimiter, RequestRateLimiter
│   │   ├── attempt_limits.py     DB-backed limits counted from audit_logs
│   │   ├── client_ip.py          Trusted-proxy client IP resolution
│   │   └── credentials.py        AES-256-GCM CredentialCipher (GitHub tokens)
│   ├── api/routes/               One router per area (all mounted under /api/v1)
│   │   ├── health.py  auth.py  workspaces.py  projects.py  catalog.py  activity.py
│   │   ├── runs.py  github.py  intelligence.py  engineering.py  execution.py
│   │   └── appbuilder.py  ai_providers.py
│   ├── schemas/                  Pydantic request/response models per area (+ common.py, team.py)
│   ├── services/                 Use cases and background workers (see table below)
│   ├── repositories/             Membership-scoped queries: identity, tenancy, runs, github
│   ├── models/                   SQLAlchemy ORM: base, identity, tenancy, audit, runs, github, intelligence,
│   │                             engineering, execution, appbuilder
│   └── integrations/github/      base.py (port), app_provider.py (real App, httpx2), mock.py (simulated)
├── migrations/
│   ├── env.py                    Resolves URL from config attributes (tests) or FORGE_DATABASE_URL
│   ├── script.py.mako
│   └── versions/                 0001 … 0012 (see §2.3)
└── tests/                        pytest suite (~552 tests, real PostgreSQL test DB, scripted/mock providers)
    ├── conftest.py               Fixtures; uses FORGE_TEST_DATABASE_URL (database name must end in _test)
    ├── api_helpers.py            Shared helpers
    └── test_*.py                 auth, csrf, tenancy, isolation, runs, github, intelligence, engineering,
                                  execution, appbuilder, ai providers, provider enablement, migrations, config …
```

### 2.1 Important forge-api files

| File | Purpose | Key items | Depends on / used by |
|---|---|---|---|
| `app/main.py` | Application factory and composition root | `create_app()`, `UnsafeConfiguration`, `lifespan` (starts/stops workers) | Imports every router, worker, forge-control factories (`build_provider`, `ProviderPool`, `build_decision_engine`, `build_sandbox_provider`, `build_preview_provider`, `build_default_registries`) |
| `app/core/config.py` | All configuration | `Settings`, `get_settings()`, `provider_credentials()`, `github_problems()`, `production_problems()`, `LLM_PROVIDERS`, `SELECTABLE_PROVIDERS` | Used by `main.py`, deps, services; imports `forge_control.providers.openai_compat.check_free_model` |
| `app/security/deps.py` | Request dependencies | `current_session`, `current_user`, `client_info`, `DB`, `CurrentUser`, `Client` | `services/auth.resolve_session`, `core/db.get_db` |
| `app/services/auth.py` | Register/login/logout | `register`, `login`, `resolve_session`, `logout`, `logout_all` | passwords, tokens, attempt_limits, audit, repositories/identity |
| `app/services/tenancy.py` | Workspaces, members, projects + authorization | `project_access`, role checks (404/403) | repositories/tenancy; used by nearly every other service |
| `app/services/runs.py`, `run_quotas.py`, `run_dispatcher.py` | Workflow runs, admission control, execution threads | `start_run`, approvals, `admit`, `RunDispatcher` | forge-control `WorkflowEngine`, `DisabledRunner` |
| `app/services/github.py`, `github_tokens.py`, `github_webhooks.py`, `ingestion.py`, `ingestion_archive.py`, `snapshot_reader.py`, `snapshot_retention.py` | GitHub connect/link, token cache, webhooks, snapshot ingestion, read-only reader, retention | `GitHubIntegration`, `InstallationTokens`, `IngestionWorker`, `DbSnapshotReader` | integrations/github, security/credentials, forge-control `repository.py` |
| `app/services/intelligence.py`, `analysis_worker.py` | Repository analyses | `AnalysisWorker` | forge-control `intelligence` |
| `app/services/engineering.py`, `engineering_state.py`, `engineering_worker.py` | Engineering tasks, derived state, job execution | `EngineeringWorker`, `_validate_resume` | forge-control `engineering`, `checkpoint` |
| `app/services/execution.py`, `execution_worker.py`, `working_copy_retention.py` | Working copies, apply/rollback, (blocked) tests | `ExecutionWorker`, `record_environment` | forge-control `engineering/application.py`, `execution/sandbox.py` |
| `app/services/appbuilder.py`, `appbuilder_worker.py`, `appbuilder_preview.py` | App Builder use cases, build worker, preview records | `AppBuilderWorker`, `status_info` | forge-control `appbuilder` |
| `app/services/ai_providers.py` | Provider listing, connection test, selection validation | `EnabledPool`, `resolve`, `validate_selection`, `list_providers`, `test_connection` | forge-control `ProviderPool` (via `main.py`) |
| `app/services/catalog.py`, `status.py`, `activity.py`, `team.py`, `audit.py` | Catalog/platform DTOs, status endpoint, dashboards, team/activity feed, audit writer | | registries, models |

### 2.2 Data model by file (`app/models/`)

| File | Tables |
|---|---|
| `identity.py` | `users`, `user_sessions` |
| `tenancy.py` | `workspaces`, `workspace_members`, `projects` |
| `audit.py` | `audit_logs` |
| `runs.py` | `workflow_runs`, `step_runs`, `run_events`, `approvals` |
| `github.py` | `github_oauth_states`, `github_connections`, `github_installation_tokens`, `project_repositories`, `repository_snapshots`, `snapshot_files`, `snapshot_directories`, `github_webhook_deliveries` |
| `intelligence.py` | `repository_analyses`, `analysis_findings`, `analysis_evidence` |
| `engineering.py` | `engineering_tasks`, `engineering_jobs`, `task_plan_versions`, `task_requirements`, `implementation_steps`, `proposed_patches`, `patch_files`, `patch_review_findings`, `patch_validation_results`, `approval_records`, `engineering_task_events` |
| `execution.py` | `execution_environments`, `execution_policies`, `working_copies`, `working_copy_files`, `patch_applications`, `applied_files`, `rollback_records`, `execution_jobs`, `execution_logs` |
| `appbuilder.py` | `app_versions`, `app_build_events`, `app_previews` |

### 2.3 Migrations (`forge-api/migrations/versions/`)

| Revision | Content |
|---|---|
| `0001_initial_schema` | Users, sessions, workspaces, memberships, projects, audit logs |
| `0002_workflow_runs` | Workflow runs, step runs, run events, approvals |
| `0003_step_inputs_retry_metadata` | Step input snapshots, run retry metadata |
| `0004_run_paging_indexes` | Indexes for run-history paging and event polling |
| `0005_audit_attempt_index` | Audit-log index for DB-backed attempt limits |
| `0006_github_repository_snapshots` | GitHub connections, project repositories, snapshots (Phase 4) |
| `0007_relink_tree_index_webhooks` | Relinking history, snapshot tree index, webhook deliveries (Phase 4.2) |
| `0008_repository_intelligence` | Analyses, findings, evidence (Phase 5) |
| `0009_engineering_execution` | Engineering tasks, plans, patches, reviews, validation, approvals (Phase 6) |
| `0010_secure_execution` | Working copies, applications, rollbacks, jobs, logs, policies (Phase 7) |
| `0011_app_builder` | Immutable app versions per project |
| `0012_app_builder_agent` | Agent progress on versions, build events, preview records |

## 3. forge-control (library)

```
forge-control/
├── pyproject.toml                No required dependencies; optional extra "anthropic"
├── README.md
├── forge_control/
│   ├── __init__.py               __version__ = "0.1.0"
│   ├── contracts.py              ExecutionContext, StepInputs, StepResult, StepStatus, EventSink/RepoReader ports
│   ├── checkpoint.py             serialize_result / deserialize_result (resumable engineering jobs)
│   ├── repository.py             RepositorySnapshotReader protocol + shared path policy
│   ├── registry/                 base.py (strict keyed Registry), bootstrap.py (build_default_registries)
│   ├── agents/                   base.py, registry.py, builtin.py (PM, architect, developer, tester, reviewer),
│   │                             prompted.py (PromptedAgent), reasoning.py (model reasoning traces),
│   │                             examples/security_auditor.py
│   ├── tools/                    base.py, registry.py (least-privilege tool resolution)
│   ├── workflows/                definition.py (WorkflowDefinition, StepDef), builtin.py, engine.py (WorkflowEngine)
│   ├── providers/                base.py, mock.py, anthropic.py, openai_compat.py, pool.py, factory.py, structured.py
│   ├── decisions/                base.py, rules.py, mock.py, jev.py, fallback.py, factory.py
│   ├── intelligence/             access.py, agents.py, evidence.py, redaction.py, safety.py, narrative.py,
│   │                             workflow.py, analyzers/ (facts, languages, manifests, source)
│   ├── engineering/              understanding, planning, generation, proposals, diffs, paths, review,
│   │                             validation, application, agents, workflow
│   ├── appbuilder/               agent, planning, generation, prompts, files, inspection, review, events,
│   │                             tools, demo, preview
│   ├── execution/                base.py (DisabledRunner), sandbox.py (policies, Disabled/Docker-detection providers),
│   │                             remote.py (LIBRARY ONLY)
│   └── taskgraph/                model, scheduler, runner, state, diagnosis, repair (LIBRARY ONLY)
└── tests/                        pytest (639 passed per the lead's run): providers, pool, openai_compat, engine,
                                  agents, intelligence, engineering, appbuilder, execution, taskgraph, …
```

### 3.1 Important forge-control files

| File | Purpose | Key classes / functions | Relationships |
|---|---|---|---|
| `contracts.py` | Types shared with forge-api; context carries no user identity | `ExecutionContext`, `StepInputs`, `StepResult`, `StepStatus` | Used by every agent, the engine and forge-api workers |
| `workflows/engine.py` | Runs a workflow step by step | `WorkflowEngine.run`, `execute_step`, `RunHooks` | Agents via `AgentRegistry`; persistence via hooks supplied by forge-api |
| `workflows/builtin.py` | Built-in workflows | `FEATURE_DEVELOPMENT`, `SECURITY_REVIEW` | Registered in `registry/bootstrap.py` |
| `registry/bootstrap.py` | Registers all agents/tools/workflows and validates cross-references | `build_default_registries`, `Registries` | Called once by `create_app()` |
| `agents/prompted.py` | Base for one-prompt agents | `PromptedAgent`, `handoff` | `providers.structured.parse_structured` |
| `providers/base.py` | Provider interface | `LLMProvider`, `CompletionRequest`, `Completion`, `Message`, `ProviderError` | Implemented by mock, anthropic, openai_compat |
| `providers/factory.py` | Server-default provider | `build_provider`, `ProviderSelection` | Called by `create_app()` |
| `providers/openai_compat.py` | Groq / OpenRouter / Gemini HTTP adapter (stdlib `urllib`) | `OpenAICompatProvider`, `PRESETS`, `FREE_MODELS`, `check_free_model`, `PaidModelBlocked` | `intelligence.redaction`, `providers.structured` |
| `providers/pool.py` | Per-request provider choice with free-tier proof | `ProviderPool`, `ProviderUnavailable`, `ProviderInfo`, `ConnectionResult` | Wrapped by forge-api `EnabledPool` |
| `providers/structured.py` | JSON extraction + field validation | `schema_instructions`, `parse_structured` | Used by prompted agents and adapters |
| `intelligence/access.py` | Budgeted, redacting snapshot view | `BoundedSnapshotAccess`, `RepoSnapshotTool`, `AccessLimits` | Wraps forge-api's `DbSnapshotReader` |
| `engineering/workflow.py` | Engineering workflows | `plan_workflow`, `patch_workflow`, `ENGINEERING_REVIEW_WORKFLOW` | Used by `EngineeringWorker` |
| `engineering/application.py` | Pure apply/rollback on overlays | `apply_patch`, `ApplicationRefused` | Used by `ExecutionWorker` |
| `appbuilder/agent.py` | Staged App Builder agent | `run_app_agent`, `StaleVersionError` | planning, generation, inspection, review, events; used by `AppBuilderWorker` |
| `execution/sandbox.py` | Sandbox abstraction | `build_sandbox_provider`, `DisabledSandboxProvider`, `DockerSandboxProvider` (detection only) | Used by `create_app()` / `ExecutionWorker` |
| `appbuilder/preview.py` | Preview abstraction | `build_preview_provider`, `DisabledPreviewProvider`, `ContainerPreviewProvider` (detection only) | Used by `create_app()` |
| `execution/remote.py` | Remote execution contract + fake provider | Lifecycle transitions, bundle validation | **Not imported by forge-api** |
| `taskgraph/*` | Dependency-aware task graphs, diagnosis, approval-gated repair | `TaskGraph`, runner, scheduler | **Not imported by forge-api** |

## 4. forge-ui (frontend)

```
forge-ui/
├── package.json                  next 16.5.0, react 19.3.1; dev: typescript, tailwindcss, vitest …
├── next.config.ts                /api/* rewrite to FORGE_API_URL; security headers
├── proxy.ts                      Per-request CSP nonce + HSTS for pages
├── postcss.config.mjs            @tailwindcss/postcss plugin
├── tsconfig.json                 strict, noUncheckedIndexedAccess, "@/*" path alias
├── vitest.config.ts              environment node; tests/**/*.test.ts(x)
├── AGENTS.md · README.md
├── app/
│   ├── layout.tsx · page.tsx · globals.css
│   ├── (auth)/                   layout.tsx, login/page.tsx, register/page.tsx
│   └── (app)/                    layout.tsx (session guard, AppShell, GlobalModelSelector)
│       ├── dashboard/  agents/ agents/[key]/  workflows/ workflows/[key]/
│       ├── workspaces/[id]/  projects/[id]/  runs/[id]/  snapshots/[id]/  analyses/[id]/  tasks/[id]/
│       └── builder/ (page, layout, template)  builder/[id]/
├── components/                   AppShell, GlobalModelSelector, ui (primitives), tabs, icons
├── features/                     One folder per area: api.ts + components (+ hooks)
│   ├── auth/ (AuthProvider)  workspaces/  projects/  runs/  workflows/  dashboard/  catalog/  agents/  ai/
│   ├── github/  intelligence/  engineering/  execution/
│   └── appbuilder/ (workspace, conversation, code, versions, insights, approval, preview, rebuild, useBuildEvents …)
├── hooks/                        useApiData.ts, useInterval.ts
├── lib/                          api.ts (fetch wrapper + types), aiProviders.ts, aiSelection.ts, csp.ts, runs.ts,
│                                 engineering.ts, execution.ts, github.ts, intelligence.ts, appbuilder.ts, dashboard.ts,
│                                 workflows.ts, agents.ts, validation.ts, dataState.ts
└── tests/                        vitest suite (372 passed per the lead's run)
```

### 4.1 Important forge-ui files

| File | Purpose | Relationships |
|---|---|---|
| `lib/api.ts` | `apiRequest`, `ApiError`, `parseErrorDetail`, `parseRetryAfter`; shared API types | Every `features/*/api.ts` |
| `next.config.ts` | Rewrites `/api/*` to forge-api; static security headers | Runtime routing between UI and API |
| `proxy.ts` + `lib/csp.ts` | Nonce-based CSP, HSTS | Applied to page responses |
| `features/auth/AuthProvider.tsx` | Current user, logout, 401 handling | `hooks/useApiData.ts`, `app/(app)/layout.tsx` |
| `hooks/useApiData.ts` | Loading/error state, reload, 401 → login | Used by pages |
| `lib/aiProviders.ts`, `lib/aiSelection.ts`, `features/ai/components.tsx`, `components/GlobalModelSelector.tsx` | Provider list, connection test, persisted selection, the single model picker | `GET /ai/providers`; selection sent with App Builder / engineering requests |
| `features/appbuilder/*` | App Builder workspace (prompt, live stage events, code/diff, versions, approval, preview status) | `/app-builder/*` endpoints |
| `features/runs/*`, `lib/runs.ts` | Run view, event paging, poll intervals | `/runs/*` endpoints |

## 5. scripts/, infra/, CI

| Path | Purpose |
|---|---|
| `scripts/setup.ps1` | Install project-local deps (`.venv`, `node_modules`), then run `db_setup.py` if needed |
| `scripts/db_setup.py` | Interactive: create role `forgeos_app` and databases `forgeos`/`forgeos_test` on PostgreSQL 19, write app password to `.env`, migrate |
| `scripts/dev.ps1` | Migrate, then start API (:8000) and UI (:3000) |
| `scripts/migrate.ps1` | Alembic upgrade (or any alembic subcommand) |
| `scripts/test.ps1` | Boundary check, migration drift check, pytest, UI tests, typecheck, build |
| `scripts/check_boundaries.py` | Static import rules (forge-control must not import forge-api, web frameworks, DB drivers or SDKs) |
| `scripts/llm_readiness.py` | Offline AI-config check (never calls a model) |
| `scripts/github_readiness.py` | Offline GitHub App config check |
| `scripts/smoke_runs.py`, `scripts/restart_check.py` | Live checks against a running API (stdlib only) |
| `scripts/snapshot_retention.py`, `scripts/working_copy_retention.py` | Opt-in retention, dry run by default |
| `scripts/tests/` | Tests for the boundary and LLM-readiness scripts |
| `infra/README.md` | Lists *planned* contents (docker-compose, sandbox image, deployment notes); nothing exists yet |
| `.github/workflows/ci.yml` | Ubuntu CI: Python 3.12 + `postgres:17` service; Node 24 + pnpm |

## Related docs

- [architecture.md](architecture.md) (ARCHITECTURE) · [INTERNAL_WORKING.md](INTERNAL_WORKING.md) · [TECH_STACK.md](TECH_STACK.md)
- [extending.md](extending.md): how to add agents, tools, workflows
- [operations.md](operations.md) · [../CONTRIBUTING.md](../CONTRIBUTING.md) · [../README.md](../README.md)
