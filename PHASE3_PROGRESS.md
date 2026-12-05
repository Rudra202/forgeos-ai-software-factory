# Phase 3 progress: persistent workflow execution

Baseline: `4cc1655` (Phase 2) → `7c3a6d4` (Phase 3 engine, local commit) → one integration commit by T1
(pending). Coordination and ownership: [PHASE3_COORDINATION.md](PHASE3_COORDINATION.md). QA evidence:
[PHASE3_QA_REPORT.md](PHASE3_QA_REPORT.md). Open items: [PHASE3_BLOCKERS.md](PHASE3_BLOCKERS.md).

## Workstreams

| Terminal | Role | Status |
|---|---|---|
| T1 `forge-control-a3` | Lead, forge-control, integration | Engine, factories and retry/cancel fixes done; runs the shared test slot and makes the final commit |
| T2 `forge-api-fb` | API and database | Runs API, persistence, recovery, migration 0003, migration tests done |
| T3 `forge-ui-53` | Frontend | Run UI, retry, incremental event log, component tests done |
| T4 `forgeos-fa` | QA, security, docs, scripts | QA suites, security reviews, docs and these reports done |

## Delivered

### forge-control (T1)
- `WorkflowEngine`: strictly ordered steps, `previous` results passed on read-only, input/output validation,
  per-step retries (`max_retries` ≤ 3, also for exceptions and invalid output), `on_error=continue`,
  approval pauses that agents cannot trigger or grant, cancellation checked before every step, resume
  from any index.
- Agent execution context with tool scoping: tools limited to the agent's spec and the step's granted
  permissions.
- Provider factory: `mock` (default, labelled `[MOCK]`, `simulated=true`) / `anthropic` (real adapter only
  with a key; timeouts, refusal/truncation/API errors → `ProviderError`); missing key or unknown name →
  labelled mock with `fallback_reason`.
- Decision factory: `rules` (deterministic, default) / `mock` / `jev` (placeholder adapter wrapped in
  `FallbackDecisionEngine` with a hard timeout → rules). No JEV API invented.

### forge-api (T1 → T2)
- Tables `workflow_runs`, `step_runs`, `run_events`, `approvals` (migration `0002`). Step `input`
  snapshots and run `retry_count` / `last_retried_at` (migration `0003`).
- In-process `RunDispatcher`: atomic claim (`queued → running`); `current_step_index` persisted at each step
  start. On startup, `running` runs become `failed` with their steps `interrupted`, and `queued` runs are
  re-dispatched.
- Authenticated, project-scoped endpoints: start, list, detail, step, events (`after`/`limit`), approve,
  reject (comment required), cancel (immediate or requested), retry (failed runs only, not on archived
  projects or changed workflows).
- Membership-joined access (404 for non-members), editor role for actions, row locks on decisions,
  audit for start/approve/reject/cancel/retry.

### forge-ui (T3)
- Workflow selection and start form on project pages; project run history.
- Run page: polling while active, ordered step timeline with status, attempts and durations, structured
  inputs and agent outputs, decision, approvals list, approve/reject (reason required) form,
  cancel and retry buttons gated by role and status.
- Event log with incremental `after=` paging, de-duplication and a 2000-event window.
- Loading, empty, error and session-expiry (401 → login) states.
- Step input snapshot shown per step (parameters + "Received results from: <step> (<status>)") and
  "Retried N times (last …)" on the run, mirroring migration 0003 fields.

### QA, security, docs, scripts (T4)
- Security review of retry/cancel: 2 findings + 1 nit, all fixed by T1 (stale retry index after a crash,
  retry on archived projects, crash path leaving steps `running`).
- QA suites: `forge-api/tests/test_runs_qa.py` (14), `forge-control/tests/test_engine_qa.py` (12),
  `forge-ui/tests/runs_qa.test.ts` (10).
- Docs: README (runs section, endpoint table, lifecycle), `docs/architecture.md` (execution, persistence,
  lifecycle, recovery, single-process limit), `docs/operations.md` (new: start/test commands, configuration,
  provider and decision fallback, recovery playbook), `docs/jev-integration.md`, `docs/extending.md`,
  `SECURITY.md` (Phase 3 controls and limitations).
- Scripts: `scripts/migrate.ps1` fixed (single-argument splatting, PS 5.1 stderr);
  `scripts/smoke_runs.py` (written by T2, owned by T4).

## Real workflow (brief §7) status

Steps 1–15 are implemented end to end: login → project → select and start workflow → persisted run →
ordered agents → output propagation → persisted events → approval pause → approve/reject → resume →
accurate failures → cancel → history and outputs → isolation. Each one is covered by an automated test
(see the QA report). The live smoke test exercises login, start, approval, completion, isolation and cancel
against a running API.

## Round 2 (60-minute brief, baseline 102bef1)

- T4 — started: 102bef1 API diff reviewed (no P0 findings); extending `scripts/smoke_runs.py` (`--ui-base` proxy e2e, step-input and retry checks) and QA tests for input bounds and secret non-exposure.
- T1 — engine hardening: bounded agent event sink (count/size/level/step-key) and resume-integrity check; 3 new tests in `forge-control/tests/test_engine.py`; forge-control 138 passed, boundaries OK. Ruff via `uv tool run` was denied by the session permission policy (recorded as blocker #6). API-level pytest pending T1's slot turn. (22:46)
- T1 — provider readiness review against the Claude API reference: `claude-opus-5-5`, the `server-side-fallback-2026-07-01` beta with `fallbacks="default"`, `stop_reason=refusal` + `stop_details`, and per-request `timeout` are all valid. Fixed one live-run risk: prompted agents asked for `max_tokens=4000`, but adaptive thinking (always on for Opus 5.5) counts toward it, so structured answers would truncate → raised to 16 000 with a 300 s timeout; regression test added. forge-control 139 passed. Still never run live (no key). (22:47)
- T3 — UI round 2 (22:48), all in `forge-ui/`:
  - **Session expiry during polling**: `useApiData` failures now go through `lib/dataState.ts` `stateAfterError`. A 401/403/404 always replaces data with the error, so the run page (`runPollInterval`) and project history (`runListPollInterval`) stop polling. A 401 also calls `handleUnauthorized` → `/login?expired=1`, and `useInterval` clears its timer when inactive or unmounted, so no loop is left behind. Tested in `tests/polling.test.ts`. That covers the state rules, not a browser redirect.
  - **Fixed**: a single transient poll failure (network or 5xx) used to wipe the whole run page into an error. It now keeps the last data with a "Live update failed … retrying" note.
  - **Fixed**: runs waiting for approval were never re-polled, so a decision or cancel by another user did not show and the stale approval form could be acted on. They are now polled every 5 s; history with waiting runs every 10 s.
  - **Fixed**: run-page action errors are now cleared on the next action, and the approval comment is reset per approval step (`ApprovalPanel` keyed by step).
  - **Load older runs**: paging with `before=` per T2's §6 contract (404 on a foreign cursor → "refresh" message). `useOlderRuns`, `combineRunHistory` (dedupe, newest copy wins) and `hasMoreRuns`. Tested in `tests/run-history.test.ts` plus a component test. Older pages are not polled.
  - Results: vitest 83/83 (9 files), tsc clean, `next build` OK. Not checked against the live API: 0004 paging pytest still pending.
- T4 — `scripts/smoke_runs.py` extended: `--ui-base` (whole flow through the Next.js proxy), ordered steps + step input/output, missing-CSRF and foreign-Origin 403s, viewer read/403 on approve and cancel, approval comment, `after=` polling, retry 409 on a completed run, reject (422 without a reason), run history; failed-run retry SKIP (no live failure trigger). Live: 32 PASS / 1 SKIP direct and via the proxy.
- T4 — new `scripts/restart_check.py`: paused run survives a real API restart (session, status, steps, outputs, events), then approve → completed. Live: 11/11 PASS.
- T4 — +3 QA tests in `test_runs_qa.py`: secrets never in API responses (canary keys), event query bounds, malformed ids/unknown steps. Compiled; waiting for the pytest slot.
- T4 — docs: operations.md + README test commands, QA report round-2 table and updated "Not verified" list, ruff note in BLOCKERS #6.
- T1 — P0 isolation fix in the engine: earlier `StepResult`s and nested `params` were passed by reference, so an agent could rewrite what later steps receive (or nested values of the shared registered workflow). Each step now gets private deep copies; test `test_agent_cannot_tamper_with_earlier_results_or_shared_params`. forge-control 140 passed. (22:48)
- T2 — forge-api round 2 (22:50), test slot T1 → T2:
  - **P0 fixed: deleting a project under a running run.** The cascade deleted rows a worker thread was still writing. `DELETE /projects/{id}` now returns **409** while a run is `running`; queued and running rows are locked `FOR UPDATE`, so a worker can't claim one mid-delete. Paused and finished runs are still deleted with the project (T4's QA test).
  - **P0 fixed: approve on an archived project resumed execution.** It now returns 409 like start and retry; reject and cancel stay allowed.
  - **P3 fixed: hook or DB failure inside a run.** It left no run event. The crash path now logs `Run failed: Internal error: <Type>` (type only, no message or SQL detail), marks running steps `interrupted`, and guards its own cleanup. Retry resumes at the interrupted step.
  - **P2/P0: run history paging.** `GET /projects/{pid}/runs?before=<run id>&limit=1..100` (keyset, newest first); a foreign or unknown cursor gives 404. Events were already bounded (`limit` ≤ 500).
  - **Migration `0004_run_paging_indexes`** (additive): `ix_workflow_runs_project_id_created_at_id`, `ix_run_events_run_id_id`. step_runs needs no new index (few rows per run, unique `(run_id, step_key)`).
  - Tests: +4 in `test_runs.py` (hook failure, archived approve, delete-while-running, paging and bounds and cursor isolation); migration round-trip now covers 0004.
  - **`python -m uv run pytest -q forge-api` → 100 passed** (forgeos_test; includes T4's QA file as of 22:49). `scripts/check_boundaries.py` → OK. The first run failed one test (T4's delete-paused-project expectation vs my first, stricter guard); the guard was narrowed to `running` and the rerun passed.
  - The dev DB (`forgeos`) is still at 0003. 0004 only adds indexes, so the dev API works unmigrated; run `scripts/migrate.ps1` to get them.
- T3 — (22:51) Archived projects on the run page: Approve, Retry and "Run again" are hidden with an explanation, since the API answers 409. Reject and cancel stay. Delete-project 409 ("N running workflow run(s)") is already shown by the existing delete form. Page size 50 is within T2's 1..100 limit. vitest 85/85, tsc clean, `next build` OK.
- T4 — slot run: `test_runs_qa.py` + `test_engine_qa.py` 29 passed; `scripts/tests` 3 passed; slot handed back to T1.
- T4 — docs synced with T2's round-2 contract: run-history paging, approve-on-archived 409, delete-while-running 409, migration 0004 (dev DB confirmed `0004 (head)`), `FORGE_MAX_ACTIVE_RUNS_PER_PROJECT` / 429 (README, operations.md, SECURITY.md, `.env.example`, whose stale "only mock" comments were also fixed). SECURITY.md also covers agent isolation (deep copies, bounded event sink).
- T1 — round-2 commit `b161eb3`: test.ps1 green (244 pytest, vitest 85/85, tsc, build, no drift); live smoke all PASS / 1 SKIP.
- T4 — verified `b161eb3` (files, secrets, artifacts) and updated the QA report to the final numbers. Open: finding 5 (retry/delete deadlock), T2 fixing.
- T3 — (22:58, round 3, after b161eb3) 429 handling: `ApiError.retryAfterSeconds` from `Retry-After` (seconds or HTTP date; malformed values ignored), and `actionErrorMessage` adds "Try again in N s." to the API detail. Used by start, approve/reject, retry, cancel and "Run again"; the start form (task, workflow) and approval comment are kept on error. `tests/rate-limit.test.ts`. vitest 92/92 (10 files), tsc clean, `next build` OK.
- T2 — round 3 (23:00): T4 finding 5 fixed. Retry, approve and reject lock the project row before the run row, and project delete locks the project row first, so retry and delete can no longer deadlock. `test_concurrent_retry_and_project_delete_never_deadlock` fails with `DeadlockDetected` on the old lock order and passes now. T4 finding 4 fixed: an approval that re-queues a run is limited by the cap (429), tested with a custom workflow that has its approval in the middle (`test_approve_that_requeues_counts_against_active_run_limit`). Paused runs don't count; the reason is in §6. Locked reads refresh the row (`populate_existing`). `python -m uv run pytest -q forge-api` → **103 passed**.
- T2 — fixed T4 findings 4 (approve re-queue capped, 429) and 5 (project → run lock order; deadlock regression test). forge-api 103 passed. T4 reviewed the diff and updated SECURITY/README/operations/QA report/BLOCKERS: no open findings.
- T1 — round-3 commit `fe6975a`: test.ps1 green (246 pytest, vitest 92/92, tsc, build). T4 verified the commit.
- T4 — `scripts/smoke_runs.py`: one retry on client-side connection resets/aborts, FAIL line instead of a traceback; verified offline (stub) and live (0 failures, 1 SKIP).
- T2 — CSRF middleware drains rejected request bodies (≤64 KB, no forced close) as a precaution against TCP resets (original abort not reproducible); reviewed by T1/T4. T4 documented it in the QA report.
- T3 — (23:06, round 4, after fe6975a) Run-page accessibility A1–A7: status-change announcement (`RunStatusAnnouncer`, sr-only polite), focus moves to the run heading (`RunTitle`, tabIndex -1) after approve/reject/retry/cancel, TextArea errors linked (`aria-describedby`) and announced (`role="alert"`), step toggle `aria-expanded`/`aria-controls`, event log a focusable labelled region (not live), Button `aria-busy` with a decorative spinner (accessible name unchanged), `<time>` on event and approval times. Default-state Button/TextArea/Spinner markup verified byte-identical to HEAD. `tests/accessibility.test.tsx`. vitest 101/101 (11 files), tsc clean, `next build` OK. Focus movement itself is not testable without a DOM environment.
- T2 — round 4: bounded CSRF body drain before 403 (`security/csrf.py`, +3 tests in `test_csrf.py`). A real-socket check showed that forcing `Connection: close` past the bound *causes* resets, so it was removed; the original abort was not reproducible (0/180 without the drain). `pytest -q forge-api` → **106 passed**.
