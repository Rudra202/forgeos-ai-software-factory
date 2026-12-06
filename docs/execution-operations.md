# Execution operations

## Configuration

| Variable | Default | Effect |
|---|---|---|
| `FORGE_EXECUTION_MODE` | `disabled` | Sandbox provider: `disabled`/`static` → disabled provider; `docker` → detection-only provider. Both BLOCK execution |
| `FORGE_EXECUTION_WORKERS` | 1 | Execution worker threads (in the API process) |
| `FORGE_EXECUTION_MAX_ACTIVE_PER_PROJECT` / `_PER_WORKSPACE` | 3 / 5 | Queued or running execution jobs; 429 beyond |
| `FORGE_EXECUTION_MAX_RUNNING_PER_WORKSPACE` | 1 | Running jobs per workspace, so one workspace can't occupy every worker |
| `FORGE_EXECUTION_MAX_REQUESTS_PER_HOUR` | 60 | Apply, rollback, run and retry requests per user (database-backed) |
| `FORGE_WORKING_COPY_RETENTION_DAYS` | 0 (off) | Used only by `scripts/working_copy_retention.py` |
| `FORGE_EXECUTION_LOG_RETENTION_DAYS` | 30 | Used only by the same script |

## Health and status

- **`GET /api/v1/health`** (public): API and database health.
- **`GET /api/v1/platform/status`** (signed in) reports:
  - database;
  - per-worker configured and alive thread counts (runs, ingestion, analysis, engineering, execution);
  - queue depth by status for **your workspaces only**;
  - GitHub mode, enabled and simulated;
  - sandbox provider and `can_execute`;
  - LLM provider and simulated;
  - `single_process: true`.

  It holds no secrets, URLs or paths.
- **`GET /api/v1/execution/capabilities`** (signed in): the sandbox status the UI shows.

## Correlation IDs

- Every response carries `X-Request-ID`. A safe client value (8–64 characters of `[A-Za-z0-9._-]`) is kept; anything else is replaced.
- Every log record has a `request_id` attribute. Add `%(request_id)s` to your log format to print it.
- Unexpected errors return `{"detail": "Internal server error", "reference": "<request id>"}`, never exception text, and are logged with the same ID.
- Workers log job IDs.

## Recovery and rollback procedures

| Situation | What happens | What to do |
|---|---|---|
| API restarted during an execution job | The job becomes `interrupted` (nothing was written) | **Retry** on the task's Execution tab (editor); every check runs again |
| Job stuck `running` past its timeout | The reaper (every worker poll, a few seconds) marks it `timed_out` once the timeout plus 60 s has passed | Retry if it was an apply or rollback job |
| Application refused | The application is `failed`, with the reason and per-file problems; the working copy is unchanged | Fix the cause: re-approve the current version, re-plan or re-propose on a fresh snapshot, or roll back the existing application |
| Rollback refused ("modified after the application") | Nothing changed | Inspect the working copy's files; discard the working copy if it can't be trusted (history is kept) |
| Working copy no longer wanted | — | **Discard working copy** (editor), or retention |
| "Execution is BLOCKED" | No validated sandbox | Expected on this host; see [sandbox-architecture.md](sandbox-architecture.md) |

## Retention (explicit; dry run by default)

```
python -m uv run python scripts/working_copy_retention.py --days 30 --log-days 30
python -m uv run python scripts/working_copy_retention.py --days 30 --log-days 30 --apply --confirm-database forgeos
```

The script:
- discards working copies that are active, have no running job, and haven't changed for N days;
- deletes their overlay rows and keeps their history;
- deletes log lines of jobs that finished more than M days ago, keeping the job records;
- **never deletes snapshots**;
- refuses to change anything unless `--confirm-database` matches the connected database and the server is PostgreSQL 19 with role `forgeos_app`;
- audits every discard.

## Manual setup for a future sandbox (not done; requires approval)

1. Provide a supported isolation runtime on a dedicated host (for example rootless containers or microVMs). The Windows 11 Home development machine has none.
2. Implement and review a provider meeting [sandbox-architecture.md](sandbox-architecture.md#what-a-future-validated-provider-must-do).
3. Run its isolation self-tests on that host.
4. Only then let it report `validated=True`.

## Limits that still apply

- **Single process.** Workers are threads in the single API process. Don't run more than one API process.
- **In-memory queue state.** Queue state is in PostgreSQL, but claims and timeouts assume one process.
