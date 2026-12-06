"""Secure execution and patch application (Phase 7).

* ``working_copies`` + ``working_copy_files``: a copy-on-write overlay on an immutable snapshot. Only files that
  differ from the snapshot are stored; nothing is written to the host filesystem or a repository.
* ``patch_applications`` + ``applied_files``: an approved patch applied to a working copy, with before/after hashes.
  At most one applied application per working copy at a time (the next one needs the snapshot state back).
* ``rollback_records``: every rollback attempt, including refused ones.
* ``execution_jobs`` + ``execution_logs``: queued work (apply, rollback, test) with bounded, redacted logs.
  At most one queued/running job per working copy. ``executed_code`` can only be true for a provider that
  reported a validated sandbox; no such provider exists in this phase.
* ``execution_policies``: per-project policy (command templates, limits). Network and dependency installation are
  constrained off at the database level.
* ``execution_environments``: sandbox capability detections (presence facts only; no paths or configuration).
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

JOB_KINDS = ("apply", "rollback", "test")
JOB_STATUSES = ("queued", "running", "completed", "failed", "cancelled", "timed_out", "interrupted", "blocked")
ACTIVE_EXECUTION = ("queued", "running")
APPLICATION_STATUSES = ("queued", "applied", "failed", "rolled_back", "cancelled")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class ExecutionEnvironment(Base):
    __tablename__ = "execution_environments"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32))
    available: Mapped[bool] = mapped_column(Boolean)
    validated: Mapped[bool] = mapped_column(Boolean)
    capabilities: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class ExecutionPolicyRow(Base):
    __tablename__ = "execution_policies"
    __table_args__ = (
        UniqueConstraint("project_id", name="uq_execution_policies_project"),
        CheckConstraint("network = 'none'", name="network_disabled"),
        CheckConstraint("dependency_install = false", name="dependency_install_disabled"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    policy: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    network: Mapped[str] = mapped_column(String(16), default="none", server_default="none")
    dependency_install: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class WorkingCopy(Base):
    __tablename__ = "working_copies"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'discarded')", name="status_valid"),
        Index("uq_working_copies_active_task", "task_id", unique=True, postgresql_where=text("status = 'active'")),
        Index("ix_working_copies_project_created", "project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("engineering_tasks.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("repository_snapshots.id", ondelete="SET NULL"))
    commit_sha: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active")
    #: Bumped by every change to the overlay (application, rollback, discard).
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
    discarded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkingCopyFile(Base):
    """One file that differs from the snapshot (``content`` NULL = deleted in the working copy)."""

    __tablename__ = "working_copy_files"
    __table_args__ = (
        UniqueConstraint("working_copy_id", "path", name="uq_working_copy_files_path"),
        CheckConstraint("(content IS NULL) = (sha256 IS NULL)", name="content_hash_consistent"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    working_copy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("working_copies.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(1024))
    content: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str | None] = mapped_column(String(64))
    application_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("patch_applications.id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PatchApplication(Base):
    __tablename__ = "patch_applications"
    __table_args__ = (
        CheckConstraint(_in("status", APPLICATION_STATUSES), name="status_valid"),
        Index("uq_patch_applications_applied", "working_copy_id", unique=True, postgresql_where=text("status = 'applied'")),
        Index("ix_patch_applications_task_created", "task_id", "created_at"),
        UniqueConstraint("task_id", "client_request_id", name="uq_patch_applications_client_request"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("engineering_tasks.id", ondelete="CASCADE"))
    working_copy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("working_copies.id", ondelete="CASCADE"))
    patch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("proposed_patches.id", ondelete="CASCADE"), index=True)
    approval_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("approval_records.id", ondelete="CASCADE"))
    plan_version: Mapped[int] = mapped_column(Integer)
    patch_version: Mapped[int] = mapped_column(Integer)
    patch_digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="queued", server_default="queued")
    error: Mapped[str | None] = mapped_column(Text)
    problems: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    checks: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    client_request_id: Mapped[uuid.UUID | None] = mapped_column()
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rolled_back_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AppliedFile(Base):
    __tablename__ = "applied_files"
    __table_args__ = (
        UniqueConstraint("application_id", "path", name="uq_applied_files_path"),
        CheckConstraint("change_type IN ('add', 'modify', 'delete')", name="change_type_valid"),
        CheckConstraint("before_source IN ('snapshot', 'overlay', 'absent')", name="before_source_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patch_applications.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(String(1024))
    change_type: Mapped[str] = mapped_column(String(8))
    before_sha256: Mapped[str | None] = mapped_column(String(64))
    before_source: Mapped[str] = mapped_column(String(16))
    after_sha256: Mapped[str | None] = mapped_column(String(64))


class RollbackRecord(Base):
    __tablename__ = "rollback_records"
    __table_args__ = (CheckConstraint("status IN ('queued', 'completed', 'refused', 'failed', 'cancelled')",
                                      name="status_valid"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patch_applications.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="queued", server_default="queued")
    reason: Mapped[str | None] = mapped_column(Text)
    problems: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExecutionJob(Base):
    __tablename__ = "execution_jobs"
    __table_args__ = (
        CheckConstraint(_in("kind", JOB_KINDS), name="kind_valid"),
        CheckConstraint(_in("status", JOB_STATUSES), name="status_valid"),
        # Only a validated sandbox may ever report executed code; apply/rollback never execute anything.
        CheckConstraint("executed_code = false OR kind = 'test'", name="only_tests_execute"),
        Index("uq_execution_jobs_active_copy", "working_copy_id", unique=True,
              postgresql_where=text("status IN ('queued', 'running')")),
        Index("ix_execution_jobs_status_created", "status", "created_at"),
        Index("ix_execution_jobs_workspace_status", "workspace_id", "status"),
        Index("ix_execution_jobs_task_created", "task_id", "created_at"),
        UniqueConstraint("task_id", "client_request_id", name="uq_execution_jobs_client_request"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("engineering_tasks.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    workspace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    working_copy_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("working_copies.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="queued", server_default="queued")
    application_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("patch_applications.id", ondelete="SET NULL"))
    rollback_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("rollback_records.id", ondelete="SET NULL"))
    #: The policy in force when the job was requested (commands, limits); later policy edits don't change it.
    policy: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    command_key: Mapped[str | None] = mapped_column(String(32))
    timeout_s: Mapped[int] = mapped_column(Integer)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    executed_code: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    exit_code: Mapped[int | None] = mapped_column(Integer)
    resource_usage: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    log_bytes: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    client_request_id: Mapped[uuid.UUID | None] = mapped_column()
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExecutionLog(Base):
    """One redacted log line. Total bytes per job are capped by the job's policy."""

    __tablename__ = "execution_logs"
    __table_args__ = (
        UniqueConstraint("job_id", "seq", name="uq_execution_logs_seq"),
        CheckConstraint("stream IN ('system', 'stdout', 'stderr')", name="stream_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("execution_jobs.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    stream: Mapped[str] = mapped_column(String(8))
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
