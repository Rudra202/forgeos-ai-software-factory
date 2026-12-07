"""App Builder: immutable application versions per project (each row is also the generation job).

* A row is created ``queued`` by a request (generate, modify or restore) and processed by ``AppBuilderWorker``.
  On success it holds the COMPLETE file set of that version; failed rows keep no files.
* Versions are never edited after they succeed: a modification or a restore creates a new version, so history
  and rollback are preserved and nothing is silently overwritten.
* ``simulated`` is true for demo-template output (no AI provider configured); the UI labels it.
* At most one queued/running row per project (partial unique index).
* Agent progress (0012): ``stage``/``progress`` follow the agent pipeline, every agent event is an
  ``app_build_events`` row (at most ``MAX_EVENTS_PER_VERSION``), and ``cancel_requested`` lets an editor stop a build
  between stages (the version then ends ``cancelled``).
* ``app_previews`` records preview lifecycle requests. Without a validated isolation runtime they are ``blocked``;
  nothing stored here is ever executed by ForgeOS.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

APP_VERSION_KINDS = ("generate", "modify", "restore")
APP_VERSION_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")
APP_EVENT_LEVELS = ("info", "warning", "error")
APP_PREVIEW_STATUSES = ("blocked", "queued", "starting", "running", "stopped", "failed", "expired")
MAX_EVENTS_PER_VERSION = 500


class AppVersion(Base):
    __tablename__ = "app_versions"
    __table_args__ = (
        CheckConstraint("kind IN ('generate', 'modify', 'restore')", name="kind_valid"),
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')", name="status_valid"),
        CheckConstraint("progress >= 0 AND progress <= 100", name="progress_range"),
        UniqueConstraint("project_id", "version", name="uq_app_versions_project_version"),
        Index("uq_app_versions_active", "project_id", unique=True,
              postgresql_where=text("status IN ('queued', 'running')")),
        Index("ix_app_versions_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="queued", server_default="queued")
    stack: Mapped[str] = mapped_column(String(64))
    prompt: Mapped[str] = mapped_column(Text)
    #: The succeeded version this one was built from (modify/restore); results are merged onto exactly that version.
    base_version: Mapped[int | None] = mapped_column(Integer)
    #: The succeeded version whose files the agent builds on (0012; default: ``base_version``). It may be an older,
    #: user-selected version; ``base_version`` stays the current version at request time (stale guard, diff baseline).
    source_version: Mapped[int | None] = mapped_column(Integer)
    files: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    changed_paths: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    deleted_paths: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    summary: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(String(32))
    model: Mapped[str | None] = mapped_column(String(100))
    simulated: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    usage: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # --- agent pipeline (0012) ---
    stage: Mapped[str | None] = mapped_column(String(16))
    progress: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    requirements: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    inspection: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    review: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    improved: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    model_calls: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")


class AppBuildEvent(Base):
    """One agent event of a build, in emission order (``seq`` from 1). Messages are user-safe by contract."""

    __tablename__ = "app_build_events"
    __table_args__ = (
        UniqueConstraint("version_id", "seq", name="uq_app_build_events_version_seq"),
        CheckConstraint("level IN ('info', 'warning', 'error')", name="level_valid"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app_versions.id", ondelete="CASCADE"))
    seq: Mapped[int] = mapped_column(Integer)
    stage: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(32))
    level: Mapped[str] = mapped_column(String(8), default="info", server_default="info")
    message: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    simulated: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AppPreview(Base):
    """A preview request for one version. ``url`` is only ever a loopback URL returned by a validated provider."""

    __tablename__ = "app_previews"
    __table_args__ = (
        CheckConstraint("status IN ('blocked', 'queued', 'starting', 'running', 'stopped', 'failed', 'expired')",
                        name="status_valid"),
        Index("ix_app_previews_project_created", "project_id", "created_at"),
        Index("ix_app_previews_status_expires", "status", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str | None] = mapped_column(Text)
    missing: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    url: Mapped[str | None] = mapped_column(String(200))
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
