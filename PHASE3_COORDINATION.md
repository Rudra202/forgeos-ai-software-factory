# Phase 3 — Multi-terminal coordination

Owner of this file: **Terminal 1 (lead / forge-control)**. Other terminals may append to
*§6 Interface change requests* and *§7 Status log* only.

Baseline commits (never rewrite): `4cc1655` (Phase 2), `7c3a6d4` (Phase 3 engine, local only).
No push, no deploy, no Docker/virtualization changes, no secrets in git, no user-code execution.

## 1. Terminals and file ownership

| Terminal | Session | Owns (may edit) |
|---|---|---|
| T1 lead | `forge-control-a3` | `forge-control/**`, `PHASE3_COORDINATION.md` |
| T2 API | `forge-api-fb` | `forge-api/**` (app, migrations, `tests/test_runs.py` and other existing API tests) |
| T3 UI | `forge-ui-53` | `forge-ui/**` except QA files below |
| T4 QA/docs | `forgeos-fa` | `README.md`, `docs/**`, `scripts/**`, new QA-only files: `forge-api/tests/test_runs_qa.py`, `forge-control/tests/test_engine_qa.py`, `forge-ui/tests/runs_qa.test.ts` |

Rules: edit only what you own; changes to another terminal's files go through §6. `uv.lock`,
`pyproject.toml` files and `package.json` are shared — request in §6 first.

**Test slot.** `forgeos_test` is a single shared database; two concurrent pytest runs corrupt each
other (seen once already). Only the holder below runs pytest / `scripts/test.ps1`. UI vitest and
`tsc` are DB-free and may run anytime.

`TEST SLOT HOLDER: T1` (T1 runs the full suite at integration points and hands out the slot by message.)

**Commit.** Only T1 creates the single integration commit, after every workstream reports done
and the full `scripts/test.ps1` passes. No other terminal commits.

## 2. Contract: forge-control → forge-api (Python)

Public imports (stable for Phase 3):

```python
from forge_control.workflows import WorkflowEngine, WorkflowDefinition, StepDef, RunHooks, EngineOutcome
from forge_control.contracts import ExecutionContext, StepResult, StepStatus, StepInputs, EventSink
from forge_control.providers.factory import build_provider        # -> ProviderSelection(provider, active, simulated, ...)
from forge_control.decisions.factory import build_decision_engine # -> DecisionSelection(engine, ...)
```

- `WorkflowEngine.run(definition, ctx, hooks, *, start_index=0, previous=None) -> EngineOutcome`
  - Executes steps `start_index..` strictly in order; `previous` maps step_key → `StepResult` for
    already-finished steps (fed to later prompts).
  - `EngineOutcome.status ∈ {completed, failed, waiting_for_approval, cancelled}`;
    `next_index` = index to resume from (`len(steps)` when finished); `failed_step` / `approval_step` set when relevant.
  - Never raises for agent errors; agent exceptions/invalid output → FAILED result; retried up to `StepDef.max_retries`.
- `RunHooks` (implemented by forge-api, `DbRunHooks`):
  - `step_started(step, attempt)` — called before every attempt. **forge-api must persist
    `current_step_index` = step position here** (crash-safe retry relies on it).
  - `step_finished(step, result, attempts)`
  - `cancel_requested() -> bool` — polled before every step.
- `WorkflowEngine.classify(definition, ctx) -> Decision | None` — advisory only, never raises.
- Approval: only `StepDef.requires_approval` pauses a run. Agents cannot request, grant or skip
  approval (non-terminal agent statuses are invalid output). `Decision` has no field that can
  change approval or authorization.
- Providers: `build_provider("mock" | "anthropic", api_key=..., model=...)`. Missing key or unknown
  name → labelled mock fallback (`simulated=True`). Anthropic adapter is tested only with a fake client.
- Decisions: `build_decision_engine("rules" | "mock" | "jev", ...)`. JEV is wrapped in
  `FallbackDecisionEngine` (timeout → rules). `JevDecisionEngine.decide` raises `DecisionError`
  until real JEV docs exist — **no endpoints are invented**.
- Limits: task ≤ 10 000 chars, step output JSON ≤ 256 000 bytes, summary ≤ 500 chars.

## 3. Contract: forge-api → forge-ui (HTTP, `/api/v1`)

All routes require a session; mutations require header `X-Forge-Request: 1` (CSRF) and pass the
Origin check. A run is visible only to members of its project's workspace — non-members get **404**
(never 403, to avoid leaking existence). Acting requires role `editor` or `owner` (viewer → 403).

| Method & path | Role | Notes |
|---|---|---|
| `GET /workflows` | member | catalog |
| `POST /projects/{pid}/runs` `{workflow_key, task}` | editor | 201 `RunDetail`; 409 if project archived |
| `GET /projects/{pid}/runs` | viewer | `RunSummary[]`, newest first, max 50 |
| `GET /runs/{id}` | viewer | `RunDetail` (steps, approvals, decision, `role`) |
| `GET /runs/{id}/steps/{step_key}` | viewer | `Step` |
| `GET /runs/{id}/events?after=&limit=` | viewer | `RunEvent[]` ascending id; poll with `after` |
| `POST /runs/{id}/approve` `{step_key, comment?}` | editor | 409 unless that step is `awaiting_approval` |
| `POST /runs/{id}/reject` `{step_key, comment}` | editor | comment required (422); run → `rejected` |
| `POST /runs/{id}/cancel` | editor | waiting/queued → `cancelled` now; running → `cancel_requested`, stops before next step or at the approval checkpoint |
| `POST /runs/{id}/retry` | editor | **failed runs only** (else 409); archived project → 409; resumes at the failed/interrupted step, earlier results and approvals kept; audited `run.retry` |

Run status: `queued → running → waiting_for_approval → (queued → running …) → completed | failed | rejected | cancelled`; `failed --retry--> queued`.
Step status: `pending, running, succeeded, failed, skipped, awaiting_approval, approved, rejected, cancelled, interrupted`.
TS types live in `forge-ui/lib/api.ts` and must mirror `forge-api/app/schemas/runs.py`.

## 4. Persistence (forge-api, migration `0002_workflow_runs`)

Tables `workflow_runs`, `step_runs`, `run_events`, `approvals`; check constraints on status values.
One in-process dispatcher (thread pool); runs are claimed atomically (`queued → running`).
On startup: `running` runs → `failed` (steps → `interrupted`), `queued` runs re-dispatched.
**POC limitation:** single API process; multi-process needs a shared queue + leases.

## 5. Security invariants (tested; do not weaken)

- Tenant isolation through workspace membership on every run/step/event/approval query.
- Approvals recorded against a real user; nothing in forge-control can approve.
- Run actions (start/approve/reject/cancel/retry) audited with workspace id.
- No repository or user code is executed (`ExecutionRunner` disabled/static only).
- Provider keys and JEV keys are server-side settings only; never logged or returned.

## 6. Interface change requests

_Append: `date — terminal — request — status`._

- 2026-12-05 — T1 — Added `POST /runs/{id}/retry`; `step_started` persists `current_step_index`;
  cancel during an approval step ends `cancelled` (no pause); crash path marks running steps
  `interrupted`; retry refuses archived projects. Implemented by T1 before T2 took ownership of
  forge-api — **T2 now owns these files**. — done, tests in `test_runs.py`.
- 2026-12-05 — T3 — UI Retry button (`runsApi.retry`, `RetryRunButton`). — done.
- 2026-12-05 — T2 — Reviewed T1's handed-over forge-api diff (retry, cancel-at-checkpoint, `current_step_index`
  in `step_started`, crash path → `interrupted`, archived check): correct and consistent with forge-api style;
  cancel-vs-pause race is safe (cancel takes `FOR UPDATE`, the conditional pause UPDATE re-checks
  `cancel_requested`). One change: `POST /runs/{id}/retry` now returns **409 "Workflow definition changed…"**
  when persisted steps no longer match the registered definition (was 200 then immediate re-fail).
  Contract otherwise unchanged; UI `runsApi.retry` → `RunDetail` needs no change. — done, not yet run.
- 2026-12-05 — T2 — New `forge-api/tests/test_migrations.py`: single head, models == migrations at head
  (autogenerate compare), and 0002→0001→base→0001→head round-trip with table-set assertions.
  **The round-trip drops all tables in forgeos_test** — run only while holding the test slot (normal
  full-suite run is fine; it restores head in `finally`). — done, not yet run.
- 2026-12-05 — T4 — T4 takes `SECURITY.md` (unowned doc) and creates `docs/operations.md`, `PHASE3_PROGRESS.md`, `PHASE3_QA_REPORT.md`, `PHASE3_BLOCKERS.md`. — done.

- 2026-12-05 — T2 — **Migration `0003_step_inputs_retry_metadata`** (additive; downgrade drops the 3 columns):
  `step_runs.input JSONB NULL`, `workflow_runs.retry_count INTEGER NOT NULL DEFAULT 0`,
  `workflow_runs.last_retried_at TIMESTAMPTZ NULL`. **API fields (additive, for T3 → `forge-ui/lib/api.ts`):**
  - `RunStep.input: { params: Record<string, unknown>; previous_steps: { step_key: string; status: string }[] } | null`
    — in `RunDetail.steps[]` and `GET /runs/{id}/steps/{key}`. Snapshot of what the engine handed the agent:
    the step's static params + earlier steps whose results it received (`succeeded|approved|skipped|failed`,
    by reference — their outputs are on those steps). No prompts, task text, repo content or provider data.
    `null` for steps not yet started and for steps of runs created before 0003.
  - `RunSummary.retry_count: number` and `RunSummary.last_retried_at: string | null` (also on `RunDetail`).
    `POST /runs/{id}/retry` increments the count; audit `run.retry` details now include `retry_count`.
  - Recovery message for interrupted runs now says Retry resumes from the interrupted step.
  **Dev DB:** the running dev API needs `scripts/migrate.ps1` (on `forgeos`) + restart before it serves these
  columns; tests migrate `forgeos_test` to head automatically. — done, static checks only; pytest not run.

- 2026-12-05 — T1 — Round 2 engine contract (forge-control, additive): agents now log through a
  `BoundedEventSink` — max `MAX_AGENT_EVENTS_PER_STEP`=200 events per step across attempts (then one
  suppression warning), messages truncated to 2 000 chars, unknown levels → `info`, `step_key` forced to
  the agent's own step. `WorkflowEngine.run(..., previous=...)` now fails (no step executed) if `previous`
  is given but lacks a result for any step before `start_index`; `previous=None` keeps the old behaviour.
  No forge-api/forge-ui change required (dispatcher always passes complete `previous`). — done; tests in `test_engine.py`.

- 2026-12-05 — T1 — Engine: `StepInputs.previous` values and `params` are now private deep copies per step
  (agents can't alter later steps' inputs or the shared definition). Prompted agents request `max_tokens`=16 000,
  `timeout_s`=300 (room for adaptive thinking). No API/UI change. — done.
- 2026-12-05 — T2 — Round 2 API contract changes (all tested: forge-api 100 passed):
  - `GET /projects/{pid}/runs?before=<run uuid>&limit=<1..100, default 50>` → `RunSummary[]`, newest first,
    keyset `(created_at, id)`; `before` = id of the last run of the previous page. No `has_more`: a page shorter
    than `limit` is the last (a full last page is followed by `[]`). Unknown/foreign `before` → **404**
    "Run not found"; malformed uuid, `limit` < 1 or > 100 → **422**.
  - `POST /runs/{id}/approve` on an archived project → **409** "Archived projects cannot resume…"; reject/cancel allowed.
  - `DELETE /projects/{id}` while a run is `running` → **409** "Project has N running workflow run(s)…".
    Queued/paused/finished runs are deleted with the project as before.
  - Crash/hook failure: run `failed`, error `Internal error: <ExceptionType>`, running steps `interrupted`,
    event `Run failed: Internal error: <ExceptionType>` (level `error`).
  - Migration `0004_run_paging_indexes` (indexes only). — done.
- 2026-12-05 — T2 — **Active-run cap:** `POST /projects/{pid}/runs` and `POST /runs/{id}/retry` → **429** with
  `Retry-After: 30` and detail "This project already has N workflow runs queued or running (limit M)…" when the
  project already has `FORGE_MAX_ACTIVE_RUNS_PER_PROJECT` (default 5) runs `queued`/`running`. Paused
  (`waiting_for_approval`) runs don't count; approve is never limited. Check is serialised per project
  (project row lock). — implemented, compile/import ok; pytest pending slot.
- 2026-12-05 — T4 — Round 2: T4 updated `.env.example` (unowned template; comments only + `FORGE_DECISION_ENGINE=rules`, `FORGE_DECISION_TIMEOUT_SECONDS`, `FORGE_MAX_ACTIVE_RUNS_PER_PROJECT`); no secrets. — done.
- 2026-12-05 — T2 — Round 3:
  - **Lock order is now always project row → run row(s)** (start: project; retry/approve/reject: project → run;
    delete_project: project → queued/running runs → delete; cancel: run only, takes no project lock). Fixes
    T4 finding 5 (retry vs delete deadlock → 500); regression test reproduced `DeadlockDetected` with the old
    order before the fix.
  - **Approve that re-queues a run now counts against the cap** (T4 finding 4): `POST /runs/{id}/approve` → **429**
    (`Retry-After: 30`, same detail) when the project already has `max_active_runs_per_project` runs
    queued/running. Approving a workflow's *last* step completes the run (queues nothing) and is never limited;
    both built-in workflows approve on their last step, so in practice this affects custom workflows only.
    Reject is never limited.
  - **Decision: paused (`waiting_for_approval`) runs do NOT count** toward the cap. They hold no worker and make
    no LLM calls; counting them would let unanswered approvals block all new work. The cap bounds queued +
    running work, and every path into `queued` (start, retry, approve) now checks it.
  - forge-api pytest: 103 passed (forgeos_test). — done.
- 2026-12-05 — T2 — Round 4: CSRF 403s now read and discard the request body (≤ 64 KiB) before replying;
  the check itself is unchanged. Past 64 KiB it stops reading and does **not** force `Connection: close`.
  On a real uvicorn socket that variant caused resets (12/60 aborts at 512 KiB) and was dropped.
  Measured on this machine (60 rejected POSTs each at 16/48/512 KiB): 0 aborts without the drain and 0 with it,
  so T1's one-off abort was not reproduced; the drain is a safe precaution, not a proven fix. forge-api 106 passed. — done.

## 7. Status log

_Append: `time — terminal — status`._

- 22:40 — T1 — 7c3a6d4 verified; full suite green except one flaky cancel test (race on
  classification) → fixed deterministically. Retry/cancel/crash fixes added; `test_runs.py` 22/22.
- 22:45 — T4 — security review of retry/cancel: 2 findings + 1 nit → all fixed by T1.
- 22:50 — T2 — `scripts/smoke_runs.py` written (now owned by T4).
- 22:55 — T1 — live smoke test vs dev API (`forgeos` DB): 15/15 PASS.
- 22:55 — T3 — Retry UI done; vitest 18/18, tsc clean.
- 22:55 — T4 — README/docs updated for runs lifecycle and retry.
- 22:29 — T2 — handover review done; 1 fix + 1 new test + new test_migrations.py. Static checks ok; pytest NOT run (T1 holds slot). New tests to run: `test_retry_refused_when_workflow_definition_changed`, `tests/test_migrations.py`.
- 22:30 — T3 — UI types verified field-for-field vs `schemas/runs.py` (no drift; `decision` keys match forge-control `Decision`). Added `canActOnRuns`/`canCancel`/`canRetry` in `lib/runs.ts`, run API client tests (`tests/runs-api.test.ts`) and SSR component tests for auth/error/empty states (`tests/run-components.test.tsx`; vitest config: `@` alias + `.tsx`). vitest 40/40, tsc clean, `next build` OK (9 routes). Known gap: event log reads the first 500 events only (no `after` paging); API exposes no step inputs, so the UI shows outputs only.
- 22:31 — T4 — QA files written: `forge-api/tests/test_runs_qa.py` (8 tests: audit detail, approval records, viewer reads, CSRF on run mutations, concurrent approve/reject, retry history, retry refusals, event polling), `forge-control/tests/test_engine_qa.py` (12 tests: start-index/task guards, propagation across resume, resume-from-failed, failing approval step, cancel at start/resume, exception + invalid-output retries, params, on_error=continue), `forge-ui/tests/runs_qa.test.ts` (10 tests: action visibility matrix, runsApi calls/CSRF/encoding/errors). vitest 50/50, tsc clean. Python files compile; awaiting T1's pytest run.
- 22:31 — T3 — Event-log gap fixed: incremental paging (`fetchEventPages` pages with `after=` until a short page; polls fetch only after the last seen id), dedupe by id, keep the newest 2000 with a "Showing the latest N events" note (`mergeEvents`, `features/runs/useRunEvents.ts`). Tests: `tests/run-events.test.ts`. vitest 58/58 (7 files, incl. T4 `runs_qa`), tsc clean, `next build` OK. Step inputs remain a documented limitation.
- 22:34 — T3 — FINAL: skipped-fetch fix (`singleFlight` in `lib/runs.ts`; `useRunEvents` coalesces calls made during an in-flight fetch into one follow-up fetch, drops queued fetches after unmount). vitest 61/61 (7 files), tsc clean, `next build` OK (9 routes). T3 frozen for the commit.
- 22:35 — T2 — 0003 (step inputs + retry metadata) implemented: model, migration, hook, retry, schemas, tests (`test_step_input_snapshot_records_params_and_previous_steps`, retry-count asserts, 0003 round-trip). Compile/import ok, single head 0003, offline SQL reviewed. pytest NOT run (T1 holds slot).
- 22:50 — T4 — Role D deliverables: PHASE3_PROGRESS.md, PHASE3_QA_REPORT.md, PHASE3_BLOCKERS.md, docs/operations.md (new), SECURITY.md Phase 3 section, JEV/extending/architecture docs updated for factories + migration 0003. +6 isolation/manipulation tests in test_runs_qa.py (compiled, NOT yet run). Integration mismatch reported to T3: step `input`, `retry_count`, `last_retried_at` missing from forge-ui types/UI.
- 22:38 — T3 — FINAL 2: mirrored 0003 fields in `lib/api.ts` (`RunStep.input: StepInput | null`, `retry_count`, `last_retried_at`). Step timeline shows an "Inputs" section (Parameters as JSON, "Received results from" list) beside the output; omitted when `input` is null. Run page shows "Retried N times (last …)"; run history shows a "retried N×" badge. Step-inputs limitation closed. vitest 69/69 (7 files), tsc clean, `next build` OK. T3 frozen for the commit.
- 22:58 — T4 — Verified T3's contract fix (step input + retry metadata in types/UI): vitest 69/69, tsc clean. Reports updated: mismatch resolved. No code changes by T4.
- 22:40 — T1 — FINAL: all four workstreams final. Final-tree `scripts/test.ps1` EXIT 0 (boundaries OK,
  pytest 231 passed, alembic no drift, vitest 69/69, tsc clean, next build OK). Dev DB → `0003 (head)`;
  live smoke 15/15 PASS. Integration commit created by T1.
- 22:50 — T2 — round 2 done, forge-api pytest 100 passed on forgeos_test; slot → T4.
- 22:56 — T1 — Round-2 integration commit **b161eb3**: test.ps1 EXIT 0 (pytest 244, no drift, vitest 85/85, tsc, build); dev DB 0004; live smoke all PASS (1 SKIP). Freeze lifted. Round 3: T2 findings 4/5 (slot → T2), T3 429 handling, T4 verification.
- 23:00 — T2 — round 3 done (lock order + approve cap), forge-api 103 passed; slot → T1.
- 23:03 — T1 — Round-3 validation: test.ps1 EXIT 0 (pytest 246, no drift, vitest 92/92, tsc, build). Live smoke: run 1 aborted at 'approve from a foreign Origin' with a client-side WinError 10053 (request never processed); 60/60 direct foreign-Origin requests returned 403; rerun 33 PASS / 0 FAIL / 1 SKIP. Logged as a smoke-script robustness item for T4. Round-3 commit by T1.
- 23:09 — T1 — Round-4 validation: test.ps1 EXIT 0 (pytest 249, no drift, vitest 101/101, tsc, build); live smoke 2 runs × 33 PASS / 0 FAIL / 1 SKIP, no tracebacks. QA wording corrected: CSRF drain is a precaution (abort not reproducible). Round-4 commit by T1.
