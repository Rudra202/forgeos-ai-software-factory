# forge-api

FastAPI backend of ForgeOS. Python package: `app`.

## Responsibility

Authentication, authorization and tenant isolation, persistence (PostgreSQL via async SQLAlchemy),
audit logging, and exposing forge-control's registries. forge-api depends on forge-control; never the reverse.

## Layout

```
app/
  main.py               create_app(): lifespan (engine), CSRF middleware, error mapping, routers
  core/                 config (FORGE_* env), db (async engine/session), errors, loop (Windows selector loop)
  models/               User, UserSession, Workspace, WorkspaceMember, Project, AuditLog
  repositories/         tenancy.py = membership-scoped queries (the isolation layer); identity.py
  services/             auth, tenancy (roles/authorization), audit, catalog (forge-control bridge)
  security/             passwords (Argon2id), tokens, csrf, rate_limit, deps (current user, client IP)
  schemas/              Pydantic request/response models (inputs forbid unknown fields)
  api/routes/           health, auth, workspaces, projects, catalog
migrations/             Alembic (0001_initial_schema)
tests/                  API + DB integration tests against forgeos_test
```

## API (`/api/v1`)

| Method & path | Auth | Notes |
|---|---|---|
| `GET /health` | – | `database: ok/unavailable/not_configured` |
| `POST /auth/register` · `/auth/login` | – | sets session cookie; login rate-limited |
| `POST /auth/logout` · `/auth/logout-all` | session | revokes session(s) |
| `GET /auth/me` | session | |
| `GET/POST /workspaces` | session | create makes caller owner |
| `GET/PATCH /workspaces/{id}` | member / owner | |
| `GET/POST /workspaces/{id}/members` · `DELETE …/members/{user_id}` | member / owner | owner can't be removed; members may leave |
| `GET/POST /workspaces/{id}/projects` | member / editor | |
| `GET /workspaces/{id}/audit` | owner | last 100 entries |
| `GET/PATCH/DELETE /projects/{id}` | member / editor / owner | delete needs `?confirm=<project name>` |
| `GET /agents` · `/workflows` · `/platform` | session | registries + honest mock/execution status |
| GitHub, snapshots | see [docs/github-integration.md](../docs/github-integration.md) | |
| `POST /projects/{id}/engineering-tasks` · `GET/PATCH /engineering-tasks/{id}` · `…/plans` · `…/patches` · `…/approve` · `…/reject` · `…/history` | viewer / editor | engineering execution: see [docs/engineering-execution.md](../docs/engineering-execution.md#api-all-under-apiv1) |
| `GET /execution/capabilities` · `GET /platform/status` · `…/execution-policy` · `…/working-copy` · `…/applications` · `…/executions` | viewer / editor / owner | execution and patch application: see [docs/execution-engine.md](../docs/execution-engine.md#api-all-under-apiv1) |
| `POST /snapshots/{id}/analyses` · `GET /analyses/{id}[/findings\|/evidence]` · `POST /analyses/{id}/retry` · `GET /projects/{id}/analyses` · `GET /snapshots/{id}/explain` | viewer / editor | repository intelligence: see [docs/repository-intelligence.md](../docs/repository-intelligence.md#api) |

Non-members always receive 404. All non-GET requests need `X-Forge-Request: 1`.

## Run

```powershell
./scripts/dev.ps1                 # from repo root: migrate + API + UI
# API only:
python -m uv run uvicorn app.main:app --app-dir forge-api --no-proxy-headers --port 8000 --loop app.core.loop:selector_loop_factory
```

The `--loop` flag matters on Windows: psycopg's async driver cannot use the default Proactor loop.

## Tests

```powershell
python -m uv run pytest forge-api/tests
```

Tests use `FORGE_TEST_DATABASE_URL` (database name must end in `_test`), run migrations to head, and
truncate tables between tests. If the test database is not configured, tests **fail** instead of skipping.
