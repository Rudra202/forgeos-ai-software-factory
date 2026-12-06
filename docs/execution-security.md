# Execution security (Phase 6)

The platform-wide policy is in [SECURITY.md](../SECURITY.md), and repository-intelligence controls are in [security.md](security.md). This page covers engineering execution.

## Threat model

The threats are:
- **Repository content:** untrusted, possibly hostile. It may carry instructions aimed at an AI, secrets, hostile file names, and code that would run if imported or built.
- **Model output:** untrusted. It may propose edits outside the plan, paths outside the repository, or dangerous code.
- **Other tenants:** they must learn nothing.
- **Concurrent users:** they must not silently overwrite each other.
- **Automation:** it must never be able to approve, apply or execute.

## Controls

| Threat | Control | Tested by |
|---|---|---|
| Executing repository or proposed code | Nothing is executed: plan, patch, review and validation use parsing only (`ast.parse`, `json`, `tomllib`). The workflow context gets a `DisabledRunner`, and no agent calls it. Even with `FORGE_EXECUTION_MODE=docker`, `sandbox` and `test_execution` are **BLOCKED**. The database rejects any validation row with `executed_code = true` | `test_validation_never_executes_code`, `test_validation_catches_syntax_errors_and_tampering_but_never_executes`, migration test |
| Agent-proposed shell commands | No tool can run a command. The "test plan" is descriptive data only (test file and framework); it is never executed | design; validation tests |
| Applying patches | No code path applies a patch to a repository, a working tree or GitHub; patches are database rows | design (no apply endpoint) |
| Path traversal, absolute paths, drives, backslashes, control characters | `normalize_repo_path` plus `check_change_path` on every plan and patch path, re-checked at validation | path-policy tests, revision tests (`../`, `/etc/passwd`, `C:/…`, `\`, BEL) |
| Symlink attacks | Snapshots never contain symlinks (ingestion skips them). Patches may only modify stored files, and may only add files inside directories that exist in the snapshot. A symlinked directory is therefore unknown, and adding beneath it is refused, as is modifying the link itself | `linked/evil.py`, `linked`, `app/link.py` revision tests |
| Secret and VCS locations | `.git/`, dependency/build directories and secret-looking files (`.env`, keys, …) can't be added or changed | path tests |
| Portability tricks | Windows device names (`nul`, `com1`, …) and trailing dots or spaces are refused | path tests |
| Malicious file names | Paths are data: stored and rendered as text. Diffs and findings are rendered with React text, never HTML | `test_malicious_filenames_are_data`, UI component tests |
| Prompt injection | Requirements come only from the user's request; repository text can at most add a risk note about itself. The patch prompt keeps a fixed system message, with repository text redacted inside `<untrusted_repository_data>`. Model edits outside the plan are refused | `test_secrets_and_injection_never_steer_or_leak`, forge-control injection tests |
| Secret leakage | Model input is redacted. Findings and evidence are redacted, and a credential added in a patch is a critical finding without its value. Events and audit hold versions, counts and ids only. Errors are generic type names | leakage test (events, audit, findings, job steps and errors, API output) |
| Stale or conflicting changes | Base SHA-256 is verified at generation and validation. Freshness is checked against the newest snapshot, and stale patches can't be approved | `test_failed_validation_and_stale_patches_cannot_be_approved` |
| Concurrent modification | Optimistic `version` on edits; revisions must name the current patch; one active job per task (partial unique index); job results are discarded if the task changed meanwhile | `test_concurrent_edits_and_duplicate_requests`, `test_results_of_a_job_are_discarded…` |
| Duplicate requests | `client_request_id` (unique per project for tasks, per task for jobs); identical in-flight jobs are returned | duplicate tests |
| Cross-tenant access | Every query joins task → project → workspace membership; non-members get 404 on all 20 endpoint/method pairs; mutations need editor | `test_other_workspaces_learn_nothing`, `test_viewers_read_but_cannot_…` |
| Unauthorized or automatic approval | Editor only; bound to versions and digest; invalidated by any change; no agent pathway | approval tests |
| Restart | Interrupted jobs become failed on startup; explicit retry; results all-or-nothing | `test_restart_recovery_and_retry` |
| Abuse | Per-user hourly limits on tasks and requests (database-backed); bounded inputs (title 200, description 10 000, ≤ 20 files of ≤ 512 KB per revision, 2 MB per patch) and bounded lists | rate-limit and input tests |
| Least privilege between steps | `repo:read` everywhere; `patch:propose` only for the patch step; review and validation get read-only `patch:read` | `test_steps_without_the_propose_grant_cannot_write_a_patch` |

## Sandbox status: BLOCKED

Phase 7 adds the sandbox provider architecture; the status is unchanged. See [sandbox-architecture.md](sandbox-architecture.md).


ForgeOS has **no validated isolation boundary** on this machine:
- the execution mode is `disabled`;
- the Docker runner is unimplemented and unvalidated;
- Docker, WSL and virtualization are unavailable.

Following the Phase 6 rules, nothing was installed or reconfigured. Validation is therefore static only, and every result says tests were **not** executed.

Enabling execution later requires all of the following:
- a validated sandbox: no network, read-only base, resource limits, disposable workspace, no host mounts or credentials;
- a security review;
- its own tests and approval.

## Known limitations

- **Heuristic detection.** Injection, secret and security detection can miss things. The structural controls above are the real defence.
- **No real implementations without a model.** Placeholder patches are deliberately not real code, and AI generation was verified only with the mock provider.
- **Self-approval.** The task creator can approve their own task; separation of duties isn't enforced in this phase.
