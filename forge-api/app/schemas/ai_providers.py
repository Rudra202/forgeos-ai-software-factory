"""Provider selection and connection-test shapes (Contract C). Keys are never part of any request or response."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from app.schemas.common import InputModel, OutputModel

ProviderKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32, pattern=r"^[a-z0-9_-]+$")]
ModelId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[A-Za-z0-9._:/-]+$")]
FreeTier = Literal["verified", "attested", "unverified"]


class ProviderSelection(InputModel):
    """Optional per-request choice of provider/model; validated against the server's provider pool."""

    provider: ProviderKey
    model: ModelId | None = None


class ProviderInfoOut(OutputModel):
    key: str
    label: str
    configured: bool
    models: list[str]
    default_model: str
    free_tier: FreeTier
    note: str | None


class ServerDefaultOut(OutputModel):
    mode: Literal["real", "mock"]
    provider: str
    model: str | None


class ProvidersOut(OutputModel):
    providers: list[ProviderInfoOut]
    default: ServerDefaultOut
    #: False when the server has no provider pool: per-request selection is then refused (409).
    selection_available: bool


class ConnectionTestIn(InputModel):
    model: ModelId | None = None


class ConnectionTestOut(OutputModel):
    provider: str
    ok: bool
    kind: str
    message: str
    latency_ms: int = Field(ge=0)
    model: str
    free_tier: FreeTier
