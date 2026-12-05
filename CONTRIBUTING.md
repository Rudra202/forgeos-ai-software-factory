# Contributing to ForgeOS

## Ground rules

1. **Respect module boundaries.** UI = presentation, API = auth/tenancy/persistence/integrations,
   control = orchestration. `forge_control` must never import `app`, FastAPI, SQLAlchemy or DB drivers.
2. **Authorization lives in forge-api.** Every project-scoped endpoint verifies workspace membership
   server-side. Never rely on the UI to hide data.
3. **No secrets in code or git.** Use `.env` (ignored). `.env.example` holds placeholders only.
4. **Label simulated behaviour.** Mocks set `simulated=True`; runners report `executed_code`.
   No fake success responses in user-facing flows.
5. **Type hints, input validation, focused modules, meaningful tests.**

## Workflow

```powershell
git switch -c feat/<short-name>
python -m uv run pytest
python scripts/check_boundaries.py
corepack pnpm@12.26.0 --filter forge-ui test
corepack pnpm@12.26.0 --filter forge-ui typecheck
corepack pnpm@12.26.0 --filter forge-ui build
```

Commit messages follow Conventional Commits (`feat:`, `fix:`, `chore:`, `docs:`, `test:`).

## Adding things

Agents, workflows, providers, decision engines and tools are added by implementing an interface
and registering it. See [docs/extending.md](docs/extending.md).

## Dependencies

- Python: add to the relevant module's `pyproject.toml`, then `python -m uv sync`. forge-control
  stays dependency-free unless there is a strong reason (vendor SDKs go in optional extras).
- UI: `corepack pnpm@12.26.0 --filter forge-ui add <pkg>`. Install scripts are blocked unless
  allowed in `pnpm-workspace.yaml` (`allowBuilds`).
