# Operating ForgeOS locally (Phase 3)

Windows / PowerShell, from `C:\Users\user\Desktop\ForgeOS`. These commands only use the dedicated `forgeos`
(development) and `forgeos_test` (tests) databases. They never touch any other database or PostgreSQL
instance.

## Start

```powershell
./scripts/dev.ps1          # applies migrations, then opens API (:8000) and UI (:3000) windows
```

Or run the pieces yourself:

```powershell
./scripts/migrate.ps1                                         # alembic upgrade head on FORGE_DATABASE_URL
python -m uv run uvicorn app.main:app --app-dir forge-api --host 127.0.0.1 --port 8000 --loop app.core.loop:selector_loop_factory
corepack pnpm@12.26.0 --filter forge-ui dev                   # http://localhost:3000
```

Keep `--loop app.core.loop:selector_loop_factory`: async psycopg needs a selector event loop on Windows.
Run **one** API process only (no `--workers N`, no second instance). See *Recovery* below.

## Test

| What | Command | Database |
|---|---|---|
| Everything (boundaries, pytest, migration drift, vitest, tsc, build) | `./scripts/test.ps1` | `forgeos_test` |
| Python tests | `python -m uv run pytest -q` | `forgeos_test` |
| One API test file | `python -m uv run pytest forge-api/tests/test_runs_qa.py -q` | `forgeos_test` |
| Control-layer tests (no DB) | `python -m uv run pytest forge-control/tests -q` | none |
| UI unit tests / typecheck | `corepack pnpm@12.26.0 --filter forge-ui test` / `typecheck` | none |
| Live smoke test (API must be running) | `python scripts/smoke_runs.py --base http://127.0.0.1:8000` | `forgeos` (via the API) |
| Same smoke test through the UI proxy (UI + API running) | `python scripts/smoke_runs.py --ui-base http://localhost:3000` | `forgeos` |
| Live restart check (restart the API when prompted) | `python scripts/restart_check.py` | `forgeos` |

`forgeos_test` is a single shared database, and two pytest runs at the same time corrupt each other's data.
Only one terminal or agent session should run pytest at a time.

`smoke_runs.py` registers two throwaway users, then checks:
- ordered execution and the step input/output snapshot;
- non-member 404s, missing-CSRF-header and foreign-Origin 403s;
- viewer read 200, approve and cancel 403;
- approval with comment and completion, event polling with `after=`;
- retry refused (409) on a completed run;
- cancel, and reject (reason required, 422 without one);
- run history.

A failed run can't be induced live without a provider hook, so the retry-success path prints `SKIP` (pytest
covers it). With `--ui-base` the identical flow goes through the Next.js `/api` proxy, a browser-free
end-to-end check of UI → API wiring, cookies and CSRF. It prints PASS/FAIL/SKIP per check and exits with 1
on any failure.

`restart_check.py` pauses a run at approval, then waits while you stop and restart the API (one process
only). It verifies that the session, run status, steps, outputs and all events survived, and that approving
afterwards completes the run.

## Configuration (`.env`, git-ignored)

| Variable | Default | Effect |
|---|---|---|
| `FORGE_LLM_PROVIDER` | `mock` | `mock` or `anthropic` |
| `FORGE_LLM_API_KEY` / `FORGE_LLM_MODEL` | unset | Needed for `anthropic`. Without a key the labelled mock is used |
| `FORGE_DECISION_ENGINE` | `rules` | `rules`, `mock` or `jev` |
| `FORGE_DECISION_TIMEOUT_SECONDS` | `5.0` | Hard timeout for the primary decision engine before rules answer |
| `FORGE_JEV_BASE_URL` / `FORGE_JEV_API_KEY` | unset | JEV adapter settings (see [jev-integration.md](jev-integration.md)) |
| `FORGE_MAX_ACTIVE_RUNS_PER_PROJECT` | `5` | Runs `queued` or `running` at once per project. Starting, retrying, or approving a step that resumes later steps returns **429** with `Retry-After: 30` above it. Approving the final step (completes the run) isn't limited |

The dashboard's *Platform mode* panel (`GET /api/v1/platform`) shows the active provider, the decision engine,
and any fallback reason.

### Provider fallback

- `mock` (default) produces deterministic, schema-valid output. It is prefixed `[MOCK]`, and runs and steps
  are flagged `simulated=true`.
- `anthropic` with a key uses the real adapter. Every call has a timeout, and refusals, truncation and API
  errors become a `ProviderError`.
- `anthropic` without a key, or an unknown provider name, falls back to the mock **at startup**. The
  fallback reason is logged and shown on the platform panel.
- A provider error **during** a step fails that attempt. The step's `max_retries` applies, and then the run
  fails with the error recorded. Nothing silently switches to the mock mid-run, so real and simulated
  output are never mixed within one run.

### Decision engine fallback

- `rules` (default) is deterministic classification of task type, complexity and risk, plus suggested
  agents.
- `jev` wraps the JEV adapter in a fallback: a timeout, any exception or an invalid decision makes the rules
  engine answer, and the reason is logged. JEV is not implemented yet (no API docs), so rules always answer.
- Decisions are advisory only. They cannot skip approval or change authorization.

## Recovery

| Situation | What happens | What to do |
|---|---|---|
| API stopped or crashed while a run was `running` | On next startup the run becomes `failed` and its in-flight step `interrupted`, with an explanatory log entry | Open the run and click **Retry** (editor). It resumes at the interrupted step, keeping earlier results and approvals |
| API stopped with runs `queued` | Re-dispatched automatically on startup | Nothing |
| Run `waiting_for_approval` across a restart | Stays paused; approvals are in the database | Approve or reject as normal |
| Agent or provider error | Step retried up to its `max_retries`, then the run is `failed` with the error | Fix the cause (e.g. provider key), then **Retry** |
| Workflow definition changed since the run started | Retry or resume fails with "Workflow definition changed…" | Start a new run |
| Run stuck `running` while the API is up | Shouldn't happen: worker exceptions mark the run `failed` | Restart the API; recovery marks it `failed`, then retry |
| Database migrations out of date | API errors on startup or queries | `./scripts/migrate.ps1`, check with `./scripts/migrate.ps1 current` (expect `0004 (head)`) |

Rejected and cancelled runs are human decisions and can't be retried; start a new run instead.

Deleting a project is refused (409) while any of its runs is `running`; wait for it to pause or finish, or cancel
it. Queued, paused and finished runs are deleted with the project, along with their steps, events and approvals.
Archived projects can't start, approve or retry runs, but paused runs there can still be rejected or cancelled.

### Why only one API process

The dispatcher is a thread pool inside the API process, and recovery runs at startup. A second process would
mark the first one's live runs as `failed`. Multi-process deployment needs a separate worker with a durable
queue and leases, which is future work.
