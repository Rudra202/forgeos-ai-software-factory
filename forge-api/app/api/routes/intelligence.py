"""Repository intelligence endpoints (all under /api/v1; mutations need the CSRF header)."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response, status

from app.schemas.intelligence import (
    AnalysisIdentity,
    AnalysisOut,
    EvidenceOut,
    EvidencePageOut,
    ExplainOut,
    FindingOut,
    FindingPageOut,
)
from app.security.deps import DB, AppSettings, Client, CurrentUser
from app.services import intelligence as service

router = APIRouter(tags=["intelligence"])
Section = Literal["overview", "architecture", "dependencies", "code", "tests", "documentation", "security"]


def _wake(request: Request):
    worker = request.app.state.analysis_worker
    return worker.wake if worker is not None else (lambda: None)


def _identity(analysis, snapshot, repository) -> AnalysisIdentity:
    return AnalysisIdentity(project_id=analysis.project_id, repository_id=repository.id,
                            github_repository_id=repository.github_repository_id,
                            repository_full_name=f"{repository.owner}/{repository.name}", snapshot_id=snapshot.id,
                            commit_sha=snapshot.commit_sha, branch=snapshot.branch, analysis_version=analysis.analysis_version)


def _out(analysis, snapshot, repository) -> AnalysisOut:
    return AnalysisOut(id=analysis.id, identity=_identity(analysis, snapshot, repository), status=analysis.status,
                       progress=analysis.progress, stage=analysis.stage, error=analysis.error, attempts=analysis.attempts,
                       summary=analysis.summary or {}, stats=analysis.stats or {}, ai_used=analysis.ai_used,
                       requested_by=analysis.requested_by, created_at=analysis.created_at, started_at=analysis.started_at,
                       finished_at=analysis.finished_at)


@router.post("/snapshots/{snapshot_id}/analyses", response_model=AnalysisOut)
async def start_analysis(snapshot_id: uuid.UUID, request: Request, response: Response, user: CurrentUser, db: DB,
                         client: Client, settings: AppSettings) -> AnalysisOut:
    analysis, created = await service.start_analysis(db, user, snapshot_id, settings=settings, ip=client.ip,
                                                     wake=_wake(request))
    response.status_code = status.HTTP_202_ACCEPTED if created else status.HTTP_200_OK
    access = await service.analysis_access(db, user, analysis.id)
    return _out(access.analysis, access.snapshot, access.repository)


@router.get("/projects/{project_id}/analyses", response_model=list[AnalysisOut])
async def list_analyses(project_id: uuid.UUID, user: CurrentUser, db: DB,
                        before: Annotated[uuid.UUID | None, Query()] = None,
                        limit: Annotated[int, Query(ge=1, le=100)] = 20) -> list[AnalysisOut]:
    return [_out(a, s, r) for a, s, r in await service.list_analyses(db, user, project_id, before=before, limit=limit)]


@router.get("/analyses/{analysis_id}", response_model=AnalysisOut)
async def get_analysis(analysis_id: uuid.UUID, user: CurrentUser, db: DB) -> AnalysisOut:
    access = await service.analysis_access(db, user, analysis_id)
    return _out(access.analysis, access.snapshot, access.repository)


@router.post("/analyses/{analysis_id}/retry", response_model=AnalysisOut, status_code=status.HTTP_202_ACCEPTED)
async def retry_analysis(analysis_id: uuid.UUID, request: Request, user: CurrentUser, db: DB, client: Client,
                         settings: AppSettings) -> AnalysisOut:
    access = await service.retry_analysis(db, user, analysis_id, settings=settings, ip=client.ip, wake=_wake(request))
    return _out(access.analysis, access.snapshot, access.repository)


@router.get("/analyses/{analysis_id}/findings", response_model=FindingPageOut)
async def list_findings(
    analysis_id: uuid.UUID, user: CurrentUser, db: DB,
    section: Annotated[Section | None, Query()] = None,
    category: Annotated[str | None, Query(max_length=32, pattern=r"^[a-z_]+$")] = None,
    after: Annotated[int | None, Query(ge=-1)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> FindingPageOut:
    access = await service.analysis_access(db, user, analysis_id)
    rows, evidence = await service.findings(db, analysis_id, section=section, category=category, after=after, limit=limit + 1)
    page = rows[:limit]
    return FindingPageOut(
        identity=_identity(access.analysis, access.snapshot, access.repository),
        findings=[FindingOut(position=f.position, agent=f.agent, category=f.category, kind=f.kind, title=f.title,
                             detail=f.detail, confidence=f.confidence, data=f.data or {},
                             evidence=[EvidenceOut.model_validate(e) for e in evidence[f.id]]) for f in page],
        next_after=page[-1].position if len(rows) > limit else None)


@router.get("/analyses/{analysis_id}/evidence", response_model=EvidencePageOut)
async def list_evidence(
    analysis_id: uuid.UUID, user: CurrentUser, db: DB,
    path: Annotated[str | None, Query(max_length=1024)] = None,
    after: Annotated[int | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> EvidencePageOut:
    access = await service.analysis_access(db, user, analysis_id)
    rows = await service.evidence_page(db, analysis_id, path=path, after=after, limit=limit + 1)
    page = rows[:limit]
    return EvidencePageOut(identity=_identity(access.analysis, access.snapshot, access.repository),
                           evidence=[EvidenceOut.model_validate(e) for e in page],
                           next_after=page[-1].id if len(rows) > limit else None)


@router.get("/snapshots/{snapshot_id}/explain", response_model=ExplainOut)
async def explain(snapshot_id: uuid.UUID, request: Request, user: CurrentUser, db: DB, settings: AppSettings,
                  path: Annotated[str, Query(min_length=1, max_length=1024)]) -> ExplainOut:
    result = await service.explain(db, user, snapshot_id, path, settings=settings, maker=request.app.state.sync_maker,
                                   limiter=request.app.state.explain_limiter)
    snap = await db.get(service.RepositorySnapshot, snapshot_id)
    return ExplainOut(snapshot_id=snapshot_id, commit_sha=snap.commit_sha if snap else "", **result)
