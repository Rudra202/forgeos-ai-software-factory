# ForgeOS

A modular, multi-user AI software factory (POC). Developers register, get a personal workspace,
create projects, invite teammates, and run multi-agent workflows with human approval checkpoints.
GitHub integration arrives in a later phase.

> **Status: Phase 3 — persistent workflow execution.** Database-backed workflow runs and step runs
> (queued → running → waiting_for_approval → completed / failed / rejected / cancelled / interrupted),
> ordered agent execution with structured output propagation, tool-permission enforcement, retries,
> human approval/rejection by project editors, cancellation, audit, and restart recovery.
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
password and session secret into the git-ignored `.env`, then applies migrations.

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
| API docs (dev) | http://127.0.0.1:8000/api/docs |

## What is real vs simulated

| Component | State |
|---|---|
| Auth, sessions, workspaces, projects, members, audit | **Real**, persisted in PostgreSQL |
| Agent & workflow registries | **Real** registrations from forge-control |
| Workflow runs, steps, events, approvals | **Real**, persisted; executed by an in-process worker |
| AI provider | **Mock** by default (`[MOCK]` output, `simulated=true`). Set `FORGE_LLM_PROVIDER=anthropic` + `FORGE_LLM_API_KEY` for the real adapter; without a key it falls back to the labelled mock |
| Decision engine | **Rules** (deterministic) by default; `mock` available; `jev` wraps the adapter with timeout + rule fallback (JEV API not yet documented, so rules answer) |
| Code execution | **Disabled**; nothing is executed |
| GitHub | **Not connected** |

The dashboard's *Platform mode* panel shows this live from `GET /api/v1/platform`.

## Docs

- [Architecture](docs/architecture.md) · [Extending ForgeOS](docs/extending.md) · [JEV integration](docs/jev-integration.md)
- [CONTRIBUTING](CONTRIBUTING.md) · [SECURITY](SECURITY.md)
