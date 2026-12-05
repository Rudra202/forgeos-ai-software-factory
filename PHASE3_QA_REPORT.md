# Phase 3 QA report

Owner: T4 (`forgeos-fa`). Results below are only from runs that actually happened, with who ran them.
Pytest runs use the shared `forgeos_test` database and are run only by the test-slot holder (T1), so
concurrent runs can't corrupt each other.

## Results

**Final (round 3), commit `fe6975a`:** `./scripts/test.ps1` green (T1): **246 pytest passed** (incl. the deadlock
and approve-cap regression tests), **vitest 92/92**, tsc clean, `next build` OK. Commit verified by T4: 16 files,
no secrets, `.env`, logs or build artifacts.

**Smoke client hardening (round 3, T4):** in one live run the foreign-Origin check died client-side with
`ConnectionAbortedError` (WinError 10053) and crashed the script. The server was fine: 60/60 direct foreign-Origin
POSTs returned 403 (T1). `Client.request` now retries once on `ConnectionResetError` / `ConnectionAbortedError`
(including when wrapped in `URLError`). A second drop is reported as `FAIL … HTTP 0: connection dropped twice`
instead of a traceback, and other connection errors (API down) still reach the "API reachable" check. Verified
offline with a stubbed opener (drop once → success, drop twice → FAIL line, refused → propagates) and live
against the dev API: 0 failures, 1 SKIP.

**Suspected cause, precautionary server-side change (T2, reviewed by T1 and T4):** the CSRF middleware answered 403
before reading the request body; replying with unread request bytes can make Windows send a TCP reset, which the
client sees as WinError 10053 instead of the 403. **The original abort was not reproducible** (0/180 aborts at
16–512 KiB even without the change), so this is a harmless precaution, not a proven fix; the smoke client's single
retry remains the guard. `CSRFMiddleware` now reads and discards the rejected request's body (at most
`MAX_DRAIN_BYTES` = 64 KB) before answering. Past that bound it stops reading but does **not** force
`Connection: close`, because closing with unread bytes is what causes the reset (T2 measured 12/60 aborts at
512 KiB with close, 0/60 without); the server discards the remainder itself. Rejection logic is unchanged and the
app is never called for a rejected request. Tests: `test_csrf.py::test_rejected_request_body_is_drained_before_403`,
`test_oversized_rejected_body_drain_is_bounded_without_forcing_close`, `test_allowed_request_body_is_left_for_the_app`.
The smoke client keeps its single retry as a safety net for other transient resets.

**Round 2, commit `b161eb3`:** `./scripts/test.ps1` passed on the frozen tree (T1): module boundaries OK,
**244 pytest passed** (incl. T2's `test_active_run_limit_per_project`), alembic no drift, **vitest 85/85**, tsc
clean, `next build` OK. Dev DB at `0004 (head)`. Live `scripts/smoke_runs.py` against that exact code: all PASS,
1 SKIP (failed-run retry), no tracebacks. Commit verified by T4: 37 files, no `.env`, build output, logs or
databases; `.env.example` placeholders only; the only key-like strings are labelled test canaries/fakes.

The table below is the round-1 record (commit `102bef1`), kept for history.

| Check | Command | Result | Run by / when |
|---|---|---|---|
| Module boundaries | `python -m uv run python scripts/check_boundaries.py` (in `test.ps1`) | OK | T1, final tree |
| Python tests (all) | `python -m uv run pytest -q` (in `test.ps1`) | **231 passed** | T1, round-1 tree: includes all 14 `test_runs_qa.py` tests, `test_engine_qa.py`, `test_migrations.py` (round-trip through 0003) |
| Migration drift | `python -m uv run alembic -c forge-api/alembic.ini check` | No new upgrade operations | T1, final tree |
| UI unit + component tests | `corepack pnpm@12.26.0 --filter forge-ui test` | **69/69** (7 files) | T1, round-1 tree |
| TypeScript | `corepack pnpm@12.26.0 --filter forge-ui typecheck` | clean | T1, final tree |
| Production build | `corepack pnpm@12.26.0 --filter forge-ui build` | OK | T1, final tree |
| Full validation | `./scripts/test.ps1` | **EXIT 0, "All checks passed."** | T1, final tree |
| Dev DB migrations | `./scripts/migrate.ps1` then `current` | `0003 (head)` | T1, final tree |
| Live smoke test | `python scripts/smoke_runs.py` against the dev API (`forgeos` DB, migrated to 0003) | **15/15 PASS**, no errors in the API log | T1, final tree |

Earlier intermediate runs (224 pytest, 58/61 vitest) were superseded by the final-tree runs above.

### Round 2 live checks (T4, 2026-12-05, dev API on `forgeos`, one API process, UI dev server)

| Check | Command | Result |
|---|---|---|
| Extended smoke test, direct | `python scripts/smoke_runs.py` | **32 PASS, 0 FAIL, 1 SKIP** (retry of a failed run: no live failure trigger) |
| Extended smoke test via UI proxy | `python scripts/smoke_runs.py --ui-base http://localhost:3000` | **32 PASS, 0 FAIL, 1 SKIP**; re-run after adding the foreign-Origin check: 0 failures |
| Live restart persistence | `python scripts/restart_check.py` + API killed and restarted by hand | **11/11 PASS**: session, paused status, steps/outputs and all events survived; approve after restart → completed |
| QA suites (T4 slot) | `python -m uv run pytest -q forge-api/tests/test_runs_qa.py forge-control/tests/test_engine_qa.py` | **29 passed** (17 API incl. 3 round-2 tests, 12 engine) |
| Boundary tests | `python -m uv run pytest -q scripts/tests` | **3 passed** |
| forge-api suite (T2 slot) | `python -m uv run pytest -q forge-api` | **100 passed** (T2 report) |
| UI tests / typecheck | `corepack pnpm@12.26.0 --filter forge-ui test` / `typecheck` | **83/83**, clean (T4, with T3's round-2 changes) |

## Requirement → test mapping

API tests are in `forge-api/tests/`, control tests in `forge-control/tests/`, UI tests in `forge-ui/tests/`.

| Requirement (brief Role D / §9) | Tests |
|---|---|
| Workflow execution ordering | `test_engine.py::test_runs_steps_in_order_and_propagates_outputs`; `test_runs.py::test_run_executes_in_order_pauses_for_approval_then_completes` |
| Input/output propagation | `test_engine.py::test_each_step_sees_only_earlier_results`, `test_previous_results_are_read_only`; `test_engine_qa.py::test_outputs_propagate_across_approval_resume`, `test_step_params_reach_agent`, `test_continued_failure_is_visible_to_later_steps`; `test_runs.py::test_outputs_propagate_into_later_prompts`, `test_step_input_snapshot_records_params_and_previous_steps` |
| Successful completion | `test_runs.py::test_run_executes_in_order_pauses_for_approval_then_completes`; smoke test |
| Failure handling | `test_engine.py::test_failure_stops_run_and_keeps_earlier_results`, `test_unknown_agent_fails_step`; `test_engine_qa.py::test_failed_approval_step_fails_run_instead_of_pausing`; `test_runs.py::test_agent_failure_fails_run_and_keeps_earlier_results` |
| Safe retry | Step retries: `test_engine.py::test_retry_until_success`, `test_retries_exhausted`; `test_engine_qa.py::test_exception_in_agent_is_retried_and_reported`, `test_invalid_output_counts_as_failed_attempt_and_is_retried`; `test_runs.py::test_step_retry_is_recorded`. Run retry: `test_runs.py::test_failed_run_can_be_retried_from_failed_step`, `test_retry_after_crash_resumes_at_interrupted_step_and_keeps_earlier_outputs`, `test_retry_refused_on_archived_project`, `test_retry_refused_when_workflow_definition_changed`; `test_runs_qa.py::test_retry_keeps_original_failure_in_execution_log`, `test_retry_refused_for_rejected_cancelled_completed_and_waiting_runs`; `test_engine_qa.py::test_resume_from_failed_step_reruns_only_that_step_onwards` |
| Approval | `test_engine.py::test_approval_pauses_and_resume_continues`; `test_runs.py::test_resume_after_approval_continues_from_next_step`, `test_approval_must_target_the_awaiting_step`, `test_editor_member_can_approve`; `test_runs_qa.py::test_approval_and_rejection_rows_record_who_when_and_why`, `test_concurrent_approvals_produce_exactly_one_decision` |
| Agents cannot approve | `test_engine.py::test_agent_cannot_request_or_grant_approval`; `test_decisions.py::test_decision_cannot_express_approval_bypass` |
| Rejection | `test_runs.py::test_rejection_requires_comment_and_ends_run`; `test_runs_qa.py::test_approval_and_rejection_rows_record_who_when_and_why` |
| Cancellation | `test_engine.py::test_cancellation_checked_between_steps`; `test_engine_qa.py::test_cancel_before_first_step_runs_nothing`, `test_cancel_on_resume_reports_resume_index`; `test_runs.py::test_cancel_waiting_run_and_terminal_conflict`, `test_cancel_running_run_stops_before_next_step`, `test_cancel_during_approval_step_does_not_pause`; smoke test |
| Persistence | `test_runs.py::test_run_state_survives_new_app_instance`; `test_migrations.py` (single head, models = migrations, every revision downgrades and upgrades) |
| Restart recovery | `test_runs.py::test_restart_recovery_marks_interrupted_and_requeues`, `test_retry_after_crash_resumes_at_interrupted_step_and_keeps_earlier_outputs` |
| Two-user isolation | `test_runs.py::test_two_user_run_isolation` (every run endpoint → 404 for the other user); smoke test |
| Unauthorized approval | `test_runs.py::test_viewer_can_read_but_not_approve_cancel_or_start`; `test_runs_qa.py::test_role_is_per_workspace_not_global`*, `test_removed_member_loses_access_and_cannot_decide`* |
| Unauthorized cancellation | `test_runs.py::test_viewer_can_read_but_not_approve_cancel_or_start`, `test_two_user_run_isolation`; `test_runs_qa.py::test_role_is_per_workspace_not_global`* |
| Cross-project access | `test_runs.py::test_two_user_run_isolation`; `test_runs_qa.py::test_project_run_lists_never_mix_projects`*, `test_deleting_project_removes_its_runs_and_history`*; `test_isolation.py` (Phase 2) |
| ID manipulation | `test_runs_qa.py::test_smuggled_ids_and_status_fields_are_rejected`*; `test_isolation.py::test_cannot_move_project_or_change_owner_via_request_ids` |
| Authentication required | `test_runs_qa.py::test_unauthenticated_requests_are_refused`* |
| CSRF regression | `test_csrf.py` (7, Phase 2); `test_runs_qa.py::test_run_mutations_without_csrf_header_are_refused_and_change_nothing` (approve/reject/cancel/retry/start) |
| Audit | `test_runs.py::test_audit_records_run_actions`; `test_runs_qa.py::test_retry_and_decisions_audit_actor_workspace_and_details` |
| Tool permission boundaries | `test_engine.py::test_tool_permissions_enforced_and_tools_scoped`; `test_tools.py` |
| Provider factory and fallback | `test_factories.py` (mock default, missing key → labelled mock, unknown name → fallback, Anthropic request shape, refusal/truncation/errors → `ProviderError`, key required) |
| Decision factory, fallback and timeout | `test_factories.py::test_fallback_on_timeout`, `test_fallback_on_jev_error_and_invalid_decision`, `test_primary_used_when_healthy`, `test_jev_key_never_in_repr`, `test_decision_factory*`, `test_rules_engine_*` |
| Module boundaries | `scripts/tests/test_boundaries.py` (repo clean, forbidden import detected) + `check_boundaries.py` step in `test.ps1` |
| Event log polling | `test_runs_qa.py::test_event_polling_with_after_returns_only_newer_events`, `test_event_query_bounds_are_validated`; UI `run-events.test.ts` |
| Run history paging (round 2) | `test_runs.py` keyset paging tests (limit bounds 422, unknown or foreign `before` → 404); UI `run-history.test.ts` |
| Archived / delete guards (round 2) | `test_runs.py` (approve on archived → 409, delete project while a run is `running` → 409); `test_runs_qa.py::test_deleting_project_removes_its_runs_and_history` (non-running runs cascade) |
| Secret non-exposure | `test_runs_qa.py::test_provider_and_jev_secrets_never_appear_in_api_responses`; `test_factories.py::test_jev_key_never_in_repr` |
| Malformed input | `test_runs_qa.py::test_malformed_ids_and_unknown_steps`, `test_smuggled_ids_and_status_fields_are_rejected` |
| Concurrency / deadlock | `test_runs.py::test_concurrent_retry_and_project_delete_never_deadlock`; `test_runs_qa.py::test_concurrent_approvals_produce_exactly_one_decision` |
| Active-run limit (round 2) | `test_runs.py::test_active_run_limit_per_project` (T2; 429 on start and retry above `FORGE_MAX_ACTIVE_RUNS_PER_PROJECT`). **Passed** in the round-2 final run (244); approve re-queue cap: `test_approve_that_requeues_counts_against_active_run_limit`; UI 429 handling: `rate-limit.test.ts` (T3) |
| Agent log flooding | `test_engine.py` (`BoundedEventSink`: 200 events per step, 2 000-char messages, step key forced; T1 round 2) |
| API/UI client and visibility | UI `runs_qa.test.ts` (role × status matrix for retry/cancel, CSRF header only on mutations, path encoding, 409/404 → `ApiError`), `runs-api.test.ts`, `runs.test.ts`, `run-components.test.tsx` (SSR states) |

\* = added after the first integrated run; verified in the round-1 final run (231 passed) and again in round 2 (244 passed).

## Integration verification (T4)

| Boundary | Result |
|---|---|
| forge-control → forge-api | Contract §2 matches the code: `RunHooks.step_started` persists `current_step_index`; `EngineOutcome` fields are used as documented; factories are wired in `forge-api/app/main.py` from settings |
| forge-api → forge-ui | Endpoints and paths match `features/runs/api.ts`. Mismatch found and **resolved**: step `input`, `retry_count` and `last_retried_at` (migration 0003) were missing from `forge-ui/lib/api.ts`. T3 added the types and the display; T4 re-verified vitest 69/69 and tsc clean |
| Docs → code | Start command in docs corrected to include `--loop app.core.loop:selector_loop_factory` (from `scripts/dev.ps1`) |

## Security review findings (T4)

| # | Finding | Severity | Status |
|---|---|---|---|
| 1 | Retry after crash or restart restarted from a stale `current_step_index`, re-running and overwriting completed steps | Medium | Fixed by T1 (`step_started` persists the index) + test |
| 2 | Retry allowed on archived projects (start is refused there) | Low | Fixed by T1 + test |
| 3 | Crash path left the running step shown as `running` forever | Nit | Fixed by T1 (marked `interrupted`) |
| 4 | Round 2: approving re-queues a run without checking `FORGE_MAX_ACTIVE_RUNS_PER_PROJECT`, and paused runs aren't counted, so mass approvals can exceed the cap (execution is still limited to 2 worker threads) | Low | **Fixed by T2** (T1 decision): an approval that re-queues a run now returns 429 over the cap; final-step approvals (which complete the run) aren't limited. Test `test_approve_that_requeues_counts_against_active_run_limit` |
| 5 | Round 2: lock-order deadlock between retry (run → project lock) and project delete (project → cascade into runs); Postgres aborts one transaction, probably a 500 | Low (rare race) | **Fixed by T2**: every path locks the project row before run rows. Test `test_concurrent_retry_and_project_delete_never_deadlock` reproduced psycopg `DeadlockDetected` with the old order and passes with the fix. forge-api 103 passed (T2) |

Round 2 also reviewed and found sound: keyset paging and cursor scoping, the delete guard, T1's bounded agent
event sink, deep-copied step inputs and resume-completeness check (dispatcher includes `failed`/`approved`
results), and T3's error-state handling (401/403/404 stop polling).

Reviewed and found sound: membership joins on every run query (404 for non-members), editor checks,
`FOR UPDATE` on decisions, atomic `queued → running` claim, the conditional pause update for cancel at the
checkpoint, global CSRF coverage, audit with workspace id, and no secrets in the diff (only a
`sk-test-not-real` test fake).

## Not verified

- Anthropic adapter against the real API (no key; fake client only).
- JEV (no docs; the adapter always falls back to rules).
- Browser-driven end-to-end UI test (no Playwright in the repo). **Partly closed in round 2:** the full smoke flow
  runs through the Next.js proxy (`--ui-base`), covering UI→API wiring, cookies and CSRF, but not rendering or clicks.
- Live recovery of a run interrupted **mid-step** (the mock provider finishes steps instantly, so a restart can't land
  inside one); covered by pytest `test_restart_recovery_*` and `test_retry_after_crash_*`. Paused-run persistence across
  a real restart **is** verified live (round 2).
- Multi-process API behaviour (unsupported by design).
- Python lint (`ruff` not installed).
