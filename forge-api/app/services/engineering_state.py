"""Engineering task state rules shared by the API (async) and the worker (sync).

The task status is *derived* from stored facts, never set ad hoc, so it can't drift from the data:

* ``cancelled`` is terminal;
* an active job: ``planning`` (plan job) or ``changes_proposed`` (patch or review job);
* a valid decision on the *current* plan and patch versions: ``approved`` / ``rejected``;
* a current patch: ``awaiting_approval``; a current plan: ``awaiting_review``; otherwise ``draft``.

Any change to the description, plan or patch clears or replaces the current versions and invalidates every open
decision (recorded with a reason), so an approval can never outlive the exact proposal it was given for.
"""

from __future__ import annotations

import uuid
from typing import Any

from forge_control.engineering import ProposalWorkspace
from sqlalchemy import Select, Update, func, select, update

from app.models import (
    ApprovalRecord,
    EngineeringJob,
    EngineeringTask,
    EngineeringTaskEvent,
    PatchFile,
    PatchReviewFinding,
    PatchValidationResult,
    ProjectRepository,
    ProposedPatch,
    RepositorySnapshot,
    SnapshotFile,
)
from app.models.engineering import ACTIVE_JOB

MAX_EVENT_DETAILS = 20


def derive_status(task: EngineeringTask, active_kind: str | None, decision: str | None) -> str:
    if task.status == "cancelled":
        return "cancelled"
    if active_kind is not None:
        return "planning" if active_kind == "plan" else "changes_proposed"
    if task.current_patch_version is not None and task.current_plan_version is not None:
        return decision or "awaiting_approval"
    if task.current_plan_version is not None:
        return "awaiting_review"
    return "draft"


def active_job_stmt(task_id: uuid.UUID) -> Select:
    return select(EngineeringJob).where(EngineeringJob.task_id == task_id, EngineeringJob.status.in_(ACTIVE_JOB))


def current_decision_stmt(task: EngineeringTask) -> Select:
    return (select(ApprovalRecord).where(
        ApprovalRecord.task_id == task.id, ApprovalRecord.plan_version == task.current_plan_version,
        ApprovalRecord.patch_version == task.current_patch_version, ApprovalRecord.invalidated_at.is_(None))
        .order_by(ApprovalRecord.decided_at.desc()).limit(1))


def invalidate_stmt(task_id: uuid.UUID, reason: str) -> Update:
    return (update(ApprovalRecord).where(ApprovalRecord.task_id == task_id, ApprovalRecord.invalidated_at.is_(None))
            .values(invalidated_at=func.now(), invalidated_reason=reason[:500])
            .returning(ApprovalRecord.id, ApprovalRecord.decision))


def event(task_id: uuid.UUID, kind: str, actor: uuid.UUID | None, **details: Any) -> EngineeringTaskEvent:
    safe = {k: v for k, v in list(details.items())[:MAX_EVENT_DETAILS] if isinstance(v, (int, float, bool, str, type(None)))
            and (not isinstance(v, str) or len(v) <= 200)}
    return EngineeringTaskEvent(task_id=task_id, actor_id=actor, kind=kind, details=safe)


# --- patches ----------------------------------------------------------------------------------------------

def patch_rows(ws: ProposalWorkspace, *, task_id: uuid.UUID, plan_version_id: uuid.UUID, version: int,
               snapshot_id: uuid.UUID, commit_sha: str, user: uuid.UUID | None,
               parent_version: int | None = None) -> tuple[ProposedPatch, list[PatchFile]]:
    patch = ProposedPatch(id=uuid.uuid4(), task_id=task_id, plan_version_id=plan_version_id, version=version,
                          parent_version=parent_version, generator=ws.generator, simulated=ws.simulated,
                          summary=ws.summary[:2000], notes=ws.notes[:20], rejected=ws.rejected[:100], digest=ws.digest(),
                          snapshot_id=snapshot_id, base_commit_sha=commit_sha, created_by=user)
    files = [PatchFile(patch_id=patch.id, position=i, path=f.path, change_type=f.change_type, base_sha256=f.base_sha256,
                       new_sha256=f.new_sha256, line_ending=f.line_ending, additions=f.additions, deletions=f.deletions,
                       diff=f.diff, new_content=f.new_content, reason=f.reason, requirement_keys=list(f.requirement_keys),
                       unit_keys=list(f.unit_keys))
             for i, f in enumerate(sorted(ws.files.values(), key=lambda f: f.path))]
    return patch, files


def review_rows(patch_id: uuid.UUID, findings: list[dict[str, Any]] | None,
                validation: list[dict[str, Any]] | None) -> tuple[list[PatchReviewFinding], list[PatchValidationResult]]:
    review = [PatchReviewFinding(patch_id=patch_id, position=i, category=f["category"][:32], severity=f["severity"],
                                 status=f["status"], title=f["title"][:300], detail=f.get("detail") or "",
                                 path=f.get("path"), line_start=f.get("line_start"), line_end=f.get("line_end"),
                                 side=f.get("side"), evidence=f.get("evidence") or "")
              for i, f in enumerate(findings or [])]
    checks = [PatchValidationResult(patch_id=patch_id, position=i, kind=r["kind"][:32], status=r["status"],
                                    summary=r["summary"], details=r.get("details") or {}, executed_code=False)
              for i, r in enumerate(validation or [])]
    return review, checks


# --- freshness (stale patch detection) ------------------------------------------------------------------------

def freshness_inputs_stmts(patch_snapshot_id: uuid.UUID, project_id: uuid.UUID) -> tuple[Select, Select]:
    """(the patch snapshot's repository link, the project's active link and its newest completed snapshot)."""
    own = select(RepositorySnapshot.project_repository_id).where(RepositorySnapshot.id == patch_snapshot_id)
    latest = (select(ProjectRepository.id, RepositorySnapshot.id, RepositorySnapshot.commit_sha)
              .outerjoin(RepositorySnapshot, (RepositorySnapshot.project_repository_id == ProjectRepository.id)
                         & (RepositorySnapshot.status == "completed"))
              .where(ProjectRepository.project_id == project_id, ProjectRepository.unlinked_at.is_(None))
              .order_by(RepositorySnapshot.created_at.desc().nulls_last()).limit(1))
    return own, latest


def newer_files_stmt(snapshot_id: uuid.UUID, paths: list[str]) -> Select:
    return select(SnapshotFile.path, SnapshotFile.sha256).where(SnapshotFile.snapshot_id == snapshot_id,
                                                                 SnapshotFile.path.in_(paths))


def freshness(patch_snapshot_id: uuid.UUID | None, own_repo: uuid.UUID | None, latest: Any,
              newer: dict[str, str], files: list[tuple[str, str, str | None]]) -> dict[str, Any]:
    """Is the proposal still based on the repository's current content?"""
    if patch_snapshot_id is None or own_repo is None:
        return {"status": "stale", "reason": "The snapshot this proposal was made from no longer exists", "conflicts": []}
    if latest is None:
        return {"status": "stale", "reason": "The project no longer has a linked repository", "conflicts": []}
    active_repo, latest_id, latest_sha = latest
    if active_repo != own_repo:
        return {"status": "stale", "reason": "The project's repository link changed", "conflicts": []}
    if latest_id is None or latest_id == patch_snapshot_id:
        return {"status": "current", "reason": "Based on the newest snapshot", "conflicts": []}
    conflicts = []
    for path, change_type, base in files:
        now = newer.get(path)
        if change_type == "add" and now is not None:
            conflicts.append({"path": path, "problem": "now exists in the newer snapshot"})
        elif change_type != "add" and now != base:
            conflicts.append({"path": path, "problem": "changed or removed in the newer snapshot"})
    if conflicts:
        return {"status": "stale", "reason": f"{len(conflicts)} file(s) changed since the proposal was made",
                "conflicts": conflicts[:50], "latest_commit_sha": latest_sha}
    return {"status": "compatible", "reason": "A newer snapshot exists, but none of the changed files differ",
            "conflicts": [], "latest_commit_sha": latest_sha}


def freshness_result(f: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "freshness", "status": "failed" if f["status"] == "stale" else "passed", "summary": f["reason"],
            "details": f, "executed_code": False}
