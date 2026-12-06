"""FastAPI application factory.

Run locally (see scripts/dev.ps1):
    python -m uv run uvicorn app.main:app --app-dir forge-api --no-proxy-headers --port 8000 --loop app.core.loop:selector_loop_factory
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from forge_control.decisions import build_decision_engine
from forge_control.execution import DisabledRunner
from forge_control.providers import build_provider
from forge_control.registry.bootstrap import build_default_registries
from forge_control.workflows import WorkflowEngine
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app import __version__
from app.api.routes import auth, catalog, health, projects, runs, workspaces
from app.core.config import Settings, get_settings
from app.core.db import build_engine, build_sessionmaker
from app.core.errors import DomainError, TooManyRequests
from app.security.csrf import CSRFMiddleware
from app.security.rate_limit import LoginRateLimiter
from app.services.run_dispatcher import RunDispatcher

API_PREFIX = "/api/v1"
log = logging.getLogger("forgeos")


def _secret(value) -> str | None:
    return value.get_secret_value() if value is not None else None


class UnsafeConfiguration(RuntimeError):
    """Raised at startup when production settings are unsafe. Lists setting names, never their values."""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    is_prod = settings.env == "production"
    if problems := settings.production_problems():
        raise UnsafeConfiguration("Refusing to start with unsafe production settings: " + "; ".join(problems))

    # forge-control wiring (built once; registries are validated at construction).
    registries = build_default_registries()
    provider_selection = build_provider(settings.llm_provider, api_key=_secret(settings.llm_api_key),
                                        model=settings.llm_model)
    decision_selection = build_decision_engine(
        settings.decision_engine, jev_base_url=settings.jev_base_url, jev_api_key=_secret(settings.jev_api_key),
        timeout_s=settings.decision_timeout_seconds,
    )
    if is_prod and provider_selection.fallback_reason:
        # A production deployment that asked for a real provider must not quietly serve simulated output.
        raise UnsafeConfiguration(f"LLM provider {provider_selection.requested!r} is unavailable "
                                  f"({provider_selection.fallback_reason}); refusing to fall back to the mock")
    for sel in (provider_selection, decision_selection):
        if sel.fallback_reason:
            log.warning("Using %s instead of %s: %s", sel.active, sel.requested, sel.fallback_reason)

    dispatcher: RunDispatcher | None = None
    sync_engine = None
    if settings.database_url is not None:
        # Run workers are synchronous threads, so they use a separate sync engine (same database/role).
        sync_engine = create_engine(settings.database_url.get_secret_value(), pool_pre_ping=True,
                                    pool_size=settings.run_workers + 1, max_overflow=2)
        dispatcher = RunDispatcher(
            maker=sessionmaker(sync_engine, expire_on_commit=False), registries=registries,
            engine=WorkflowEngine(registries.agents), provider=provider_selection.provider,
            decisions=decision_selection.engine,
            # Docker is unvalidated and StaticRunner is not built yet: nothing ever executes code.
            runner=DisabledRunner(), workers=settings.run_workers,
            max_running_per_workspace=settings.running_runs_per_workspace,
            max_events_per_run=settings.max_events_per_run,
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = None
        if settings.database_url is not None:
            engine = build_engine(settings.database_url.get_secret_value())
            app.state.sessionmaker = build_sessionmaker(engine)
        app.state.active_lifespans += 1
        if dispatcher is not None and app.state.active_lifespans == 1:
            await asyncio.to_thread(dispatcher.start)  # includes interrupted-run recovery
        try:
            yield
        finally:
            app.state.active_lifespans -= 1
            if app.state.active_lifespans == 0:
                if dispatcher is not None:
                    await asyncio.to_thread(dispatcher.stop)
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
    app.state.active_lifespans = 0
    app.state.login_limiter = LoginRateLimiter(settings.login_max_failures, settings.login_window_seconds,
                                               ip_max_failures=settings.login_max_failures_per_ip)
    app.state.registries = registries
    app.state.provider_selection = provider_selection
    app.state.decision_selection = decision_selection
    app.state.dispatcher = dispatcher
    app.state.sync_engine = sync_engine

    app.add_middleware(CSRFMiddleware, allowed_origins=settings.allowed_origins)

    @app.exception_handler(DomainError)
    async def _domain_error(_: Request, exc: DomainError) -> JSONResponse:
        headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, TooManyRequests) else None
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=headers)

    @app.exception_handler(IntegrityError)
    async def _integrity_error(_: Request, exc: IntegrityError) -> JSONResponse:
        return JSONResponse({"detail": "Conflicting data"}, status_code=409)

    for router in (health.router, auth.router, workspaces.router, projects.router, catalog.router, runs.router):
        app.include_router(router, prefix=API_PREFIX)
    return app


app = create_app()
