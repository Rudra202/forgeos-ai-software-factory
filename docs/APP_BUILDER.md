# App Builder: architecture overview

**Summary.** The App Builder turns a plain-language description into a **Next.js + React + TypeScript** project made
of source files. A staged pipeline (`run_app_agent`, `forge_control/appbuilder/agent.py`) asks the model to
understand and plan the request, then to generate files. ForgeOS validates and statically inspects the files,
optionally asks the model to review and fix them, and stores the result as an immutable **version**. Users can request
changes, restore earlier versions, rebuild failed builds with another provider, record an approval, and download a
ZIP. **ForgeOS never compiles, runs or previews the generated code.** Live preview exists only as a blocked lifecycle
(`DisabledPreviewProvider`).

This page is the architecture overview. The user journey, API table, settings and safety rules are in
[app-builder.md](app-builder.md); the preview approval request is in [app-builder-preview.md](app-builder-preview.md).

## 1. Capability summary

| | Capability | Status | Where |
|---|---|---|---|
| A | **Code generation** (new app, modification, improve rounds) | Implemented. Real model calls with a configured provider; labelled demo template otherwise | `appbuilder/agent.py`, `prompts.py`, `generation.py`, `planning.py` |
| B | **Static validation and review** | Implemented. File validation, static inspection (no execution), credential scan, optional model review with evidence checks | `files.py`, `inspection.py`, `review.py`, `tools.py` |
| C | **ZIP export** | Implemented. Any succeeded version, regular `0644` files under one folder, audited | `forge-api/app/services/appbuilder.py: export_zip` |
| D | **Compilation** (`npm install`, `next build`, type-check) | **Not implemented** | none |
| E | **Execution** (running the app or its tests) | **Not implemented.** `sandbox.run_checks` is registered but always refuses | `appbuilder/tools.py: DisabledSandboxChecksTool` |
| F | **Live preview** | **Not implemented.** Requests are recorded as `blocked` | `appbuilder/preview.py: DisabledPreviewProvider` (default), `ContainerPreviewProvider` (detection only) |

Every result carries the limitation "Generated code was not compiled, run or tested; only static checks ran."
(`NOT_EXECUTED`).

## 2. Components

| Layer | Files | Responsibility |
|---|---|---|
| forge-control | `appbuilder/agent.py` | `run_app_agent`: the staged pipeline, call budget, deadline, cancellation, stale-version guard |
| | `appbuilder/prompts.py`, `planning.py`, `generation.py`, `review.py` | Prompts; strict parsers for understanding/plan, generated files, review findings; `merge` of changes onto a base |
| | `appbuilder/files.py` | `AppFile`, `validate_path`, `validate_files`, `files_from_json` |
| | `appbuilder/inspection.py` | `inspect_app` (static checks), `find_credentials` |
| | `appbuilder/tools.py` | `AgentToolbox`: `files.list`, `files.read`, `inspect.static` on the in-memory draft; `sandbox.run_checks` always disabled |
| | `appbuilder/events.py` | `STAGES`, `AgentEvent`, `EventLog` |
| | `appbuilder/demo.py` | Labelled demo template used when the provider is simulated |
| | `appbuilder/preview.py` | `PreviewProvider` abstraction; no provider can run |
| forge-api | `services/appbuilder.py` | Create, change, rebuild, restore, approval, cancel, events, `export_zip`, status |
| | `services/appbuilder_worker.py` | `AppBuilderWorker`: claims queued versions, resolves the provider, runs the agent, stores results and events |
| | `services/appbuilder_preview.py` | Preview records (blocked without a validated runtime) |
| | `api/routes/appbuilder.py` | REST endpoints under `/api/v1` |
| forge-ui | `app/(app)/builder/`, `features/appbuilder/*` | Landing/create form (`landing.tsx`), workspace (`workspace.tsx`), stage timeline and event feed (`agent.tsx`, `useBuildEvents.ts`), file tree/code/diff (`code.tsx`), conversation (`conversation.tsx`), plan/review tabs (`insights.tsx`), versions/restore/ZIP (`versions.tsx`), approval (`approval.tsx`), rebuild with another provider (`rebuild.tsx`), provider note (`model.tsx`), preview panel (`preview.tsx`) |

The App Builder pipeline is **not** a registered `Agent` and does not run on the `WorkflowEngine`. Its stages run in
one function inside one worker thread. See [AGENT_ARCHITECTURE.md](AGENT_ARCHITECTURE.md).

## 3. Generation pipeline

`STAGES = ("understand", "plan", "generate", "inspect", "review", "improve", "ready")`

```mermaid
flowchart LR
    U[understand<br/>model call 1] --> P[plan<br/>same call 1]
    P --> G[generate<br/>model call 2]
    G --> I[inspect<br/>static checks]
    I --> R{review<br/>model call 3<br/>if ai_review}
    R --> M{improve<br/>call per round<br/>only for error findings}
    M --> Y[ready<br/>final validation +<br/>credential scan]
```

| Stage | AI mode (real provider) | Demo mode (`simulated=True`) | Failure behaviour |
|---|---|---|---|
| understand | Call 1 (`UNDERSTAND_PLAN`, ≤4,000 tokens): requirements, pages/routes, data models, plus the plan | Request sentences become requirements | Fatal |
| plan | Uses the plan from call 1: files, tasks, decisions, open questions (open questions become limitations) | Fixed template file plan | Fatal |
| generate | Call 2 (`GENERATE`): strict JSON files. New app: the file set. Modification: changes and removals merged onto the base version | Demo template / demo modification | Fatal; "nothing was saved" |
| inspect | `inspect.static` on the draft (see section 4) | same, real | Fatal only if the tool itself fails |
| review | Call 3 (`REVIEW`, ≤4,000 tokens) when `FORGE_APP_BUILDER_AI_REVIEW=true` and the draft is ≤400,000 chars | skipped | **Non-fatal**: provider error or malformed output gives a warning event, `reviewed=false` and a limitation |
| improve | One call per round (`FORGE_APP_BUILDER_MAX_IMPROVE_ROUNDS`, 0–2, default 1), only when error findings exist. The answer must name the current draft revision (`based_on_revision`); changes are merged and revalidated, then re-inspected; review findings are kept only while their evidence is still in the file | skipped | **Non-fatal**: the round is discarded and the previous files are kept |
| ready | Final `validate_files`, required files, credential scan (`find_credentials`), stale check; a modification must change something | same | Fatal |

**Bounds** (`AgentOptions`): at most `2 + ai_review + max_improve_rounds` model calls (4 by default, 5 at most),
`max_tokens` per call capped by `FORGE_LLM_MAX_OUTPUT_TOKENS`, each call's timeout `min(timeout_s, time left)`, an
overall deadline (`total_timeout_s`, 900 s default). The request may be up to 8,000 chars. A modification sends the
whole base version, up to 400,000 chars. `should_cancel` is checked before every stage and every model call; a call in
flight is not interrupted. A provider that returns `simulated=True` output in AI mode is refused, so mock text is
never stored as AI output.

**Events**: every stage emits `AgentEvent`s (`stage_started`, `stage_completed`, `stage_skipped`, `stage_failed`,
`message`, `decision`, `file_written`, `finding`). The worker stores each as an `app_build_events` row, commits it
immediately, and updates `stage`/`progress`. The UI polls `GET .../versions/{v}/events?after=<seq>`.

## 4. File validation and static inspection

**File validation** (`files.py`, applied after generation, after each improve round, at ready, and again on load and
export): only relative POSIX paths (no `..`, absolute paths, drive letters, backslashes, control characters);
forbidden segments `.git`, `node_modules`, `.next`, `.vercel`, `.ssh`; `.env*` refused; allow-listed extensions; no
case-insensitive duplicates or file/directory clashes; limits of 80 files, 200,000 bytes per file, 1,500,000 bytes per
version, 200-char paths, depth 12. Modifications may change at most 40 files (`MAX_CHANGED_FILES`). Required files:
`package.json` and `app/page.tsx` (or `src/app/page.tsx`).

**Static inspection** (`inspection.py: inspect_app`, nothing executed). Findings have severity `error`, `warning` or
`info`:

| Check | Severity |
|---|---|
| `package.json` missing, not a JSON object, or missing a required script | error |
| Dependency outside the allow-list (`next`, `react`, `react-dom`, `typescript`) | warning |
| Import of a package that `package.json` does not declare | error |
| Relative import that does not resolve, or points outside the project | error |
| Next.js `page`/`layout` without a default export; no home page; a planned route with no page | error |
| Client-only hooks without `'use client'` (and related client-component checks) | warning |
| Placeholder markers (incomplete code); empty files | warning |
| Invalid JSON files | error |
| Credential-like content | error |

**Model review** (`review.py: parse_review`): a finding is kept only if its evidence can be checked. A finding about a
file must quote an excerpt (≥8 chars) that really occurs in that file. A "missing functionality" finding must quote
one of the analysed requirements. Everything else is discarded and counted. At most 30 findings. Only error-severity
findings trigger an improve round.

## 5. Versions, modify, restore, rebuild

Each `app_versions` row is both the build job and the immutable snapshot of one version (`kind`: `generate`, `modify`,
`restore`; status `queued`, `running`, `succeeded`, `failed`, `cancelled`).

| Action | API | Behaviour (`services/appbuilder.py`) |
|---|---|---|
| Create | `POST /app-builder/apps` | Creates a normal project (membership, roles, audit apply) and queues version 1 (`generate`) |
| Modify | `POST /projects/{id}/app/versions` `{prompt, base_version, from_version?}` | `base_version` must equal the current succeeded version (stale guard, else 409). `from_version` may build on an earlier succeeded version. Queues a `modify` version (or `generate` if none succeeded yet) |
| Restore | `POST .../versions/{v}/restore` `{base_version}` | Creates a **new** `succeeded` version immediately with v's files, requirements, plan, inspection and review; `model_calls=0`; history is never rewritten |
| Rebuild | `POST .../versions/{v}/rebuild` `{provider?, model?}` | Only the latest version, only if `failed`/`cancelled` and not a restore, only while the app is still where it was built from. Queues a **new** version with the same prompt; the failed one is kept. Full pipeline re-run (no step-level resume) |
| Cancel | `POST .../versions/{v}/cancel` | Queued: cancelled immediately. Running: `cancel_requested`; the agent stops at the next stage boundary; a result arriving after the request is discarded |

Rules: one active build per project; archived projects are read-only; per-user hourly limit
(`FORGE_APP_BUILDER_MAX_REQUESTS_PER_HOUR`) and per-workspace active builds
(`FORGE_APP_BUILDER_MAX_ACTIVE_PER_WORKSPACE`). The worker re-checks the head version before saving, so results are
discarded if the app moved on during the build. A restart marks running builds `failed` (or `cancelled` if a cancel
was requested).

## 6. Approval

`POST .../versions/{v}/approval` (`decide`) records an editor's decision, `approved` or `changes_requested`, with an
optional note, on a succeeded version. Decisions are append-only audit rows (`appbuilder.approval`); the latest one is
the version's state (`pending` when none). An optional `expected` value guards against concurrent decisions (409).
Approval is **sign-off only**: it never runs, previews, installs or deploys the code. ZIP export is the only way code
leaves ForgeOS.

`run_app_agent` also has an `ai_approved` parameter that stops a build before any model call
(`AgentApprovalRequired`). The worker does not pass it (default `True`), so this gate is not used by the API today.

## 7. ZIP export

`GET .../versions/{v}/download` → `export_zip`: viewer access; only `succeeded` versions with files; files reloaded
through `files_from_json` (re-validated; failure → 422); entries written under one folder `<slug>-v<N>/` with a fixed
timestamp and mode `0644` (`0o100644`; never a symlink or executable); audited as `appbuilder.export`. The ZIP is
built in memory. ForgeOS never writes generated files to disk.

## 8. Provider selection

- **Server default**: `AppBuilderWorker` gets `provider_selection.provider` and `simulated`. With the mock (the
  default) the builder runs in **demo mode**: the fixed template, labelled `[DEMO]`, `simulated=true`.
  `GET /app-builder/status` reports `mode` (`ai`/`demo`), provider, model, agent limits and preview availability.
- **Per request**: `AppCreate`, `ChangeRequest` and `RebuildRequest` accept `{provider, model}`. It is validated by
  `ai_providers.validate_selection` (enabled, configured, free model) and stored in `app_versions.usage["selection"]`.
  The worker resolves it through the provider pool (`_provider_for`). A pool provider is always treated as a real
  provider (`simulated=False`).
- **Failures**: understand/plan/generate/ready failures mark the version `failed` with `AI provider error (<kind>)`
  and a hint (`PROVIDER_HINTS`, e.g. for `truncated`, `too_large`, `rate_limit`). There is no automatic fallback; the
  user rebuilds with another provider (`rebuild.tsx`).

See [AI_PROVIDER_ARCHITECTURE.md](AI_PROVIDER_ARCHITECTURE.md) for the pool, free-model policy and Groq limits.
Note that [app-builder.md](app-builder.md)'s "AI provider" section describes only the server-default configuration.

## 9. Verified evidence

| Evidence | Covers |
|---|---|
| Real Groq build (`openai/gpt-oss-120b`): status `succeeded`, 8 files, 2 model calls | A, B (real provider) |
| `forge-api/tests/test_appbuilder_api.py::test_real_generation_modification_restore_and_zip` (scripted model) | generation, modification, restore and ZIP export through the API |
| forge-control test suite (639 passed) and forge-api suite (~552 passing) | unit/integration coverage including the pipeline, validation and preview refusal |

None of this evidence covers D, E or F, because they are not implemented.

## 10. Limitations

- Single stack (Next.js/React/TypeScript); dependency allow-list of four packages.
- No compilation, execution, test run or live preview (D–F).
- Large apps may hit output caps (`truncated`). Free-tier limits are tighter: Groq caps output at 3,000 tokens and
  refuses requests estimated above 7,500 tokens, so modifications and reviews of larger apps can fail as `too_large`.
- Rebuild re-runs the whole pipeline; there is no checkpoint/resume.
- Builds run on threads inside the single API process; a restart fails in-flight builds.
- No manual file editing in the UI; changes go through conversation, restore or rebuild.

## Related docs

- [app-builder.md](app-builder.md): user journey, API table, settings, safety
- [app-builder-preview.md](app-builder-preview.md): why preview is blocked and what enabling it requires
- [AI_PROVIDER_ARCHITECTURE.md](AI_PROVIDER_ARCHITECTURE.md): providers, selection, rate limits
- [AGENT_ARCHITECTURE.md](AGENT_ARCHITECTURE.md): registered agents (the App Builder pipeline is separate)
- [sandbox-architecture.md](sandbox-architecture.md): isolation requirements for any future execution
