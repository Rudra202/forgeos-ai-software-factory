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
