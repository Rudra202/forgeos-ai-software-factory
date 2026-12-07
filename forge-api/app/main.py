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
from forge_control.appbuilder import build_preview_provider
from forge_control.decisions import build_decision_engine
from forge_control.execution import DisabledRunner
from forge_control.execution.sandbox import build_sandbox_provider
from forge_control.providers import build_provider
from forge_control.providers.pool import ProviderPool
from forge_control.registry.bootstrap import build_default_registries
from forge_control.workflows import WorkflowEngine
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app import __version__
from app.api.routes import (
    activity,
    ai_providers,
    appbuilder,
    auth,
    catalog,
    engineering,
    execution,
    github,
    health,
    intelligence,
    projects,
    runs,
    workspaces,
)
from app.core.config import Settings, get_settings
from app.core.db import build_engine, build_sessionmaker
from app.core.errors import DomainError, TooManyRequests
from app.core.request_id import RequestIdMiddleware, install_log_record_factory
from app.integrations.github import GitHubError, build_github_provider
from app.security.credentials import CredentialCipher, CredentialError
from app.security.csrf import CSRFMiddleware
from app.security.rate_limit import LoginRateLimiter, RequestRateLimiter
from app.services import ai_providers as ai_provider_service
from app.services.analysis_worker import AnalysisWorker
from app.services.appbuilder_worker import AppBuilderWorker
from app.services.engineering_worker import EngineeringWorker
from app.services.execution_worker import ExecutionWorker, record_environment
from app.services.github import GitHubIntegration
from app.services.github_tokens import InstallationTokens
from app.services.ingestion import IngestionWorker
from app.services.ingestion_archive import Limits
from app.services.intelligence import limits as intelligence_limits
from app.services.run_dispatcher import RunDispatcher

API_PREFIX = "/api/v1"
log = logging.getLogger("forgeos")


def _secret(value) -> str | None:
    return value.get_secret_value() if value is not None else None


class UnsafeConfiguration(RuntimeError):
    """Raised at startup when production settings are unsafe. Lists setting names, never their values."""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    install_log_record_factory()
    is_prod = settings.env == "production"
    if problems := settings.production_problems():
        raise UnsafeConfiguration("Refusing to start with unsafe production settings: " + "; ".join(problems))

    # forge-control wiring (built once; registries are validated at construction).
    registries = build_default_registries()
    provider_selection = build_provider(settings.llm_provider, api_key=_secret(settings.llm_api_key),
                                        model=settings.llm_model, max_retries=settings.llm_max_retries,
                                        max_output_tokens=settings.llm_max_output_tokens)
    # User-selectable free-tier providers (Groq / Gemini / OpenRouter). Keys stay inside the pool; the server default
    # above is still what runs when a request names no provider.
    # Only FORGE_AI_ENABLED_PROVIDERS are listed/selectable (default: Groq); disabled ones are refused, never re-routed.
    provider_pool = ai_provider_service.EnabledPool(
        ProviderPool(settings.provider_credentials(), gemini_attested=settings.gemini_free_tier_attested,
                     max_retries=settings.llm_max_retries, max_output_tokens=settings.llm_max_output_tokens),
        settings.ai_enabled_providers)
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

    # GitHub + credential encryption: misconfiguration fails fast in every environment (no default key).
    if github_problems := settings.github_problems():
        raise UnsafeConfiguration("GitHub integration is misconfigured: " + "; ".join(github_problems))
    cipher = None
    if settings.credential_encryption_key is not None:
        try:
            cipher = CredentialCipher(settings.credential_encryption_key.get_secret_value(),
                                      [k.get_secret_value() for k in settings.credential_decryption_keys])
        except CredentialError as exc:
            raise UnsafeConfiguration(f"Invalid credential encryption key configuration: {exc}") from None
    try:
        github_selection = build_github_provider(settings)
    except GitHubError as exc:
        raise UnsafeConfiguration(f"GitHub provider could not be built: {exc}") from None
    tokens = InstallationTokens(cipher, github_selection.provider) if cipher and github_selection.provider else None
    github_integration = GitHubIntegration(selection=github_selection, tokens=tokens,
                                           limiter=RequestRateLimiter(settings.github_requests_per_minute, 60))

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
    sync_maker = sessionmaker(sync_engine, expire_on_commit=False) if sync_engine is not None else None
    analysis_worker: AnalysisWorker | None = None
    if sync_maker is not None:
        analysis_worker = AnalysisWorker(
            maker=sync_maker, provider=provider_selection.provider,
            decisions=decision_selection.engine, limits=intelligence_limits(settings),
            use_llm=settings.intelligence_use_llm, workers=settings.intelligence_workers,
        )
    engineering_worker: EngineeringWorker | None = None
    if sync_maker is not None:
        engineering_worker = EngineeringWorker(
            maker=sync_maker, provider=provider_selection.provider, decisions=decision_selection.engine,
            limits=intelligence_limits(settings), use_llm=settings.engineering_use_llm,
            workers=settings.engineering_workers, pool=provider_pool,
        )
    # App Builder: agent pipeline (model calls + static inspection + storage); generated code is never executed.
    # Preview provider: detection only in this phase (no validated runtime), so previews are recorded as blocked.
    preview_provider = build_preview_provider(settings.app_builder_preview_provider)
    appbuilder_worker: AppBuilderWorker | None = None
    if sync_maker is not None:
        appbuilder_worker = AppBuilderWorker(
            maker=sync_maker, provider=provider_selection.provider, simulated=provider_selection.simulated,
            max_tokens=settings.llm_max_output_tokens, timeout_s=float(settings.app_builder_timeout_seconds),
            workers=settings.app_builder_workers, ai_review=settings.app_builder_ai_review,
            max_improve_rounds=settings.app_builder_max_improve_rounds, preview_provider=preview_provider,
            pool=provider_pool,
        )
    # Sandbox provider follows execution_mode. Only a validated runtime may execute; none exists in this phase, so both
    # choices report BLOCKED (docker is detection only). Tests may replace app.state.sandbox_provider.
    sandbox_provider = build_sandbox_provider(settings.execution_mode)
    execution_worker: ExecutionWorker | None = None
    if sync_maker is not None:
        execution_worker = ExecutionWorker(
            maker=sync_maker, provider=sandbox_provider, limits=intelligence_limits(settings),
            workers=settings.execution_workers, max_running_per_workspace=settings.execution_max_running_per_workspace,
        )
    ingestion_worker: IngestionWorker | None = None
    if sync_engine is not None and tokens is not None:
        ingestion_worker = IngestionWorker(
            maker=sessionmaker(sync_engine, expire_on_commit=False), provider=github_selection.provider, tokens=tokens,
            limits=Limits(max_files=settings.ingest_max_files, max_file_bytes=settings.ingest_max_file_bytes,
                          max_total_bytes=settings.ingest_max_total_bytes),
            max_archive_bytes=settings.ingest_max_archive_bytes, workers=settings.ingest_workers,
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
        if ingestion_worker is not None and app.state.active_lifespans == 1:
            await asyncio.to_thread(ingestion_worker.start)  # includes interrupted-ingestion recovery
        if analysis_worker is not None and app.state.active_lifespans == 1:
            await asyncio.to_thread(analysis_worker.start)  # includes interrupted-analysis recovery
        if engineering_worker is not None and app.state.active_lifespans == 1:
            await asyncio.to_thread(engineering_worker.start)  # includes interrupted-job recovery
        if appbuilder_worker is not None and app.state.active_lifespans == 1:
            await asyncio.to_thread(appbuilder_worker.start)  # includes interrupted-build recovery
        if execution_worker is not None and app.state.active_lifespans == 1:
            execution_worker.provider = app.state.sandbox_provider
            await asyncio.to_thread(execution_worker.start)  # includes interrupted-execution recovery
            await asyncio.to_thread(record_environment, sync_maker, app.state.sandbox_provider)
        try:
            yield
        finally:
            app.state.active_lifespans -= 1
            if app.state.active_lifespans == 0:
                if dispatcher is not None:
                    await asyncio.to_thread(dispatcher.stop)
                if ingestion_worker is not None:
                    await asyncio.to_thread(ingestion_worker.stop)
                if analysis_worker is not None:
                    await asyncio.to_thread(analysis_worker.stop)
                if engineering_worker is not None:
                    await asyncio.to_thread(engineering_worker.stop)
                if execution_worker is not None:
                    await asyncio.to_thread(execution_worker.stop)
                if appbuilder_worker is not None:
                    await asyncio.to_thread(appbuilder_worker.stop)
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
    app.state.provider_pool = provider_pool
    app.state.decision_selection = decision_selection
    app.state.dispatcher = dispatcher
    app.state.sync_engine = sync_engine
    app.state.github = github_integration
    app.state.ingestion_worker = ingestion_worker
    app.state.analysis_worker = analysis_worker
    app.state.engineering_worker = engineering_worker
    app.state.execution_worker = execution_worker
    app.state.appbuilder_worker = appbuilder_worker
    app.state.preview_provider = preview_provider
    app.state.sandbox_provider = sandbox_provider
    app.state.explain_limiter = RequestRateLimiter(settings.intelligence_explain_per_minute, 60)
    app.state.sync_maker = sync_maker

    # The GitHub webhook is HMAC-authenticated and never reads the session cookie (see github_webhooks.py).
    app.add_middleware(CSRFMiddleware, allowed_origins=settings.allowed_origins,
                       exempt_post_paths=frozenset({f"{API_PREFIX}/github/webhook"}))

    @app.exception_handler(DomainError)
    async def _domain_error(_: Request, exc: DomainError) -> JSONResponse:
        headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, TooManyRequests) else None
        return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=headers)

    @app.exception_handler(IntegrityError)
    async def _integrity_error(_: Request, exc: IntegrityError) -> JSONResponse:
        return JSONResponse({"detail": "Conflicting data"}, status_code=409)

    # Outermost: every response (including CSRF refusals and unexpected errors, which it turns into a generic 500 with
    # a reference) carries the correlation ID.
    app.add_middleware(RequestIdMiddleware)

    for router in (health.router, auth.router, workspaces.router, projects.router, catalog.router, runs.router,
                   github.router, intelligence.router, engineering.router, execution.router, appbuilder.router, activity.router,
                   ai_providers.router):
        app.include_router(router, prefix=API_PREFIX)
    return app


app = create_app()
