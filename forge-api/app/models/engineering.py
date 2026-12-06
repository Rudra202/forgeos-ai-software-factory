"""Engineering execution (Phase 6): tasks, plan versions, proposed patches, reviews, validation, approvals, jobs.

* Everything hangs off ``engineering_tasks.project_id``: access always goes through the project's workspace.
* Plan versions and patch versions are immutable once written; a change makes a *new* version.
* Patches are stored proposals (diff + proposed content). Nothing in the database is ever applied to a repository.
* ``approval_records`` bind a decision to one (plan version, patch version, patch digest). Any later change marks
  the approval invalidated; nothing approves automatically.
* ``patch_validation_results.executed_code`` is constrained to false: no result can claim code was run.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

TASK_STATUSES = ("draft", "planning", "awaiting_review", "changes_proposed", "awaiting_approval", "approved",
                 "rejected", "cancelled")
JOB_KINDS = ("plan", "patch", "review")
JOB_STATUSES = ("queued", "running", "completed", "failed")
ACTIVE_JOB = ("queued", "running")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class EngineeringTask(Base):
    __tablename__ = "engineering_tasks"
    __table_args__ = (
        UniqueConstraint("project_id", "client_request_id", name="uq_engineering_tasks_client_request"),
        CheckConstraint(_in("status", TASK_STATUSES), name="status_valid"),
        Index("ix_engineering_tasks_project_created", "project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="draft", server_default="draft")
    #: Optimistic-concurrency version: bumped by every content change (description, new plan, new patch, cancel).
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    current_plan_version: Mapped[int | None] = mapped_column(Integer)
    current_patch_version: Mapped[int | None] = mapped_column(Integer)
    client_request_id: Mapped[uuid.UUID | None] = mapped_column()
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EngineeringJob(Base):
    """One workflow execution for a task (the task <-> workflow association), recoverable after a restart."""

    __tablename__ = "engineering_jobs"
    __table_args__ = (
        CheckConstraint(_in("kind", JOB_KINDS), name="kind_valid"),
        CheckConstraint(_in("status", JOB_STATUSES), name="status_valid"),
        CheckConstraint("progress BETWEEN 0 AND 100", name="progress_range"),
        # At most one queued/running job per task: duplicate requests return the active job.
        Index("uq_engineering_jobs_active", "task_id", unique=True, postgresql_where=text("status IN ('queued', 'running')")),
        Index("ix_engineering_jobs_task_created", "task_id", "created_at"),
        Index("ix_engineering_jobs_status_created", "status", "created_at"),
        UniqueConstraint("task_id", "client_request_id", name="uq_engineering_jobs_client_request"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("engineering_tasks.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    workflow_key: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="queued", server_default="queued")
    stage: Mapped[str | None] = mapped_column(String(64))
    progress: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    #: Task version when queued; results are discarded if the task changed meanwhile.
    task_version: Mapped[int] = mapped_column(Integer)
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("repository_snapshots.id", ondelete="SET NULL"))
    plan_version: Mapped[int | None] = mapped_column(Integer)
    patch_version: Mapped[int | None] = mapped_column(Integer)
    steps: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    #: Optional idempotency key from the client: a repeated request returns the same job.
    client_request_id: Mapped[uuid.UUID | None] = mapped_column()
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TaskPlanVersion(Base):
    __tablename__ = "task_plan_versions"
    __table_args__ = (UniqueConstraint("task_id", "version", name="uq_task_plan_versions_version"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("engineering_tasks.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("repository_snapshots.id", ondelete="SET NULL"))
    commit_sha: Mapped[str] = mapped_column(String(40))
    task_version: Mapped[int] = mapped_column(Integer)
    understanding: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    plan: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    plan_review: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    engine_version: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TaskRequirement(Base):
    __tablename__ = "task_requirements"
    __table_args__ = (
        UniqueConstraint("plan_version_id", "key", name="uq_task_requirements_key"),
        CheckConstraint("origin IN ('explicit', 'inferred')", name="origin_valid"),
        Index("ix_task_requirements_task", "task_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    plan_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("task_plan_versions.id", ondelete="CASCADE"))
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("engineering_tasks.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(8))
    kind: Mapped[str] = mapped_column(String(24))
    origin: Mapped[str] = mapped_column(String(16))
    text: Mapped[str] = mapped_column(Text)
    source: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class ImplementationStep(Base):
    __tablename__ = "implementation_steps"
    __table_args__ = (
        UniqueConstraint("plan_version_id", "key", name="uq_implementation_steps_key"),
        CheckConstraint("complexity IN ('low', 'medium', 'high')", name="complexity_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    plan_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("task_plan_versions.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    key: Mapped[str] = mapped_column(String(8))
    title: Mapped[str] = mapped_column(Text)
    layer: Mapped[str] = mapped_column(String(16))
    complexity: Mapped[str] = mapped_column(String(8))
    requirement_keys: Mapped[list[str]] = mapped_column(JSONB, default=list)
    depends_on: Mapped[list[str]] = mapped_column(JSONB, default=list)
    files: Mapped[list[str]] = mapped_column(JSONB, default=list)
    risks: Mapped[list[str]] = mapped_column(JSONB, default=list)
    tests: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    completion_criteria: Mapped[list[str]] = mapped_column(JSONB, default=list)
    dependency_evidence: Mapped[list[Any]] = mapped_column(JSONB, default=list)


class ProposedPatch(Base):
    __tablename__ = "proposed_patches"
    __table_args__ = (
        UniqueConstraint("task_id", "version", name="uq_proposed_patches_version"),
        CheckConstraint("generator IN ('ai', 'placeholder', 'manual')", name="generator_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("engineering_tasks.id", ondelete="CASCADE"))
    plan_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("task_plan_versions.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    parent_version: Mapped[int | None] = mapped_column(Integer)
    generator: Mapped[str] = mapped_column(String(16))
    simulated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    summary: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    rejected: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    digest: Mapped[str] = mapped_column(String(64))
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("repository_snapshots.id", ondelete="SET NULL"))
    base_commit_sha: Mapped[str] = mapped_column(String(40))
    review_status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PatchFile(Base):
    __tablename__ = "patch_files"
    __table_args__ = (
        UniqueConstraint("patch_id", "path", name="uq_patch_files_path"),
        CheckConstraint("change_type IN ('add', 'modify', 'delete')", name="change_type_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    patch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("proposed_patches.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(String(1024))
    change_type: Mapped[str] = mapped_column(String(8))
    base_sha256: Mapped[str | None] = mapped_column(String(64))
    new_sha256: Mapped[str | None] = mapped_column(String(64))
    line_ending: Mapped[str] = mapped_column(String(8))
    additions: Mapped[int] = mapped_column(Integer)
    deletions: Mapped[int] = mapped_column(Integer)
    diff: Mapped[str] = mapped_column(Text)
    new_content: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text, default="")
    requirement_keys: Mapped[list[str]] = mapped_column(JSONB, default=list)
    unit_keys: Mapped[list[str]] = mapped_column(JSONB, default=list)


class PatchReviewFinding(Base):
    __tablename__ = "patch_review_findings"
    __table_args__ = (
        UniqueConstraint("patch_id", "position", name="uq_patch_review_findings_position"),
        CheckConstraint("severity IN ('critical', 'high', 'medium', 'low', 'info')", name="severity_valid"),
        CheckConstraint("status IN ('confirmed', 'potential')", name="status_valid"),
        CheckConstraint("line_start IS NULL OR (line_start >= 1 AND line_end >= line_start AND path IS NOT NULL)",
                        name="line_range_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    patch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("proposed_patches.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    category: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str] = mapped_column(Text, default="")
    path: Mapped[str | None] = mapped_column(String(1024))
    line_start: Mapped[int | None] = mapped_column(Integer)
    line_end: Mapped[int | None] = mapped_column(Integer)
    side: Mapped[str | None] = mapped_column(String(8))
    evidence: Mapped[str] = mapped_column(Text, default="")


class PatchValidationResult(Base):
    __tablename__ = "patch_validation_results"
    __table_args__ = (
        UniqueConstraint("patch_id", "kind", name="uq_patch_validation_results_kind"),
        CheckConstraint("status IN ('passed', 'failed', 'warning', 'skipped', 'blocked')", name="status_valid"),
        CheckConstraint("executed_code = false", name="never_executed"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    patch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("proposed_patches.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16))
    summary: Mapped[str] = mapped_column(Text, default="")
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    executed_code: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ApprovalRecord(Base):
    __tablename__ = "approval_records"
    __table_args__ = (
        CheckConstraint("decision IN ('approved', 'rejected')", name="decision_valid"),
        Index("ix_approval_records_task_decided", "task_id", "decided_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("engineering_tasks.id", ondelete="CASCADE"))
    patch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("proposed_patches.id", ondelete="CASCADE"), index=True)
    plan_version: Mapped[int] = mapped_column(Integer)
    patch_version: Mapped[int] = mapped_column(Integer)
    patch_digest: Mapped[str] = mapped_column(String(64))
    decision: Mapped[str] = mapped_column(String(16))
    comment: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invalidated_reason: Mapped[str | None] = mapped_column(Text)


class EngineeringTaskEvent(Base):
    """Task activity. Details hold versions, counts and ids only, never repository content."""

    __tablename__ = "engineering_task_events"
    __table_args__ = (Index("ix_engineering_task_events_task_id", "task_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("engineering_tasks.id", ondelete="CASCADE"))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(48))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
