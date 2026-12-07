# AI Sprint Coordination (lead: repo-root session T1, sole committer — no commits this sprint)

Baseline: 174036b (clean). Deadline: 120 min. Workers append ONLY to §8 (progress) and §9 (blockers/questions).

## 1. Finding (no redesign)
All agents (PromptedAgent → `ctx.provider`) and App Builder (`run_app_agent(provider, ...)`) already call ONE
`LLMProvider` built once in `forge-api/app/main.py` via `forge_control.providers.build_provider`.
So adding one adapter makes every registered agent + App Builder real. No per-agent provider code.

## 2. Free model decision (revised after T2 proposal)
One stdlib adapter `forge_control/providers/openai_compat.py` (OpenAI-compatible Chat Completions, `urllib`, NO install).
Presets in scope: **`groq`** and **`openrouter`** only. Gemini/Ollama OUT of scope this sprint (billing-linked keys /
local install + base_url SSRF surface). **No `base_url` setting**: endpoints are fixed constants per preset.
- groq: `https://api.groq.com/openai/v1/chat/completions`, allowlist of free-tier models, default `llama-3.3-70b-versatile`.
- openrouter: `https://openrouter.ai/api/v1/chat/completions`, model MUST end `:free`, default
  `meta-llama/llama-3.3-70b-instruct:free`; never send `models`/fallback lists.
- Model outside allowlist → ValueError at build time (factory → visible config error, NOT silent fallback to a paid model).
- Which preset is the demo one = whichever free key the user supplies (asked).

## 3. Shared contract (binding) — base.py UNCHANGED
Agents/App Builder keep calling `ctx.provider.complete(CompletionRequest) -> Completion{text, provider, model, usage,
simulated}`; errors `ProviderError(kind, retryable)`. No new request/trace fields.
Adapter behaviour mirrors anthropic.py: `redact()` outbound text, size cap → `too_large`, `max_tokens` capped (free
models: cap at 8192), `schema_instructions(json_schema)` appended to system prompt (no `response_format`), explicit
timeout, bounded retries honouring Retry-After (total wait ≤ ~10s), kinds auth/permission/not_found/rate_limit/timeout/
unavailable/server/invalid_request/truncated(finish_reason=length)/invalid_output. Key never in messages/logs.
`build_provider(name, *, api_key, model, max_retries, max_output_tokens)` signature unchanged (no base_url).
`SUPPORTED = ("mock","anthropic","groq","openrouter")`. `ProviderSelection.mode` property ("mock"|"real") OK.
forge-api: `llm_provider` accepts groq/openrouter; `llm_model` allows `/`; env names unchanged
(FORGE_LLM_PROVIDER / FORGE_LLM_API_KEY / FORGE_LLM_MODEL).

## 4. Ownership
| Role | Session | Files |
|---|---|---|
| T1 lead | forgeos-81 (repo root) | this file, `.env.example`, `forge-api/app/core/config.py` (llm validators only), integration, forge-api pytest (DB slot), smoke test, UI demo |
| T2 provider | forgeos-01 | `forge-control/forge_control/providers/**`, `forge-control/tests/test_openai_compat*.py` |
| T3 agents | forge-control-c5 | `forge-control/forge_control/agents/**`, workflow/registry wiring, their tests |
| T4 App Builder | forge-api-db | `forge-api/app/{routes,services,schemas}/appbuilder*.py` + appbuilder tests, `forge-ui/features/appbuilder/**`, `forge-ui/lib/appbuilder.ts`. Approval = append-only events, NO migration, editor role + tenant scoped. Real-model build path has priority over approval UI. |

## 5. Safety (all terminals)
No paid calls, no installs, no .env edits, no migrations/destructive DB, no push/deploy/commit, no generated-code
execution, no auto patch apply, never touch LNT-Project. Preserve auth, tenant isolation, approvals.

## 6. Tests
Lead holds the single DB test slot: workers must NOT run forge-api pytest (shared forgeos_test DB). forge-control
pytest (DB-free) is fine for T2; T4 runs vitest/tsc. Real-model calls: lead only, only with a user-configured free key.

## 7. Timeline
T+65 code done & reported in §8 · T+90 lead integration tests · T+110 UI demo.

## 8. Progress (workers append: time, terminal, changed files, status — 3 lines max)
- 17:30 T4 DONE. Real path: badge/version label read adapter.name+model (groq/openrouter OK); per-call 300s/total 900s fine; worker adds actionable hints for truncated/too_large/rate_limit/timeout/auth (`services/appbuilder_worker.py`). Risk: Groq free TPM (~12k) vs review call (all files + 8192 max_tokens) → prefer openrouter for demo.
- T4 approval: POST `/projects/{id}/app/versions/{n}/approval` {decision: approved|changes_requested, note?, expected?} (editor, tenant via project_access, succeeded only, 409 on stale `expected`); `VersionOut.approval` {version,decision|pending,note,by,at}. Append-only `audit_logs` rows action `appbuilder.approval` (no migration, build event stream untouched); sign-off only, nothing run/applied. Files: `app/{routes,services,schemas}/appbuilder.py`.
- T4 UI: `features/appbuilder/approval.tsx` (new) + workspace wiring, `api.ts`, `lib/appbuilder.ts`; tooltip "billed"→"real model call". tsc OK, vitest 329/329. Lead pytest to run: `forge-api/tests/test_appbuilder_approval_api.py` (new) + `test_appbuilder_agent_api.py`, `test_appbuilder_api.py`, `test_appbuilder_integration.py`.
- T2 DONE: new `providers/openai_compat.py` (groq+openrouter, fixed endpoints, stdlib, `PaidModelBlocked(ValueError)`, `check_free_model()`), `factory.py` (SUPPORTED+groq/openrouter, `ProviderSelection.mode`), `structured.py` (tolerant JSON extraction for T3), new `tests/test_openai_compat.py`.
- T2 tests: forge-control pytest 439 passed (38 new). base.py and build_provider signature unchanged; `__init__.py` unchanged (adapter is lazy-imported to avoid a circular import).
- T2 note: paid model → factory raises even with no key; missing key → mock fallback with fallback_reason (existing policy). No real smoke test run (none confirmed; T1 owns it).
- T3 DONE: new `agents/reasoning.py` (role profiles for 13 deterministic agents + shared GUARD; `with_reasoning()` adds a validated `data["reasoning"]` trace {status, trace_id, provider, model, simulated, output, usage, duration_ms, error_kind}; failure → status "failed" + summary "· AI reasoning unavailable", never success; `require_llm` → step FAILED). Edited: `agents/prompted.py` (GUARD, `data["trace"]`, `handoff()`), `agents/examples/security_auditor.py` (adds the redacted diff), `engineering/agents.py` + `intelligence/agents.py` (hook), `engineering/workflow.py` (new `plan_workflow(use_llm)`; `patch_workflow(True)` now adds use_llm to every step plus a `security_audit` step before validation; reg. +architecture_analyst, security_auditor). Specs unchanged, still 20 agents.
- T3 tests: new `tests/test_agent_reasoning.py` (13 tests: real vs mock labelling, malformed/partial/provider errors, redaction, 20-agent gateway coverage, end-to-end demo stops at the human gate); forge-control pytest 452 passed. ruff is not in .venv, so lint was not run.
- T3 integration (T1, forge-api): demo = `engineering_plan` (6 steps) then `engineering_patch` (4 steps) = the 10 demo agents. In `engineering_worker._plan` use `plan_workflow(self.use_llm)` (not `ENGINEERING_PLAN_WORKFLOW`); persist `result.data["reasoning"]`/`["trace"]` in `_Hooks.step_finished` to show it in the UI. ⚠ `test_engineering_api.py::test_secrets_and_injection_never_steer_or_leak` reads `provider.calls[before]` as the patch request; after the `_plan` switch it becomes the understand-step reasoning call, so select by system prompt == PATCH_SYSTEM_INSTRUCTIONS.

## 9. Blockers / questions
- [T1] No LLM credential configured (root .env has no FORGE_LLM_*). Real smoke test needs the user to supply a free
  OpenRouter key. Asked user.
- [T1] RESOLVED: user chose Groq free tier and will add FORGE_LLM_PROVIDER=groq + FORGE_LLM_API_KEY to root .env themselves.
  Groq free TPM (~12k) risk for App Builder review/improve: demo with a small prompt; FORGE_APP_BUILDER_AI_REVIEW=false is a user .env option.
- [T1] config.py now validates groq/openrouter via forge_control check_free_model (38/38 config tests pass). Full forge-api suite running.
- [T1] Groq free tier verified from live docs: only openai/gpt-oss-120b|20b (30 RPM, 1K RPD, 8K TPM). Allowlist narrowed (T2), cap 3000, pre-send too_large >7500.
- [T1] Integrated T3: engineering_worker uses plan_workflow(use_llm) and persists bounded step reasoning; injection test now checks ALL model calls. forge-control 460 passed (lead run).
- [T1] WAITING: user to add Groq key to .env. forge-api full suite in progress.

---------------------------------------------------------------------------------------------------------------------
# PHASE 2 — Three-provider selection & failed-step recovery (binding; lead T1 = forgeos-81)

## P2.1 User decisions (2026-12-07)
1. Model failure with AI enabled → the step FAILS and the job pauses for a provider switch. No deterministic-only or
   placeholder fallback when use_llm is on (placeholder stays ONLY for use_llm=false).
2. No migration. Paused = job status 'failed' + resumable checkpoint in the existing `engineering_jobs.steps` JSONB.
3. Gemini allowed, but real calls only when FORGE_GEMINI_FREE_TIER_ATTESTED=true (user confirms no billing) AND the model
   is confirmed live via Google's models API. OpenRouter: only ':free' models whose live /models pricing is $0.
4. App Builder: provider/model selection + "rebuild failed version with another provider". No mid-stage resume.

## P2.2 Contract A — forge-control providers (T2 forgeos-01)
`forge_control/providers/openai_compat.py`: add preset `gemini`
(`https://generativelanguage.googleapis.com/v1beta/openai/chat/completions`, Bearer key). Fixed endpoints, no base_url.
FREE_MODELS["gemini"]: a SMALL allowlist; IDs must be confirmed via the live models API before any real call
(connection test does this; do not trust memory). Same caps style as groq (choose conservative max_output_tokens).
New `forge_control/providers/pool.py`:
```
FreeTier = Literal["verified", "attested", "unverified"]
@dataclass(frozen=True) class ProviderInfo: key: str; label: str; configured: bool; models: tuple[str, ...];
    default_model: str; free_tier: FreeTier; note: str | None
@dataclass(frozen=True) class ConnectionResult: ok: bool; kind: str  # ok|auth|permission|not_found|rate_limit|timeout|unavailable|paid_blocked|not_configured|error
    message: str; latency_ms: int; model: str; free_tier: FreeTier
class ProviderPool:
    def __init__(self, credentials: Mapping[str, str | None], *, gemini_attested: bool = False, max_retries: int = 2,
                 max_output_tokens: int = 16_000, transport: Transport | None = None, list_transport=None) -> None
    def available(self) -> list[ProviderInfo]                 # groq, gemini, openrouter (+ "mock" only if nothing configured? NO: mock is never offered as a choice)
    def get(self, provider: str, model: str | None) -> LLMProvider   # cached per (provider, model); raises ProviderUnavailable(ValueError) if no key, PaidModelBlocked if not free; gemini without attestation → ProviderUnavailable
    def test_connection(self, provider: str, model: str | None) -> ConnectionResult  # GET models endpoint ONLY (0 tokens); openrouter: model must be listed with pricing prompt=="0" and completion=="0"; never includes key
```
Keys never in messages/logs/results. Mock tests only (fake transports). Existing build_provider/Groq behaviour unchanged.

## P2.3 Contract B — forge-control agents (T3 forge-control-c5)
With params["use_llm"] True: a ProviderError / invalid model output makes the step return FAILED with
`data["trace"]` / `data["reasoning"]` carrying error_kind/retryable (no deterministic fallback). Patch generation with
use_llm: provider failure → FAILED step (no placeholder). use_llm False: unchanged. StepResult.data of every step must
be JSON-serialisable (checkpointed). Expose a helper `serialize_result(StepResult)->dict` / `deserialize_result(dict)->StepResult`
in forge_control/contracts.py (or a new checkpoint.py) — round-trip tested.

## P2.4 Contract C — forge-api (T4 forge-api-db)
Selection: plan/patch/review requests + retry accept optional `{"provider": str, "model": str}`; validated via
`app.state.provider_pool.get()` (422/409 on unknown/unconfigured/paid). Stored in `job.steps["_selection"]`.
Worker: provider = pool.get(selection) or the server default. Per step persist provider/model/trace (already in reasoning).
Checkpoint on failure: `job.steps["_checkpoint"] = {"failed_step": key, "error_kind": kind, "resumable": true,
"completed": {key: serialize_result(...)}, "proposal": <bounded serialized ProposalWorkspace for patch jobs>}`;
`job.stage = "awaiting_provider"`. retry_job: if a resumable checkpoint exists → resume with previous=completed,
start_index=index(failed_step), new selection; completed steps never re-run; else old behaviour. Attempt limits, RBAC
(editor), tenant scoping, rate limits unchanged. Approval gate unchanged; nothing auto-approved/applied.
Routes: `GET /api/v1/ai/providers` (authenticated) → ProviderInfo list + server default; `POST /api/v1/ai/providers/{key}/test`
`{"model"?}` (authenticated, rate-limited via existing attempt_limits, 0 tokens). App Builder: create/change/retry accept
the same optional selection; a failed version can be rebuilt with another provider (new version; old kept).
## P2.5 Contract D — forge-ui (T3 after Contract B, unless T4 finishes first)
Provider/model dropdowns (label, model, configured/connection status, free-tier badge verified/attested/unverified,
current selection) on engineering task Plan/Propose patch actions, on a paused job ("Paused — choose a provider" + Resume),
and in App Builder create/retry. "Test connection" button per provider with clear ok/auth/rate_limit/timeout/error states.
Use `lib/` API clients; no keys ever shown.

## P2.6 Ownership (strict)
| Who | Files |
|---|---|
| T1 lead | this file, `forge-api/app/core/config.py`, `forge-api/app/main.py` (pool wiring), `.env.example`, integration, DB test slot |
| T2 forgeos-01 | `forge-control/forge_control/providers/**`, `forge-control/tests/test_openai_compat*.py`, `forge-control/tests/test_provider_pool.py` |
| T3 forge-control-c5 | `forge-control/forge_control/agents/**`, `engineering/{agents,generation,workflow}.py`, `contracts.py` or new `checkpoint.py`, their tests; then `forge-ui/**` except `features/appbuilder/**` |
| T4 forge-api-db | `forge-api/app/{routes,services,schemas}/{engineering*,appbuilder*}`, new `forge-api/app/api/routes/ai_providers.py` + service/schema, their tests (written; lead runs pytest), `forge-ui/features/appbuilder/**`, `forge-ui/lib/appbuilder.ts` |
Config names (T1): FORGE_GROQ_API_KEY (falls back to FORGE_LLM_API_KEY when FORGE_LLM_PROVIDER=groq), FORGE_GEMINI_API_KEY,
FORGE_OPENROUTER_API_KEY, FORGE_GEMINI_FREE_TIER_ATTESTED (default false). Settings fields: groq_api_key, gemini_api_key,
openrouter_api_key (SecretStr|None), gemini_free_tier_attested: bool. app.state.provider_pool: ProviderPool.
Safety as Phase 1 §5. Mock providers only in tests. NO real API calls without lead + user approval.

## P2.8 Progress (append: time, who, files, tests — 3 lines)
- [T1] config.py: groq_api_key/gemini_api_key/openrouter_api_key (SecretStr), gemini_free_tier_attested=False,
  Settings.provider_credentials() -> {"groq","gemini","openrouter"} (legacy FORGE_LLM_API_KEY only for its own provider).
  test_config 39 passed. .env.example documents names. main.py pool wiring waits for T2's pool.py.
- [T2] DONE: `providers/openai_compat.py` (+gemini preset, allowlist gemini-2.5-flash/-flash-lite, cap 4096), new `providers/pool.py` (ProviderPool/ProviderInfo/ConnectionResult/ProviderUnavailable per P2.2), new `tests/test_provider_pool.py` (23). build_provider/Groq unchanged.
- [T2] Live proof once per (provider, model) via models endpoint before first openrouter/gemini call ($0 pricing / listed); failure → ProviderError kind paid_blocked|not_found|… from complete(); get() does no I/O.
- [T2] Tests: forge-control 438 passed excluding T3's in-progress test_agent_reasoning.py (SyntaxError at time of run) + test_engineering.py.
- [T3] Contract B DONE: with use_llm, a model failure FAILS the step. `agents/reasoning.py` (no fallback; `data["reasoning"]` {status, error_kind, retryable, provider, model, trace_id…}), `engineering/generation.py` (`GenerationFailed`, no placeholder when AI on; placeholder only when use_llm=false), `engineering/agents.py` (patch step FAILED + `data["trace"]`; success trace too), `agents/prompted.py` (`data["trace"]` incl. retryable). New `forge_control/checkpoint.py`: `serialize_result`/`deserialize_result` (+`_results` for dicts; strict, versioned `v:1`, ValueError on bad input/non-JSON data).
- [T3] Tests: forge-control pytest 486 passed (all, incl. T2's). Round-trip covered for every step of the 10-step demo + strict-validation cases; placeholder-fallback test replaced by 3 fail-the-step tests.
- [T3] forge-api test to update (T4/T1, not edited): `test_engineering_api.py::test_secrets_and_injection_never_steer_or_leak` (l.420-434: use_llm=True + default MockProvider → malformed edits → patch job now FAILS; drop `generator == "placeholder"`/"placeholder used" asserts, use a MockProvider responder returning one valid in-plan edit, or assert the paused checkpoint). l.112 is use_llm=False → unchanged.
- [T3] Contract D DONE (engineering): new `forge-ui/lib/aiProviders.ts` (types per T4's JSON, `aiProvidersApi.list/test`, `selectionBody`, `normalizeSelection`, free-tier/connection labels, `isPausedJob`/`pausedMessage`) + new `features/ai/components.tsx` (`ProviderPicker` container + pure `ProviderPickerView`: provider/model selects, unconfigured disabled, free-tier badge, note, Test connection with ok/auth/rate_limit/timeout/error states, 429 via actionErrorMessage). Edited `features/engineering/api.ts` (optional selection on requestPlan/requestPatch/rerunReview/retryJob, flat fields), `lib/engineering.ts` (Job.selection/checkpoint), `features/engineering/components.tsx` (JobStatus "Paused — choose a provider" + Resume + picker slot), `app/(app)/tasks/[id]/page.tsx` (picker by Plan/Propose patch; resume with selection).
- [T3] Tests: new `forge-ui/tests/ai-providers.test.tsx` (11); vitest 340/340, tsc clean (no lint script). Mocks only, no real calls. App Builder UI not touched: T4 can reuse `ProviderPicker` + `selectionBody` from features/ai + lib/aiProviders.
- [T4] Contract C DONE. New `api/routes/ai_providers.py`, `services/ai_providers.py`, `schemas/ai_providers.py` (GET /ai/providers, POST /ai/providers/{key}/test: 30/user/h via attempt_limits, threadpool, 0 tokens). Engineering: flat {provider?, model?} on plans/patches/review/retry (422 invalid/paid, 409 unavailable/no pool), `steps._selection`, worker pause → status failed + stage `awaiting_provider` + `steps._checkpoint` (completed via forge_control.checkpoint, pre-step proposal snapshot, ≤2 MB, task_version-bound); retry resumes at failed step; JobOut hides `_` keys, adds `selection`/`checkpoint`. App Builder: selection on create/change (stored in `usage.selection`), POST versions/{n}/rebuild (failed/cancelled latest → new version), paid_blocked/not_found hints.
- [T4] UI: `features/appbuilder/rebuild.tsx` (new), ProviderPicker in landing + change form, `api.ts`, `lib/appbuilder.ts`. vitest 342/342, tsc clean. NOT run: forge-api pytest. Lead runs: `tests/test_ai_providers_api.py` (new), `test_engineering_api.py` (secrets test rewritten: pause + resume), `test_appbuilder_approval_api.py`, `test_appbuilder_agent_api.py`, `test_appbuilder_api.py`, `test_engineering_reasoning_persist.py`.
- [T4] NEEDS T1 in main.py: (1) include `ai_providers.router` in the router tuple; (2) pass `pool=provider_pool` to BOTH `AppBuilderWorker(...)` and `EngineeringWorker(...)`. Without (2) selections validate but the job/build fails "not available on this server".
## P2.9 Blockers / conflicts

---------------------------------------------------------------------------------------------------------------------
# PHASE 3 — Professional UI/UX refinement & global model selection (binding; lead T1 = forgeos-81)
START GATE: no edits until T1 posts "P3 GO" (after the Phase 2 forge-api suite + audit). Read-only until then.
>>> P3 GO — issued by T1 after user approval. Phase 2 audit PASS (forge-api 530+1, forge-control 522, vitest 342, tsc,
>>> next build). Dev API restarted (provider routes live: /api/v1/ai/providers → 401 unauthenticated, as required).
>>> Rules: NO model-triggering action (build/plan/patch/review/retry/resume/rebuild) without lead + user approval;
>>> no paid calls, migrations, commits, deploys; no forge-api pytest except by T1; report blockers immediately.

## P3.1 Decisions (relayed by T4 from the user)
- Selection persistence: browser localStorage, validated against GET /api/v1/ai/providers on load (drop unknown/
  unconfigured/blocked entries; never auto-pick an unverified or paid model). Jobs/builds keep the selection they ran with.
- Browser QA: throwaway local user on the DEV DB only (never real accounts), headless Edge screenshots. Claim browser
  results only if actually performed.
- Minimal backend: no migrations, no new large deps, no paid calls, no commits; do not remove features.

## P3.2 Shared contracts
A) `forge-ui/lib/aiSelection.ts` (T4): `useAiSelection(): {selection, setSelection, providers, status, refresh}`;
   storage key `forgeos.ai.selection.v1`; value `{provider, model} | null` (null = server default); validation via
   `aiProvidersApi.list()`. Selection rules from lib/aiProviders.ts (T3) are the single source: free-tier labels,
   disabled unconfigured, unverified clearly marked, never silently select paid/unknown.
B) ONE picker: `features/ai/components.tsx` `ProviderPicker` (T3) gets a compact variant + controlled props driven by
   `useAiSelection`; every surface (header/global, engineering actions, paused-job resume, App Builder create/change/
   rebuild) uses it. No other dropdowns.
C) Design tokens (T1): `app/globals.css` CSS variables (neutral scale, ONE accent, semantic success/warning/danger/
   info, radius sm/md/lg, shadow sm/md, motion durations with `prefers-reduced-motion: reduce` → 0) and
   `components/ui.tsx` primitives (Button, Badge/Pill, Card, Panel, Tabs, IconButton, focus ring). Workers consume
   tokens/primitives; they don't add parallel kits. The App Builder's own Btn/Pill/FOCUS_RING kit migrates onto
   components/ui (T4), keeping behaviour + tests.

## P3.3 Ownership
| Who | Files |
|---|---|
| T1 lead | `forge-ui/app/globals.css`, `forge-ui/components/ui.tsx` (+ new `components/ui/*` if split), AppShell/nav, Dashboard (`app/(app)/page.tsx` / dashboard feature), this file, final verification |
| T4 forge-api-db | `features/appbuilder/**`, `lib/appbuilder.ts`, `app/(app)/builder/**`, NEW `lib/aiSelection.ts`, App Builder tests; backend only if strictly needed (tell T1 first) |
| T3 forge-control-c5 | `features/ai/**`, `lib/aiProviders.ts`, engineering/agents/workflows/runs features + their pages/tests |
| T2 forgeos-01 | standby: a11y/responsive review on request; no forge-ui edits unless assigned |
Order: T1 publishes tokens/primitives FIRST (target 30 min after GO) — until then T3/T4 restructure layout/markup only
and keep existing classes. tsc + vitest per worker; `next build` + browser QA by T1 at the end (T4 may screenshot).

## P3.7 Autonomous mode (user away ~1h, explicit order)
Routine engineering decisions without asking. HARD limits: no paid calls, no real model generation/builds/AI workflows,
no dev-DB record creation (users/workspaces/projects/App Builder), no migrations/schema/DB cleanup, no commits/pushes/
deploys, no generated-code execution, no keys in UI/logs/screenshots. Screenshots: existing accounts/records only.
T2 = read-only provider review (fixes only inside providers/**). Unowned pages (auth, workspaces, projects, snapshots,
analyses) → T1 token migration.

## P3.8 Progress (append 3 lines)
- [T1] Tokens (globals.css: semantic light/dark vars + @theme utilities, radii/shadows/motion) + components/ui.tsx on tokens
  (server-safe; +cx, FOCUS_RING, Button size, IconButton, Panel) + components/tabs.tsx (client, WAI-ARIA). vitest 342/342 at landing.
- [T1] AppShell on tokens, skip link, headerSlot (global model selector goes here at integration), full width for /builder/<id>.
  Dashboard: 0 raw hues, new MetricStrip (real counts, "—" loading, "5+" capped). Tests: dashboard 17, accessibility 20.
- [T1] Unowned areas migrated to tokens (0 raw hues left): features/{auth,workspaces,projects,intelligence,github,execution},
  app/(auth)/layout, app/(app)/{workspaces,projects,snapshots,analyses}/[id]/page. Mapper: scratchpad tokenize.py.
  vitest 355/355 (30 files); tsc clean except T4's in-progress features/appbuilder/workspace.tsx (onShowReview).
- [T3] P3 DONE: ONE `ProviderPicker` (`features/ai/components.tsx`): controlled `{value,onChange,providers?,providersStatus?,compact?,disabled?,idPrefix}`, tokens, compact variant; used on Engineering (actions + paused Resume) and Agent detail via `useAiSelection`. `ai_mode`: `forge_control/agents/reasoning.py` (+`AI_MODE` on PatchGenerator) → forge-api `schemas/catalog.py` AgentOut + `services/catalog.py` + `tests/test_catalog.py` (written, NOT run: lead). UI: `lib/api.ts` (Agent.ai_mode), `lib/agents.ts` (AI_MODES, aiModeOf, runsWithText, NO_TRACE_TEXT), `lib/aiProviders.ts` (SELECTION_SCOPE_NOTE, workflowRunsProviderText), `lib/runs.ts` (stepTrace/traceLine; trace/reasoning hidden from output fields).
- [T3] Pages: Agents (card mode pill; detail "AI" panel: mode, "Runs with: … (your current selection)", compact picker + scope note, "No run trace recorded" fallback), runs timeline (`StepTraceLine`: real/simulated/failed + provider·model·time·tokens·trace id), Workflows (states "Workflow runs use the server default: …" — runs API takes no selection, so no picker there by design), Engineering/agents/workflows/runs/tasks markup moved to tokens (no raw hues left in owned files).
- [T3] Tests: new `forge-ui/tests/agents-ai.test.tsx` (7) + forge-control `test_ai_mode_classifies_every_registered_agent`; vitest 356/356, tsc 0 errors, forge-control pytest 523 passed. No browser QA by me; no model-triggering actions.
- [T1] Integrated T3 (catalog+ai_providers pytest 12 passed). Workflows: no picker (runs API has no selection; runs use
  server default) — accepted, documented. NEW components/GlobalModelSelector.tsx in AppShell headerSlot (shared
  useAiSelection + ProviderPicker). tsc 0 errors; vitest 356/356.
- [T1] T2 review integrated: redirect key-leak FIXED (no-redirect opener), openrouter server default now live-verified,
  proof TTL 1h, key scrubbing; forge-control 532 passed. App startup smoke OK (mock/groq/openrouter).
  Follow-ups sent: T4 PROVIDER_HINTS gaps; T3 retryable-server tone + two-picker id check.
- [T4] DONE App Builder redesign: one connected workbench (Files | Generated code/Changes/Plan/Review + approval footer | Chat/Agent/Versions/Preview), explorer toggle, resizable assistant panel (drag or ←/→, remembered; capped below xl), failure stated once (rebuild bar; chat + toast = headline via `splitError`), useful empty editor (pipeline + next step), stale breakout margin removed (was 120px h-overflow under the new full-width shell). Builder kit migrated onto components/ui + components/tabs + tokens; syntax/diff keep an intentional dark code surface; file-type tags neutral; landing glow + redundant "AI is on" box removed.
- [T4] NEW `lib/aiSelection.ts` (useAiSelection, key `forgeos.ai.selection.v1`, validated via normalizeSelection; nothing sent until the list loads) + `features/appbuilder/model.tsx` (ModelNote: one line naming the model; choice made in T1's header selector, so no per-form dropdowns). Rebuild bar keeps T3's compact ProviderPicker (retry with another provider). Backend: PROVIDER_HINTS + permission/unavailable/server/invalid_output/refusal.
- [T4] tsc clean, vitest 358/358 (new tests/ai-selection.test.ts). Lead pytest: forge-api/tests/test_appbuilder_approval_api.py (new hint test). Screens (read-only, qa-ui on dev DB): C:\Users\user\Documents\ForgeOS-P3-screens\T4\{before,after} at 1440/1024/768/375, all overflow-x 0.
- [T1] FINAL CHECKS: forge-api 538 passed (exit 0, 13m38s); forge-control 532 passed; vitest 358/358 (30 files);
  tsc 0; next build OK. Dev API restarted with all code (health ok, /ai/providers 401 unauth). HEAD = 174036b (no
  commits); 0 migration changes. Screens: Documents/ForgeOS-P3-screens/T4/{before,after}, T1/after (+ -v2 dashboard).
## P3.9 Blockers
- [INCIDENT, T4, reported by T4] Baseline-screenshot script created an App Builder app for throwaway user
  qa-ui@example.com on the DEV DB (project bd6ef8fb…, v1). Dev API runs groq → ~1 unapproved REAL free-tier Groq call
  (failed `truncated`, nothing saved, nothing billed). Fix: scripts read-only, never create builds/plans/patches.
  Dev DB now holds: 1 throwaway user + its workspace/project + failed v1. Rule for all: NO action that can trigger a
  model call without explicit lead + user approval.
- [T4] Review fixes (user request): retry with "Server default" clears stored provider; pause at step 1 reruns (no stale
  patch seed, `_resume_point`); unknown provider 422; Hide-files editor width; App Builder forms wait for a chosen model
  (`selectionBlocker`); approval bar reload after 409. tsc 0, vitest 360/360.
- [T1] Closed the same silent-default race on `tasks/[id]` (plan/patch/review/retry use selectionBlocker). FINAL (22:40):
  forge-api 540 passed (13m10s, includes T4 fixes); forge-control 532; vitest 360/360; tsc 0; next build OK; boundaries OK.
  Open for user: dev API restart (still pre-22:14 code); optional-review-step failure pauses the job (keep vs. note).

---
# SPRINT 120 (start 23:00, feature freeze 00:50, report 01:00) — Phase 3.5 / 4 / 5 / 6 foundations
Rules (all): no real model calls, paid calls, migrations, commits, deploys, Docker/WSL/VM, generated-code execution,
LNT, PG14/15, secret exposure; do NOT restart/stop :8000 or :3000. No dev-DB writes. Small, testable, additive changes;
do not rewrite existing modules. forge-api pytest = T1 only (send T1 the file list). One owner per file; shared files →
ask T1 first. Label results IMPLEMENTED+TESTED / IMPLEMENTED-UNVERIFIED / DESIGN ONLY / BLOCKED.
Milestones: 23:15 plan posted below (3 lines) · 00:15 checkpoint report · 00:50 STOP features, send tests+files to T1.

## S.1 Ownership
| Who | Phase | Files (NEW unless noted) |
|---|---|---|
| T1 lead | 3 close-out, 3.5 hardening, integration | this file; review of P3 backend routes; targeted tests; final verification |
| T2 forgeos-01 | 4 execution foundations | `forge-control/forge_control/execution/remote.py` (+ `preview_lifecycle.py` if needed), `forge-control/tests/test_execution_remote.py`. Existing `execution/{base,sandbox}.py` + `appbuilder/preview.py`: additive only, tell T1 first |
| T3 forge-control-c5 | 5 task graph foundations | `forge-control/forge_control/taskgraph/**`, `forge-control/tests/test_taskgraph*.py`. Do not edit `workflows/engine.py` |
| T4 forge-api-db | 6 team/collab foundations | forge-api: new `services/team.py` / route additions in `api/routes/workspaces.py` (T4 owns for this sprint), schemas, `tests/test_team_*.py`; forge-ui `features/workspaces/**` team/activity UI + tests. No migrations: features needing new columns (assignment) = DESIGN ONLY |

## S.2 Plans / progress (append, 3 lines)
- T3 (23:01) PLAN Phase 5: new `forge_control/taskgraph/` = model.py (TaskGraph/Node/RetryPolicy + validation: cycles, missing deps, dup ids, size caps) · scheduler.py (Kahn topo, stable ready-set, concurrency cap, skip/block dependents) · runner.py (dispatch via existing AgentRegistry/Agent protocol, bounded edge outputs, StepResult reuse).
- T3 PLAN cont.: diagnosis.py (model/validation/dependency/timeout/internal + retryable + short reason, from ProviderError/StepResult) · state.py (versioned checkpoint via forge_control/checkpoint.py, strict resume of failed/unfinished nodes only) · repair.py (RepairProposal never auto-applied; apply needs explicit RepairApproval bound to proposal id+hash).
- T3 PLAN tests: tests/test_taskgraph*.py with fake agents/providers only (determinism, cycles, cap, propagation, resume, corrupt checkpoint, no auto-apply). Only forge-control pytest. No engine.py edits.
- T2 (23:05) PLAN Phase 4: NEW `forge_control/execution/remote.py` only (no edits to base/sandbox/preview; reuses `_validate_relative_path`, `CancelToken`, `redact`). RemoteState enum + TRANSITIONS table (illegal → `IllegalTransition`); Bundle (relative paths, file/size caps, sha256 content hash); RemoteLimits (cpu/mem/disk/wall-clock); NetworkPolicy (deny default, https registry allowlist); BoundedLog (line/byte caps, redaction).
- T2 PLAN cont.: PreviewGrant (HMAC-signed token bound to owner+session+expiry, TTL-capped, verify rejects tamper/expiry/other owner); RemoteExecutionProvider ABC upload→build→start_preview→status/logs→stop→cleanup (idempotent), cancel + wall-clock timeout; FakeRemoteProvider (in-memory, injectable clock, scripted build_fail/timeout/provider_down/oom). executed_code always False.
- T2 PLAN tests: `tests/test_execution_remote.py` = reusable `RemoteProviderConformance` class (subclass per provider) + traversal, oversize, illegal transitions, timeout, cancel, cleanup, redaction, TTL. forge-control pytest only.
- [T4] PLAN P6: NEW forge-api `services/team.py` + `schemas/team.py` + routes added to `api/routes/workspaces.py`: PATCH /workspaces/{id}/members/{member_id} {role: editor|viewer} (owner only; workspace owner/last owner never demoted; audit `workspace.member_role_change`), GET /workspaces/{id}/activity (any member; cursor-paginated UNION of audit_logs + workflow_runs + engineering_task_events + app_versions for THIS workspace only; no ip, audit details whitelisted).
- [T4] UI: `features/workspaces/team.tsx` (members + role select + remove, owner-gated) and `activity.tsx` (feed, filters, load more) on tokens, wired into the workspace page; tests `forge-ui/tests/workspace-team.test.tsx`. Tests for T1: `forge-api/tests/test_team_roles.py`, `test_team_activity.py` (isolation: non-member 404, viewer 403, no cross-workspace rows).
- [T4] DESIGN ONLY (needs tables): assignment, org hierarchy, notifications → note in S.2 by 00:50. Roles stay owner/editor/viewer (no "admin" exists; "owner/admin only" = owner).
- [T1] 3.5 hardening: reviewed ai_providers route/service (key/model regex-capped, 30/h test limit, audited, 0-token
  test, unknown→422), App Builder rebuild (editable lock, latest-only, quotas, member 403/404 tests). NEW
  forge-ui/tests/task-page-selection.test.tsx (4): plan/patch/review disabled + reason while model unconfirmed; mutation-checked (fails 2/4 on pre-fix page).
- T2 (23:10) IMPLEMENTED+TESTED: `execution/remote.py` + `tests/test_execution_remote.py` (57 passed; reusable `RemoteProviderConformance`); forge-control 589 passed; boundaries OK. Isolated (not wired); base/sandbox/preview untouched.
- T3 (23:07) CHECKPOINT Phase 5: IMPLEMENTED+TESTED, isolated (not wired into forge-api). NEW `forge_control/taskgraph/{model,scheduler,diagnosis,state,runner,repair}.py` + `tests/test_taskgraph.py`. forge-control pytest 639 passed (taskgraph 50/50). engine.py untouched. Repairs need an explicit RepairApproval (id+digest+approver); a timed-out agent thread is abandoned, not killed.
- [T1] CHECKPOINT verified by T1: forge-control 639 passed (incl. remote 57 + taskgraph 50); boundaries OK; T4 forge-api
  team_roles+team_activity+tenancy 24 passed. Finding → T4: activity feed exposes audit rows to all members while
  /audit is owner-only → switch non-owner audit source to an action ALLOW-list + test.
- [T4] DESIGN ONLY (P6, each needs a migration; nothing built). ASSIGNMENT: `assignments(id, workspace_id FK, target_type IN ('engineering_task','app'), target_id, assignee_id FK users, assigned_by, created_at, unique(target_type,target_id))`; assignee must be a workspace member (editor+); clear on member removal (service hook in remove_member + change_role to viewer); audited `assignment.set/clear`; appears in the activity feed as a 5th source.
- [T4] DESIGN ONLY: ORG HIERARCHY `organizations(id,name,owner_id)` + `organization_members(org_id,user_id,role owner|admin|member)` + nullable `workspaces.organization_id`. Org admin = implicit workspace owner via a view in `repo.get_workspace_for_user` (max(org role mapped, workspace role)); 404-for-non-members rule unchanged; billing/limits per org later. Only place "admin" should exist.
- [T4] DESIGN ONLY: NOTIFICATIONS `notifications(id, user_id, workspace_id, source, ref, kind, read_at, created_at)` fan-out written by a worker from the same 4 feed sources (+assignments), only to current members, allow-listed details only (reuse services/team._safe); GET /notifications (cursor, unread count), POST read; no email/push until a provider + opt-in exist.
- T3 OPEN ITEM Phase 5 (accepted by T1 as IMPLEMENTED+TESTED, isolated): `taskgraph/runner.py` abandons a timed-out attempt but cannot kill its daemon thread (it runs until the agent returns; late result discarded). Before real agents are wired in: process isolation or cooperative cancellation (e.g. a cancel token checked by agents/provider calls, plus provider-level timeouts).
- T2 Phase 4 open items (security, before any real provider): (a) preview token travels in the URL query (Referer/history/log exposure) → exchange it once for an HttpOnly, Secure, SameSite cookie scoped to the preview origin; (b) `status`/`logs`/`stop`/`cancel` do not authorize the caller → the API layer must check the user against `RemoteStatus.owner_id` (+ workspace) on every call; (c) `FakeRemoteProvider`'s default signing key is hardcoded and for tests only → a real provider must take a secret ≥32 bytes from server settings, never a default.
- [T4] P6 IMPLEMENTED+TESTED (T1 pytest 24 passed before the audit allow-list fix; rerun pending): PATCH /workspaces/{id}/members/{member_id} + GET /workspaces/{id}/activity (`services/team.py`, `schemas/team.py`, `routes/workspaces.py`), non-owners see allow-listed audit actions only. UI: `features/workspaces/{activity.ts,activity-panel.tsx,api.ts,components.tsx}` + page wiring; tsc 0, vitest 372/372 (+8 in tests/workspace-team.test.tsx). NOT browser-checked: dev API :8000 runs pre-sprint code (no /activity), and restarting it needs user approval.
- [T1] SPRINT FINAL (23:30): forge-api 551 passed + 1 setup ERROR (test_tenancy member_listing: PG "remaining connection
  slots reserved" — caused by T1's overlapping targeted run on forgeos_test at ~23:16; not a code defect) → test_tenancy
  rerun alone 13 passed. forge-control 639; vitest 372/372 (32); tsc 0; next build OK; boundaries + compileall OK.
  HEAD 174036b, no commits, 0 migration files. Dev API :8000 still pre-22:14 code → new team routes not live (restart needs user OK).

## PROVIDER VERIFICATION (00:00, user-approved)
- .env now has FORGE_GEMINI_API_KEY / FORGE_OPENROUTER_API_KEY (SET), FORGE_GEMINI_FREE_TIER_ATTESTED NOT SET → Gemini
  stays blocked (user choice); Gemini key is not AI-Studio format (AIza…). Earlier misnamed keys were printed once by a
  T1 redaction bug → user rotated. API restarted twice (approved): health ok, team routes live.
- OpenRouter: meta-llama/llama-3.3-70b-instruct:free WITHDRAWN (not in live list) → pinned default now
  google/gemma-4-31b-it:free (openai_compat.py:75, pool.py:57; test fixture follows the constant). Key auth OK,
  is_free_tier=true, usage 0, $0 pricing proven live. Real calls: 3× rate_limit (429), 0 successes.
- Groq: connection ok; real text + JSON calls OK (79/78 and 128/180 tokens).
- Real switch test (test DB): Groq patch → invalid_output (pause at `patch`, resumable) → retry on openrouter routed
  correctly (step ran on openrouter) → 429 → paused again, checkpoint kept; 0 patches, 0 applications, 0 approvals.
- Flaky: test_provider_pool::test_urllib_transports_do_not_follow_redirects… (WinError 10053, ~1/6).
