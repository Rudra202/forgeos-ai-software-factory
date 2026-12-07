# Feature verification matrix

Status of every user-facing feature as of 2026-12-08, with the evidence behind it.

**Status:** VERIFIED · PARTIALLY IMPLEMENTED · NOT IMPLEMENTED · NOT VERIFIED
**Evidence types:** *Real* = real Groq model call · *API* = API test on a real PostgreSQL test DB with a scripted model ·
*Unit* = isolated unit/component test · *Browser* = manual screenshot check in a signed-in browser.

| Feature | Status | Evidence | Test coverage | Demo suitability |
|---|---|---|---|---|
| Registration, sign-in, sessions, sign-out | VERIFIED | API, Browser (sign-in used for screenshots) | `test_auth.py` 13, `test_csrf.py` 10, `test_abuse_limits.py` 8, `test_client_ip.py` 14 | Safe |
| Dashboard (metrics, runs, activity) | VERIFIED | Unit, Browser | `dashboard.test.tsx` | Safe |
| Workspaces and members | VERIFIED | API | `test_tenancy.py` 13, `test_isolation.py` 7 | Safe |
| Projects | VERIFIED | API | `test_tenancy.py`, `test_runs.py` | Safe |
| Roles and permissions (owner/editor/viewer) | VERIFIED | API | `test_team_roles.py` 7, `test_tenancy.py` | Safe |
| Agent catalog and agent detail | VERIFIED | API, Unit, Browser | `test_catalog.py` 5, `agents.test.tsx`, `agents-ai.test.tsx` | Safe |
| Built-in workflow runs (start, approve, reject, retry, cancel) | VERIFIED | API, Browser (pages) | `test_runs.py` 31, `test_run_hardening.py` 47, `test_runs_qa.py` 17 | Safe |
| User-defined workflows | NOT IMPLEMENTED | — | — | Do not claim |
| Provider choice for workflow runs | NOT IMPLEMENTED | Runs use the server default (Groq) | — | Explain |
| Repository connection (mock GitHub) and snapshots | VERIFIED (simulated) | API | `test_github.py` 52, `test_github_hardening.py` 42 | Safe; say "simulated repository" |
| Repository intelligence (analysis) | VERIFIED | API, Unit | `test_intelligence_api.py` 15, `test_intelligence.py` 37 | Safe (deterministic) |
| Engineering planning | VERIFIED | Real (Groq 17:56), API | `test_engineering_api.py` 31 | Needs approval for a real call |
| Engineering patch generation | PARTIALLY IMPLEMENTED (works, not reliable) | Real success 17:56; real `invalid_output` 2026-12-08 | `test_engineering_api.py` | Rehearse first; have the recorded run as fallback |
| Security audit / code review steps | VERIFIED | Real (17:56 run), API | `test_engineering_reasoning_persist.py` 10 | Safe |
| Human approval (engineering) | VERIFIED | API; real run ended at `awaiting_approval` with 0 approvals/applications | `test_engineering_api.py` | Safe |
| Apply an approved patch to a ForgeOS-managed working copy, with rollback (separate confirmed step; nothing executed) | VERIFIED | API | `test_execution_api.py` 18 (approval alone applies nothing; exact fingerprint; rollback; paths cannot reach the host) | Safe, optional |
| Pause on model failure + resume with another provider | PARTIALLY IMPLEMENTED | API (scripted); live routing proven, completion blocked by OpenRouter 429 | `test_engineering_resume_midjob.py`, `test_ai_providers_api.py` | Explain only (Groq-only mode) |
| Provider selection UI (header, Engineering, App Builder) | VERIFIED | Unit, Browser (header) | `ai-providers.test.tsx`, `ai-selection.test.ts`, `task-page-selection.test.tsx` | Safe; shows Groq only |
| Groq-only mode (others disabled, 422) | VERIFIED | API, offline app check | `test_provider_enablement.py` 13 | Safe |
| App Builder generation | VERIFIED | Real (Groq 18:27, 8 files), API | `test_appbuilder_agent_api.py` 41, `test_appbuilder_api.py` 15 | Needs approval for a real call; 23 existing succeeded versions as fallback |
| App Builder modification | VERIFIED | API | `test_real_generation_modification_restore_and_zip` | Needs approval for a real call |
| Generated file review / static validation | VERIFIED | Unit, API | forge-control `test_appbuilder.py` 54, `test_appbuilder_agent.py` 56 | Safe |
| App Builder approval | VERIFIED | API | `test_appbuilder_approval_api.py` 14 | Safe |
| Version history and restore | VERIFIED | API | restore test (v3 restore, 409 on stale restore) | Safe |
| ZIP export | VERIFIED | API | ZIP content-type and filename asserted | Safe |
| Compilation of generated apps | NOT IMPLEMENTED | `execution_mode="disabled"` | — | Do not claim |
| Execution of generated apps | NOT IMPLEMENTED | `DisabledSandboxProvider` | — | Do not claim |
| Live preview | NOT IMPLEMENTED | `DisabledPreviewProvider` | — | Do not claim |
| Team: change member role | VERIFIED (API) / NOT VERIFIED (browser) | API, Unit | `test_team_roles.py` 7, `workspace-team.test.tsx` 8 | Check in browser first |
| Activity feed | VERIFIED (API) / NOT VERIFIED (browser) | API, Unit | `test_team_activity.py` 5 | Check in browser first |
| Audit log (owner-only) | VERIFIED | API | `test_tenancy.py`, `test_team_activity.py` | Safe |
| Tenant isolation | VERIFIED | API | cross-workspace and viewer cases in tenancy/isolation/team tests | Safe |
| Task graph (Phase 5) | NOT IMPLEMENTED in the app (library only) | Unit | `test_taskgraph.py` 50 | Mention as future work |
| Remote execution contract (Phase 4) | NOT IMPLEMENTED in the app (library only, fake provider) | Unit | `test_execution_remote.py` 57 | Mention as future work |
| Gemini | NOT VERIFIED (disabled) | Never called | adapter/pool unit tests | Do not demo |
| OpenRouter | NOT VERIFIED (disabled) | Auth + $0 pricing verified; generation 429 | adapter/pool unit tests | Do not demo |
