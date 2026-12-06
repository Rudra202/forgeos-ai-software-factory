# Patch application

## Approval is not application

Approving a patch (Phase 6) records a decision and changes nothing else. Applying it is a **separate, explicit request**:

```
POST /api/v1/engineering-tasks/{id}/applications
{"patch_version": 2, "patch_digest": "<64 hex: the fingerprint you saw>", "confirm": "apply", "client_request_id": "<uuid>"}
```

The UI shows the fingerprint and asks for confirmation before sending this.

## Checks before queueing (API, under the task row lock)

| Check | Refused with |
|---|---|
| Caller is an editor or owner of the workspace; project active; task not cancelled | 404 / 403 / 409 |
| Task status is `approved`, `patch_version` is current, and a valid (not invalidated) approval exists for the current plan and patch versions | 409 |
| `patch_digest` equals the approval's digest and the stored patch's digest | 409 "fingerprint does not match" |
| Not stale: compared with the newest snapshot of the same repository link | 409 "stale" |
| `patch_integrity` and `path_policy` validation passed | 409 |
| The working copy (created if needed) is based on the patch's snapshot **and** commit | 409 "different snapshot or commit" |
| No job is queued or running on the working copy, and nothing is already applied to it | 409 |
| Capacity: active jobs per project and per workspace; requests per user per hour | 429 with `Retry-After` |

A repeated `client_request_id` returns the same application (200).

## Checks again in the worker (`forge_control.engineering.application.apply_patch`)

These run under row locks on the job, application, task and working copy, immediately before anything is written:

1. **Approval still valid.** It is still the current decision, still `approved`, the same approval record, and the same current patch version. Editing the task, re-planning or revising the patch after the request makes the worker refuse.
2. **Fingerprint.** The digest is recomputed from the stored patch rows (path, change type, base hash, new hash) and must equal both the approval and the patch. Any tampering with stored rows is refused, including a path change; tested.
3. **Base commit.** The patch's commit must equal the working copy's.
4. **Path policy.** Each path is re-checked against the snapshot:
   - traversal, absolute, drive, backslash and control-character paths are refused;
   - VCS, dependency and secret locations are refused;
   - non-portable names are refused;
   - binary or oversized files can't be modified;
   - new files may be added only inside existing directories, so a symlinked directory, which snapshots never contain, is unreachable.
5. **Base content.** Each file's current content in the working copy (overlay, or snapshot verified against its recorded hash) must equal the patch's base hash. Added paths must not exist.
6. **Apply and verify.** Each diff is applied to that content and must reproduce the approved content and hash exactly. Re-diffing must yield the approved diff. Deletions must remove the whole file.
7. **Cancellation.** If cancellation was requested, nothing is written.

The write happens in **one transaction**:
- overlay rows for changed files, with content and SHA-256, or a deletion marker;
- `applied_files` rows (before hash and source, after hash);
- the application marked `applied`, with its checks;
- the working-copy version incremented;
- a task event `patch_applied`;
- the audit entry `execution.patch_applied`.

Any refusal records:
- the application as `failed`, with a safe reason and per-file problems;
- an `application_refused` event;
- an `execution.patch_refused` audit entry.

The working copy is left untouched.

## Working copies

- **Copy-on-write overlay** on an immutable snapshot (`working_copies` + `working_copy_files`). Only files that differ are stored, so source files aren't duplicated.
- **Fixed base.** A working copy starts from an exact snapshot and commit, and records both.
- **Never written to disk.** Nothing goes to the host filesystem, the repository or GitHub. A future validated sandbox would materialize snapshot plus overlay inside its own disposable workspace.
- **One per task.** At most one active working copy per task (partial unique index), so tasks never share or overwrite each other's copies.
- **Discarding** (explicit, or by retention) deletes the overlay rows only. Applications, applied-file hashes, rollbacks and jobs stay as history. Snapshots are never deleted by any working-copy operation.

## Rollback

`POST …/applications/{id}/rollback` with `{"confirm": "rollback"}` queues a rollback job. The worker restores the snapshot state of the application's files only if, for every file:
- the state before the application was the snapshot (or the path was absent);
- the working copy still holds **exactly** the content the application produced (after-hash match).

Otherwise it refuses, records a `rollback_records` row with status `refused` and the per-file problems (for example "modified after the application"), and changes nothing.

Rollback never touches your repository. There is no rollback against a user's real repository, because ForgeOS never writes to one.

## Recovery

| Situation | What happens |
|---|---|
| API restart during a job | The job becomes `interrupted`. Nothing was written, because the write is a single transaction at the end. Retrying it re-runs every check |
| Job running past its timeout plus 60 s | The reaper marks it `timed_out`; its results can no longer be written |
| Stale or invalidated approval | Refused at request time, or by the worker if it happened in between |
