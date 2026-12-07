# Agent architecture

**Summary.** A ForgeOS agent is a Python class in `forge-control` that implements one method,
`run(ctx, inputs) -> StepResult`. Agents are registered by key in an `AgentRegistry` and are run one step at a time by
the `WorkflowEngine`. They do not call or import each other. The only way one agent's output reaches another is that
the engine passes the results of earlier steps (`StepInputs.previous`) to later steps: a **sequential hand-off**, not
agent-to-agent messaging. There are 20 registered agents in four families (built-in prompted agents, a security
auditor, repository-intelligence agents, engineering agents). The App Builder "agent" is a separate staged pipeline,
not a registered `Agent` (see [APP_BUILDER.md](APP_BUILDER.md)).

Sources: `forge_control/agents/`, `forge_control/registry/bootstrap.py`, `forge_control/intelligence/agents.py`,
`forge_control/engineering/agents.py`, `forge_control/workflows/engine.py`, `forge_control/contracts.py`,
`forge-api/app/services/catalog.py`, `forge-api/app/services/engineering_worker.py`.

## 1. Building blocks

| Type | File | Role |
|---|---|---|
| `AgentSpec` | `agents/base.py` | Frozen metadata: `key`, `name`, `description`, `capabilities` (labels), `required_tools` (tool keys), `version` |
| `Agent` | `agents/base.py` | Abstract base; subclasses set `spec` and implement `run(ctx, inputs)` |
| `PromptedAgent` | `agents/prompted.py` | Base for agents whose result **is** one structured model call (`instructions`, `output_schema`) |
| `IntelligenceAgent` | `intelligence/agents.py` | Base for deterministic, evidence-backed repository analysis over the `repo_snapshot` tool |
| `EngineeringAgent` | `engineering/agents.py` | Base for deterministic engineering steps over the `repo_snapshot` tool (plus proposal tools for some) |
| `AgentRegistry` | `agents/registry.py` | Registers agent **classes** (not instances); `create(key)` makes a fresh instance per step |
| `ExecutionContext` | `contracts.py` | What an agent receives about the run (see section 4) |
| `StepInputs` / `StepResult` | `contracts.py` | Step input (`step_key`, `previous`, `params`) and output (`status`, `summary`, `data`, `error`, `simulated`) |

Registry keys are validated lowercase slugs (`registry/base.py`, regex `^[a-z][a-z0-9_.-]{1,63}$`). Registering a key
twice raises `DuplicateKeyError` unless `replace=True`.

### Where agents are registered

| Registry builder | Agents | Used by |
|---|---|---|
| `build_default_registries()` (`registry/bootstrap.py`) | all 20: `BUILTIN_AGENTS`, `SecurityAuditorAgent`, `INTELLIGENCE_AGENTS`, `ENGINEERING_AGENTS` | forge-api `app.state.registries`: the catalog API (`GET /agents`, `GET /workflows`) and the `RunDispatcher` |
| `build_intelligence_registries()` (`intelligence/workflow.py`) | the 6 intelligence agents | forge-api `AnalysisWorker` |
| `build_engineering_registries()` (`engineering/workflow.py`) | the 8 engineering agents + `ArchitectureAnalystAgent` + `SecurityAuditorAgent` | forge-api `EngineeringWorker` (one registry per job, with tools bound to that job) |

`Registries.validate()` fails at construction if an agent requires an unregistered tool or a workflow names an
unregistered agent.

## 2. AI mode

`ai_mode(agent_cls)` in `agents/reasoning.py` classifies how an agent uses the model gateway; the catalog API returns
it as `AgentOut.ai_mode`.

| AI mode | Rule in code | Meaning |
|---|---|---|
| `model` | `AI_MODE = "model"` declared, or subclass of `PromptedAgent` | The step result is a model call's validated output |
| `model_reasoning` | spec key is in `PROFILES` | Deterministic result; when the step has `params["use_llm"]`, one extra model call adds a validated `data["reasoning"]` trace. The deterministic result is never replaced |
| `runner` | anything else | Never calls a model (only the tester) |

## 3. Agent responsibility table

"Inputs" means what the agent reads besides `ctx.task`. "Tools" means `AgentSpec.required_tools`; the engine gives an
agent only those tools, and only if the step grants their permissions.

### 3.1 Built-in agents (`agents/builtin.py`) and the security auditor (`agents/examples/security_auditor.py`)

| Key | Name | Responsibility | Inputs | Outputs (`StepResult.data`) | AI mode | Tools | Used by workflow |
|---|---|---|---|---|---|---|---|
| `project_manager` | Project Manager | Breaks the task into requirements with acceptance criteria | task; `previous` results (via `handoff()`, each capped at 4,000 chars) | `goal`, `requirements`, `open_questions` + `provider`, `model`, `simulated`, `trace` | model | none | `feature_development` (step `requirements`) |
| `architect` | Architect | Proposes an implementation plan | as above, plus up to 300 file paths from `ctx.repo` when present | `approach`, `files_to_change`, `risks`, `test_strategy` + metadata | model | none | `feature_development` (`architecture`) |
| `developer` | Developer | Proposes code changes as text; never applies them | task; `previous` | `summary`, `proposed_changes`, `notes` + metadata | model | none | `feature_development` (`implementation`, `max_retries=1`) |
| `tester` | Tester | Sends an `ExecutionRequest` (`params["command"]`, default `pytest -q`; files from earlier `data["files"]`) to `ctx.runner` and reports the outcome | `previous` `data["files"]`, `params["command"]` | `mode`, `executed_code`, `exit_code`, `stdout`, `stderr` (last 4,000 chars), `files_checked` | runner | none (uses `ctx.runner`) | `feature_development` (`testing`, `on_error="continue"`) |
| `reviewer` | Reviewer | Reviews proposed changes; verdict and findings | task; `previous` | `verdict`, `findings`, `suggestions` + metadata | model | none | `feature_development` and `security_review` (step `review`, `requires_approval=True`) |
| `security_auditor` | Security Auditor | Audits proposed changes for injection, authz gaps, secrets, unsafe execution | task; `previous`; the first `data["diff_excerpt"]` found in `previous` (max 12,000 chars) | `risk_summary`, `findings`, `fixes` + metadata | model | none | `security_review` (`audit`); model-backed `engineering_patch` (`security_audit`) |

In the app the `RunDispatcher` always passes a `DisabledRunner`, so the tester returns `skipped` with
`executed_code=False` ("Execution is disabled; no code was run.").

### 3.2 Repository-intelligence agents (`intelligence/agents.py`)

All six extend `IntelligenceAgent`, require the `repo_snapshot` tool (`repo:read`), and return
`{"agent", "findings": [...], "truncated_findings", ...}` (findings capped by `params["max_findings"]`, default 200,
max 1000). Details: [agent-capabilities.md](agent-capabilities.md).

| Key | Name | Responsibility | AI mode | Used by workflow |
|---|---|---|---|---|
| `repository_explorer` | Repository Explorer | Structure, languages, frameworks, configuration, important files; also returns `overview` | model_reasoning | `repository_intelligence` (`explore`) |
| `architecture_analyst` | Architecture Analyst | Entry points, API routes, data models, module relationships, data-flow hypotheses | model_reasoning | `repository_intelligence` (`architecture`); model-backed `engineering_plan` (`architecture`) |
| `dependency_analyst` | Dependency Analyst | Manifests, versions, lockfiles, version-spec risks (no CVE data) | model_reasoning | `repository_intelligence` (`dependencies`) |
| `code_understanding` | Code Understanding | Classes, functions, imports, interfaces of the most relevant files | model_reasoning | `repository_intelligence` (`code`) |
| `test_analyst` | Test Analyst | Tests, tested modules, apparent gaps (no coverage data) | model_reasoning | `repository_intelligence` (`tests`) |
| `documentation_analyst` | Documentation Analyst | READMEs, architecture docs, setup guides | model_reasoning | `repository_intelligence` (`docs`) |

The `AnalysisWorker` runs `INTELLIGENCE_WORKFLOW` without `use_llm` in any step's params, so these agents make no model
call there. The optional AI overview of an analysis is a separate call (`intelligence/narrative.py`,
`FORGE_INTELLIGENCE_USE_LLM`), not an agent step. `architecture_analyst` does make a reasoning call when it runs inside
the model-backed engineering plan workflow.

### 3.3 Engineering agents (`engineering/agents.py`)

All eight extend `EngineeringAgent` (require `repo_snapshot`). Earlier results are read with `plan_inputs()` (from
this run's `understand`/`plan` steps, or from a seeded `planned` result for patch and review jobs). Details:
[task-planning.md](task-planning.md), [patch-generation.md](patch-generation.md), [code-review.md](code-review.md).

| Key | Name | Responsibility | Inputs | Outputs (`data`) | AI mode | Tools | Used by workflow |
|---|---|---|---|---|---|---|---|
| `task_understanding` | Task Understanding | Objectives, requirements, constraints, acceptance criteria, risks, questions, relevant files | task, snapshot | `understanding` | model_reasoning | `repo_snapshot` | `engineering_plan` (`understand`) |
| `requirement_decomposition` | Requirement Decomposition | Ordered implementation units with dependencies and completion criteria | `understanding` | `decomposition` | model_reasoning | `repo_snapshot` | `engineering_plan` (`decompose`) |
| `context_retrieval` | Repository Context | Reads target files (bounded, redacted), records symbols and related tests | `previous["decompose"]` | `context` | model_reasoning | `repo_snapshot` | `engineering_plan` (`context`) |
| `implementation_planner` | Implementation Planner | File-level changes with reasons, risks, tests, evidence | understanding, decomposition, context | `plan` (with `units`, `snapshot`) | model_reasoning | `repo_snapshot` | `engineering_plan` (`plan`) |
| `plan_reviewer` | Plan Reviewer | Uncovered requirements, missing tests, risks | understanding, decomposition, plan | `plan_review` | model_reasoning | `repo_snapshot` | `engineering_plan` (`plan_review`, `on_error="continue"`) |
| `patch_generator` | Patch Generator | Proposed change set (unified diffs) for planned files; never applies it | understanding, plan; `ctx.provider` when `params["use_llm"]` | `patch` (generator, files, rejected, digest), `simulated`, `trace` when AI was used | model (`AI_MODE`) | `repo_snapshot`, `proposal_store` | `engineering_patch` (`patch`) |
| `code_reviewer` | Code Reviewer | Reviews the diff: requirements, security, tenant isolation, authz, errors, tests | plan, understanding, proposal (read-only) | `review`, `counts`; with `use_llm` also `diff_excerpt` (redacted, ≤12,000 chars), `diff_truncated` | model_reasoning | `repo_snapshot`, `proposal_reader` | `engineering_patch`, `engineering_review` (`code_review`) |
| `validation_planner` | Validation | Static validation (integrity, paths, syntax), test discovery, test plan; never executes code | proposal, snapshot, `ctx.runner` | `validation` | model_reasoning | `repo_snapshot`, `proposal_reader` | `engineering_patch`, `engineering_review` (`validation`, `requires_approval=True`) |

When `FORGE_ENGINEERING_USE_LLM` is off, `patch_generator` produces the labelled placeholder (no model call) and the
other agents run deterministically only.

## 4. How an agent receives a task

The caller (a forge-api worker) builds an `ExecutionContext` (`contracts.py`):

| Field | Content |
|---|---|
| `run_id`, `project_id` | Identifiers (the engineering worker passes the job id and an empty project id) |
| `task` | The developer task text (the engine refuses empty or >10,000 chars) |
| `events` | `EventSink` (forge-api's DB sink or an in-memory sink); wrapped per step in `BoundedEventSink` |
| `provider` | The `LLMProvider` for this run (see [AI_PROVIDER_ARCHITECTURE.md](AI_PROVIDER_ARCHITECTURE.md)) |
| `decisions` | `DecisionEngine` used only for advisory classification |
| `tools` | Full `ToolRegistry`; the engine replaces it per step with a scoped registry |
| `runner` | `ExecutionRunner`; forge-api always passes `DisabledRunner` |
| `repo` | Optional `RepoReader` (not set by the `RunDispatcher`) |

The context carries no user identity, session or credential; forge-api has already authorized the caller.

Per step, the engine builds `StepInputs(step_key, previous, params)`. `previous` holds deep copies of all earlier
results (read-only mapping), `params` a deep copy of `StepDef.params`. Prompted agents see earlier results through
`handoff()` (`agents/prompted.py`), which strips provider metadata and bulky fields and reduces a successful
`reasoning` trace to its `output` (as `ai_reasoning`).

## 5. Execution lifecycle (`WorkflowEngine`, `workflows/engine.py`)

```mermaid
sequenceDiagram
    participant W as forge-api worker
    participant E as WorkflowEngine
    participant H as RunHooks
    participant A as Agent (fresh instance)
    W->>E: classify(definition, ctx)  (RunDispatcher only)
    W->>E: run(definition, ctx, hooks, start_index, previous)
    loop each step from start_index
        E->>H: cancel_requested()?
        E->>E: execute_step: create agent, scope tools, BoundedEventSink, copy inputs
        loop attempt 1 .. max_retries+1
            E->>H: step_started(step, attempt)
            E->>A: run(step_ctx, inputs)
            A-->>E: StepResult (or exception)
            E->>E: validate_step_result
        end
        E->>H: step_finished(step, result, attempts)
        alt FAILED and on_error=fail
            E-->>W: EngineOutcome(failed)
        else requires_approval
            E-->>W: EngineOutcome(waiting_for_approval, next_index)
        end
    end
    E->>H: cancel_requested()? (once more after the last step)
    E-->>W: EngineOutcome(completed | cancelled)
```

- **`classify()`**: builds a `DecisionRequest` and calls `ctx.decisions.decide()`. Advisory only; any exception is
  logged as a warning and `None` is returned. Only the `RunDispatcher` calls it (once per run, stored in
  `workflow_runs.decision`).
- **`run()`**: refuses an empty/oversized task or invalid `start_index`. On resume with `previous`, every step before
  `start_index` must have a result, otherwise the run fails.
- **`execute_step()`**: `agents.create(step.agent_key)` and `ctx.tools.scoped(spec.required_tools,
  granted=step.granted_permissions)`. A `RegistryError` (unknown agent/tool, permission not granted) gives one
  FAILED result with no retry.
- **Retries**: up to `StepDef.max_retries` extra attempts (0–3) when the result is FAILED. Exceptions and invalid
  outputs also count as FAILED attempts.
- **Hooks** (`RunHooks` protocol): `step_started`, `step_finished`, `cancel_requested`. Hooks persist progress; the
  engine has no persistence of its own.
- **`BoundedEventSink`**: at most 200 agent events per step (all attempts), each at most 2,000 chars; unknown levels
  become `info`; agents can log only against their own step. After the cap, one warning, then events are dropped.
- **Output validation** (`validate_step_result`): must be a `StepResult`, status only `succeeded`/`failed`/`skipped`,
  string summary (truncated to 500 chars), `data` a JSON-serialisable dict ≤256,000 bytes. An agent cannot return
  `awaiting_approval`; pausing is decided only by the workflow definition.

## 6. Error handling

| Situation | What happens |
|---|---|
| Agent raises | Converted to `StepResult(FAILED, "<name> raised an error", error="<Type>: <msg>")` |
| Invalid agent output | `StepResult(FAILED, "Invalid agent output", error=<problem>)` and an error event |
| Provider error in a `PromptedAgent` | FAILED with `data["trace"]` containing `error_kind`, `retryable` |
| Model reasoning failure (`with_reasoning`) | The step becomes FAILED with `data["reasoning"]` (status `failed`, `error_kind`); the deterministic data is kept in `data` but the step is not reported as success |
| Patch generation model failure | `GenerationFailed` → FAILED with `data["trace"]` (`error_kind`) |
| Internal error in intelligence/engineering agents | Generic `Internal error (TypeName)`; repository text never appears in errors |
| Step FAILED, `on_error="fail"` | Run ends `failed` with `failed_step` |
| Step FAILED, `on_error="continue"` | Warning event; next step runs |

`error_kind` values come from `ProviderError.kind` (e.g. `rate_limit`, `timeout`, `auth`, `truncated`) or
`invalid_output`.

### Pause and resume on model failure (engineering jobs only)

In `forge-api/app/services/engineering_worker.py`, `_Hooks.step_finished` records the first FAILED step whose trace
has an `error_kind`. `_Hooks.cancel_requested()` then returns `True`, so the engine stops before the next step. This
applies to any step, including `on_error="continue"` steps. The worker then:

1. Builds a checkpoint (`_paused`): `failed_step`, `error_kind`, provider/model, the step's error, the serialized
   results of every earlier step (`forge_control.checkpoint.serialize_result`) and, for patch jobs, the proposal
   workspace as it was before the failed step. It is marked `resumable` only if serialization worked and it is
   ≤2,000,000 bytes.
2. Ends the job `failed` with stage `awaiting_provider` and stores the checkpoint in `job.steps["_checkpoint"]`.
3. On `POST /engineering-tasks/{id}/jobs/{job_id}/retry` (optionally with another provider), `_resume_point`
   deserializes the checkpoint and `_validate_resume` checks that it seeds exactly the steps before the failed one,
   each succeeded/skipped (or failed where `on_error="continue"`). The engine then resumes at the failed step, so
   completed steps are not re-run. An unreadable or inconsistent checkpoint means a full re-run.

Workflow runs (`RunDispatcher`) and App Builder builds do not use this mechanism. See
[WORKFLOW_ARCHITECTURE.md](WORKFLOW_ARCHITECTURE.md).

## 7. Limitations

- **No agent-to-agent communication.** Agents never call each other; later steps only read earlier results.
- **Strictly sequential workflows.** The `WorkflowEngine` runs one step at a time. The dependency-aware
  `taskgraph` runner (bounded concurrency) is a tested library that forge-api does not use.
- **Tools are narrow.** Only `repo_snapshot`, `proposal_store` and `proposal_reader` are registered. Built-in prompted
  agents have no tools. The `architect` reads `ctx.repo` only if a `RepoReader` is set, and the `RunDispatcher` does
  not set one.
- **Nothing executes code.** Every forge-api worker passes a `DisabledRunner`; the tester reports `skipped`.
- **Provider per run.** Workflow runs always use the server default provider. Per-request provider selection exists
  only for engineering jobs and App Builder builds.
- **Approval is human-only.** Agents cannot request, grant or skip approval.
- **Single process.** Workers are threads in the single API process (see the `RunDispatcher` docstring).

## Related docs

- [WORKFLOW_ARCHITECTURE.md](WORKFLOW_ARCHITECTURE.md): workflow definitions, runs, checkpoints, task graph
- [AI_PROVIDER_ARCHITECTURE.md](AI_PROVIDER_ARCHITECTURE.md): providers, pool, selection, failure handling
- [APP_BUILDER.md](APP_BUILDER.md): the App Builder pipeline
- [agent-capabilities.md](agent-capabilities.md): repository intelligence agents in depth
- [engineering-execution.md](engineering-execution.md), [task-planning.md](task-planning.md),
  [patch-generation.md](patch-generation.md), [code-review.md](code-review.md)
- [extending.md](extending.md): adding an agent, workflow, tool or provider
