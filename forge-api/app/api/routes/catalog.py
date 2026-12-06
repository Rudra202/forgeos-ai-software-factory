from __future__ import annotations

from fastapi import APIRouter, Request

from app.schemas.catalog import AgentOut, PlatformOut, WorkflowOut
from app.security.deps import DB, AppSettings, CurrentUser
from app.services import catalog, status

router = APIRouter(tags=["catalog"])


@router.get("/agents", response_model=list[AgentOut])
async def list_agents(request: Request, user: CurrentUser) -> list[AgentOut]:
    return catalog.list_agents(request.app.state.registries)


@router.get("/workflows", response_model=list[WorkflowOut])
async def list_workflows(request: Request, user: CurrentUser) -> list[WorkflowOut]:
    return catalog.list_workflows(request.app.state.registries)


@router.get("/platform", response_model=PlatformOut)
async def platform(request: Request, user: CurrentUser, settings: AppSettings) -> PlatformOut:
    return catalog.platform_info(settings, request.app.state.provider_selection, request.app.state.decision_selection)


@router.get("/platform/status")
async def platform_status(request: Request, user: CurrentUser, db: DB) -> dict:
    """Worker liveness, integrations, sandbox and provider status, and queue depth for the caller's workspaces."""
    return await status.platform_status(db, user, request.app)
