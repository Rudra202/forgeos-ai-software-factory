"""FastAPI application factory.

Run locally (see scripts/dev.ps1):
    python -m uv run uvicorn app.main:app --app-dir forge-api --port 8000 --loop app.core.loop:selector_loop_factory
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from forge_control.registry.bootstrap import build_default_registries
from sqlalchemy.exc import IntegrityError

from app import __version__
from app.api.routes import auth, catalog, health, projects, workspaces
from app.core.config import Settings, get_settings
from app.core.db import build_engine, build_sessionmaker
from app.core.errors import DomainError, TooManyRequests
from app.security.csrf import CSRFMiddleware
from app.security.rate_limit import LoginRateLimiter

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    is_prod = settings.env == "production"

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = None
        if settings.database_url is not None:
            engine = build_engine(settings.database_url.get_secret_value())
            app.state.sessionmaker = build_sessionmaker(engine)
        try:
            yield
        finally:
            app.state.sessionmaker = None
            if engine is not None:
                await engine.dispose()

    app = FastAPI(
        title="ForgeOS API",
        version=__version__,
        lifespan=lifespan,
        docs_url=None if is_prod else "/api/docs",
        redoc_url=None,
        openapi_url=None if is_prod else "/api/openapi.json",
    )
    app.state.settings = settings
    app.state.sessionmaker = None
    app.state.login_limiter = LoginRateLimiter(settings.login_max_failures, settings.login_window_seconds)
    # Built once; validates that every workflow references registered agents.
    app.state.registries = build_default_registries()

    app.add_middleware(CSRFMiddleware, allowed_origins=settings.allowed_origins)

    @app.exception_handler(DomainError)
    async def _domain_error(_: Request, exc: DomainError) -> JSONResponse:
        headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, TooManyRequests) else None
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=headers)

    @app.exception_handler(IntegrityError)
    async def _integrity_error(_: Request, exc: IntegrityError) -> JSONResponse:
        return JSONResponse({"detail": "Conflicting data"}, status_code=409)

    for router in (health.router, auth.router, workspaces.router, projects.router, catalog.router):
        app.include_router(router, prefix=API_PREFIX)
    return app


app = create_app()
