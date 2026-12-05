# Phase 3 blockers and known limitations

None of these block the Phase 3 deliverable. Each has a working, documented fallback.

| # | Item | Why blocked | Current behaviour / fallback | To unblock |
|---|---|---|---|---|
| 1 | JEV decision engine | No JEV API documentation or credentials | `JevDecisionEngine.decide` raises `DecisionError`; `FallbackDecisionEngine` → deterministic rules, reason shown on the platform panel. No endpoints invented | Provide JEV docs (endpoints, auth, schemas, errors) and a non-production key; implement `forge_control/decisions/jev.py` against recorded responses |
| 2 | Real LLM provider | No Anthropic API key configured | Labelled mock (`[MOCK]`, `simulated=true`). The Anthropic adapter is tested only against a fake client and has **never been run live** | Set `FORGE_LLM_PROVIDER=anthropic`, `FORGE_LLM_API_KEY`, optionally `FORGE_LLM_MODEL`; run the smoke test |
| 3 | GitHub integration | Out of scope (Phase 4) | Agents produce proposals only; nothing is applied to a repository | Phase 4 |
| 4 | Multi-process / multi-host API | Dispatcher is an in-process thread pool; startup recovery assumes it is the only worker | Run exactly one API process (documented in README, architecture and operations docs) | Separate worker with a durable queue and leases |
| 5 | Code execution | Docker / virtualization unavailable and unvalidated on the dev machine | `DisabledRunner`; no repository or user code is executed | Validate a sandboxed runner; security review |
| 6 | Python lint | `ruff` is not installed in the project environment, and adding it changes shared `pyproject.toml`/`uv.lock` | Not run. Tests, `py_compile`, boundary check and `tsc` are run. Round 2: running ruff as a one-off tool (`uv tool run`) was denied by the session permission policy; still not run | Add ruff as a dev dependency via a §6 request |
| 7 | Browser end-to-end UI test | No browser automation dependency (Playwright etc.) in the repo; adding one changes shared `package.json` | UI covered by vitest unit + SSR component tests, and the API flow by `scripts/smoke_runs.py` against a live API | Add Playwright and an e2e suite |

## Open findings

None.

## Resolved during Phase 3

- Retry vs project-delete deadlock (T4 finding 5). **Fixed by T2:** consistent project → run lock order, plus a
  concurrency regression test that reproduced the deadlock before the fix.
- Approvals bypassing the active-run cap (T4 finding 4). **Fixed by T2:** re-queueing approvals are capped (429).

- Step inputs were not exposed by the API. **Resolved in the API by T2:** migration `0003` adds a
  `step_runs.input` snapshot (params + which earlier steps a step received), returned by the step and run
  endpoints; **UI display done by T3** (Inputs section per step, retry count on the run).
- Event log was limited to the first 500 events. **Resolved by T3:** incremental `after=` paging.
- Retry resumed from a stale index after a crash, and retry worked on archived projects. **Resolved by T1**
  (T4 review findings).
