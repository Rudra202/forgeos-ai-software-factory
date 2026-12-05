"""FastAPI application factory.

Run locally:  python -m uv run uvicorn app.main:app --app-dir forge-api --reload --port 8000
"""

from __future__ import annotations

from fastapi import FastAPI

from app import __version__
from app.api.routes import health
from app.core.config import Settings, get_settings

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    is_prod = settings.env == "production"
    app = FastAPI(
        title="ForgeOS API",
        version=__version__,
        # Interactive docs only outside production.
        docs_url=None if is_prod else "/api/docs",
        redoc_url=None,
        openapi_url=None if is_prod else "/api/openapi.json",
    )
    app.state.settings = settings
    app.include_router(health.router, prefix=API_PREFIX)
    return app


app = create_app()
