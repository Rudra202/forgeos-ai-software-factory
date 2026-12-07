"""User-selectable pool of free-tier providers: Groq, Gemini and OpenRouter (contract: AI_SPRINT_COORDINATION.md P2.2).

* ``available()`` describes each provider for the UI. The mock is never offered as a choice.
* ``get()`` returns a provider for ``(provider, model)``, cached. It raises ``ProviderUnavailable`` (no key; Gemini
  without the operator's free-tier attestation) or ``PaidModelBlocked`` (model outside the free policy). It does no
  network I/O.
* Live free-tier proof happens once per ``(provider, model)`` before the first real completion, and on demand in
  ``test_connection()``. Both use only the provider's models endpoint (0 tokens):
  - OpenRouter: the model must be listed with non-empty ``pricing`` whose every field (prompt, completion, request,
    image, web_search, internal_reasoning, cache, ...) is zero; anything non-zero or unparseable is blocked.
  - Gemini: the model must be listed by Google's models API (pricing is not exposed, hence the attestation).
  - Groq: the allowlist comes from Groq's published free-tier table; ``test_connection`` confirms the key and model.
  ``test_connection`` for OpenRouter also calls ``GET /api/v1/key`` (0 tokens) so a bad key fails as ``auth``; only
  the non-secret ``is_free_tier`` flag is reported (never the key, its label or usage).
  A failed proof raises ``ProviderError`` from ``complete()`` (kind ``paid_blocked``, ``not_found``, ...), so the step
  fails visibly. Nothing falls back to another provider, model or mock.
* Keys are never placed in messages, results, ``repr`` or logs.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from forge_control.providers.base import Completion, CompletionRequest, LLMProvider, ProviderError
from forge_control.providers.openai_compat import (
    MAX_RESPONSE_BYTES,
    OPENER,
    PRESETS,
    FREE_MODELS,
    OpenAICompatProvider,
    PaidModelBlocked,
    Response,
    Transport,
    check_free_model,
)

FreeTier = Literal["verified", "attested", "unverified"]
#: (url, headers, timeout) -> (status, lower-cased headers, body)
ListTransport = Callable[[str, dict[str, str], float], Response]

POOL_PROVIDERS = ("groq", "gemini", "openrouter")
MODELS_ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1/models",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/models",
    "openrouter": "https://openrouter.ai/api/v1/models",
}
#: OpenRouter's model list is public, so test_connection also checks the key here (0 tokens).
OPENROUTER_KEY_ENDPOINT = "https://openrouter.ai/api/v1/key"
#: Suggested OpenRouter choices; any ``vendor/model:free`` is accepted, and every one is pricing-checked live first.
OPENROUTER_SUGGESTED = ("google/gemma-4-31b-it:free", "google/gemma-4-26b-a4b-it:free")
LIST_TIMEOUT_S = 10.0
#: A free-tier proof is re-checked after this long (pricing and model availability can change while the API runs).
VERIFY_TTL_S = 3600.0
_now = time.monotonic  # patched in tests


class ProviderUnavailable(ValueError):
    """The provider cannot be used: not configured, or (Gemini) free tier not attested."""


@dataclass(frozen=True)
class ProviderInfo:
    key: str
    label: str
    configured: bool
    models: tuple[str, ...]
    default_model: str
    free_tier: FreeTier
    note: str | None


@dataclass(frozen=True)
class ConnectionResult:
    ok: bool
    #: ok|auth|permission|not_found|rate_limit|timeout|unavailable|paid_blocked|not_configured|error
    kind: str
    message: str
    latency_ms: int
    model: str
    free_tier: FreeTier


def urllib_get(url: str, headers: dict[str, str], timeout: float) -> Response:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with OPENER.open(req, timeout=timeout) as resp:  # fixed https endpoints only; redirects are not followed
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, exc.read(MAX_RESPONSE_BYTES + 1)


class _Failure(Exception):
    def __init__(self, kind: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retryable = retryable


class _VerifiedProvider(LLMProvider):
    """Proves the model is free/live (once, via the pool) before delegating to the real adapter."""

    def __init__(self, pool: ProviderPool, inner: OpenAICompatProvider) -> None:
        self._pool = pool
        self._inner = inner
        self.name = inner.name
        self.model = inner.model

    def __repr__(self) -> str:
        return f"VerifiedProvider(provider={self.name!r}, model={self.model!r})"

    def complete(self, request: CompletionRequest) -> Completion:
        self._pool._ensure_verified(self.name, self.model)
        return self._inner.complete(request)


class ProviderPool:
    def __init__(self, credentials: Mapping[str, str | None], *, gemini_attested: bool = False, max_retries: int = 2,
                 max_output_tokens: int = 16_000, transport: Transport | None = None,
                 list_transport: ListTransport | None = None) -> None:
        self._keys = {p: (credentials.get(p) or "").strip() or None for p in POOL_PROVIDERS}
        self._gemini_attested = bool(gemini_attested)
        self._max_retries = max_retries
        self._max_output_tokens = max_output_tokens
        self._transport = transport
        self._list = list_transport or urllib_get
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, str], LLMProvider] = {}
        #: (provider, model) -> monotonic time of the last successful proof.
        self._verified: dict[tuple[str, str], float] = {}

    def __repr__(self) -> str:
        configured = [p for p in POOL_PROVIDERS if self._keys[p]]
        return f"ProviderPool(configured={configured})"

    # ---- descriptions -------------------------------------------------------------------------------------------
    def available(self) -> list[ProviderInfo]:
        return [self._info(p) for p in POOL_PROVIDERS]

    def _info(self, provider: str) -> ProviderInfo:
        preset = PRESETS[provider]
        configured = self._keys[provider] is not None
        note: str | None = None
        if provider == "groq":
            models = tuple(sorted(FREE_MODELS["groq"]))
            tier: FreeTier = "verified"
        elif provider == "gemini":
            models = tuple(sorted(FREE_MODELS["gemini"]))
            tier = "attested" if self._gemini_attested else "unverified"
            if not self._gemini_attested:
                note = "Real calls are blocked until FORGE_GEMINI_FREE_TIER_ATTESTED=true (no billing on the key)."
            else:
                note = "Free tier attested by the operator; each model is confirmed live before first use."
        else:
            models = tuple(dict.fromkeys((preset.default_model, *OPENROUTER_SUGGESTED)))
            with self._lock:
                proven = any(k[0] == "openrouter" and self._fresh(k) for k in self._verified)
            tier = "verified" if proven else "unverified"
            note = "Only ':free' models; $0 pricing is checked against the live model list before first use."
        if not configured:
            note = "Not configured (no API key)." if note is None else f"Not configured (no API key). {note}"
        return ProviderInfo(provider, preset.label, configured, models, preset.default_model, tier, note)

    # ---- providers ----------------------------------------------------------------------------------------------
    def get(self, provider: str, model: str | None = None) -> LLMProvider:
        provider, model = self._resolve(provider, model)
        key = self._keys[provider]
        if key is None:
            raise ProviderUnavailable(f"{PRESETS[provider].label} is not configured (no API key)")
        check_free_model(provider, model)
        if provider == "gemini" and not self._gemini_attested:
            raise ProviderUnavailable("Gemini real calls are blocked until FORGE_GEMINI_FREE_TIER_ATTESTED=true")
        with self._lock:
            cached = self._cache.get((provider, model))
            if cached is None:
                inner = OpenAICompatProvider(provider, key, model, max_retries=self._max_retries,
                                             transport=self._transport, max_output_tokens=self._max_output_tokens)
                cached = inner if provider == "groq" else _VerifiedProvider(self, inner)
                self._cache[(provider, model)] = cached
            return cached

    def _resolve(self, provider: str, model: str | None) -> tuple[str, str]:
        name = (provider or "").strip().lower()
        if name not in POOL_PROVIDERS:
            raise ProviderUnavailable(f"Unknown provider '{provider}' (choose one of: {', '.join(POOL_PROVIDERS)})")
        return name, ((model or "").strip() or PRESETS[name].default_model)

    def _fresh(self, key: tuple[str, str]) -> bool:
        """Caller holds the lock."""
        proved_at = self._verified.get(key)
        return proved_at is not None and _now() - proved_at < VERIFY_TTL_S

    def _mark_verified(self, provider: str, model: str) -> None:
        with self._lock:
            self._verified[(provider, model)] = _now()

    def _ensure_verified(self, provider: str, model: str) -> None:
        with self._lock:
            if self._fresh((provider, model)):
                return
            self._verified.pop((provider, model), None)  # expired: prove again before the next call
        try:
            self._prove(provider, model)
        except _Failure as failure:
            raise ProviderError(failure.message, kind=failure.kind, retryable=failure.retryable) from None
        self._mark_verified(provider, model)

    # ---- connection test ----------------------------------------------------------------------------------------
    def test_connection(self, provider: str, model: str | None = None) -> ConnectionResult:
        started = time.monotonic()
        try:
            provider, model = self._resolve(provider, model)
        except ProviderUnavailable as exc:
            return ConnectionResult(False, "error", str(exc), 0, model or "", "unverified")
        tier = self._info(provider).free_tier

        def result(ok: bool, kind: str, message: str, free_tier: FreeTier = tier) -> ConnectionResult:
            return ConnectionResult(ok, kind, message, int((time.monotonic() - started) * 1000), model, free_tier)

        if self._keys[provider] is None:
            return result(False, "not_configured", f"{PRESETS[provider].label} is not configured (no API key)")
        try:
            check_free_model(provider, model)
        except PaidModelBlocked as exc:
            return result(False, "paid_blocked", str(exc))
        account = ""
        try:
            if provider == "openrouter":
                account = self._openrouter_account()
            self._prove(provider, model)
        except _Failure as failure:
            return result(False, failure.kind, failure.message)
        self._mark_verified(provider, model)
        label = PRESETS[provider].label
        if provider == "openrouter":
            return result(True, "ok", f"Connected to {label}; {model} is listed with $0 pricing{account}", "verified")
        if provider == "gemini" and not self._gemini_attested:
            return result(True, "ok", f"Connected to {label}; {model} is live. Real calls stay blocked until "
                                      "FORGE_GEMINI_FREE_TIER_ATTESTED=true")
        return result(True, "ok", f"Connected to {label}; {model} is available")

    # ---- live proof (models endpoint only, 0 tokens) ------------------------------------------------------------
    def _prove(self, provider: str, model: str) -> None:
        entry = self._list_models(provider).get(model)
        label = PRESETS[provider].label
        if entry is None:
            raise _Failure("not_found", f"{label} does not list model {model} for this key")
        if provider == "openrouter":
            pricing = entry.get("pricing") if isinstance(entry.get("pricing"), dict) else {}
            # Every listed price (request, image, web_search, internal_reasoning, cache, ...) must be zero, and
            # prompt/completion must be present; anything missing, non-zero or unparseable counts as paid.
            if (not pricing or not _is_zero(pricing.get("prompt")) or not _is_zero(pricing.get("completion"))
                    or not all(_is_zero(v) for v in pricing.values())):
                raise _Failure("paid_blocked", f"{model} is not priced at $0 on OpenRouter; paid models are blocked")

    def _openrouter_account(self) -> str:
        """Check the OpenRouter key (0 tokens). Returns a non-secret suffix for the result message."""
        raw = self._get("openrouter", OPENROUTER_KEY_ENDPOINT)
        try:
            data = json.loads(raw)["data"]
        except (ValueError, KeyError, TypeError):
            raise _Failure("error", "OpenRouter returned a malformed key status") from None
        free = data.get("is_free_tier") if isinstance(data, dict) else None
        if free is True:
            return " (account: free tier)"
        if free is False:
            return " (account: has paid credits; only $0 models are used)"
        return ""

    def _get(self, provider: str, url: str) -> bytes:
        label = PRESETS[provider].label
        headers = {"Accept": "application/json", "User-Agent": "forge-control",
                   "Authorization": f"Bearer {self._keys[provider]}"}
        try:
            status, _headers, raw = self._list(url, headers, LIST_TIMEOUT_S)
        except TimeoutError:
            raise _Failure("timeout", f"{label} did not answer within {LIST_TIMEOUT_S:.0f}s", True) from None
        except OSError:
            raise _Failure("unavailable", f"Could not reach the {label} API", True) from None
        if status != 200:
            raise _status_failure(label, status)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise _Failure("error", f"{label} response is too large")
        return raw

    def _list_models(self, provider: str) -> dict[str, dict[str, Any]]:
        label = PRESETS[provider].label
        raw = self._get(provider, MODELS_ENDPOINTS[provider])
        try:
            data = json.loads(raw)["data"]
            entries = {_model_id(e["id"]): e for e in data if isinstance(e, dict) and isinstance(e.get("id"), str)}
        except (ValueError, KeyError, TypeError):
            raise _Failure("error", f"{label} returned a malformed model list") from None
        return entries


def _status_failure(label: str, status: int) -> _Failure:
    if 300 <= status < 400:
        return _Failure("unavailable", f"{label} answered with an unexpected redirect (HTTP {status}); not followed")
    if status in (400, 401):
        return _Failure("auth", f"{label} rejected the API key (HTTP {status})")
    if status in (402, 403):
        return _Failure("permission", f"{label} denied access (HTTP {status})")
    if status == 404:
        return _Failure("not_found", f"{label} models endpoint not found (HTTP 404)")
    if status == 429:
        return _Failure("rate_limit", f"{label} rate limit reached", True)
    if status >= 500:
        return _Failure("unavailable", f"{label} API error (HTTP {status})", True)
    return _Failure("error", f"{label} returned HTTP {status}")


def _model_id(raw: str) -> str:
    return raw.removeprefix("models/")  # Gemini lists IDs as "models/<id>"


def _is_zero(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    try:
        return float(value) == 0.0
    except (TypeError, ValueError):
        return False
