# UI sprint: Dashboard, Agents and Workflows. Coordination and contract

Lead: **T1 `forgeos-d8` (repo root)**. Base commit: `0ccf0c1` (preserve; no reset, branch switch or commits by workers).
Workers append only to §9 (progress) and §10 (questions). Deadline: 2026-12-07 evening.

## 0. Rules

- Edit only your files (§2). Anything else needs T1's approval (§10 or SendMessage).
- **Never invent data**: agent states, progress percentages, metrics, events, approvals or statistics. Use the API.
  When data does not exist, show an explicit "unavailable" or empty state. Demo data, if ever needed, is labelled **DEMO**.
- No new dependencies. No backend or migration changes except T1's (§4). No paid AI, no preview, no execution of
  generated code, no commits or pushes. **App Builder files are frozen** (`app/(app)/builder/**`,
  `features/appbuilder/**`, `lib/appbuilder*.ts`, `tests/appbuilder*`).
- Keep the auth, authorization and tenant-isolation UX intact (401 → login handoff via `useApiData`/`useMutation`;
  404 for undiscoverable resources). Text from the API is rendered as text only (never `dangerouslySetInnerHTML`).
- Tests: vitest in `node` env with `renderToStaticMarkup` (see existing `tests/*.test.tsx`). Only T1 runs backend/DB
  tests. Run `corepack pnpm@12.26.0 --filter forge-ui test` and `typecheck` before reporting.

## 1. Data reality (what the API can and cannot say)

| Need | Source | Notes |
|---|---|---|
| Agents (20) | `GET /agents`: key, name, description, capabilities, required_tools, version | Registry only. **No runtime status exists** for agents |
| Agent activity | **new** `GET /agents/activity` (§4.2) | Derived from workflow-run steps only. Intelligence and engineering agents run inside their own jobs and are **not tracked per agent**: say "No workflow-run activity recorded", never "Idle" |
| Workflows (definitions) | `GET /workflows`: ordered steps (agent_key, requires_approval, on_error fail/continue, max_retries) | **Linear**: each step depends on the previous one. No DAG exists, so don't draw one |
| Runs across projects | **new** `GET /runs` (§4.1) | Active runs, pending approvals, recent activity |
| Run detail / steps / events | `GET /runs/{id}`, `/runs/{id}/events`, `/runs/{id}/steps/{key}` | Existing (see `lib/api.ts` types) |
| Platform | `GET /platform`, `GET /platform/status` (queue counts scoped to your workspaces) | Existing |
| Workspaces/projects | `GET /workspaces` (with `project_count`), `GET /workspaces/{id}/projects` | Existing |

Run statuses: `queued, running, waiting_for_approval, completed, failed, cancelled, rejected`.
Step statuses: `pending, running, succeeded, failed, skipped, awaiting_approval, approved, rejected, cancelled,
interrupted`. "Skipped" (on_error=continue, or never reached) must look different from "succeeded".

## 2. Ownership

| Who | Owns |
|---|---|
| **T2 Agents** (`forge-control-57`) | `forge-ui/app/(app)/agents/**` (incl. new `[key]/page.tsx`), new `forge-ui/features/agents/**`, `forge-ui/features/catalog/**`, new `forge-ui/lib/agents.ts`, new `forge-ui/tests/agents*.test.tsx` |
| **T3 Workflows** (`forge-api-55`) | new `forge-ui/app/(app)/workflows/**`, `forge-ui/app/(app)/runs/**`, new `forge-ui/features/workflows/**`, `forge-ui/features/runs/**`, `forge-ui/lib/runs.ts`, new `forge-ui/lib/workflows.ts`, tests `forge-ui/tests/{runs*,run-*,workflow*}.test.ts(x)` and the existing `polling`/`runs_qa` tests |
| **T4 Dashboard + design system** (`forge-ui-7e`) | `forge-ui/components/**` (ui.tsx **additive and backward compatible**; new primitives), `forge-ui/app/globals.css` (keep the `fb-*` App Builder rules), `forge-ui/app/(app)/dashboard/**`, new `forge-ui/features/dashboard/**`, `forge-ui/features/workspaces/**`, new `forge-ui/lib/dashboard.ts`, new `forge-ui/tests/dashboard*.test.tsx`, `forge-ui/tests/accessibility.test.tsx` |
| **T1 Lead** | this file, **all backend** (§4: `forge-api/app/{api/routes,services,schemas}/activity.py`, one router line in `main.py`, `forge-api/tests/test_activity_api.py`), `forge-ui/lib/api.ts` (types for §4: added by T1 first, then frozen), docs, integration fixes |

Frozen for everyone else: `app/(app)/projects/**`, `workspaces/[id]` page, tasks, snapshots, analyses, auth, App Builder.
If `features/runs` components used by the project page (`RunList`, `StartRunForm`) change, T3 keeps their props
compatible.

## 3. Design language (all three follow it)

- **Neutral and restrained:** zinc neutrals, one accent (indigo-600 / dark indigo-400). Status colours are used only for
  status: green succeeded/completed, sky running, amber waiting/approval/skipped-with-warning, red failed/rejected,
  zinc queued/cancelled/skipped. No gradients, glows, glass effects or decorative blobs on these pages.
- **Surfaces:** `rounded-lg`, 1px `border-zinc-200` / `dark:border-zinc-800`, `bg-white` / `dark:bg-zinc-900`, at most
  `shadow-sm`. Dense lists use dividers, not a card per row.
- **Type:** page title `text-xl font-semibold tracking-tight`; section `text-sm font-semibold`; body `text-sm`; meta
  `text-xs text-zinc-500`; identifiers `font-mono text-xs`. No headings larger than `text-2xl`.
- **Overflow rules (the bug):** every flex or grid child that contains text gets `min-w-0`. Identifiers (`agent_key`,
  `workflow_key`, UUIDs) use T4's `<Identifier>` (truncate with `title` = full text, optionally `break-all` in detail
  views). Descriptions wrap (`break-words`). Cards never have fixed heights. Grids are
  `grid-cols-[repeat(auto-fill,minmax(16rem,1fr))]` or responsive `sm:`/`lg:` columns.
- **Motion:** 150–200 ms, `motion-safe:` only, used for state changes (panel open, stage change, refresh, hover and
  press). Never on navigation-blocking paths. `prefers-reduced-motion` must disable it (T4 adds a global rule).
- **Accessibility:** real buttons and links, visible `focus-visible` rings, `aria-current` for the current nav item,
  `role="status"` for live progress, labels on icon buttons, keyboard-operable panels (Esc closes).
- **States:** every data view handles loading (skeletons, not spinners, for lists), empty (purposeful text plus a
  next action), error (message plus Retry) and unavailable (explicitly says why).

### Shared primitives (T4 publishes; others import, and may use existing `ui.tsx` until they land)

`components/ui.tsx` additions (names fixed so T2/T3 can code now):
`Identifier({ value, className?, wrap? })`, `Skeleton({ className })`, `StatusPill({ tone, children })` (tones:
`neutral|accent|success|running|warning|danger`), `PageHeader({ title, description?, actions? })`,
`SectionHeader({ title, count?, actions? })`, `Unavailable({ title, children })`, `KeyValue({ items: {label, value}[] })`.
`components/icons.tsx`: one inline-SVG set (`Icon.*`, 16px, `aria-hidden`). Status mapping lives in `lib/runs.ts`
(T3): `runStatusMeta(status) → {label, tone}` and `stepStatusMeta(status) → {label, tone}`. The dashboard and agents
pages import these, never their own copies.

## 4. New backend (T1). Read-only, membership-scoped, no migration

### 4.1 `GET /api/v1/runs?status=<csv>&limit=<1..100, default 20>&before=<run_id>`

Runs in projects of workspaces you belong to, newest first. Unknown status → 422. Response: `RunFeedItem[]`:

```
RunFeedItem = RunSummary & {           // RunSummary = existing type in lib/api.ts
  project_name: string, workspace_id: string, workspace_name: string,
  current_step: { step_key: string, title: string, agent_key: string, status: StepStatus } | null
}   // current_step: the step at current_step_index while queued/running/waiting_for_approval, else null
```

### 4.2 `GET /api/v1/agents/activity?days=<1..30, default 7>`

```
{ window_days: number, source: "workflow_runs", generated_at: iso,
  agents: [{ agent_key: string,                       // every registered agent, even with no activity
             active: [{ run_id, project_id, project_name, workflow_key, step_key, step_title,
                        status: "running"|"awaiting_approval", since: iso|null }],
             counts: { [stepStatus: string]: number }, // finished step runs in the window
             last_activity_at: iso|null }] }
```

## 5. Routes and screens

- **`/dashboard` (T4):**
  - Greeting.
  - Attention strip: pending approvals and failed runs from `GET /runs`, each linking to the run.
  - Active runs, with their current step and agent.
  - Workspaces and projects summary.
  - Recent activity (recent runs).
  - Agent activity summary from `/agents/activity`, honestly scoped.
  - Platform mode (existing `PlatformStatus`, restyled).
  - Quick actions: new workspace, new app (App Builder), browse workflows.
- **`/agents` (T2):**
  - Directory of all 20 agents, with search (name, key, description, capability, tool).
  - Filter chips by capability and tool.
  - Grouping by responsibility (derive from capabilities, e.g. planning/architecture, code, review/security,
    repository analysis, testing, docs; ungrouped → "Other"). The grouping logic is deterministic and tested.
  - Cards with name, wrapped description, `<Identifier>` key, capabilities and tools.
- **`/agents/[key]` (T2):**
  - Detail: description, capabilities, required tools, version.
  - Workflows using the agent (from `/workflows`).
  - Activity (active steps linking to runs, window counts, last activity) or the honest unavailable text.
  - Unknown key → not-found state.
- **`/workflows` (T3):**
  - Definitions overview (steps, approval gates, retry and continue-on-error markers).
  - Recent runs across projects from `GET /runs`, filterable by status.
- **`/workflows/[key]` (T3):**
  - Sequential pipeline visualization (step → agent; gates; retries; on_error).
  - Runs of this workflow.
- **`/runs/[id]` (T3):**
  - Execution timeline: steps with distinct succeeded, skipped, failed, awaiting-approval and interrupted states.
  - Agent per step, attempts, durations from timestamps.
  - Step detail panel (input, output, error).
  - Events log; approvals; the existing actions (approve, reject, cancel, retry) unchanged in behaviour.
- **`AppShell` (T4):**
  - Nav: Dashboard, App builder, Agents, Workflows.
  - Responsive (collapses to a menu under `sm`), `aria-current`.

## 6. Overflow acceptance test (T1 verifies in the browser)

At 1440, 1024, 768 and 375 px on `/agents`, `/agents/architecture_analyst`, `/workflows`, `/dashboard` and a run
page, no element's content may overflow its card (`scrollWidth > clientWidth` on card text containers), and the page
must not scroll horizontally.

## 7. Integration order

1. T1 adds the §4 types to `lib/api.ts` and announces them.
2. T4 publishes the §3 primitives first (about 30–45 min), then the dashboard.
3. T2 and T3 build in parallel against the existing primitives and adopt T4's when they land.
4. T1 builds the backend and tests, then integrates, runs a browser check at four widths, and runs the full suites.

## 8. Verification T1 will run

Full pytest, vitest, tsc, next build, boundaries, alembic check (no migration expected), and headless-Edge smoke
tests: dashboard, agents (search, filter, detail), workflows, run timeline, App Builder regression, overflow at four
widths.

## 9. Progress (workers append)

### T4 Dashboard + design system (`forge-ui-7e`): done

**Primitives (§3), additive:** `components/ui.tsx` adds Identifier, Skeleton, StatusPill (+ `StatusTone`), PageHeader,
SectionHeader (with optional `id` for aria-labelledby), Unavailable and KeyValue. Existing exports are unchanged.
`components/icons.tsx` has `Icon.*` (16px, aria-hidden, focusable=false) and `IconName`. `app/globals.css` gains a global
`prefers-reduced-motion` rule; the `fb-*` rules are kept.

**AppShell:** Dashboard / App builder / Agents / Workflows, and `/runs/*` highlights Workflows. `aria-current="page"`,
`nav aria-label="Main"`. Under `sm` there is a menu toggle (aria-expanded/controls); Esc closes it and returns focus,
and it closes on navigation. Desktop links are text-only (the frozen App Builder test matches the link text exactly).
Exports `NAV`, `isNavActive`. Still `max-w-6xl`, which the App Builder full-bleed relies on.

**Dashboard (`/dashboard` to `features/dashboard/DashboardView.tsx`):** greeting, then quick actions (New workspace
inline panel with Esc, New app to /builder, Browse workflows to /workflows, Refresh). Then:
- attention strip: waiting_for_approval (oldest first) + failed (newest 5), each linking to `/runs/{id}`;
- active runs with current step, agent `<Identifier>` and step status;
- recent activity (10);
- agent activity from `/agents/activity` (active steps link to runs; finished-step totals; "From workflow runs only…
  N agents have no workflow-run activity recorded", never "idle");
- workspaces summary with project totals;
- platform mode restyled with KeyValue.

All from `GET /runs`, `/agents/activity`, `/workspaces` and `/platform`. Statuses come from `runStatusMeta`/`stepStatusMeta`
(lib/runs.ts). The page polls every 5 s only while runs are active. Every section has a skeleton, empty, error + Retry, and
"unavailable" for a 404 (a missing endpoint) state. `lib/dashboard.ts` holds the pure helpers. `features/workspaces`:
overflow fixes (truncate/min-w-0).

**Checks:** vitest 23 files / 277 tests pass (new `tests/dashboard.test.tsx`: 16; `accessibility.test.tsx`: +8
for primitives and nav). `tsc` clean. `next build` passes. Not browser-checked against the real `/runs` and `/agents/activity`.

### T2 Agents (`forge-control-57`): done (no commits)

**Files:** `app/(app)/agents/page.tsx` (rewritten), new `app/(app)/agents/[key]/page.tsx`, new `features/agents/{api,components}.tsx`,
`features/catalog/components.tsx` (adds `AgentCard` and `Chip`; `AgentGrid` fixed with a new optional `hrefFor`; `WorkflowListView`
overflow-safe; `useCatalog`, `PlatformStatus` and `PlatformDetails` unchanged), new `lib/agents.ts`, new `tests/agents.test.tsx` (18 tests).

**/agents:** all registered agents, with search (name, key, description, capability, tool; every term must match) and
capability/tool chips (`aria-pressed`; any chip within a facet, all facets combined). Grouped deterministically by
responsibility in priority order: Review & security, Testing & validation, Documentation, Repository analysis, Planning &
architecture, Code, Other. It is tested against the real 20-agent registry. The workflow list and PlatformStatus are removed;
a "Browse workflows" link goes to `/workflows`. States: skeleton, error + Retry, 404 → "Agent registry unavailable", empty
registry, and no-match + Clear filters.

**/agents/[key]** (`useParams`): description, Key (`<Identifier wrap>`), version, group, capabilities and required tools.
Workflows using the agent come from `/workflows`, with step position, approval gate, retries, continue-on-error, and links
to `/workflows/{key}`. Activity from `GET /agents/activity?days=7`: active steps link to `/runs/{id}` with
`stepStatusMeta`; finished-step counts by status; last activity. No data shows "No workflow-run activity recorded" plus
the scope note, never "idle". Unknown key → "Agent not found". The activity panel has its own loading, error and 404 states.

**Overflow root cause fixed:** `min-w-0` on grid items and every text flex child, `<Identifier>` for keys, wrapping
name/description/chips, no fixed heights, grid `repeat(auto-fill,minmax(min(16rem,100%),1fr))`.

**Checks:** vitest 24 files / 296 tests pass. `tsc`: my files are clean. The only error is in T3's in-progress `lib/workflows.ts:111`.
Not browser-checked (T1 §6).

### T3 Workflows (`forge-api-55`): done, ready for re-audit

**Shared:** `runStatusMeta`/`stepStatusMeta` in `lib/runs.ts`. These were already present with the §3 tones; I adopted them and froze the signature. T4 and T2 have been told.

**`/workflows`** (`app/(app)/workflows/page.tsx`):
- Definition cards (`WorkflowGrid`): name, `<Identifier>` key, version, wrapped description, steps in order with approval gates marked, and counts of retries and continue-on-error steps.
- Recent runs from `GET /runs` (`useRunFeed`). Filters: All / Active / Needs approval / Completed / Failed / Cancelled or rejected. Toggle buttons use `aria-pressed`, each mapped to API statuses.
- Each row shows the current step and agent from `current_step` only.
- "Load older runs" pages with `before`. Polling every 3 s while a run is active, 10 s while one is waiting, otherwise off.
- Skeleton, empty, error + Retry states.

**`/workflows/[key]`**:
- Linear pipeline: an ordered list with a connector line; no branches or DAG.
- Each step shows its agent (linked to `/agents/{key}`) and chips for approval gate, retries ×N, continues on error / stops on error, each with a full sr-only sentence.
- Definition KeyValue card.
- "Runs of this workflow": `GET /runs` has no workflow filter, so it pages 100 runs and filters client-side. The page says so explicitly ("Among the N most recent runs…").
- Unknown key → not-found state; the route param is decoded safely.

**`/runs/[id]`**: the route keeps data, polling and actions exactly as before; the layout moved to `features/runs/RunView.tsx`.
- Breadcrumb: Workflows / workflow / Run.
- KeyValue meta: Project, Started, Duration, Progress, Provider, Run ID.
- The timeline (`RunTimeline`; props compatible, plus optional `workflow`) uses the new `stepOutcome()`. States are distinct by label, tone and marker shape: succeeded/approved filled check, skipped dashed hollow, failed filled ×, "Failed · continued" (only when the definition says `on_error: continue` and the run moved on), awaiting approval, interrupted hollow red alert, running, "Not run" vs "Not reached" (run ended).
- Each step also shows its agent link, timestamps and durations, attempts with "(up to N)" from `max_retries`, and a one-line note.
- The step detail panel (inputs/output; error is always visible) is a disclosure button; Esc closes it.
- Event log lines wrap and show the level in text. Approve, reject, cancel, retry and run again behave as before.

**13 px overflow at 375 px, root cause confirmed:**
- The old breadcrumb carried the project name. With your audit name (one 48-char token) it measured 331/328 px in my harness; T4's `Breadcrumbs` items can't shrink or wrap.
- Fix: the project name moved out of the breadcrumb into a `wrap-anywhere` field (with `title`). Long crumb labels are shortened by `crumbLabel()`.
- Other latent overflows also fixed: grid/flex children without `min-w-0`; unbroken tokens in task, inputs/outputs, errors, approval comments and event lines; and step titles squeezed by the `flex-1` 0% basis (now `flex-[1_1_12rem]`).
- Verified with a temporary headless-Edge harness: pages rendered with the dev server's compiled CSS, measured in true-width iframes at 375/768/1024/1440, using your audit data plus stress data.
- Result: new run page, `/workflows` and pipeline pages had 0 page overflow and 0 inner overflow at all four widths. The old page with stress data overflowed by up to 901 px.
- The harness was not real authenticated pages, so your §6 browser audit is still needed. The harness was deleted.

**Files:**
- New: `app/(app)/workflows/page.tsx`, `app/(app)/workflows/[key]/page.tsx`, `features/workflows/components.tsx`, `features/workflows/useRunFeed.ts`, `features/runs/RunView.tsx`, `lib/workflows.ts`, `tests/workflows.test.ts`, `tests/workflow-components.test.tsx`, `tests/run-view.test.tsx`.
- Modified: `app/(app)/runs/[id]/page.tsx`, `features/runs/components.tsx` (timeline, event and approval-history wrapping; `RunList`/`StartRunForm` props unchanged), `features/runs/api.ts` (+`feed`), `lib/runs.ts` (additive: `stepOutcome`, `stepProgressText`).
- No shared or frozen files touched; no dependencies added.

**Checks:** `tsc --noEmit` clean. vitest: 27 files / 325 tests pass (new: 29 tests in 3 files; existing run, polling and runs_qa tests unchanged and passing). The dev server compiles `/workflows`, `/workflows/{key}` and `/runs/{id}` (200). No commits, no DB tests.

**Known limits:** per-workflow run history is a client-side filter over the newest runs (no API filter). Workflow definitions show their current version, which may differ from the version a past run used (the timeline only uses definition data for on_error and retry limits, and says so when the definition is gone). `next build` was not run (lead's §8).

## 10. Questions / blockers (workers append)
