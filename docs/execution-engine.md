# Execution engine (Phase 7)

Phase 7 moves ForgeOS from proposing changes to **applying approved changes to a ForgeOS-managed working copy**. It also adds a sandbox architecture for running tests. On this host, test execution is **BLOCKED**: no validated isolation runtime exists, so no repository code runs anywhere.

| What it is | What it is not |
|---|---|
| Applying an approved patch to a copy-on-write working copy, with full re-verification | Applying to your repository, a working tree on disk, or GitHub |
| A pluggable sandbox provider interface with a disabled provider and detection-only Docker provider | A sandbox. A subprocess or a separate directory is not isolation |
| Policy-defined test commands from fixed templates | Running commands proposed by a model or found in repository files |
| Job orchestration (queue, fairness, logs, timeouts, cancellation, recovery) | Multi-process workers. A single API process is still required |

Related docs:
- [sandbox-architecture.md](sandbox-architecture.md);
- [patch-application.md](patch-application.md);
- [execution-policies.md](execution-policies.md);
- [execution-operations.md](execution-operations.md);
- [execution-threat-model.md](execution-threat-model.md).

## The boundary before and after Phase 7

| | Phase 6 | Phase 7 |
|---|---|---|
| Patches | Stored proposals | Stored proposals; on explicit request, applied to a ForgeOS working copy (database overlay) |
| Approval | Recorded decision | Unchanged: still only a record. Application is a **separate** request that names the version and fingerprint |
| Code execution | None (`DisabledRunner`) | None. `test` jobs go to the sandbox provider, which reports BLOCKED; the API refuses to queue them |
| Filesystem | Nothing written | Nothing written. Working copies live in the database; only a validated sandbox provider would ever materialize files, inside the sandbox |

## Flow

1. Create task → plan → patch → review → validation (Phase 6).
2. A person approves the exact patch version (recorded with its fingerprint).
3. A person separately requests **application** (`POST /engineering-tasks/{id}/applications`):
   - with `patch_version`, the `patch_digest` they saw, and `confirm: "apply"`;
   - the API re-checks the approval, fingerprint, validation, freshness and working-copy base, then queues an `apply` job.
4. The execution worker re-verifies everything under row locks, then:
   - applies the patch to the working copy;
   - verifies the resulting diffs;
   - writes the overlay and the applied-file hashes in one transaction;
   - records events and audit entries.
5. Optionally, the person rolls the application back. This is refused if the working copy changed after the application.
6. Optionally, tests run through `POST …/executions`. **Today this returns 409, "Execution is BLOCKED"**, and records the attempt.

## Components

| Layer | Pieces |
|---|---|
| forge-control | `execution/sandbox.py`: `ExecutionPolicy`, `DependencyPolicy`, `SandboxProvider`, `DisabledSandboxProvider`, `DockerSandboxProvider` (detection only), `detect_host`, `COMMAND_TEMPLATES`, `ENV_ALLOWLIST`. `engineering/application.py`: `apply_patch` and `rollback` on an overlay (pure, verified) |
| forge-api | Models and migration `0010`; `services/execution.py` (authorization, verification, limits, audit); `services/execution_worker.py` (claim with fairness, apply, rollback, test, logs, timeouts, recovery); `services/working_copy_retention.py` with `scripts/working_copy_retention.py`; `services/status.py`; `core/request_id.py` |
| forge-ui | Task page **Execution** tab: sandbox status, policy summary, separate apply confirmation showing the fingerprint, working copy, applications with rollback, test buttons (disabled while BLOCKED), jobs with logs, resources, cancel and retry |

## API (all under `/api/v1`)

All endpoints use membership-joined authorization: non-members get **404**, and viewers get **403** on mutations. Mutations need the CSRF header. No response contains filesystem paths, environment values or host configuration.

| Method & path | Role | Notes |
|---|---|---|
| `GET /execution/capabilities` | signed in | Provider, available, validated, `can_execute`, reason, per-boundary isolation, `static_validation_only` |
| `GET /platform/status` | signed in | Worker liveness, integrations, sandbox, provider; queue depth for **your** workspaces only |
| `GET/PUT /projects/{id}/execution-policy` | viewer / **owner** | `expected_version` required to change; see [execution-policies.md](execution-policies.md) |
| `GET/POST /engineering-tasks/{id}/working-copy` · `POST …/discard` · `GET …/file?path=` | viewer / editor | Overlay file list with hashes; file view from the overlay or the snapshot (≤ 512 KB) |
| `POST /engineering-tasks/{id}/applications` | editor | Body: `patch_version`, `patch_digest`, `confirm: "apply"`, optional `client_request_id`. 202, or 200 for a repeat |
| `GET …/applications` · `…/applications/{id}` | viewer | Checks, problems, applied files with before/after hashes, rollbacks |
| `POST …/applications/{id}/rollback` | editor | Body `confirm: "rollback"` |
| `POST /engineering-tasks/{id}/executions` | editor | Body `command` (a template enabled by the policy). **409 BLOCKED** without a validated sandbox |
| `GET …/executions?before&limit≤100` · `…/executions/{job}` · `…/logs?after&limit≤500` | viewer | Paginated jobs and logs |
| `POST …/executions/{job}/cancel` · `…/retry` | editor | Cancel a queued or running job; retry a failed, interrupted or timed-out apply/rollback job |

## Data model (migration `0010`, additive)

| Table | Purpose |
|---|---|
| `execution_environments` | Capability detections at startup (presence facts; last 20 kept) |
| `execution_policies` | One policy per project. Checks: `network = 'none'` and `dependency_install = false` |
| `working_copies` | Task, project, snapshot, commit, status, version. At most one active per task |
| `working_copy_files` | Overlay: only files that differ from the snapshot (content or a deletion), with SHA-256 |
| `patch_applications` | Patch, approval, digest, status, checks, problems. At most one `applied` per working copy; idempotency key |
| `applied_files` | Per-file change type, before hash and source (snapshot, overlay or absent), after hash |
| `rollback_records` | Every rollback attempt, including refused ones with the per-file problems |
| `execution_jobs` | Kind (`apply`/`rollback`/`test`), status, captured policy, timeout, cancel flag, exit code, resource usage, log bytes. At most one queued or running job per working copy. `executed_code` is only allowed for `test` |
| `execution_logs` | Redacted lines, capped per job by the policy |

Task activity reuses `engineering_task_events`, extended with `patch_applied`, `application_refused`, `patch_rolled_back`, `rollback_refused`, `execution_blocked` and similar events; there is no duplicate events table. Audit entries are recorded under `execution.*`.

## Known limitations

- **No test execution.** No validated sandbox exists, so tests never run and runtime isolation is unverified. See [sandbox-architecture.md](sandbox-architecture.md).
- **Working copies never leave ForgeOS.** They aren't exported, pushed or turned into a branch. That would be a separate, separately approved phase.
- **One applied patch at a time.** A working copy holds one applied patch; a later version needs a rollback first.
- **Single API process.** Jobs run in it, so more than one API process is not supported.
