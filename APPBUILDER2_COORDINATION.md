# App Builder 2.0: coordination and shared contract

Owner: **Terminal 1 (root, lead: `forgeos-d8`)**. Workers append only to §8 (progress) and §9 (questions/blockers).
Base commit: `7b8caa3` (must be preserved: no reset, revert, amend, branch switch or commit by workers).

## 0. Rules for every terminal

- Edit **only** the files you own (§2). Need a change elsewhere? Ask the lead through §9 or SendMessage.
- Never access `C:\Users\user\Desktop\LNT-Project`. PostgreSQL 19 on :5432 only. No Docker/WSL/VM/Hyper-V or
  security changes. No new npm/pip dependencies. No paid AI calls (tests use scripted providers, never a real key).
- Never execute generated code anywhere (API process, host shell or tests). Preview stays **blocked** (§5).
- Do not weaken auth, roles (non-member → 404, viewer read-only), CSRF, rate limits, or file validation.
- **Test slot:** only **Terminal 3 (forge-api)** runs DB tests during implementation, and only
  `forge-api/tests/test_appbuilder*.py` plus `test_migrations.py`. Others run DB-free checks only:
  `pytest forge-control/tests`, vitest, tsc. The lead runs the full suite at integration.
- No commits by workers. The lead commits once after integration.

## 1. Agent workflow (product)

Stages, in order: `understand → plan → generate → inspect → review → improve → ready`.

| Stage | AI mode (provider configured) | Demo mode (no key; everything labelled `[DEMO]`, `simulated=true`) |
|---|---|---|
| understand | model call #1 (with plan): requirements list | deterministic: sentences of the prompt become requirements |
| plan | same call #1: files with purpose, key decisions | deterministic: the template's file plan |
| generate | model call #2: files (existing strict JSON contract) | demo template (existing) |
| inspect | **real deterministic static checks, never execution** (§3.3) | same, real |
| review | model call #3 (if `ai_review`): findings JSON | `stage_skipped` ("AI review needs a configured provider") |
| improve | model call #4 only if error-severity findings and rounds remain: changed files, merged + revalidated | `stage_skipped` |
| ready | final validation passed; version succeeds | same |

At most **4 model calls per build** (`1 + 1 + 1 + max_improve_rounds`; default rounds = 1). A modification uses the
same pipeline with the saved base version as context (generate/improve return changes only, which are merged).

## 2. File ownership

| Terminal | Owns (create/edit) |
|---|---|
| **T2 forge-control** (`forge-control-57`) | `forge-control/forge_control/appbuilder/**` (existing + new `agent.py`, `inspection.py`, `preview.py`, `prompts.py` if wanted), `forge-control/tests/test_appbuilder*.py` |
| **T3 forge-api** (`forge-api-55`) | `forge-api/app/models/appbuilder.py`, `forge-api/app/schemas/appbuilder.py`, `forge-api/app/services/appbuilder*.py`, `forge-api/app/api/routes/appbuilder.py`, new `forge-api/migrations/versions/0012_app_builder_agent.py`, `forge-api/tests/test_appbuilder*.py`; **appbuilder-only lines** in `forge-api/app/core/config.py` (`app_builder_*` settings), `forge-api/app/main.py` (App Builder wiring), `forge-api/app/models/__init__.py`, `forge-api/tests/conftest.py` (`TABLES` string), `forge-api/tests/test_migrations.py` (`APPBUILDER_TABLES` + 0012 test) |
| **T4 forge-ui** (`forge-ui-7e`) | `forge-ui/app/(app)/builder/**`, `forge-ui/features/appbuilder/**`, `forge-ui/lib/appbuilder*.ts`, `forge-ui/tests/appbuilder*.test.ts(x)`, keyframes/utility additions in `forge-ui/app/globals.css` |
| **T1 lead** | this file, `docs/app-builder*.md`, `README.md`, `.env.example`, `SECURITY.md`, integration fixes anywhere after workers report |

Everything else is frozen. In particular, nobody touches `forge_control/providers/**`, the auth, tenancy or CSRF code, or other features.

## 3. forge-control contract (T2 implements, T3 consumes)

All importable from `forge_control.appbuilder`. Keep `generate_app`, `merge`, `parse_output`, `validate_*` and
`files_from_json` working and backward compatible.

### 3.1 Agent

```python
STAGES = ("understand", "plan", "generate", "inspect", "review", "improve", "ready")
EventKind = Literal["stage_started", "stage_completed", "stage_skipped", "stage_failed",
                    "message", "decision", "file_written", "finding"]

@dataclass(frozen=True)
class AgentEvent:
    stage: str                 # one of STAGES
    kind: EventKind
    message: str               # user-safe, <= 500 chars, never secrets or raw provider errors
    data: dict[str, Any]       # JSON-serializable, small (<= 4 KB when json-dumped); e.g. {"path": ..., "bytes": ...}
    simulated: bool            # True in demo mode

@dataclass(frozen=True)
class AgentOptions:
    max_tokens: int = 16_000
    timeout_s: float = 300.0
    ai_review: bool = True
    max_improve_rounds: int = 1   # 0..2

@dataclass(frozen=True)
class AgentResult:
    generation: GenerationResult   # FINAL files (after improve), summary, changed/deleted vs base, provider, model, simulated, usage (summed)
    requirements: list[dict]       # [{"id": "R1", "kind": "functional"|"non_functional"|"assumption", "text": str}]
    plan: dict                     # {"summary": str, "files": [{"path": str, "purpose": str}], "decisions": [str]}
    inspection: list[dict]         # findings (3.2), source "inspection", from the FINAL files
    review: list[dict]             # findings (3.2), source "review" ([] when skipped)
    improved: bool                 # an improve round changed files
    model_calls: int               # real provider calls made (0 in demo mode)

class AgentCancelled(Exception): ...

def run_app_agent(provider: LLMProvider, request: str, *, name: str, simulated: bool,
                  base: list[AppFile] | None = None, base_version: int | None = None,
                  options: AgentOptions = AgentOptions(),
                  on_event: Callable[[AgentEvent], None] = lambda e: None,
                  should_cancel: Callable[[], bool] = lambda: False) -> AgentResult
```

- Raises `GenerationError` (invalid output: safe message), `ProviderError` (provider failure) or `AgentCancelled`
  (checked between stages). Emits `stage_started` / `stage_completed|stage_skipped|stage_failed` for every stage
  it reaches, in order. `on_event` exceptions propagate (the API uses them to stop).
- If `provider` returns `simulated=True` while `simulated=False` was requested, raise `ProviderError` (as now).
- Review output that is malformed is **not fatal**: emit a `message` event and continue with `review=[]`.
  Improve output that is malformed or invalid is **not fatal**: keep the pre-improve files, emit a `message`.
- The final file set always passes `validate_files` and the required-files check.

### 3.2 Finding shape

```python
{"id": "I1"|"V1", "severity": "error"|"warning"|"info", "path": str|None, "message": str (<= 300),
 "source": "inspection"|"review"}
```

### 3.3 Inspection (deterministic, static, no execution) `inspect_app(files) -> list[dict]`

Minimum checks: `package.json` parses and has `scripts.dev/build`; dependencies outside the allow-list
(next, react, react-dom, typescript, @types/*) → warning; relative imports (`./`, `../`, `@/`) that resolve to no
file → error; files using React hooks/event handlers in `app/**` without `'use client'` → warning; placeholder
markers (`TODO: implement`, `... rest of`, `/* placeholder */`) → warning; empty files → warning.

### 3.4 Preview abstraction (`preview.py`)

```python
REQUIRED_PREVIEW_ISOLATION = (*sandbox.REQUIRED_ISOLATION, "network_egress_blocked", "loopback_only_port")

@dataclass(frozen=True)
class PreviewCapabilities:
    provider: str; available: bool; validated: bool; isolation: dict[str, bool]
    reason: str; missing: list[str]; detected: dict[str, Any]
    def can_run(self) -> bool  # available and validated and all isolation

class PreviewUnavailable(Exception)   # str(exc) is user-safe

class PreviewProvider(ABC):
    key: str
    def capabilities(self) -> PreviewCapabilities
    def start(self, files: list[AppFile], *, preview_id: str, ttl_s: int) -> str  # returns local URL; raises PreviewUnavailable
    def stop(self, preview_id: str) -> None

class DisabledPreviewProvider     # default; never runs anything
class ContainerPreviewProvider    # detection ONLY (docker/podman CLI via shutil.which, nothing executed); always unavailable,
                                  # reason says it is not implemented/validated and needs approval
def build_preview_provider(name: str) -> PreviewProvider   # "disabled" | "container"; unknown -> disabled
```

`missing` must name concrete prerequisites, e.g. `"isolated runtime (container/VM) not installed"`,
`"provider not implemented/validated"`.

## 4. forge-api contract (T3 implements, T4 consumes). All under `/api/v1`, CSRF on mutations

### 4.1 Changes to existing shapes (additive)

- `VersionSummary` adds `stage: str|null`, `progress: int (0..100)`, `model_calls: int`, `source_version: int|null`;
  `status` adds `"cancelled"`.
- `ChangeRequest` (POST `/projects/{id}/app/versions`) adds optional `from_version: int`: improve a selected earlier
  succeeded version (default: current). `base_version` must still equal the current version (stale guard). The row
  stores `base_version` = current at request time and `source_version` = the version built on;
  `changed_paths`/`deleted_paths` are relative to the source. (Approved 2026-12-07, T3 proposal.)
- Previews past `expires_at` become `expired` (sweep; nothing is executed).
- `VersionOut` (detail) adds `requirements`, `plan` (object or null), `inspection`, `review` (finding lists),
  `improved: bool`.
- `GET /app-builder/status` adds
  `agent: {"stages": [...STAGES], "ai_review": bool, "max_improve_rounds": int, "max_model_calls": int}` and
  `preview: {"provider": str, "available": bool, "reason": str, "missing": [str]}` (keep `preview_available` and
  `preview_message`).

### 4.2 New endpoints

| Method & path | Role | Response |
|---|---|---|
| `GET /projects/{id}/app/versions/{v}/events?after=<seq>&limit=<1..500, default 200>` | viewer | `{"events": [Event], "next_after": int, "done": bool}`; `done` = version not queued/running |
| `POST /projects/{id}/app/versions/{v}/cancel` | editor | `VersionSummary` (409 unless queued/running) |
| `POST /projects/{id}/app/versions/{v}/preview` | editor | `PreviewOut` (201). With no validated runtime: status `"blocked"` + reason (no error) |
| `GET /projects/{id}/app/preview` | viewer | `PreviewOut` or `null` (latest for the project) |
| `DELETE /projects/{id}/app/preview` | editor | `PreviewOut` (stopped), 404 if none |

```
Event     = {seq: int, stage: str, kind: EventKind, level: "info"|"warning"|"error", message: str, data: object,
             simulated: bool, created_at: iso}
PreviewOut = {id: uuid, version: int, status: "blocked"|"queued"|"starting"|"running"|"stopped"|"failed"|"expired",
              provider: str, reason: str|null, missing: [str], url: str|null, created_at: iso, expires_at: iso|null}
```

Non-members get 404 on all of these; viewers 403 on mutations; archived projects 409 on mutations.

### 4.3 Persistence (migration `0012`, additive)

- `app_versions` + `stage VARCHAR(16) NULL`, `progress INT DEFAULT 0`, `requirements JSONB DEFAULT '[]'`,
  `plan JSONB NULL`, `inspection JSONB DEFAULT '[]'`, `review JSONB DEFAULT '[]'`, `improved BOOL DEFAULT false`,
  `model_calls INT DEFAULT 0`, `cancel_requested BOOL DEFAULT false`; status check adds `'cancelled'`.
- `app_build_events` (BigInteger identity `id`, `version_id` FK cascade, `seq` int unique per version, stage, kind,
  level, message, data JSONB, simulated, created_at), at most 500 per version (extra events dropped, last one a
  warning).
- `app_previews` (uuid, project FK cascade, version int, status, provider, reason, missing JSONB, url NULL,
  created_by, created_at, expires_at, stopped_at). Audit: `appbuilder.preview_start` / `appbuilder.preview_stop` /
  `appbuilder.cancel`.

### 4.4 Settings (`FORGE_` prefix)

`APP_BUILDER_AI_REVIEW=true`, `APP_BUILDER_MAX_IMPROVE_ROUNDS=1` (0..2), `APP_BUILDER_PREVIEW_PROVIDER=disabled`
(`disabled`|`container`), `APP_BUILDER_PREVIEW_TTL_SECONDS=900`.

### 4.5 Worker

The worker calls `run_app_agent`. Each event becomes an `app_build_events` row and updates `stage`/`progress`. A
cancel sets `cancel_requested`; `should_cancel` reads it, and the version ends `cancelled`. Restart recovery:
`running` → `failed` (as now). The stale-base check and one active build per project are unchanged.

## 5. Preview status (decided by the lead)

No isolated runtime exists on this host (Windows 11 **Home**: no Hyper-V, no Windows Sandbox, no Docker or Podman,
no WSL distro). Preview therefore ships as lifecycle, API and UI with an honest **blocked** state. Nothing runs
on the host or in the API process. The approval request for a real runtime is in the final report and
`docs/app-builder.md`.

## 6. UI scope (T4)

IDE-style workspace on `/builder/[id]`, responsive. Within it:

- **Header:** mode badge (AI or DEMO), version picker, Cancel, Download ZIP.
- **Agent panel:** the stage timeline (7 stages) with live state (pending, active with animation, done, skipped,
  failed) and progress, plus the live event feed. Poll events every 1 s while the build is active
  (`after=next_after`).
- **Plan tab:** requirements and plan files with their purpose and decisions.
- **Review tab:** inspection and review findings by severity, clickable to open the file.
- **Explorer:** changed-file markers, plus a diff view against the base version (client-side line diff, no new deps).
- **Code viewer:** line numbers and light syntax highlighting (own tokenizer, no deps; text only, never
  `dangerouslySetInnerHTML`).
- **Conversation:** with the change form.
- **Preview panel:** lifecycle (Start/Stop, blocked reason with the `missing` list).
- **Versions:** with restore. The `/builder` landing page gets a polished hero, prompt box and app cards.

Keep the existing labels honest (demo is never "AI"). No new npm dependencies.

## 7. Integration order

T2 and T3 work in parallel. T3 codes against §3 and may stub `run_app_agent` until T2 reports. T4 codes against §4
using fixtures. When all three report in §8, the lead integrates, runs the full suite, migration check, UI
build and live smoke test, then commits.

## 8. Progress (workers append)

### T2 forge-control: DONE (no commits)

**Files** (all new except `__init__.py`; `generation.py`, `files.py` and `demo.py` are unchanged):
`forge_control/appbuilder/{agent,events,inspection,planning,review,prompts,tools,preview}.py`, `__init__.py` (exports),
`forge-control/tests/test_appbuilder_agent.py` (56 tests).

**§3 contract implemented exactly**: `run_app_agent`, `AgentOptions`, `AgentResult`, `AgentEvent`, `AgentCancelled`,
`STAGES`, `EventKind`, `inspect_app`, and all of §3.4. Everything is importable from `forge_control.appbuilder`.
Calls: understand+plan=1, generate=1, review=1 (if `ai_review`), improve=1 per round, only while error findings exist.
`AgentOptions.max_model_calls` gives the bound (4 by default). Malformed **or provider-failed** review/improve is non-fatal.

**Optional additive extras (the defaults give exact §3 behaviour):**
- kwargs: `latest_version: Callable[[], int|None] | None = None` → `StaleVersionError(GenerationError)`, checked before
  generate, before each improve round and at ready. `ai_approved: bool = True`: when False with a real provider,
  raises `AgentApprovalRequired` (`.estimate = {max_model_calls, max_tokens_per_call}`) before any call.
  `clock` is for tests only.
- `AgentOptions.total_timeout_s = 900.0` (overall deadline; each call's timeout = min(timeout_s, time left)); `.max_model_calls` property.
- `AgentResult`: `improve_rounds: int`, `limitations: list[str]` (always includes "not compiled, run or tested"; demo
  label first in demo mode), `tool_calls: list[{tool, ok, error}]`.
- `event.data` always has `status` (`STAGE_STATUS`: understanding_requirements|planning|generating|reviewing|fixing|
  completed; on failure, cancel or approval: failed|cancelled|waiting_for_approval) and `at` (ISO UTC). `stage_failed` data
  has `reason` (invalid_output|stale_version|timeout) or `error_kind` + `retryable` (provider). Data ≤ 4 KB and message
  ≤ 500 chars, both enforced and redacted. Demo messages start `[DEMO] `.
- Finding extras: `category`, `line`, `evidence` (redacted excerpt; credentials appear only as `[REDACTED:<kind>]`).
  Review findings also carry `verified: true` and optional `requirement`. Unverifiable review findings are discarded:
  evidence must occur in the named file, or quote a requirement.
- Requirement extra: `category` (purpose|feature|page|data_model|design|other). Plan extras: `purpose`, `pages`,
  `data_models`, `design`, `tasks` (`depends_on` may only name earlier tasks), `open_questions`, `source` (model|demo).
- Other exports: `STAGE_STATUS`, `StaleVersionError`, `AgentApprovalRequired`, `find_credentials`, `AgentToolbox`
  (in-memory read/inspect tools only; `sandbox.run_checks` is registered but always refuses; fs/net/shell/secrets
  permissions cannot be granted).

**Checks:** `pytest forge-control/tests` → 401 passed (DB-free). `scripts/check_boundaries.py` → OK.
**Update (lead's condition, then FROZEN):** when an AI review or improve round fails or returns malformed output, its events carry
`data.level = "warning"`, and review's `stage_completed` carries `data.reviewed` (false when the review failed, true when it ran).
A limitation is recorded too. T3: map an event's level from `data.level` when present, before falling back to the kind.
`forge_control/appbuilder/**` is now frozen except for contract-mismatch fixes. Tests: 401 passed. Boundaries: OK.

### T3 forge-api (`forge-api-55`): DONE, ready for integration

**Built (§4 plus the approved extras):**
- **Migration `0012_app_builder_agent`** (additive): adds `app_versions` columns `source_version, stage, progress,
  requirements, plan, inspection, review, improved, model_calls, cancel_requested` (all nullable or server-defaulted, so
  existing rows stay valid). The status check gains `'cancelled'`, and `ck_app_versions_progress_range` (0..100) is
  added. New tables: `app_build_events` (unique `(version_id, seq)`, level check, FK cascade) and `app_previews`
  (status check, FK cascade on project, SET NULL on user; indexes `(project_id, created_at)` and
  `(status, expires_at)`). Downgrade drops exactly those and keeps every version row: `cancelled` becomes `failed`,
  with error "Cancelled" if none was recorded. **Applied only to `forgeos_test`. The dev DB `forgeos` is NOT migrated
  (lead to approve `alembic upgrade head` there).**
- **Worker** calls `run_app_agent(..., options=AgentOptions(...), on_event, should_cancel, latest_version)`. Each event
  is one row, committed on its own (live polling), and updates `stage` and monotonic `progress` (100 only at
  ready+succeeded). Level comes from `data.level` first, else `stage_failed` → error, else finding severity, else info.
  Events are capped at 500 per version, and the 500th is the warning "Event limit reached…". Cancel: `should_cancel`
  reads `cancel_requested`, and `AgentCancelled` → `cancelled`. A result that arrives after a cancel request is
  discarded. A failure racing a cancel ends `cancelled`. Failures are stored as the safe message: `GenerationError`
  (incl. `StaleVersionError`), `ProviderError` as "AI provider error (kind): …", or else
  "Internal error (<Type>)". The worker adds no duplicate terminal event when the agent already emitted one. Stale
  guard unchanged: `base_version` must still be current at save. **Restart recovery:** `running` → `failed`
  (interrupted), or `cancelled` if a cancel was pending, plus a terminal event. Live previews are stopped. The idle loop
  sweeps expired previews every 30 s.
- **`from_version`** (approved): optional on `POST /projects/{id}/app/versions`. It must be a succeeded version
  (else 404). `base_version` is still the current-version guard (409 if stale). Stored as `source_version`; the agent
  receives the source files and `base_version=source_version`. Exposed in `VersionSummary.source_version`. Restores set
  `source_version` to the restored version and copy its requirements, plan and findings (`model_calls=0`).
- **Endpoints** exactly as §4.2: events (`after`, `limit` 1..500, default 200; `next_after` = last seq or `after`;
  `done`), cancel (queued → `cancelled` at once; running → `cancel_requested`, status stays `running`; 409
  otherwise), and preview POST/GET/DELETE. `{version}` path params are bounded to 1..2^31-1 on all App Builder routes
  (422, not a DB error).
- **Preview** (`app/services/appbuilder_preview.py`): `build_preview_provider(settings.app_builder_preview_provider)`.
  If `can_run()` is false, the row is `blocked` with the provider's reason and `missing`, and `start()` is never called.
  The validated path (unreachable on this host) only accepts a provider URL that is `http` + loopback host + explicit
  port 1024-65535 + no credentials; otherwise the preview fails, is stopped, and no URL is shown. There is one live
  preview per project (a new start stops the old one). TTL expiry happens lazily on GET and in the sweep (→ `expired`).
  DELETE → `stopped`, and is allowed on archived projects because stopping only reduces exposure. Preview IDs are
  UUIDv4, and lookups always go through the project after the access check.
- **Status**: `agent` (`max_model_calls` from `AgentOptions.max_model_calls`) and `preview` added;
  `preview_available` and `preview_message` kept.
- **Security**: same `project_access` rules on all new routes (non-member 404, viewer 403, archived 409 on cancel and
  preview start). Mutations sit behind the existing CSRF middleware (incl. DELETE). Preview starts are audited and count
  toward `app_builder_max_requests_per_hour` (rate check only, not the active-build cap). Audit:
  `appbuilder.cancel`, `appbuilder.preview_start`, `appbuilder.preview_stop`.
- **Settings**: `app_builder_ai_review`, `app_builder_max_improve_rounds` (0..2), `app_builder_preview_provider`
  (`disabled`|`container`), `app_builder_preview_ttl_seconds` (>=1).

**Tests (DB slot, forgeos_test only):** `test_appbuilder_api.py` (15, adapted to the real multi-call agent: scripted
understand/generate/review answers), new `test_appbuilder_agent_api.py` (41: events, order, paging without
duplicates or gaps, stage/progress, cancel running/queued/after-result, safe failure messages, restart recovery,
event cap, from_version, roles and isolation on every new endpoint, malformed → 422, CSRF/Origin, blocked preview never
starts, preview rate limit, lifecycle with an in-memory validated fake: replace/expire/sweep/restart, 8 unsafe URLs
refused, real agent in demo mode, level mapping), `test_migrations.py` (11, incl. a new 0012 round-trip with data).
**67 passed.** `alembic check` against forgeos_test: no drift. `scripts/check_boundaries.py`: OK. No ruff in the env.
No paid calls, nothing executed, no dev-DB operations, no commits.

**Not done / for the lead:** migrate the dev DB; docs (`docs/app-builder.md` API table: events, cancel, preview,
`from_version`, `source_version`, statuses `cancelled` and preview `expired`). The full suite was not run (outside my
slot).

### T4 forge-ui (`forge-ui-7e`): done

**Files (owned paths only):** `app/(app)/builder/{page,layout,template}.tsx`, `app/(app)/builder/[id]/page.tsx`;
`features/appbuilder/{api,components,workspace,agent,code,insights,conversation,preview,versions,landing,primitives,icons,toast}.tsx|ts`,
`features/appbuilder/useBuildEvents.ts`; `lib/appbuilder.ts`; `tests/appbuilder.test.tsx`, `tests/appbuilder-workspace.test.tsx`;
keyframes + `.fb-skeleton` + reduced-motion rule appended to `app/globals.css`. No new dependencies. Existing exports kept.

**Contract use (checked against T3's schemas/routes):** §4 types in `lib/appbuilder.ts` (stage/progress/model_calls/source_version,
`cancelled`, requirements/plan/inspection/review/improved, Event/EventsPage, PreviewOut, status.agent/preview). Events polled every
1 s while queued/running with `after=next_after` (up to 3 pages/tick, dedupe by seq), stop on `done`. Change form sends optional
`from_version` ("Improve this version (vN)" when viewing an older succeeded version). Cancel, preview start/get/stop wired.
ZIP export via fetch+blob so failures show a toast (filename from `Content-Disposition`, sanitised).

**Workspace `/builder/[id]`:** header (save state, AI/DEMO badge, version picker, Cancel build, Refresh, Download ZIP);
left explorer (collapsible tree, filter, A/M markers, type glyphs, arrow keys); center tabs Code (own tokenizer, line numbers,
wrap, copy) / Diff vs base (Myers line diff, hunks) / Plan / Review (findings by severity, click opens file); right tabs
Agent (7-stage timeline + live log + progress from API, indeterminate when unknown) / Chat (conversation, changed files,
change form with examples, Ctrl+Enter) / Preview (lifecycle; blocked reason + `missing` list; iframe only if status `running`
with a same-origin or http(s) URL, sandboxed without allow-same-origin) / Versions (timeline, confirm-then-restore with
explanation, compare metadata). Below `lg`: Files / Code / Agent & chat switcher. Landing: hero, prompt box with examples,
app cards with live progress, skeletons.

**Honesty rules:** stages are done only from API events (or a later stage reached); review shows **Not reviewed** (amber) unless
`stage_completed` has `data.reviewed === true`; demo labelled everywhere (badge, banner, events `DEMO`, plan note, review skipped);
no fake URLs; disabled actions carry the reason.

**Checks:** `pnpm --filter forge-ui test` 22 files / 253 tests pass (54 App Builder: helpers, timeline, components, workspace with
fixture API, responsive classes, navigation, loading/error states, ZIP export). `tsc --noEmit` clean. `next build` passes.

**Notes for lead:** (1) workspace goes full-width via a negative margin inside AppShell's `max-w-6xl` (AppShell is not mine).
(2) A real running preview on another origin would also need CSP `frame-src` (lib/csp.ts, not mine); moot while blocked.
(3) Not smoke-tested in a browser against the live API.

## 9. Questions / blockers (workers append)
