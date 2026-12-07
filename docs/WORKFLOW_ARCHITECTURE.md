# Workflow architecture

**Summary.** A workflow is data: an ordered tuple of steps, each naming an agent by key
(`forge_control/workflows/definition.py`). One engine, `WorkflowEngine`, runs every workflow sequentially. forge-api
runs workflows in three places, each with its own background worker and database tables:

| Executor (forge-api) | Workflows | Started by | Provider |
|---|---|---|---|
| `RunDispatcher` (`services/run_dispatcher.py`) | `feature_development`, `security_review` (the run catalog) | `POST /projects/{id}/runs` | server default only |
| `EngineeringWorker` (`services/engineering_worker.py`) | `engineering_plan`, `engineering_patch`, `engineering_review` | engineering task plan/patch/review requests | server default or a per-job selection |
| `AnalysisWorker` (`services/analysis_worker.py`) | `repository_intelligence` | repository analysis requests | server default (only for the optional narrative) |

The Phase 5 task graph (`forge_control/taskgraph/`) is a separate, dependency-aware runner. It is tested but **not
integrated** into forge-api or forge-ui.

For the agents themselves see [AGENT_ARCHITECTURE.md](AGENT_ARCHITECTURE.md).

## 1. Workflow definitions

### `StepDef` and `WorkflowDefinition` (`workflows/definition.py`)

| `StepDef` field | Meaning |
|---|---|
| `key`, `agent_key`, `title` | Step identity and the agent that runs it (keys are validated slugs) |
| `requires_approval` | The engine pauses after this step until a person approves |
| `on_error` | `fail` (default: stop the run) or `continue` |
| `granted_permissions` | Tool permissions the step grants (least privilege; checked when tools are scoped) |
| `params` | Static parameters, frozen (`MappingProxyType`) so one run cannot mutate a shared definition |
| `max_retries` | Extra attempts after a FAILED attempt, 0–3 |

`WorkflowDefinition` (`key`, `name`, `description`, `steps`, `version`) needs at least one step and unique step keys.
`WorkflowRegistry` holds definitions by key.

### Built-in definitions

| Key | Defined in | Steps (`key` → agent) | Registered in |
|---|---|---|---|
| `feature_development` | `workflows/builtin.py` | `requirements`→project_manager, `architecture`→architect (`repo:read`), `implementation`→developer (`repo:read`, `max_retries=1`), `testing`→tester (`exec:sandboxed`, continue), `review`→reviewer (**approval**) | default registries (run catalog) |
| `security_review` | `workflows/builtin.py` | `audit`→security_auditor (`repo:read`), `review`→reviewer (**approval**) | default registries (run catalog) |
| `repository_intelligence` | `intelligence/workflow.py` | `explore`, `architecture`, `dependencies` (`max_findings=600`), `code`, `tests`, `docs`; all `repo:read`, all continue | intelligence registries only |
| `engineering_plan` | `engineering/workflow.py` | `understand`, `decompose`, `context`, `plan` (fail fast), `plan_review` (continue); all `repo:read` | engineering registries only |
| `engineering_patch` | `engineering/workflow.py` | `patch`→patch_generator (`repo:read`, `patch:propose`), `code_review` (continue), `validation` (continue, **approval**); review steps `repo:read`, `patch:read` | engineering registries only |
| `engineering_review` | `engineering/workflow.py` | `code_review`, `validation` (**approval**) for a person-edited revision | engineering registries only |

The intelligence and engineering workflows are deliberately kept out of the run catalog because they need tools that
forge-api binds to one authorized snapshot or proposal.

### Model-backed engineering variants

`plan_workflow(use_llm)` and `patch_workflow(use_llm)` (`engineering/workflow.py`) choose the variant from
`FORGE_ENGINEERING_USE_LLM`:

| | `use_llm=False` | `use_llm=True` (`_model_backed`) |
|---|---|---|
| `engineering_plan` | exactly `ENGINEERING_PLAN_WORKFLOW` | every step gets `params["use_llm"]=True`; `architecture` step (architecture_analyst, continue) inserted before `plan` |
| `engineering_patch` | `patch` step gets `use_llm=False` (labelled placeholder generator) | every step gets `use_llm=True`; `security_audit` step (security_auditor, continue, no permissions) inserted before `validation` |

The keys stay the same and the human approval gate at `validation` is unchanged. The `security_audit` step reads the
bounded `diff_excerpt` the `code_review` step publishes when `use_llm` is on. This is a sequential hand-off of data
through `previous`, not a conversation between agents.

## 2. Workflow runs (`RunDispatcher`)

### Creating a run (`services/runs.py: start_run`)

1. Editor role on the project; the workflow key must be registered; the project row is locked and must be `active`.
2. `run_quotas.admit` (admission quotas).
3. A `WorkflowRun` (`status="queued"`, `provider`/`provider_simulated` from the server default selection) and one
   `StepRun` per step are inserted; a `RunEvent` and an audit record (`run.start`) are written.
4. `dispatcher.submit()` wakes a worker.

### Executing a run (`services/run_dispatcher.py`)

- **Queue = database.** Workers claim the next queued run under the `SCHEDULER` advisory lock with a conditional
  `queued → running` update. Fair scheduling picks the workspace with the fewest running runs and skips workspaces
  at `max_running_per_workspace` and archived projects.
- `_execute` rebuilds `previous` from persisted `StepRun` rows (`succeeded`, `approved`, `skipped`, `failed`), refuses
  to run if the workflow is no longer registered or its step keys changed, builds an `ExecutionContext` with the server
  provider, the decision engine and a `DisabledRunner`, classifies the task once, then calls
  `engine.run(..., start_index=current_step_index, previous=previous)`.
- `DbRunHooks` commit every step transition (`running` with the input snapshot, then
  `succeeded`/`skipped`/`failed`/`awaiting_approval`) and update `current_step_index`.
- `DbEventSink` caps events per run (`max_events_per_run`, default 5,000); lifecycle events are always written.
- A crash in `_execute` marks the run `failed` with `Internal error: <Type>` only.
- **Startup recovery**: runs left `running` become `failed` (or `cancelled` if a cancel had been requested) with step
  status `interrupted`; `queued` runs are picked up again.

### Run actions (`api/routes/runs.py`, editor or owner)

| Route | Precondition | Effect |
|---|---|---|
| `POST /runs/{id}/approve` `{step_key, comment}` | run `waiting_for_approval`, step `awaiting_approval`, project active | `Approval` row; step `approved`; run `queued` (re-admitted against quotas) or `completed` if it was the last step |
| `POST /runs/{id}/reject` `{step_key, comment}` | same, archived allowed | step `rejected`; run `rejected`; pending steps `cancelled` |
| `POST /runs/{id}/cancel` | not terminal | `running`: sets `cancel_requested` (the current agent call finishes; the engine stops before the next step or after the last); otherwise immediately `cancelled` |
| `POST /runs/{id}/retry` | run `failed`, `retry_count < FORGE_MAX_RUN_RETRIES` (default 3), workflow unchanged, project active | steps from `current_step_index` reset to `pending`, earlier results kept; run `queued` |

Rejected and cancelled runs cannot be retried. Details: [approval-workflow.md](approval-workflow.md).

### Run lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued: start_run
    queued --> running: worker claims (conditional update)
    queued --> cancelled: cancel
    running --> waiting_for_approval: step with requires_approval finished
    running --> completed: last step done
    running --> failed: step FAILED with on_error=fail / crash / restart while running
    running --> cancelled: cancel_requested seen before a step or after the last
    waiting_for_approval --> queued: approve (more steps left)
    waiting_for_approval --> completed: approve (no steps left)
    waiting_for_approval --> rejected: reject
    waiting_for_approval --> cancelled: cancel
    failed --> queued: retry (resumes at current_step_index)
    completed --> [*]
    rejected --> [*]
    cancelled --> [*]
```

A run that reaches `waiting_for_approval` while `cancel_requested` is set ends `cancelled` instead. A `completed`
transition is conditional: if a cancel was requested during the final step, the run ends `cancelled` and keeps the
step outputs.

## 3. Engineering jobs (`EngineeringWorker`)

Engineering work is organised as tasks with plan and patch versions (see
[engineering-execution.md](engineering-execution.md)). Each plan, patch or review request queues an
`EngineeringJob` (`kind` = `plan`/`patch`/`review`; statuses `queued`, `running`, `completed`, `failed`).

Per job, `EngineeringWorker.process`:

1. Loads the job's completed snapshot and the task (fails if either is gone or the task is cancelled).
2. Resolves the provider: `job.steps["_selection"]` through the provider pool, else the server default
   (`_provider_for`).
3. Binds tools to this job only: `RepoSnapshotTool(BoundedSnapshotAccess(...))`; for patch/review a fresh or
   reconstructed `ProposalWorkspace` behind `ProposalStore`/`ProposalReader`. Builds registries with
   `build_engineering_registries`.
4. Runs `plan_workflow(use_llm)`, `patch_workflow(use_llm)` or `ENGINEERING_REVIEW_WORKFLOW` with a `DisabledRunner`.
   Patch and review jobs are seeded with a `planned` result holding the stored understanding and plan.
5. Stores everything in one transaction after locking the job and task. If the task changed or was cancelled while
   the job ran, results are discarded (`DISCARDED`).

The engine stops at `validation` (`requires_approval`). The job is then `completed`, and the task waits for a person
to approve or reject through `POST /engineering-tasks/{id}/approve|reject`. Nothing is applied by these workflows.
See [approval-workflow.md](approval-workflow.md) and [patch-application.md](patch-application.md).

### Engineering job state machine

```mermaid
stateDiagram-v2
    [*] --> queued: request plan / patch / review
    queued --> running: worker claims (FOR UPDATE SKIP LOCKED)
    running --> completed: results stored (stage "Completed")
    running --> failed_generic: JobFailed / crash / task changed / restart
    running --> failed_awaiting_provider: step failed because of the model (error_kind)
    failed_generic --> queued: retry (full re-run)
    failed_awaiting_provider --> queued: retry, optional new provider (resume at failed step if checkpoint valid)
    completed --> [*]

    state "failed (stage Failed / interrupted)" as failed_generic
    state "failed (stage awaiting_provider, _checkpoint stored)" as failed_awaiting_provider
```

`retry_job` (`services/engineering.py`) only accepts the most recent failed job of the task, no other active job, and
`attempts < FORGE_ENGINEERING_MAX_JOB_ATTEMPTS` (default 3). It also applies the hourly request limit and the
workspace capacity check.

## 4. Checkpoint and resume

### `forge_control/checkpoint.py`

- `serialize_result(StepResult)` → `{"v": 1, "status", "summary", "data", "error", "simulated"}` (JSON deep copy;
  raises `ValueError` if `data` is not JSON-serialisable, including NaN).
- `deserialize_result(payload)` validates strictly: exact key set, version 1, valid status, correct types. Anything
  else raises `ValueError`.

### Engineering worker usage

| Function | Role |
|---|---|
| `_Hooks.step_finished` | Records the first FAILED step whose trace has `error_kind`; `cancel_requested()` then returns `True` so the engine stops |
| `_paused` | Builds `{"failed_step", "error_kind", "provider", "model", "error", "completed": {...}, "proposal": {...}, "resumable"}`; `resumable` only if ≤ `MAX_CHECKPOINT_BYTES` (2,000,000) |
| `_pause` | Job `failed`, stage `awaiting_provider`, `steps["_checkpoint"]` with `task_version`; task event `job_paused` |
| `retry_job` (API) | Keeps the checkpoint only if `resumable`, `task_version` equals the task's current version, and `completed` is non-empty; otherwise drops it (full re-run). Sets or clears `_selection` |
| `_resume_point` | Deserializes `completed`, finds the index of `failed_step`, calls `_validate_resume`; on any error logs a warning and returns `(0, {})` (run from the start) |
| `_validate_resume` | `start ≥ 1`; checkpoint keys equal exactly the steps before `start`; each succeeded/skipped, or failed with `on_error="continue"` |
| `_proposal_from_json` | Patch jobs: restores the proposal workspace snapshot (originals re-read from the snapshot) when the run really resumes |

The resumed run calls `engine.run(workflow, ..., start_index=start, previous=seed + resumed)`, so completed steps never
re-run. Workflow runs use a different resume: they restart at `current_step_index` from persisted `StepRun` rows
(approval and retry), without the checkpoint codec.

## 5. Phase 5 task graph (`forge_control/taskgraph/`), not integrated

The package docstring says it builds on the existing contracts and is "Not yet wired into forge-api". No file in
`forge-api/app` or `forge-ui` imports it. It is covered by `forge-control/tests/test_taskgraph.py`.

| Module | Contents |
|---|---|
| `model.py` | `TaskNode` (`id`, `agent`, `depends_on`, `inputs`, declared `outputs`, `RetryPolicy`), immutable `TaskGraph` validated at construction (duplicate ids, unknown or self dependencies, cycles, caps: 64 nodes, 16 dependencies, 32 outputs, 16,000-byte inputs, max 5 attempts, timeout ≤900 s) |
| `scheduler.py` | Pure, deterministic scheduling: Kahn's algorithm with ties broken by declaration order; `next_batch` up to `limit` ready nodes (max concurrency 8) |
| `runner.py` | `GraphRunner(agents, max_concurrency=1, fail_fast=False)`: dispatches each node through `AgentRegistry.create`, reusing `BoundedEventSink` and `validate_step_result`; dependents see only declared outputs (each edge ≤32,000 bytes); per-attempt timeout via a daemon thread whose late result is discarded; failures block dependents |
| `diagnosis.py` | Failure kinds `model`, `timeout`, `validation`, `dependency`, `internal`, with a retryable flag; reasons from fixed templates |
| `state.py` | `GraphState` and a JSON checkpoint bound to the graph digest; `load_checkpoint` rejects tampered/stale/inconsistent state; resume re-runs only non-succeeded nodes |
| `repair.py` | `propose_repairs` (pure) suggests `rerun`, `raise_attempts`, `raise_timeout` or `manual`; `apply_repair` requires a matching `RepairApproval` (proposal id + digest, graph, approver). Nothing in the package calls `apply_repair` |

Because it is not wired in, no API route, worker, database table or UI uses task graphs today.

## 6. Limitations

- One sequential engine; no parallel steps in any integrated workflow.
- Workflow runs cannot choose a provider; they record and use the server default.
- The run catalog exposes only `feature_development` and `security_review`; the engineering and intelligence
  workflows run only through their own APIs.
- Workers are threads in one API process; restart recovery marks in-flight work failed or interrupted.
- Engineering pause/resume covers model failures only; other failures fail the job and a retry re-runs it from the
  start.
- No workflow executes code (`DisabledRunner` everywhere).

## Related docs

- [AGENT_ARCHITECTURE.md](AGENT_ARCHITECTURE.md): agents, engine internals, error handling
- [AI_PROVIDER_ARCHITECTURE.md](AI_PROVIDER_ARCHITECTURE.md): provider selection and switching
- [approval-workflow.md](approval-workflow.md): approval states and rules
- [engineering-execution.md](engineering-execution.md): engineering API and data model
- [execution-engine.md](execution-engine.md), [sandbox-architecture.md](sandbox-architecture.md): execution boundary
- [extending.md](extending.md): adding workflows
