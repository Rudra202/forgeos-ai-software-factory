"""Configurable provider selection.

Fallback policy (deliberate):
* **Configuration-time** fallback only: if a real provider is selected but cannot be built (no key,
  SDK missing), the mock is used and ``ProviderSelection.fallback_reason`` says why, so the UI labels
  output as simulated.
* **Paid models are never built**: a groq/openrouter model outside the free policy raises ``PaidModelBlocked``
  (a ``ValueError``) instead of falling back, so misconfiguration is a visible config error.
* **Runtime** errors from a real provider are never papered over with mock output: the step fails
  (and may retry). Substituting mock text for a failed real call would be a fake success.
"""

from __future__ import annotations

from dataclasses import dataclass

from forge_control.providers.base import LLMProvider
from forge_control.providers.mock import MockProvider

SUPPORTED = ("mock", "anthropic", "groq", "openrouter")
OPENAI_COMPAT = ("groq", "openrouter")


@dataclass(frozen=True)
class ProviderSelection:
    provider: LLMProvider
    requested: str
    active: str
    simulated: bool
    fallback_reason: str | None = None

    @property
    def mode(self) -> str:
        """``"mock"`` for simulated output, ``"real"`` when a real model answers (demo labelling is the caller's)."""
        return "mock" if self.simulated else "real"


def build_provider(name: str, *, api_key: str | None = None, model: str | None = None, max_retries: int = 2,
                   max_output_tokens: int = 16_000) -> ProviderSelection:
    requested = (name or "mock").strip().lower()
    if requested == "mock":
        return ProviderSelection(MockProvider(), requested, "mock", simulated=True)
    if requested == "anthropic":
        if not api_key:
            return _fallback(requested, "FORGE_LLM_API_KEY is not set")
        try:
            from forge_control.providers.anthropic import AnthropicProvider

            provider = AnthropicProvider(api_key, model, max_retries=max_retries, max_output_tokens=max_output_tokens)
            return ProviderSelection(provider, requested, "anthropic", simulated=False)
        except ImportError:
            return _fallback(requested, "the 'anthropic' package is not installed")
    if requested in OPENAI_COMPAT:
        from forge_control.providers.openai_compat import OpenAICompatProvider, check_free_model

        if model:
            check_free_model(requested, model.strip())  # paid model: raise even when the key is missing
        if not api_key:
            return _fallback(requested, "FORGE_LLM_API_KEY is not set")
        if requested == "openrouter":
            # Same live $0-pricing proof as per-request selections (ProviderPool) before the first call.
            from forge_control.providers.pool import ProviderPool

            provider = ProviderPool({"openrouter": api_key}, max_retries=max_retries,
                                    max_output_tokens=max_output_tokens).get("openrouter", model)
        else:
            provider = OpenAICompatProvider(requested, api_key, model, max_retries=max_retries,
                                            max_output_tokens=max_output_tokens)
        return ProviderSelection(provider, requested, requested, simulated=False)
    return _fallback(requested, f"unknown provider '{requested}' (supported: {', '.join(SUPPORTED)})")


def _fallback(requested: str, reason: str) -> ProviderSelection:
    return ProviderSelection(MockProvider(), requested, "mock", simulated=True, fallback_reason=reason)
