"""Liveness endpoint. Unauthenticated and free of configuration details."""

from __future__ import annotations

import forge_control
from fastapi import APIRouter, Request
from sqlalchemy import text

from app import __version__
from app.schemas.health import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health(request: Request) -> HealthResponse:
    maker = getattr(request.app.state, "sessionmaker", None)
    database = "not_configured"
    if maker is not None:
        try:
            async with maker() as session:
                await session.execute(text("SELECT 1"))
            database = "ok"
        except Exception:  # noqa: BLE001 - health must never raise or leak details
            database = "unavailable"
    return HealthResponse(
        status="ok", api_version=__version__, control_version=forge_control.__version__, database=database
    )
