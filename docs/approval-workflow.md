# Approval workflow

## States

The task status is **derived from stored facts** every time the task changes (`engineering_state.derive_status`), so it can't drift from the data:

| Status | When |
|---|---|
| `draft` | No current plan: a new task, or the description changed |
| `planning` | A plan job is queued or running |
| `awaiting_review` | A current plan exists; a person reviews it and proposes a patch (or re-plans) |
| `changes_proposed` | A patch or review job is queued or running |
| `awaiting_approval` | A current patch exists, review and validation ran, and there is no decision yet |
| `approved` / `rejected` | A valid decision exists for the current plan **and** patch versions |
| `cancelled` | Terminal; set by an editor |

```
draft ─plan─▶ planning ─▶ awaiting_review ─patch─▶ changes_proposed ─▶ awaiting_approval ─approve─▶ approved
  ▲                              │   ▲                                   │      ▲                 └reject──▶ rejected
  └──────── description edit ────┘   └──────── re-plan ─────────────────┘      └── revision / re-review ──┘
any state ─cancel─▶ cancelled
```

## Rules

- **Who.**
  - Only editors and owners of the project's workspace may approve, reject, cancel or change anything.
  - Viewers are read-only (403).
  - Non-members see nothing (404).
  - The person who created the task may also approve it; workspaces can be single-person.
- **What.** The request must name the `plan_version` and `patch_version` it decides on. Both must be the task's current versions, otherwise 409: "the proposal changed since you reviewed it". The record stores both versions and the patch **digest**.
- **Preconditions to approve.** All of these, otherwise 409:
  - no job is running;
  - the status is `awaiting_approval`;
  - validation exists;
  - `patch_integrity` and `path_policy` passed;
  - the patch is **not stale**.
- **Rejecting** requires a comment.
- **Invalidation.** Every change that creates a new plan or patch version, edits the task description, or cancels the task:
  - marks all open decisions `invalidated_at` with a reason;
  - records an `approval_invalidated` event when an approval was voided.

  The status returns to `draft`, `awaiting_review` or `awaiting_approval`, so the new version needs a new decision.
- **No automatic approval.**
  - There is no code path that creates an approval without a person's API request.
  - Agents can't request, grant or skip approval; the engine treats that as invalid output.
  - The `validation` step's `requires_approval` only pauses the engine.
- **Approval applies nothing.** It records the decision. Applying patches is out of scope for this phase. When it is built, it must require an approval whose digest matches the patch exactly, and must re-verify freshness at that moment.

## Audit and history

- **Audit log:** each decision is written to `audit_logs` as `engineering.approve` or `engineering.reject`, with the versions and digest.
- **Task history:** `GET /engineering-tasks/{id}/history` returns events, jobs and every decision, including invalidated ones with their reason.
