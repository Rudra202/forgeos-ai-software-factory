# ForgeOS

A modular, multi-user AI software factory (POC). Developers create workspaces and projects,
connect GitHub repositories, and run reusable agent workflows that inspect code, propose changes,
validate them, and **apply them only after human approval**.

> Status: **Phase 1 — foundation.** Contracts, registries, mocks, app skeletons, CI. Auth,
> database, workflows and GitHub arrive in Phases 2–4.

## Modules (modular monolith)

| Module | Stack | Responsibility |
|---|---|---|
| [`forge-ui`](forge-ui/README.md) | Next.js, React, TS, Tailwind | Presentation only |
| [`forge-api`](forge-api/README.md) | FastAPI, (SQLAlchemy, Alembic, PostgreSQL from Phase 2) | Auth, authorization, tenancy, persistence, GitHub, audit |
| [`forge-control`](forge-control/README.md) | Pure Python | Agents, workflows, providers, decisions, tools, execution |

```
Browser ─▶ forge-ui ──/api proxy──▶ forge-api ──imports──▶ forge_control
```
`forge_control` never imports forge-api (enforced by `scripts/check_boundaries.py`).
See [docs/architecture.md](docs/architecture.md).

## Prerequisites

- Python 3.12, uv (here: `python -m uv`), Node 24, pnpm 12.26 (here: `corepack pnpm@12.26.0`)
- PostgreSQL (Phase 2+)

## Setup

```powershell
./scripts/setup.ps1          # uv sync + pnpm install (project-local only)
Copy-Item .env.example .env  # then edit .env locally; never commit it
```

## Develop

```powershell
./scripts/dev.ps1            # API on :8000 and UI on :3000 in two windows
```

## Test

```powershell
python -m uv run pytest                          # forge-control + forge-api + boundary tests
python scripts/check_boundaries.py
corepack pnpm@12.26.0 --filter forge-ui test
corepack pnpm@12.26.0 --filter forge-ui build
```

## Docs

- [Architecture](docs/architecture.md) · [Extending ForgeOS](docs/extending.md) · [JEV integration](docs/jev-integration.md)
- [CONTRIBUTING](CONTRIBUTING.md) · [SECURITY](SECURITY.md)

## Mocks and simulated behaviour

Defaults are mock provider, mock decision engine and **execution disabled**. All simulated
output is flagged (`simulated=True`, `[MOCK]` prefix, `executed_code=False`) and must be
labelled as such in the UI.
