# ForgeOS architecture

## Shape: modular monolith

Three modules with strict responsibilities and one-way dependencies. No microservices.

```
 Browser ──HTTP (same origin)──▶ forge-ui (Next.js) ──/api/* rewrite──▶ forge-api (FastAPI)
                                                                            │ imports
                                                                            ▼
                                                                   forge_control (pure Python)
```

- **forge-ui** renders. It never holds credentials and never makes access decisions.
- **forge-api** authenticates, authorizes (workspace membership), persists, integrates (GitHub),
  audits, and then calls forge-control with an `ExecutionContext` built from server-side adapters.
- **forge-control** orchestrates agents and workflows against abstract ports. It has no notion of
  users, sessions, HTTP or SQL.

## Ports and adapters

forge-control defines Protocols; forge-api implements them:

| Port (forge_control) | Adapter (forge-api) |
|---|---|
| `RepoReader` | GitHub-API-backed reader with size/count caps (later phase) |
| `EventSink` | `DbEventSink`: writes `run_events` rows (Phase 3) |
| `LLMProvider` | Provider factory: Mock (default, labelled `[MOCK]`) / Anthropic when a key is configured, else labelled mock fallback |
| `DecisionEngine` | Decision factory: rules (default) / mock / JEV adapter with timeout + rule fallback |
| `ExecutionRunner` | Disabled (default) / Static; Docker is unvalidated and not enabled |

## Extension points

All are strict keyed registries (`forge_control.registry.Registry`): agents, tools, workflows,
and (Phase 3) providers and decision engines. Duplicate keys are rejected unless `replace=True`.

## Workflow execution (Phase 3)

### Persistence

Migrations: `0002_workflow_runs` (tables below), `0003_step_inputs_retry_metadata` (step `input`,
run `retry_count` / `last_retried_at`; additive, nullable or defaulted) and `0004_run_paging_indexes`
(indexes for keyset paging of run history).

| Table | Holds |
|---|---|
| `workflow_runs` | Project, workflow key/version, task, status, `current_step_index`, decision, provider, `cancel_requested`, `retry_count`, `last_retried_at`, error, timestamps |
| `step_runs` | One row per workflow step: position, agent, status, attempts, `input` snapshot (params + which earlier steps it received), summary, structured output, error, timestamps |
| `run_events` | Append-only execution log (info/warning/error), optionally tied to a step |
| `approvals` | Who approved/rejected which step, when, and why |

### Flow

1. `POST /api/v1/projects/{id}/runs`: the API checks the session and editor membership, then creates
   the run and its `step_runs` as `queued`/`pending`, audits `run.start` and submits the run to the
   in-process `RunDispatcher`.
2. A dispatcher worker claims the run atomically (`UPDATE … WHERE status='queued'`), builds an
   `ExecutionContext` (event sink, provider, decision engine, runner), classifies the task once and
   calls the forge-control `WorkflowEngine` from `current_step_index`, passing earlier step results.
3. The engine runs steps in order. Each step's input and output are validated, tools are limited to the
   agent's permissions, and failed steps retry when the step allows it. Cancellation is checked
   between steps.
4. A `requires_approval` step pauses the run (`waiting_for_approval`). An editor approves, which
   re-queues the run at the next step, or rejects, which needs a comment and ends the run as `rejected`.
   Agents can never request or grant approval. If a cancel arrives while that step's agent is
   running, the run ends `cancelled` instead of pausing.

### Lifecycle

```
queued → running → waiting_for_approval → (approve) queued … → completed
                 ↘ completed | failed | cancelled      ↘ (reject) rejected | (cancel) cancelled
failed → (retry) queued      # resumes at the failed step; earlier results/approvals kept
```

`completed`, `rejected` and `cancelled` are final. `failed` is final unless an editor retries it.
Rejected and cancelled runs are human decisions and are never retried; start a new run instead.

### Restart recovery

On startup the dispatcher's `recover()` marks every run still `running` as `failed` and marks its
in-flight step `interrupted`, logging why. It then re-submits every `queued` run. Interrupted runs are
visible in the UI and can be retried; work is never silently resumed mid-step.

### Limitation: single API process (POC)

The dispatcher is a thread pool inside the FastAPI process. Run exactly one API process. With several,
each would run recovery at startup and could mark another process's live runs as failed. Moving to a
separate worker with a durable queue and leases is future work.

### Later (Phase 4)

On approval, the API applies a change set to a new branch through the GitHub API and audits it.

## Boundary enforcement

`scripts/check_boundaries.py` (run in tests and CI) statically rejects forbidden imports in
forge-control.
