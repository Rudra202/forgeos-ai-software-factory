# forge-api

FastAPI backend of ForgeOS. Python package: `app`.

## Responsibility

- Authentication (registration, login/logout, server-side sessions) — Phase 2
- Authorization and tenant isolation (workspace membership on every project query) — Phase 2
- Users, workspaces, projects, runs, change sets, approvals, audit logs (PostgreSQL) — Phase 2+
- GitHub integration (tokens encrypted server-side, never returned to the browser) — Phase 4
- Building `forge_control.ExecutionContext` objects **after** authorization and invoking the control layer

forge-api depends on forge-control; forge-control never depends on forge-api.

## Layout

```
app/
  main.py          create_app() factory, router wiring
  core/            config (FORGE_* env vars), db, logging
  api/routes/      HTTP routes (thin: validate, authorize, delegate)
  schemas/         Pydantic request/response models
  models/          SQLAlchemy models (Phase 2)
  repositories/    data access with membership-scoped queries (Phase 2)
  services/        application services (runs, apply, audit)
  integrations/    GitHub etc.
  security/        passwords, sessions, CSRF, crypto, authz
migrations/        Alembic (created in Phase 2)
tests/
```

## Run

```powershell
python -m uv run uvicorn app.main:app --app-dir forge-api --reload --port 8000
# http://127.0.0.1:8000/api/v1/health  ·  docs: http://127.0.0.1:8000/api/docs
```

## Configuration

All settings are `FORGE_*` environment variables (see root `.env.example`). Secrets use
`SecretStr`. Defaults are safe: mock provider, mock decisions, execution disabled.

## Tests

```powershell
python -m uv run pytest forge-api/tests
```
