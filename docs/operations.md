# Operating ForgeOS locally (Phase 3.1)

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
python -m uv run uvicorn app.main:app --app-dir forge-api --no-proxy-headers --host 127.0.0.1 --port 8000 --loop app.core.loop:selector_loop_factory
corepack pnpm@12.26.0 --filter forge-ui dev                   # http://localhost:3000
```

Keep `--loop app.core.loop:selector_loop_factory`: async psycopg needs a selector event loop on Windows.
Keep `--no-proxy-headers`: by default uvicorn trusts `X-Forwarded-For` from `127.0.0.1` and rewrites the
client address before ForgeOS sees it, which would let any browser forge its IP through the Next.js proxy.
ForgeOS applies its own trusted-proxy policy (`FORGE_TRUSTED_PROXIES`) instead.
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
| `FORGE_ENV` | `development` | `production` enables `Secure`/`__Host-` cookies, disables API docs and refuses to start with unsafe settings (see SECURITY.md) |
| `FORGE_ALLOWED_ORIGINS` | localhost:3000 (dev only) | Browser origins allowed to send state-changing requests (JSON list). **Required, HTTPS and non-local in production** |
| `FORGE_TRUSTED_PROXIES` | `[]` | Proxies (IPs/CIDRs) whose `X-Forwarded-For` is honoured. Leave empty unless an edge proxy overwrites/appends the client address (SECURITY.md, *Client IP and trusted proxies*) |
| `FORGE_SESSION_TTL_HOURS` | `168` | Session lifetime; at most 720 in production |
| `FORGE_LOGIN_MAX_FAILURES` / `FORGE_LOGIN_MAX_FAILURES_PER_IP` / `FORGE_LOGIN_WINDOW_SECONDS` | `10` / `50` / `300` | Failed-login limits per email and per client IP (in-process) |
| `FORGE_REGISTER_MAX_PER_IP` / `FORGE_REGISTER_MAX_GLOBAL` / `FORGE_REGISTER_WINDOW_SECONDS` | `20` / `200` / `3600` | Registration attempts per client IP and across all clients (database-backed) |
| `FORGE_MEMBER_LOOKUP_MAX_FAILURES` / `FORGE_MEMBER_LOOKUP_WINDOW_SECONDS` | `20` / `3600` | Failed add-member lookups per user (database-backed) |
| `FORGE_RUN_WORKERS` | `2` | Worker threads executing runs in the API process |
| `FORGE_MAX_RUNNING_RUNS_PER_WORKSPACE` | `0` (= workers − 1, min 1) | Runs of one workspace executing at once; keeps a worker free for other workspaces |
| `FORGE_MAX_ACTIVE_RUNS_PER_PROJECT` | `5` | Runs `queued` or `running` at once per project |
| `FORGE_MAX_ACTIVE_RUNS_PER_WORKSPACE` | `10` | … per workspace |
| `FORGE_MAX_ACTIVE_RUNS_PER_USER` | `10` | … per user (the run's creator) |
| `FORGE_MAX_ACTIVE_RUNS_GLOBAL` | `50` | … across ForgeOS |
| `FORGE_MAX_RUN_RETRIES` | `3` | Retries allowed per failed run; then 409, start a new run |
| `FORGE_MAX_EVENTS_PER_RUN` | `5000` | Events kept per run across retries; lifecycle events are always kept |
| `FORGE_GITHUB_PROVIDER` | `disabled` | `disabled`, `mock` (labelled fixtures; never in production) or `app`. All GitHub and ingestion settings: [github-integration.md](github-integration.md#configuration) |
| `FORGE_CREDENTIAL_ENCRYPTION_KEY` | unset | Required whenever GitHub is enabled (any environment); `<key id>:<base64url 32 bytes>`; keep it in a secret manager, never in git |
| `FORGE_GITHUB_WEBHOOK_SECRET` | unset | Enables signed push/installation webhooks ([github-integration.md](github-integration.md#webhooks-phase-42-optional)) |
| `FORGE_SNAPSHOT_RETENTION_KEEP` / `FORGE_SNAPSHOT_RETENTION_MIN_AGE_DAYS` | `0` / `30` | Snapshot retention (0 = disabled); applied only by `scripts/snapshot_retention.py` |
| `FORGE_INTELLIGENCE_MAX_FILES_LISTED` / `_MAX_FILES_READ` / `_MAX_FILE_BYTES` / `_MAX_TOTAL_BYTES` | `50000` / `400` / `262144` / `16777216` | Per-analysis bounds for repository intelligence; beyond them an analysis completes and says what it did not read ([repository-intelligence.md](repository-intelligence.md#bounds-performance)) |
| `FORGE_INTELLIGENCE_MAX_REQUESTS_PER_HOUR` / `FORGE_INTELLIGENCE_EXPLAIN_PER_MINUTE` | `20` / `60` | Analysis start/retry requests per user per hour (database-backed); file-explain requests per user per minute (in process) |
| `FORGE_INTELLIGENCE_WORKERS` | `1` | Analysis worker threads in the API process |
| `FORGE_INTELLIGENCE_USE_LLM` | `false` | Adds a labelled, unverified AI overview through the configured LLM provider (mock unless an API key is set) |
| `FORGE_ENGINEERING_MAX_TASKS_PER_HOUR` / `FORGE_ENGINEERING_MAX_REQUESTS_PER_HOUR` | `30` / `60` | New engineering tasks, and plan/patch/review/revision/retry requests, per user per hour (database-backed) |
| `FORGE_ENGINEERING_WORKERS` | `1` | Engineering job worker threads in the API process |
| `FORGE_EXECUTION_*`, `FORGE_WORKING_COPY_RETENTION_DAYS`, `FORGE_EXECUTION_LOG_RETENTION_DAYS` | see [execution-operations.md](execution-operations.md) | Patch application, execution limits and fairness, retention |
| `FORGE_ENGINEERING_USE_LLM` | `false` | Ask the configured LLM provider for code edits; off = clearly labelled placeholder patches ([engineering-execution.md](engineering-execution.md)) |

Every active-run quota applies to starting, retrying, and approving a step that resumes later steps: above any
of them the API returns **429** with `Retry-After: 30` and names the quota. Approving the final step (which
completes the run) isn't limited, and paused runs don't count. `FORGE_SECRET_KEY` is no longer used; an
existing entry in `.env` is ignored and can be deleted.

The dashboard's *Platform mode* panel (`GET /api/v1/platform`) shows the active provider, the decision engine,
and any fallback reason.

### Provider fallback

- `mock` (default) produces deterministic, schema-valid output. It is prefixed `[MOCK]`, and runs and steps
  are flagged `simulated=true`.
- `anthropic` with a key uses the real adapter. Every call has a timeout, and refusals, truncation and API
  errors become a `ProviderError`.
- `anthropic` without a key falls back to the mock **at startup** (production refuses to start instead). The
  fallback reason is logged and shown on the platform panel. An unknown provider name or a malformed
  `FORGE_LLM_MODEL` is a configuration error: the API refuses to start.
- Engineering patch generation calls the provider only with `FORGE_ENGINEERING_USE_LLM=true`; otherwise no
  model request is made and patches are labelled placeholders.
- Offline check (no model request, never prints the key): `python -m uv run python scripts/llm_readiness.py`.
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
| API stopped or crashed while a run was `running` | On next startup the run becomes `failed` and its in-flight step `interrupted`, with an explanatory log entry. If cancellation had been requested, the run becomes `cancelled` instead | Open the run and click **Retry** (editor). It resumes at the interrupted step, keeping earlier results and approvals |
| API stopped with runs `queued` | They stay queued in the database and are claimed again once the API is up | Nothing |
| Run stays `queued` while the API is up | Its workspace is at `FORGE_MAX_RUNNING_RUNS_PER_WORKSPACE`, or all workers are busy; it starts when one frees up. Queued runs of archived projects never start (archiving cancels them) | Wait, or cancel it |
| 429 when starting, retrying or approving | An active-run quota is full; the message names it | Wait for runs to finish or cancel some; or raise the quota |
| 409 "Retry limit reached" | The run used `FORGE_MAX_RUN_RETRIES` retries | Start a new run |
| 429 on register / add member | Registration or member-lookup limit (database-backed, survives restarts) | Wait for `Retry-After`; to clear in development only, delete the relevant recent `auth.register*` / `workspace.member_lookup_failed` rows from `audit_logs` |
| API refuses to start: "unsafe production settings" | `FORGE_ENV=production` with a missing/unsafe setting (named in the message) | Fix the named settings |
| Run `waiting_for_approval` across a restart | Stays paused; approvals are in the database | Approve or reject as normal |
| Agent or provider error | Step retried up to its `max_retries`, then the run is `failed` with the error | Fix the cause (e.g. provider key), then **Retry** |
| Workflow definition changed since the run started | Retry or resume fails with "Workflow definition changed…" | Start a new run |
| Run stuck `running` while the API is up | Shouldn't happen: worker exceptions mark the run `failed` | Restart the API; recovery marks it `failed`, then retry |
| Database migrations out of date | API errors on startup or queries | `./scripts/migrate.ps1`, check with `./scripts/migrate.ps1 current` (expect `0010 (head)`) |

Rejected and cancelled runs are human decisions and can't be retried; start a new run instead.

Deleting a project is refused (409) while any of its runs is `running`; wait for it to pause or finish, or cancel
it. Queued, paused and finished runs are deleted with the project, along with their steps, events and approvals.
### GitHub and ingestion

| Situation | What happens | What to do |
|---|---|---|
| API stopped during an ingestion | On startup the snapshot becomes `failed` ("Interrupted") | An editor clicks **Retry ingestion** |
| Snapshot `failed` | The error names the reason (unsafe path, limits, malformed archive, GitHub unavailable/rate limit, revoked connection) | Fix the cause or raise the limit, then retry |
| 409 "reconnect GitHub" | Connection disconnected, or GitHub no longer authorizes the installation | A workspace owner reconnects GitHub (same installation → same connection) |
| Encryption key lost or rotated away | Cached installation tokens can't be decrypted | Nothing: they are ignored and re-minted. Configure a valid key and restart |
| Checking real GitHub App settings | `python -m uv run python scripts/github_readiness.py` (offline; prints only present/missing) | Fix what it lists |
| Old snapshots taking space | Retention is off by default | Set `FORGE_SNAPSHOT_RETENTION_KEEP`, dry-run `scripts/snapshot_retention.py`, then `--apply --confirm-database forgeos` |
| API stopped during a repository analysis | On startup the analysis becomes `failed` ("Interrupted"); earlier results are not mixed with new ones | An editor clicks **Retry** on the project's *Repository intelligence* card or the analysis page |
| Analysis `failed` "Every analysis agent failed" | Each agent's error type is in the analysis stats | Retry; if it persists, report it (repository content never appears in errors) |
| API stopped during an engineering job | On startup the job becomes `failed` ("Interrupted") and the task returns to its previous state; stored plans and patches are untouched | An editor clicks **Retry job** on the task page |
| Engineering job failed "The task changed while this job ran" | The task was edited, re-planned or revised meanwhile; the job's results were discarded | Request the plan or patch again |
| Approve refused (409) | Not the current versions, validation failed, or the patch is stale | Reload; re-run the review, or propose a new patch from a fresh plan |
| Execution or patch application problems | See [execution-operations.md](execution-operations.md#recovery-and-rollback-procedures) | |
| Trying the flow locally without GitHub | `FORGE_GITHUB_PROVIDER=mock` plus a generated `FORGE_CREDENTIAL_ENCRYPTION_KEY` (see [github-integration.md](github-integration.md#generating-an-encryption-key)) | Everything is labelled simulated |

## Workflow run states

| Status | Meaning | Allowed actions (editor/owner) |
|---|---|---|
| `queued` | Waiting for a worker | cancel → `cancelled` |
| `running` | A worker is executing steps | cancel → stays `running` with `cancel_requested`; stops before the next step (or after the final one) and ends `cancelled` |
| `waiting_for_approval` | Paused at a `requires_approval` step; uses no worker or quota | approve → `queued` (or `completed` at the last step); reject (comment required) → `rejected`; cancel → `cancelled` |
| `failed` | A step failed, the run crashed, or the API stopped mid-run | retry → `queued` (resumes at the failed step; at most `FORGE_MAX_RUN_RETRIES` times) |
| `completed`, `rejected`, `cancelled` | Terminal | none (409) |

Every other combination is refused with 409 and changes nothing (the full matrix is regression-tested in
`forge-api/tests/test_run_hardening.py`). Repeating a cancel on a run that is already stopping is a no-op.

**Archiving a project** cancels its queued runs, asks its running runs to stop (they end `cancelled`), and keeps
paused runs paused. Archived projects can't start, approve or retry runs, but paused runs there can still be
rejected or cancelled.

### Why only one API process

Run workers are threads inside the API process. The queue itself is the database, so claims are atomic and a
run can never execute twice, but startup recovery assumes no other process is executing runs: a second process
would mark the first one's live runs as interrupted. The login limiter is also per process. Multi-process
deployment needs worker leases (heartbeats) instead of startup recovery, which is future work.

### Deployment assumptions (production)

- A TLS-terminating edge proxy in front of forge-ui that overwrites or appends `X-Forwarded-For` and sets
  `X-Forwarded-Proto: https`; then `FORGE_TRUSTED_PROXIES` lists the proxies between it and the API.
- forge-api reachable only from forge-ui (bind to `127.0.0.1` or a private network), never directly by browsers.
- `FORGE_ENV=production`, explicit HTTPS `FORGE_ALLOWED_ORIGINS`, and exactly one API process.

## Backup and restore (manual; no scheduled backups yet)

ForgeOS uses the PostgreSQL 19 server on port 5432 (`forgeos`, tests on `forgeos_test`). The PostgreSQL 14
and 15 installations are unrelated: never point these commands at them. Credentials come from `.env`;
set `PGPASSWORD` in the shell for the command only.

```powershell
$bin = 'C:\Program Files\PostgreSQL\19\bin'
# Backup (read-only, safe while running). The file contains user data and encrypted tokens: store it privately.
& "$bin\pg_dump.exe" -h localhost -p 5432 -U forgeos_app -d forgeos -Fc -f forgeos-YYYYMMDD.dump
& "$bin\pg_restore.exe" --list forgeos-YYYYMMDD.dump | Select-String alembic_version   # sanity check
```

Restore, never over a live database:

1. Stop the API (workers run in-process; a restore under a running API leaves jobs half-written).
2. Restore into a **new, empty** database, e.g. `forgeos_restore`:
   `createdb -h localhost -p 5432 -U <admin> -O forgeos_app forgeos_restore`, then
   `pg_restore -h localhost -p 5432 -U forgeos_app -d forgeos_restore --no-owner forgeos-YYYYMMDD.dump`.
3. Point `FORGE_DATABASE_URL` at it and run `./scripts/migrate.ps1` (`alembic upgrade head`): a dump from an
   older revision is upgraded forward; a dump from a **newer** revision than the code is not supported.
4. Start the API. Startup recovery marks interrupted jobs failed; they can be retried.
5. Keep the old database until the restored one is checked, then switch names if wanted.

Limitations: no schedule, no point-in-time recovery, no off-machine copy; RPO is the age of the last manual
dump. `FORGE_CREDENTIAL_ENCRYPTION_KEY` must be backed up separately (without it, stored GitHub tokens can't
be decrypted; reconnect GitHub). Verified on 2026-12-06: `pg_dump -Fc` of `forgeos` (revision 0010, 42
tables) succeeded and `pg_restore --list` read it. A full restore drill has **not** been performed.
