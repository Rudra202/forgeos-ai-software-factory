"""Snapshot retention: a defined, conservative, opt-in policy with a dry run.

Policy (per repository link, including unlinked links kept as history):
* keep the newest ``keep`` **completed** snapshots and, separately, the newest ``keep`` **failed** ones;
* never delete a snapshot younger than ``min_age_days``;
* never delete ``queued`` or ``ingesting`` snapshots.

``keep = 0`` (the default, ``FORGE_SNAPSHOT_RETENTION_KEEP``) disables retention entirely: nothing is ever
deleted. Deleting a snapshot removes its file and directory rows (cascade); before that, one audit entry per
snapshot is written (``repository.snapshot_retention_delete``), and audit entries are never deleted, so the
history of what existed survives. Run by an operator through ``scripts/snapshot_retention.py`` (dry run by
default); nothing runs automatically.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Project, ProjectRepository, RepositorySnapshot
from app.models.base import utcnow

DELETABLE_STATUSES = ("completed", "failed")


@dataclass(frozen=True)
class RetentionCandidate:
    snapshot_id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    repository: str
    commit_sha: str
    status: str
    created_at: datetime
    file_count: int


def plan(s: Session, *, keep: int, min_age_days: int, now: datetime | None = None) -> list[RetentionCandidate]:
    """Snapshots the policy would delete (read-only)."""
    if keep <= 0:
        return []
    cutoff = (now or utcnow()) - timedelta(days=min_age_days)
    rank = func.row_number().over(
        partition_by=(RepositorySnapshot.project_repository_id, RepositorySnapshot.status),
        order_by=(RepositorySnapshot.created_at.desc(), RepositorySnapshot.id.desc()),
    ).label("rank")
    ranked = (
        select(RepositorySnapshot.id, RepositorySnapshot.commit_sha, RepositorySnapshot.status,
               RepositorySnapshot.created_at, RepositorySnapshot.file_count, ProjectRepository.owner,
               ProjectRepository.name, Project.id.label("project_id"), Project.workspace_id, rank)
        .join(ProjectRepository, ProjectRepository.id == RepositorySnapshot.project_repository_id)
        .join(Project, Project.id == ProjectRepository.project_id)
        .where(RepositorySnapshot.status.in_(DELETABLE_STATUSES))
        .subquery()
    )
    rows = s.execute(select(ranked).where(ranked.c.rank > keep, ranked.c.created_at < cutoff)
                     .order_by(ranked.c.created_at)).all()
    return [RetentionCandidate(snapshot_id=r.id, workspace_id=r.workspace_id, project_id=r.project_id,
                               repository=f"{r.owner}/{r.name}", commit_sha=r.commit_sha, status=r.status,
                               created_at=r.created_at, file_count=r.file_count) for r in rows]


def apply(s: Session, candidates: list[RetentionCandidate], *, keep: int, min_age_days: int) -> int:
    """Delete the planned snapshots, auditing each first. Re-checks status so a re-queued snapshot is spared."""
    deleted = 0
    for c in candidates:
        gone = s.execute(delete(RepositorySnapshot).where(
            RepositorySnapshot.id == c.snapshot_id, RepositorySnapshot.status.in_(DELETABLE_STATUSES))
            .returning(RepositorySnapshot.id)).first()
        if gone is None:
            continue
        s.add(AuditLog(action="repository.snapshot_retention_delete", actor_id=None, ip=None,
                       workspace_id=c.workspace_id, target_type="repository_snapshot", target_id=str(c.snapshot_id),
                       details={"project_id": str(c.project_id), "repository": c.repository, "commit": c.commit_sha,
                                "status": c.status, "file_count": c.file_count, "created_at": c.created_at.isoformat(),
                                "policy": {"keep": keep, "min_age_days": min_age_days}}))
        deleted += 1
    s.commit()
    return deleted
