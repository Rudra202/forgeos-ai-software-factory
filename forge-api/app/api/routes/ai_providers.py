"""AI provider endpoints (under /api/v1; mutations need the CSRF header). No key is ever returned."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.schemas.ai_providers import ConnectionTestIn, ConnectionTestOut, ProviderKey, ProvidersOut
from app.security.deps import DB, Client, CurrentUser
from app.services import ai_providers as service

router = APIRouter(tags=["ai-providers"])


def pool_of(request: Request):
    return getattr(request.app.state, "provider_pool", None)


@router.get("/ai/providers", response_model=ProvidersOut)
async def list_providers(request: Request, user: CurrentUser) -> ProvidersOut:
    return ProvidersOut.model_validate(service.list_providers(pool_of(request),
                                                              getattr(request.app.state, "provider_selection", None)))


@router.post("/ai/providers/{key}/test", response_model=ConnectionTestOut)
async def test_provider(key: ProviderKey, request: Request, user: CurrentUser, db: DB, client: Client,
                        body: ConnectionTestIn | None = None) -> ConnectionTestOut:
    result = await service.test_connection(db, user, pool_of(request), key, body.model if body else None, ip=client.ip)
    return ConnectionTestOut.model_validate(result)
