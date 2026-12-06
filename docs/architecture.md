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
| `RepoReader` / `RepositorySnapshotReader` | `DbSnapshotReader`: read-only view of an ingested snapshot (Phase 4; wired into runs in Phase 5) |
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

1. `POST /api/v1/projects/{id}/runs`: the API checks the session and editor membership, locks the project,
   passes the active-run quotas (`app/services/run_quotas.py`: project, workspace, user, global, under an
   advisory lock), then creates the run and its `step_runs` as `queued`/`pending`, audits `run.start` and
   wakes the in-process `RunDispatcher`.
2. The database is the queue. A dispatcher worker claims the fairest queued run atomically (under the
   scheduler advisory lock: the workspace with the fewest runs executing first, oldest first, never more than
   `FORGE_MAX_RUNNING_RUNS_PER_WORKSPACE` per workspace, never an archived project's run;
   `UPDATE … WHERE status='queued'`), builds an
   `ExecutionContext` (event sink, provider, decision engine, runner), classifies the task once and
   calls the forge-control `WorkflowEngine` from `current_step_index`, passing earlier step results.
3. The engine runs steps in order. Each step's input and output are validated, tools are limited to the
   agent's permissions, and failed steps retry when the step allows it. Cancellation is checked
   between steps and after the last one; finishing a run is also conditional on `cancel_requested`.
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

`completed`, `rejected` and `cancelled` are final. `failed` is final unless an editor retries it, at most
`FORGE_MAX_RUN_RETRIES` times. Rejected and cancelled runs are human decisions and are never retried; start a
new run instead. Archiving a project cancels its queued runs and stops its running runs. The full
status × action matrix is in [operations.md](operations.md#workflow-run-states).

### Restart recovery

On startup, before any worker exists, the dispatcher's `recover()` marks every run still `running` as
`failed` (or `cancelled`, if cancellation had been requested) and marks its in-flight step `interrupted`,
logging why. Queued runs simply stay in the database queue and are claimed again. Interrupted runs are
visible in the UI and can be retried; work is never silently resumed mid-step.

### Limitation: single API process (POC)

Run workers are threads inside the FastAPI process; the queue is the database. Run exactly one API process.
With several, each would run recovery at startup and could mark another process's live runs as failed.
Worker leases (heartbeats) instead of startup recovery are future work.

### Later (Phase 5+)

Agents read repository snapshots through the read-only `repo_snapshot` tool (Phase 5, repository intelligence); later, approved change sets are applied to a new branch
through the GitHub API (requires a separately approved write permission) and audited.

## GitHub integration and repository snapshots (Phase 4)

forge-api owns GitHub authentication, authorization, repository metadata, persistence and ingestion;
forge-control owns the read-only snapshot contracts (`forge_control/repository.py`) and the shared path
policy; forge-ui only presents. Connections belong to workspaces, a linked repository to a project, snapshots
to the linked repository. The ingestion worker uses the same database-queue pattern as runs. Details,
security properties and the data model: [github-integration.md](github-integration.md).

## Repository intelligence (Phase 5)

`forge_control.intelligence` holds the analysis logic and depends only on forge-control contracts and the
`RepositorySnapshotReader` protocol:
- `BoundedSnapshotAccess` gives a budgeted, redacting, path-normalising read view;
- the `repo_snapshot` tool (`repo:read`) exposes that view to agents;
- the static analyzers, the six agents and the `repository_intelligence` workflow build on it;
- the evidence model and its verification check what the agents return.

forge-api adds:
- the persistence (`repository_analyses`, `analysis_findings`, `analysis_evidence`; migration 0008);
- a DB-backed `DbSnapshotReader` with keyset listing;
- the `AnalysisWorker`, the same database-queue pattern as ingestion and runs;
- membership-joined endpoints.

forge-ui presents findings and links evidence to snapshot lines. The workflow runs on the existing
`WorkflowEngine` with per-step permission grants. Nothing from a repository is executed. Details:
[repository-intelligence.md](repository-intelligence.md), [agent-capabilities.md](agent-capabilities.md),
[evidence-model.md](evidence-model.md), [security.md](security.md).

## Engineering execution (Phase 6)

`forge_control.engineering` turns a request into a plan and a proposed patch on the existing `WorkflowEngine`. It contains:
- task understanding;
- decomposition and the implementation planner;
- the proposal store and diffs;
- code review and static validation.

It runs three workflows (`engineering_plan`, `engineering_patch`, `engineering_review`) with eight agents and least-privilege tools:
- `repo_snapshot` (`repo:read`) for every step;
- `proposal_store` (`patch:propose`) for the patch step only;
- `proposal_reader` (`patch:read`) for review and validation.

forge-api adds:
- migration 0009 (tasks, jobs, plan versions, requirements, steps, patches, files, findings, validation, approvals, events);
- the `EngineeringWorker`, which uses the same database-queue pattern and stores results all-or-nothing, discarding them if the task changed meanwhile;
- membership-joined endpoints;
- versioned human approvals.

forge-ui adds the task pages. Patches are never applied and nothing is executed. Details are in
[engineering-execution.md](engineering-execution.md) and [execution-security.md](execution-security.md).

## Secure execution and patch application (Phase 7)

forge-control adds two pieces:
- `execution/sandbox.py`: execution policies, a provider interface, a disabled provider and a detection-only Docker provider;
- `engineering/application.py`: pure, verified apply and rollback on a copy-on-write overlay.

forge-api adds:
- migration 0010: working copies, overlay files, applications, applied files, rollbacks, jobs, logs, policies, environment detections;
- the `ExecutionWorker`, with fair claims, re-verification under locks, all-or-nothing writes, bounded and redacted logs, a timeout reaper and interrupted-job recovery;
- request correlation IDs;
- a tenant-scoped platform status endpoint.

Approval and application are separate requests. Approved patches are applied only to ForgeOS working copies, never to a repository or the host filesystem. Test execution is BLOCKED: no validated sandbox exists. Details are in
[execution-engine.md](execution-engine.md), [sandbox-architecture.md](sandbox-architecture.md) and
[execution-threat-model.md](execution-threat-model.md).

## Boundary enforcement

`scripts/check_boundaries.py` (run in tests and CI) statically rejects forbidden imports in
forge-control.
