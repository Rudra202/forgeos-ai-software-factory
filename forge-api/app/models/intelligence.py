"""Repository intelligence results: analysis jobs, findings and evidence.

* One ``repository_analyses`` row per (snapshot, analysis version): re-requesting the same analysis is idempotent,
  a new analyzer version creates a new row, and every analysis stays attached to the snapshot it analysed.
* Findings and evidence are stored; source files are **not** copied (evidence points at snapshot paths/lines).
* Access always goes through the project's workspace membership (``project_id`` is the isolation key).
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
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

ANALYSIS_STATUSES = ("queued", "running", "completed", "failed")
FINDING_KINDS = ("fact", "inference", "unknown", "ai")


class RepositoryAnalysis(Base):
    __tablename__ = "repository_analyses"
    __table_args__ = (
        UniqueConstraint("snapshot_id", "analysis_version", name="uq_repository_analyses_snapshot_version"),
        CheckConstraint("status IN ('queued', 'running', 'completed', 'failed')", name="status_valid"),
        CheckConstraint("progress BETWEEN 0 AND 100", name="progress_range"),
        Index("ix_repository_analyses_project_created", "project_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    snapshot_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repository_snapshots.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    analysis_version: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="queued", server_default="queued", index=True)
    progress: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    stage: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    #: Repository overview (languages, frameworks, counts) from the explorer agent.
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    #: Access statistics (files listed/read, bytes, redactions), per-agent status and counts. No file contents.
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    ai_used: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    requested_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AnalysisFinding(Base):
    __tablename__ = "analysis_findings"
    __table_args__ = (
        UniqueConstraint("analysis_id", "position", name="uq_analysis_findings_analysis_position"),
        CheckConstraint("kind IN ('fact', 'inference', 'unknown', 'ai')", name="kind_valid"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        Index("ix_analysis_findings_analysis_category_position", "analysis_id", "category", "position"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    analysis_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repository_analyses.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    agent: Mapped[str] = mapped_column(String(64))
    category: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str] = mapped_column(Text, default="", server_default="")
    confidence: Mapped[float] = mapped_column(Float)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class AnalysisEvidence(Base):
    __tablename__ = "analysis_evidence"
    __table_args__ = (
        CheckConstraint("(line_start IS NULL AND line_end IS NULL) OR (line_start >= 1 AND line_end >= line_start)",
                        name="line_range_valid"),
        CheckConstraint("path IS NOT NULL OR line_start IS NULL", name="lines_need_path"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    finding_id: Mapped[int] = mapped_column(ForeignKey("analysis_findings.id", ondelete="CASCADE"), index=True)
    analysis_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("repository_analyses.id", ondelete="CASCADE"), index=True)
    path: Mapped[str | None] = mapped_column(String(1024))
    line_start: Mapped[int | None] = mapped_column(Integer)
    line_end: Mapped[int | None] = mapped_column(Integer)
    analysis_type: Mapped[str] = mapped_column(String(64))
    confidence: Mapped[float] = mapped_column(Float)
    explanation: Mapped[str] = mapped_column(String(500))
