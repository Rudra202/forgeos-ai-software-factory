"""Explicit retention for ForgeOS-managed working copies and execution logs (operator-run; never automatic).

* An *abandoned* working copy is active, has no queued/running job and hasn't changed for ``days`` days. Discarding
  it deletes only its overlay rows (ForgeOS-generated content) and marks it ``discarded``; applications, applied-file
  hashes, rollbacks and job records stay as history. Repository snapshots are never touched.
* Execution log lines of jobs that finished more than ``log_days`` days ago are deleted; the job rows (status,
  summary, exit code, resource usage) stay.
Every discard is recorded in the task's activity and the audit log.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, exists, func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, ExecutionJob, ExecutionLog, Project, WorkingCopy, WorkingCopyFile
from app.models.base import utcnow
from app.models.execution import ACTIVE_EXECUTION
from app.services import engineering_state as state


@dataclass(frozen=True)
class Candidate:
    working_copy_id: uuid.UUID
    task_id: uuid.UUID
    workspace_id: uuid.UUID
    updated_at: datetime
    files: int


def plan(s: Session, *, days: int) -> list[Candidate]:
    if days <= 0:
        return []
    cutoff = utcnow() - timedelta(days=days)
    busy = exists().where(ExecutionJob.working_copy_id == WorkingCopy.id, ExecutionJob.status.in_(ACTIVE_EXECUTION))
    files = (select(func.count()).where(WorkingCopyFile.working_copy_id == WorkingCopy.id).correlate(WorkingCopy)
             .scalar_subquery())
    rows = s.execute(select(WorkingCopy.id, WorkingCopy.task_id, Project.workspace_id, WorkingCopy.updated_at, files)
                     .join(Project, Project.id == WorkingCopy.project_id)
                     .where(WorkingCopy.status == "active", WorkingCopy.updated_at < cutoff, ~busy)
                     .order_by(WorkingCopy.updated_at)).all()
    return [Candidate(*r) for r in rows]


def apply(s: Session, candidates: list[Candidate], *, days: int) -> int:
    done = 0
    cutoff = utcnow() - timedelta(days=days)
    for c in candidates:
        copy = s.get(WorkingCopy, c.working_copy_id, with_for_update=True)
        busy = s.scalar(select(func.count()).where(ExecutionJob.working_copy_id == c.working_copy_id,
                                                   ExecutionJob.status.in_(ACTIVE_EXECUTION)))
        if copy is None or copy.status != "active" or copy.updated_at >= cutoff or busy:
            continue  # re-checked under the lock: something changed since planning
        removed = s.execute(delete(WorkingCopyFile).where(WorkingCopyFile.working_copy_id == copy.id)).rowcount
        copy.status, copy.discarded_at, copy.version = "discarded", func.now(), copy.version + 1
        s.add(state.event(copy.task_id, "working_copy_discarded", None, reason="retention", files=removed))
        s.add(AuditLog(action="execution.working_copy_retention", actor_id=None, ip=None, workspace_id=c.workspace_id,
                       target_type="working_copy", target_id=str(copy.id), details={"files": removed, "days": days}))
        s.commit()
        done += 1
    return done


def prune_logs(s: Session, *, log_days: int) -> int:
    if log_days <= 0:
        return 0
    cutoff = utcnow() - timedelta(days=log_days)
    old_jobs = select(ExecutionJob.id).where(ExecutionJob.finished_at < cutoff, ExecutionJob.status.notin_(ACTIVE_EXECUTION))
    removed = s.execute(delete(ExecutionLog).where(ExecutionLog.job_id.in_(old_jobs))).rowcount
    s.commit()
    return removed
