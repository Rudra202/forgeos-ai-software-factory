"""Repository intelligence DTOs. Every analysis response carries its snapshot identity (traceability)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from app.schemas.common import OutputModel


class AnalysisIdentity(OutputModel):
    """Where every finding and evidence item comes from."""

    project_id: uuid.UUID
    repository_id: uuid.UUID
    github_repository_id: int
    repository_full_name: str
    snapshot_id: uuid.UUID
    commit_sha: str
    branch: str
    analysis_version: str


class AnalysisOut(OutputModel):
    id: uuid.UUID
    identity: AnalysisIdentity
    status: Literal["queued", "running", "completed", "failed"]
    progress: int
    stage: str | None
    error: str | None
    attempts: int
    summary: dict[str, Any]
    stats: dict[str, Any]
    ai_used: bool
    requested_by: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class EvidenceOut(OutputModel):
    id: int
    path: str | None
    line_start: int | None
    line_end: int | None
    analysis_type: str
    confidence: float
    explanation: str


class FindingOut(OutputModel):
    position: int
    agent: str
    category: str
    kind: Literal["fact", "inference", "unknown", "ai"]
    title: str
    detail: str
    confidence: float
    data: dict[str, Any]
    evidence: list[EvidenceOut]


class FindingPageOut(OutputModel):
    identity: AnalysisIdentity
    findings: list[FindingOut]
    #: Pass as ``after`` for the next page; null on the last page.
    next_after: int | None


class EvidencePageOut(OutputModel):
    identity: AnalysisIdentity
    evidence: list[EvidenceOut]
    next_after: int | None


class ExplainOut(OutputModel):
    snapshot_id: uuid.UUID
    commit_sha: str
    path: str
    status: str
    language: str | None = None
    lines: int | None = None
    truncated: bool = False
    docstring: str = ""
    parse_error: str | None = None
    symbols: list[dict[str, Any]] = []
    imports: list[dict[str, Any]] = []
    routes: list[dict[str, Any]] = []
    entrypoints: list[dict[str, Any]] = []
