"""App Builder: immutable application versions per project (each row is also the generation job).

* A row is created ``queued`` by a request (generate, modify or restore) and processed by ``AppBuilderWorker``.
  On success it holds the COMPLETE file set of that version; failed rows keep no files.
* Versions are never edited after they succeed: a modification or a restore creates a new version, so history
  and rollback are preserved and nothing is silently overwritten.
* ``simulated`` is true for demo-template output (no AI provider configured); the UI labels it.
* At most one queued/running row per project (partial unique index).
* Nothing stored here is ever executed by ForgeOS.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

APP_VERSION_KINDS = ("generate", "modify", "restore")
APP_VERSION_STATUSES = ("queued", "running", "succeeded", "failed")


class AppVersion(Base):
    __tablename__ = "app_versions"
    __table_args__ = (
        CheckConstraint("kind IN ('generate', 'modify', 'restore')", name="kind_valid"),
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="status_valid"),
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
