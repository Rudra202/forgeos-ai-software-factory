# Engineering execution (Phase 6)

ForgeOS can take a developer's request and work through a controlled engineering process:
1. understand the request;
2. break it into implementation steps;
3. inspect the relevant code in a stored snapshot;
4. plan file-level changes with evidence;
5. propose a patch as unified diffs;
6. review that patch;
7. validate it statically;
8. wait for a human to approve or reject.

**It never applies a patch.** It doesn't write to a working tree, a repository or GitHub. It never runs repository code, tests, builds, package managers or shell commands. Approval only records a decision.

Related docs:
- [task-planning.md](task-planning.md): understanding, requirements and the plan;
- [patch-generation.md](patch-generation.md): how proposals are made, stored and verified;
- [code-review.md](code-review.md): review checks, severities and evidence;
- [approval-workflow.md](approval-workflow.md): states, approvals and invalidation;
- [execution-security.md](execution-security.md): threat model, controls and the sandbox status.

## Architecture

```
forge-ui  /projects/{id} "Engineering tasks" card · /tasks/{id} (requirements, plan, changes, review, validation, history)
   │
forge-api  routes/engineering.py ─▶ services/engineering.py (authorization, versions, approvals, audit)
   │                                       │ queue (engineering_jobs)
   │                               services/engineering_worker.py (claim, run, store in one transaction, recover)
   │                                       │ binds tools to ONE snapshot and ONE proposal per job
forge-control  engineering/ ─ understanding · planning · generation · proposals · diffs · review · validation · paths
                              agents (8) and workflows (3) on the existing WorkflowEngine
```

The engineering workflows run on the existing `WorkflowEngine`. That gives them per-step permission grants, bounded results, retries, and an approval pause that only the workflow definition controls.

| Workflow | Steps | Ends |
|---|---|---|
| `engineering_plan` | `understand` → `decompose` → `context` → `plan` → `plan_review` | `awaiting_review` (a human reviews the plan) |
| `engineering_patch` | `patch` → `code_review` → `validation` (`requires_approval`) | `awaiting_approval` |
| `engineering_review` | `code_review` → `validation` | `awaiting_approval` (after a person revises a patch, or on request) |

- **Failure handling.** The core planning chain fails fast, because each step needs the previous one. Plan review, code review and validation are independent (`on_error="continue"`): one of them failing is recorded and doesn't corrupt the other results.
- **Restart recovery.**
  - A job interrupted by an API restart becomes `failed` ("Interrupted") on startup.
  - Retry is explicit (`POST …/jobs/{id}/retry`).
  - Results are stored all-or-nothing.
  - If the task changed while a job ran (its version moved on), the job's results are discarded rather than overwriting newer work.

### Agents

All eight are ordinary forge-control agents and are listed by `GET /api/v1/agents`.

| Agent | Tools (permission) | Produces |
|---|---|---|
| Task Understanding | `repo_snapshot` (`repo:read`) | Summary, objectives, explicit and inferred requirements, constraints, acceptance criteria, risks, questions, assumptions, relevant files with evidence |
| Requirement Decomposition | `repo_snapshot` | Ordered implementation units: dependencies (import-graph evidence), complexity, risks, tests, completion criteria |
| Repository Context | `repo_snapshot` | Which target files were read, their symbols and related tests |
| Implementation Planner | `repo_snapshot` | File-level changes: path, reason, expected change, requirements, dependencies, risks, tests, evidence, inspected flag |
| Plan Reviewer | `repo_snapshot` | Uncovered requirements, missing tests, inferred targets, security-sensitive scope, rejected paths |
| Patch Generator | `repo_snapshot`, `proposal_store` (`patch:propose`) | The proposed change set: placeholder, AI or (via the API) manual |
| Code Reviewer | `repo_snapshot`, `proposal_reader` (`patch:read`) | Evidence-backed findings with severity and confirmed/potential status |
| Validation | `repo_snapshot`, `proposal_reader` (`patch:read`) | Integrity, path policy, syntax (parse only), test discovery, test plan; sandbox and test execution BLOCKED |

Only the patch step is granted `patch:propose`. A step without that grant can't reach the store, and the engine fails it (tested).

## API (all under `/api/v1`)

All endpoints use membership-joined authorization: a non-member gets **404** and a viewer gets **403** on mutations. Mutations need the CSRF header, and every list is bounded.

| Method & path | Role | Notes |
|---|---|---|
| `POST /projects/{id}/engineering-tasks` | editor | `title` ≤ 200, `description` ≤ 10 000. Optional `client_request_id` (a repeated request returns the same task with 200). Rate-limited |
| `GET /projects/{id}/engineering-tasks?before&limit≤100` | viewer | Newest first |
| `GET /engineering-tasks/{id}` | viewer | Task, status, versions, active/latest job, current decision |
| `PATCH /engineering-tasks/{id}` | editor | `expected_version` required (409 if stale). Outdates the plan and patch and invalidates decisions |
| `POST /engineering-tasks/{id}/plans` | editor | Queues a plan job on the newest completed snapshot. 409 without one. Duplicate requests return the active job |
| `GET /engineering-tasks/{id}/plans` · `/plans/{version}` | viewer | Versions, and full plan (requirements, steps, file changes, rejected paths, review) |
| `POST /engineering-tasks/{id}/patches` | editor | `plan_version` must be current. Optional `client_request_id` |
| `GET /engineering-tasks/{id}/patches` · `/patches/{version}` | viewer | Summaries; detail with files (diff preview ≤ 100 KB each), validation, review counts and live freshness |
| `GET …/patches/{version}/diff?path=` | viewer | Full diff (≤ 1 MB) and the proposed content |
| `POST …/patches/{version}/revisions` | editor | A person's edits (≤ 20 files, ≤ 512 KB each; `add`/`modify`/`delete`/`revert`) create a new version and queue a review. 409 if `version` isn't current. 422 for unsafe paths |
| `GET …/patches/{version}/review?after&limit≤200` · `POST …/review` | viewer · editor | Findings page; re-run review and validation |
| `GET …/patches/{version}/validation` | viewer | Validation results (`executed_code` is always false) |
| `POST /engineering-tasks/{id}/approve` · `/reject` | editor | Body names `plan_version` and `patch_version`. A rejection needs a comment. See [approval-workflow.md](approval-workflow.md) |
| `POST /engineering-tasks/{id}/cancel` | editor | Terminal |
| `POST /engineering-tasks/{id}/jobs/{job}/retry` | editor | Only the latest failed job |
| `GET /engineering-tasks/{id}/history?before&limit≤200` | viewer | Events, jobs and decisions (including invalidated ones) |

## Data model (migration `0009`, additive)

| Table | Holds |
|---|---|
| `engineering_tasks` | Title, description, status, optimistic `version`, current plan and patch versions; unique (`project_id`, `client_request_id`) |
| `engineering_jobs` | The task ↔ workflow association: kind, workflow key, status, stage, progress, per-step summary, attempts, error. At most one queued or running job per task (partial unique index); unique (`task_id`, `client_request_id`) |
| `task_plan_versions` | Immutable plan versions: snapshot and commit, understanding, plan, plan review, engine version |
| `task_requirements` | Requirement items per plan version: key, kind, origin (`explicit`/`inferred`, checked), text, source line |
| `implementation_steps` | Units per plan version |
| `proposed_patches` | Immutable patch versions: generator, simulated, summary, notes, refused changes, digest, base snapshot and commit, parent version |
| `patch_files` | Path, change type, base and new SHA-256, line ending, +/- counts, diff, proposed content |
| `patch_review_findings` | Category, severity, status, title, detail, path, line range, side, evidence (checked ranges) |
| `patch_validation_results` | Kind, status, summary, details; **`executed_code` constrained to false** |
| `approval_records` | Decision bound to plan version, patch version and digest; decided by and when; invalidated at and why |
| `engineering_task_events` | Activity (versions, counts, ids only) |

Everything cascades from the task, and the task cascades from the project. If a snapshot is deleted (retention), plans and patches keep their commit SHA, but their `snapshot_id` becomes null and they turn stale.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `FORGE_ENGINEERING_MAX_TASKS_PER_HOUR` | 30 | New tasks per user per hour (database-backed) |
| `FORGE_ENGINEERING_MAX_REQUESTS_PER_HOUR` | 60 | Plan, patch, review, revision and retry requests per user per hour |
| `FORGE_ENGINEERING_WORKERS` | 1 | Worker threads in the API process |
| `FORGE_ENGINEERING_USE_LLM` | false | Ask the configured LLM provider for code edits. Off: patches are labelled placeholders |

Snapshot read budgets reuse `FORGE_INTELLIGENCE_MAX_*`.

## Known limitations

- **No real code generation without a model.** With `FORGE_ENGINEERING_USE_LLM=false` (the default), or with the mock provider, the patch is a clearly marked placeholder. People can then write real changes as revisions. AI generation was verified only with the mock provider; no real model was called.
- **Static planning.** Planning is deterministic and keyword/structure based. It finds relevant files by name, symbol and route matches, so a task phrased in terms the code doesn't use may match nothing; the plan review reports that.
- **No test execution.** Tests are never executed. There is no validated sandbox, so `sandbox` and `test_execution` are always BLOCKED.
- **Approvals are records only.** Applying an approved patch is a separate step added in Phase 7, and it only writes a ForgeOS working copy; see [patch-application.md](patch-application.md). Writing to a real repository or branch is not implemented.
- **New files only in existing directories.** A patch can't create a directory; see [execution-security.md](execution-security.md).
- **Single process.** Jobs run in the API process, so run a single API process; see [operations.md](operations.md).
