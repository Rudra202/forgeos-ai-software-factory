"""Provider pool access for the API (Contract C): list providers, test a connection (0 tokens) and validate a
per-request provider/model selection.

The pool (``forge_control.providers.pool.ProviderPool``, Contract A) is ``app.state.provider_pool``; when it is absent
the server only has its default provider and selections are refused with 409. Exceptions from the pool are mapped:
``ProviderUnavailable`` (no key, Gemini not attested) → 409, any other ``ValueError`` (unknown provider/model, paid
model blocked) → 422. Pool messages never contain keys (Contract A); they are still length-capped here.
"""

from __future__ import annotations

from typing import Any

from anyio import to_thread
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, DomainError, TooManyRequests
from app.models import User
from app.security import attempt_limits
from app.services import audit

TEST_ACTION = "ai.provider_test"
#: Connection tests per user per hour (each is one models-list request to the provider, 0 tokens).
MAX_TESTS_PER_HOUR = 30
NO_POOL = "Choosing a provider is not available on this server; the default provider is used."


class InvalidSelection(DomainError):
    status_code = 422


class ProviderDisabled(ValueError):
    """A known provider that FORGE_AI_ENABLED_PROVIDERS switches off (a ValueError, so workers fail the job clearly)."""


def disabled_message(provider: str, enabled: tuple[str, ...]) -> str:
    active = ", ".join(enabled) or "none"
    return f"Provider '{provider[:40]}' is disabled on this server. Available: {active}."


class EnabledPool:
    """The provider pool restricted to the enabled providers. Disabled ones are not listed and are refused (never
    re-routed to another provider). Wraps forge_control's ProviderPool without changing it."""

    def __init__(self, pool: Any, enabled: tuple[str, ...]) -> None:
        self._pool = pool
        self.enabled = tuple(enabled)
        self.disabled = tuple(i.key for i in pool.available() if i.key != "mock" and i.key not in self.enabled)

    def _check(self, provider: str) -> None:
        if str(provider).strip().lower() in self.disabled:
            raise ProviderDisabled(disabled_message(provider, self.enabled))

    def available(self) -> list[Any]:
        return [i for i in self._pool.available() if i.key in self.enabled]

    def get(self, provider: str, model: str | None = None) -> Any:
        self._check(provider)
        return self._pool.get(provider, model)

    def test_connection(self, provider: str, model: str | None = None) -> Any:
        self._check(provider)
        return self._pool.test_connection(provider, model)


def _message(exc: BaseException) -> str:
    return (str(exc) or type(exc).__name__)[:300]


def resolve(pool: Any, provider: str, model: str | None) -> Any:
    """Return the ``LLMProvider`` for a selection, or raise a user-facing 409/422."""
    if pool is None:
        raise Conflict(NO_POOL)
    if provider.strip().lower() in getattr(pool, "disabled", ()):
        raise InvalidSelection(disabled_message(provider, pool.enabled))
    # The pool reports unknown names as ProviderUnavailable; an unknown name is a bad request, not a missing key.
    if provider.strip().lower() not in {i.key for i in pool.available()}:
        raise InvalidSelection(f"Unknown provider '{provider[:40]}'")
    try:
        return pool.get(provider, model)
    except ValueError as exc:
        if type(exc).__name__ == "ProviderUnavailable":
            raise Conflict(f"Provider '{provider}' is not available: {_message(exc)}") from None
        raise InvalidSelection(f"Invalid provider selection: {_message(exc)}") from None


def validate_selection(pool: Any, selection: Any | None) -> dict[str, Any] | None:
    """Validate an optional ``ProviderSelection`` and return the JSON form stored with the job/version."""
    if selection is None:
        return None
    provider = resolve(pool, selection.provider, selection.model)
    model = selection.model or getattr(provider, "model", None)
    return {"provider": selection.provider, "model": model}


def default_info(provider_selection: Any) -> dict[str, Any]:
    simulated = bool(getattr(provider_selection, "simulated", True))
    return {"mode": "mock" if simulated else "real",
            "provider": "mock" if simulated else str(getattr(provider_selection, "active", "mock")),
            "model": None if simulated else getattr(getattr(provider_selection, "provider", None), "model", None)}


def list_providers(pool: Any, provider_selection: Any) -> dict[str, Any]:
    infos = [] if pool is None else [
        {"key": i.key, "label": i.label, "configured": bool(i.configured), "models": list(i.models),
         "default_model": i.default_model, "free_tier": i.free_tier, "note": i.note}
        for i in pool.available() if i.key != "mock"]
    return {"providers": infos, "default": default_info(provider_selection), "selection_available": pool is not None}


async def test_connection(db: AsyncSession, user: User, pool: Any, provider: str, model: str | None, *,
                          ip: str | None) -> dict[str, Any]:
    """Rate-limited connection test. The pool only lists models (no completion, 0 tokens); runs off the event loop."""
    if pool is None:
        raise Conflict(NO_POOL)
    if provider in getattr(pool, "disabled", ()):
        raise InvalidSelection(disabled_message(provider, pool.enabled))
    known = {i.key for i in pool.available()}
    if provider not in known or provider == "mock":
        raise InvalidSelection(f"Unknown provider '{provider}'")
    wait = await attempt_limits.retry_after(db, actions=(TEST_ACTION,), limit=MAX_TESTS_PER_HOUR, window_seconds=3600,
                                            actor_id=user.id)
    if wait is not None:
        raise TooManyRequests("Too many connection tests. Try again later.", retry_after=wait)
    audit.record(db, TEST_ACTION, actor_id=user.id, ip=ip, target_type="ai_provider", target_id=provider,
                 details={"model": model})
    await db.commit()  # counts toward the limit even if the provider call below is slow or fails
    try:
        result = await to_thread.run_sync(pool.test_connection, provider, model)
    except Exception as exc:  # noqa: BLE001 - never leak details; report a generic error state
        return {"provider": provider, "ok": False, "kind": "error", "message": f"Connection test failed ({type(exc).__name__})",
                "latency_ms": 0, "model": model or "", "free_tier": "unverified"}
    return {"provider": provider, "ok": bool(result.ok), "kind": str(result.kind), "message": str(result.message)[:300],
            "latency_ms": max(0, int(result.latency_ms)), "model": str(result.model), "free_tier": result.free_tier}
