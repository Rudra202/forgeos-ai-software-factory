# ForgeOS

> **Current status (2026-12-08): demo-ready prototype, not production-ready.**
> * **AI:** Groq free tier (`openai/gpt-oss-120b`) is the only active provider and has completed real engineering and
>   App Builder runs. Gemini and OpenRouter adapters exist but are **disabled** (`FORGE_AI_ENABLED_PROVIDERS`,
>   default `["groq"]`); neither has completed a real generation. No automatic fallback between providers.
> * **Works:** auth and sessions, workspaces/projects/roles, dashboard, agent catalog, built-in workflow runs, simulated
>   GitHub snapshots, repository intelligence, engineering plan → patch → review → security audit → human approval,
>   App Builder generation/modification/review/approval, version history and restore, ZIP export, team activity.
> * **Not implemented:** compiling, executing or live-previewing generated apps; user-defined workflows; provider
>   choice for workflow runs. Phase 4 (remote execution contract) and Phase 5 (task graph) are tested libraries,
>   not wired into the app.
> * **Tests:** forge-api ~552 · forge-control 639 · forge-ui 372 · TypeScript 0 errors · production build OK.
>   Details: [Testing report](docs/TESTING_REPORT.md) · [Feature verification](docs/FEATURE_VERIFICATION.md) ·
>   [Known limitations](docs/KNOWN_LIMITATIONS.md) · [Demo guide](docs/DEMO_GUIDE.md).
>
> The sections below describe the platform as built phase by phase; where they mention an Anthropic/mock default,
> the current configuration uses Groq as described above.

A modular, multi-user AI software factory (POC). Developers register, get a personal workspace,
create projects, invite teammates, and run multi-agent workflows with human approval checkpoints.
Projects can link a GitHub repository and ingest read-only snapshots of it (Phase 4), then analyse a snapshot
with six read-only intelligence agents whose findings link to exact source lines (Phase 5), and turn a
development task into a plan and a proposed patch for human review and approval (Phase 6), and apply an approved
patch, as a separate confirmed step, to a ForgeOS-managed working copy with rollback (Phase 7).

> **New: App Builder 2.0 (prompt-to-app POC).** Describe an app at `/builder`. A staged agent (understand, plan,
> generate, inspect, review, improve) builds a Next.js + React + TypeScript project while you watch its live activity;
> then inspect, diff, modify in conversation, restore and download it as a ZIP. Real AI needs
> a configured provider (currently Groq: `FORGE_LLM_PROVIDER=groq`; Anthropic is also supported) + `FORGE_LLM_API_KEY`; otherwise a labelled demo template is used. Live preview is BLOCKED (no isolated runtime on this host):
> generated code is never executed. See [docs/app-builder.md](docs/app-builder.md).

> **Status: Phase 7 — secure execution and patch application** (approved patches are applied, by a separate
> confirmed request with fingerprint re-verification, to copy-on-write working copies with verified rollback; sandbox
> architecture, policies and job orchestration are in place, but **test execution is BLOCKED**: no validated isolation
> runtime exists on this host. See [docs/execution-engine.md](docs/execution-engine.md)). Phase 6 — controlled software engineering execution (task understanding, versioned plans,
> proposed patches as unified diffs, evidence-backed code review, static validation, and versioned human
> approval; patches are never applied, repository code is never executed, sandbox execution is BLOCKED:
> see [docs/engineering-execution.md](docs/engineering-execution.md)). Phase 5 — repository intelligence (deterministic static analysis of stored snapshots by six
> agents with `repo:read` only; every finding is a fact, inference or unknown with verified path/line evidence;
> secrets redacted, repository text treated as data, nothing executed; optional labelled AI overview: see
> [docs/repository-intelligence.md](docs/repository-intelligence.md)). Phase 4 — GitHub integration and repository ingestion (read-only snapshots; tested with the
> labelled mock GitHub provider; live GitHub needs App credentials: see
> [docs/github-integration.md](docs/github-integration.md)). Phase 3 — persistent workflow execution: Database-backed workflow runs and step runs
> (queued → running → waiting_for_approval → completed / failed / rejected / cancelled), ordered agent
> execution with structured output propagation, tool-permission enforcement, automatic step retries,
> retry of failed runs, human approval/rejection by project editors, cancellation, audit, and restart
> recovery. **Phase 3.1** hardening: non-forgeable client IPs (trusted-proxy policy), database-backed
> registration throttling, active-run quotas with fair scheduling, archive/cancel/retry reliability fixes,
> fail-fast production settings, and a nonce-based Content-Security-Policy (see [SECURITY.md](SECURITY.md)).
> Built on Phase 2: Real auth (Argon2id, server-side sessions,
> CSRF/Origin checks, rate limiting), PostgreSQL with Alembic migrations, workspace/project/member
> management with tenant isolation, audit logging, a functional dashboard, and the forge-control
> agent/workflow registries exposed through the API. AI provider and decision engine are **mocks**
> and are labelled as such; **no repository code is ever executed**.

## Modules (modular monolith)

| Module | Stack | Responsibility |
|---|---|---|
| [`forge-ui`](forge-ui/README.md) | Next.js 16, React 19, TS, Tailwind 4 | Presentation only |
| [`forge-api`](forge-api/README.md) | FastAPI, SQLAlchemy 2 (async), Alembic, PostgreSQL | Auth, authorization, tenancy, persistence, audit |
| [`forge-control`](forge-control/README.md) | Pure Python | Agents, workflows, providers, decisions, tools, execution |

```
Browser ─▶ forge-ui :3000 ──/api/* proxy──▶ forge-api :8000 ──imports──▶ forge_control
                                                   │
                                                   └──▶ PostgreSQL 19 :5432 (forgeos / forgeos_test)
```

## First-time setup (Windows, PowerShell)

Prerequisites: Python 3.12 with `uv` (`python -m uv`), Node 24 with corepack, PostgreSQL 19 on port 5432.

```powershell
cd C:\Users\user\Desktop\ForgeOS
./scripts/setup.ps1
```

This installs project-local dependencies (`.venv`, `node_modules`), then runs
`scripts/db_setup.py`, which **prompts for a PostgreSQL admin login** (never echoed or stored) and creates
only the dedicated role `forgeos_app` and databases `forgeos` / `forgeos_test`. It generates the app
password into the git-ignored `.env`, then applies migrations.

## Daily use

```powershell
./scripts/dev.ps1      # migrate, then open API (:8000) and UI (:3000) windows
```

Open http://localhost:3000, register, and you land on your dashboard.

| Task | Command |
|---|---|
| Apply migrations | `./scripts/migrate.ps1` |
| Migration status | `./scripts/migrate.ps1 current` |
| Full validation | `./scripts/test.ps1` |
| Python tests only | `python -m uv run pytest` |
| UI tests only | `corepack pnpm@12.26.0 --filter forge-ui test` |
| Live smoke test (API running) | `python scripts/smoke_runs.py` (add `--ui-base http://localhost:3000` to go through the UI proxy) |
| Live restart check | `python scripts/restart_check.py` (restart the API when prompted) |
| API docs (dev) | http://127.0.0.1:8000/api/docs |

## What is real vs simulated

| Component | State |
|---|---|
| Auth, sessions, workspaces, projects, members, audit | **Real**, persisted in PostgreSQL |
| Agent & workflow registries | **Real** registrations from forge-control |
| Workflow runs, steps, events, approvals | **Real**, persisted; executed by an in-process worker |
| AI provider | **Mock** when no provider is configured (`[MOCK]` output, `simulated=true`). Current setup: **Groq** (`FORGE_LLM_PROVIDER=groq`, free model `openai/gpt-oss-120b`), real calls verified. Per-request selection is limited to `FORGE_AI_ENABLED_PROVIDERS` (default `["groq"]`); Gemini/OpenRouter are disabled and refused with 422. Paid models are blocked in code. See [AI provider architecture](docs/AI_PROVIDER_ARCHITECTURE.md) |
| Decision engine | **Rules** (deterministic) by default; `mock` available; `jev` wraps the adapter with timeout + rule fallback (JEV API not yet documented, so rules answer) |
| Code execution | **Disabled**; nothing is executed |
| App Builder | **Real** persistence, validation, versions and ZIP export. Generation is **real AI** with an Anthropic key, otherwise a **labelled demo template**. Preview **unavailable** (no sandbox) |
| GitHub | **Mock** in the current demo setup (`FORGE_GITHUB_PROVIDER=mock`, simulated sample repositories, labelled in the UI). **Disabled** by default. `FORGE_GITHUB_PROVIDER=mock` runs the full connect → link → ingest → browse flow on labelled fixtures; `app` uses a real GitHub App (read-only: Contents + Metadata) and is **unverified live** until App credentials are supplied |
| Repository snapshots | **Real** pipeline: tarball at an exact commit, validated and filtered in memory, stored read-only in PostgreSQL. Nothing from a repository is executed |

The dashboard's *Platform mode* panel shows this live from `GET /api/v1/platform`.

## Workflow runs

A project editor starts a workflow from the project page; the run page refreshes periodically and
shows each step, its agent output, retries, failures and the approval controls.

```
queued ──▶ running ──▶ waiting_for_approval ──approve──▶ queued (resumes at next step)
              │                 ├──reject──▶ rejected
              │                 └──cancel──▶ cancelled
              ├──▶ completed
              ├──▶ cancelled   (cancel requested; stops before the next step)
              └──▶ failed ──retry──▶ queued (resumes at the failed step)
```

All endpoints are under `/api/v1`, require a session, and are scoped to projects in workspaces you
belong to (other runs return 404). Viewers can read; starting, approving, rejecting, cancelling and
retrying need the **editor** role. Approvals, rejections, cancellations and retries are audited.

| Method & path | Purpose |
|---|---|
| `POST /projects/{id}/runs` | Start a run (`workflow_key`, `task`); 429 when an active-run quota (per project, workspace, user or global; see [operations](docs/operations.md)) is full. The same quotas apply to retry and to approvals that re-queue a run |
| `GET /projects/{id}/runs?before=&limit=` | Run history for a project, newest first; keyset paging (`before` = last run id of the previous page, `limit` 1–100, default 50) |
| `GET /runs/{id}` | Run detail with steps |
| `GET /runs/{id}/steps/{step_key}` | One step's output, error and attempts |
| `GET /runs/{id}/events` | Execution log |
| `POST /runs/{id}/approve` · `/reject` | Decide the step awaiting approval (rejection needs a comment; approving on an archived project → 409) |
| `POST /runs/{id}/cancel` | Cancel a queued, running or paused run |
| `POST /runs/{id}/retry` | Re-queue a **failed** run from the failed step; earlier results and approvals are kept. Rejected and cancelled runs must be started afresh |

**Restart recovery:** on API startup, runs left `running` by a previous process are marked `failed`
(their in-flight step becomes `interrupted`, with an explanatory error) and can be retried; `queued`
runs are picked up again. Nothing is silently resumed mid-step.

**Limitation (POC):** runs execute on a small thread pool inside the API process. Run **one** API
process only; multiple processes or hosts would each run recovery and could interfere. A separate
worker with a durable queue is future work.

## Docs

**Start here (2026-12):** [Architecture](docs/architecture.md) · [Internal working](docs/INTERNAL_WORKING.md) ·
[Repository structure](docs/REPOSITORY_STRUCTURE.md) · [Tech stack](docs/TECH_STACK.md) ·
[Agents](docs/AGENT_ARCHITECTURE.md) · [AI providers](docs/AI_PROVIDER_ARCHITECTURE.md) ·
[Workflows](docs/WORKFLOW_ARCHITECTURE.md) · [App Builder overview](docs/APP_BUILDER.md) ·
[Database](docs/DATABASE_ARCHITECTURE.md) · [Security architecture](docs/SECURITY_ARCHITECTURE.md) ·
[API reference](docs/API_REFERENCE.md) · [Testing report](docs/TESTING_REPORT.md) ·
[Feature verification](docs/FEATURE_VERIFICATION.md) · [Known limitations](docs/KNOWN_LIMITATIONS.md) ·
[Demo guide](docs/DEMO_GUIDE.md) · [Instructor Q&A](docs/INSTRUCTOR_QA.md)

**Deep dives:**

- [Architecture](docs/architecture.md) · [Operations, configuration & recovery](docs/operations.md) · [Extending ForgeOS](docs/extending.md) · [JEV integration](docs/jev-integration.md)
- [App Builder](docs/app-builder.md)
- [Execution engine](docs/execution-engine.md) · [Sandbox architecture](docs/sandbox-architecture.md) · [Patch application](docs/patch-application.md) · [Execution policies](docs/execution-policies.md) · [Execution operations](docs/execution-operations.md) · [Execution threat model](docs/execution-threat-model.md) · [Production readiness](docs/production-readiness.md)
- [Engineering execution](docs/engineering-execution.md) · [Task planning](docs/task-planning.md) · [Patch generation](docs/patch-generation.md) · [Code review](docs/code-review.md) · [Approval workflow](docs/approval-workflow.md) · [Execution security](docs/execution-security.md)
- [Repository intelligence](docs/repository-intelligence.md) · [Agent capabilities](docs/agent-capabilities.md) · [Evidence model](docs/evidence-model.md) · [Intelligence security](docs/security.md)
- [GitHub integration & repository ingestion](docs/github-integration.md): verification status, App setup checklist, local credentials, encryption key, webhooks, retention, relinking, API, data model, limits, troubleshooting
- Phase 3 reports: [progress](PHASE3_PROGRESS.md) · [QA](PHASE3_QA_REPORT.md) · [blockers](PHASE3_BLOCKERS.md)
- [CONTRIBUTING](CONTRIBUTING.md) · [SECURITY](SECURITY.md)
