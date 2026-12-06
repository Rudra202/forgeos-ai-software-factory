"""Repository intelligence use cases with authorization, rate limits and audit.

Roles (per workspace; non-members always get 404, so nothing about another workspace's project, repository,
snapshot or analysis is revealed):
* viewer: read analyses, findings, evidence and the per-file explanation;
* editor: start and retry analyses (active projects only).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from forge_control.intelligence import ANALYSIS_VERSION, AccessLimits, BoundedSnapshotAccess, explain_file
from forge_control.repository import InvalidRepoPath
from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.errors import Conflict, Forbidden, NotFound, TooManyRequests
from app.models import (
    ROLE_RANK,
    AnalysisEvidence,
    AnalysisFinding,
    Project,
    ProjectRepository,
    RepositoryAnalysis,
    RepositorySnapshot,
    User,
    WorkspaceMember,
)
from app.security import attempt_limits
from app.security.rate_limit import RequestRateLimiter
from app.services import audit
from app.services import github as github_service
from app.services.snapshot_reader import DbSnapshotReader, SnapshotNotReady
from app.services.tenancy import project_access

ANALYSIS_NOT_FOUND = "Analysis not found"
REQUEST_ACTION = "repository.analysis_request"
#: UI sections -> finding categories.
SECTIONS: dict[str, tuple[str, ...]] = {
    "overview": ("summary", "language", "framework", "structure", "important_file", "config", "coverage"),
    "architecture": ("entrypoint", "route", "database", "module", "data_flow"),
    "dependencies": ("manifest", "dependency", "dependency_risk"),
    "code": ("code_unit",),
    "tests": ("test", "test_gap"),
    "documentation": ("documentation",),
    "security": ("security_note",),
}


@dataclass(frozen=True)
class AnalysisAccess:
    analysis: RepositoryAnalysis
    snapshot: RepositorySnapshot
    repository: ProjectRepository
    project: Project
    role: str


def limits(settings: Settings) -> AccessLimits:
    return AccessLimits(max_files_listed=settings.intelligence_max_files_listed,
                        max_files_read=settings.intelligence_max_files_read,
                        max_file_bytes=settings.intelligence_max_file_bytes,
                        max_total_bytes=settings.intelligence_max_total_bytes)


async def analysis_access(db: AsyncSession, user: User, analysis_id: uuid.UUID, minimum: str = "viewer",
                          *, lock: bool = False) -> AnalysisAccess:
    stmt = (select(RepositoryAnalysis, RepositorySnapshot, ProjectRepository, Project, WorkspaceMember.role)
            .join(RepositorySnapshot, RepositorySnapshot.id == RepositoryAnalysis.snapshot_id)
            .join(ProjectRepository, ProjectRepository.id == RepositorySnapshot.project_repository_id)
            .join(Project, Project.id == RepositoryAnalysis.project_id)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Project.workspace_id)
            .where(RepositoryAnalysis.id == analysis_id, WorkspaceMember.user_id == user.id,
                   ProjectRepository.project_id == RepositoryAnalysis.project_id))
    if lock:
        stmt = stmt.with_for_update(of=RepositoryAnalysis).execution_options(populate_existing=True)
    row = (await db.execute(stmt)).first()
    if row is None:
        raise NotFound(ANALYSIS_NOT_FOUND)
    access = AnalysisAccess(*row)
    if ROLE_RANK[access.role] < ROLE_RANK[minimum]:
        raise Forbidden(f"This action requires the {minimum} role")
    return access


async def _rate_limit(db: AsyncSession, user: User, settings: Settings) -> None:
    wait = await attempt_limits.retry_after(db, actions=(REQUEST_ACTION,), limit=settings.intelligence_max_requests_per_hour,
                                            window_seconds=3600, actor_id=user.id)
    if wait is not None:
        raise TooManyRequests("Too many analysis requests. Try again later.", retry_after=wait)


async def start_analysis(db: AsyncSession, user: User, snapshot_id: uuid.UUID, *, settings: Settings, ip: str | None,
                         wake: Callable[[], None]) -> tuple[RepositoryAnalysis, bool]:
    """Queue analysis of a completed snapshot. Idempotent per (snapshot, analysis version)."""
    access = await github_service.snapshot_access(db, user, snapshot_id, "editor")
    if access.project.status != "active":
        raise Conflict("Archived projects cannot start analyses")
    if access.snapshot.status != "completed":
        raise Conflict(f"Only completed snapshots can be analysed (status: {access.snapshot.status})")
    # Serialise requests for this snapshot (lock order: snapshot row, then the analysis row).
    await db.execute(select(RepositorySnapshot.id).where(RepositorySnapshot.id == snapshot_id).with_for_update())
    existing = (await db.execute(select(RepositoryAnalysis).where(
        RepositoryAnalysis.snapshot_id == snapshot_id, RepositoryAnalysis.analysis_version == ANALYSIS_VERSION))).scalar_one_or_none()
    if existing is not None:
        await db.commit()
        if existing.status == "failed":
            raise Conflict("The analysis of this snapshot failed; retry it instead")
        return existing, False
    await _rate_limit(db, user, settings)
    analysis = RepositoryAnalysis(snapshot_id=snapshot_id, project_id=access.project.id, analysis_version=ANALYSIS_VERSION,
                                  status="queued", requested_by=user.id)
    db.add(analysis)
    await db.flush()
    audit.record(db, REQUEST_ACTION, actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="repository_analysis", target_id=analysis.id,
                 details={"snapshot_id": str(snapshot_id), "commit": access.snapshot.commit_sha, "version": ANALYSIS_VERSION})
    await db.commit()
    await db.refresh(analysis)
    wake()
    return analysis, True


async def retry_analysis(db: AsyncSession, user: User, analysis_id: uuid.UUID, *, settings: Settings, ip: str | None,
                         wake: Callable[[], None]) -> AnalysisAccess:
    access = await analysis_access(db, user, analysis_id, "editor")
    if access.project.status != "active":
        raise Conflict("Archived projects cannot start analyses")
    access = await analysis_access(db, user, analysis_id, "editor", lock=True)
    if access.analysis.status != "failed":
        raise Conflict(f"Only failed analyses can be retried (status: {access.analysis.status})")
    if access.snapshot.status != "completed":
        raise Conflict("The snapshot is no longer available for analysis")
    await _rate_limit(db, user, settings)
    a = access.analysis
    a.status, a.error, a.progress, a.stage, a.started_at, a.finished_at = "queued", None, 0, None, None, None
    audit.record(db, REQUEST_ACTION, actor_id=user.id, ip=ip, workspace_id=access.project.workspace_id,
                 target_type="repository_analysis", target_id=a.id, details={"retry": True, "attempts": a.attempts})
    await db.commit()
    wake()
    return await analysis_access(db, user, analysis_id)


async def list_analyses(db: AsyncSession, user: User, project_id: uuid.UUID, *, before: uuid.UUID | None,
                        limit: int) -> list[tuple[RepositoryAnalysis, RepositorySnapshot, ProjectRepository]]:
    await project_access(db, user, project_id)
    stmt = (select(RepositoryAnalysis, RepositorySnapshot, ProjectRepository)
            .join(RepositorySnapshot, RepositorySnapshot.id == RepositoryAnalysis.snapshot_id)
            .join(ProjectRepository, ProjectRepository.id == RepositorySnapshot.project_repository_id)
            .where(RepositoryAnalysis.project_id == project_id))
    if before is not None:
        cursor = (await db.execute(select(RepositoryAnalysis.created_at, RepositoryAnalysis.id).where(
            RepositoryAnalysis.id == before, RepositoryAnalysis.project_id == project_id))).first()
        if cursor is None:
            raise NotFound(ANALYSIS_NOT_FOUND)
        stmt = stmt.where(tuple_(RepositoryAnalysis.created_at, RepositoryAnalysis.id) < tuple_(cursor.created_at, cursor.id))
    rows = await db.execute(stmt.order_by(RepositoryAnalysis.created_at.desc(), RepositoryAnalysis.id.desc()).limit(limit))
    return [tuple(r) for r in rows.all()]


async def findings(db: AsyncSession, analysis_id: uuid.UUID, *, section: str | None, category: str | None,
                   after: int | None, limit: int) -> tuple[list[AnalysisFinding], dict[int, list[AnalysisEvidence]]]:
    """One page of findings (ordered by position) with their evidence. Caller has checked access."""
    stmt = select(AnalysisFinding).where(AnalysisFinding.analysis_id == analysis_id)
    if section:
        stmt = stmt.where(AnalysisFinding.category.in_(SECTIONS[section]))
    if category:
        stmt = stmt.where(AnalysisFinding.category == category)
    if after is not None:
        stmt = stmt.where(AnalysisFinding.position > after)
    rows = list((await db.execute(stmt.order_by(AnalysisFinding.position).limit(limit))).scalars())
    evidence: dict[int, list[AnalysisEvidence]] = {f.id: [] for f in rows}
    if rows:
        for e in (await db.execute(select(AnalysisEvidence).where(AnalysisEvidence.finding_id.in_(list(evidence)))
                                   .order_by(AnalysisEvidence.id))).scalars():
            evidence[e.finding_id].append(e)
    return rows, evidence


async def evidence_page(db: AsyncSession, analysis_id: uuid.UUID, *, path: str | None, after: int | None,
                        limit: int) -> list[AnalysisEvidence]:
    stmt = select(AnalysisEvidence).where(AnalysisEvidence.analysis_id == analysis_id)
    if path:
        stmt = stmt.where(AnalysisEvidence.path == path)
    if after is not None:
        stmt = stmt.where(AnalysisEvidence.id > after)
    return list((await db.execute(stmt.order_by(AnalysisEvidence.id).limit(limit))).scalars())


async def explain(db: AsyncSession, user: User, snapshot_id: uuid.UUID, path: str, *, settings: Settings,
                  maker: sessionmaker[Session], limiter: RequestRateLimiter) -> dict[str, Any]:
    """Bounded, redacted outline of one file of a completed snapshot the user can read."""
    access = await github_service.snapshot_access(db, user, snapshot_id)
    if access.snapshot.status != "completed":
        raise Conflict(f"Snapshot is not ready (status: {access.snapshot.status})")
    if (wait := limiter.hit(f"user:{user.id}")) is not None:
        raise TooManyRequests("Too many explain requests. Try again shortly.", retry_after=wait)

    def run() -> dict[str, Any]:
        reader = BoundedSnapshotAccess(DbSnapshotReader(maker, snapshot_id),
                                       AccessLimits(max_files_listed=settings.intelligence_max_files_listed,
                                                    max_files_read=1, max_file_bytes=settings.intelligence_max_file_bytes,
                                                    max_total_bytes=settings.intelligence_max_file_bytes))
        return explain_file(reader, path)

    try:
        result = await asyncio.to_thread(run)
    except (InvalidRepoPath, SnapshotNotReady):
        raise NotFound("File not found") from None
    if result["status"] == "missing":
        raise NotFound("File not found")
    return result
