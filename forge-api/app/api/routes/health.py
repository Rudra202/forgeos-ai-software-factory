"""Liveness endpoint. Unauthenticated and deliberately free of any configuration details."""

from __future__ import annotations

import forge_control
from fastapi import APIRouter

from app import __version__
from app.schemas.health import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok", api_version=__version__, control_version=forge_control.__version__)
