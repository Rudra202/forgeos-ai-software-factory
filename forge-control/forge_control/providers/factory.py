"""Configurable provider selection.

Fallback policy (deliberate):
* **Configuration-time** fallback only: if a real provider is selected but cannot be built (no key,
  SDK missing), the mock is used and ``ProviderSelection.fallback_reason`` says why, so the UI labels
  output as simulated.
* **Runtime** errors from a real provider are never papered over with mock output: the step fails
  (and may retry). Substituting mock text for a failed real call would be a fake success.
"""

from __future__ import annotations

from dataclasses import dataclass

from forge_control.providers.base import LLMProvider
from forge_control.providers.mock import MockProvider

SUPPORTED = ("mock", "anthropic")


@dataclass(frozen=True)
class ProviderSelection:
    provider: LLMProvider
    requested: str
    active: str
    simulated: bool
    fallback_reason: str | None = None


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
    return _fallback(requested, f"unknown provider '{requested}' (supported: {', '.join(SUPPORTED)})")


def _fallback(requested: str, reason: str) -> ProviderSelection:
    return ProviderSelection(MockProvider(), requested, "mock", simulated=True, fallback_reason=reason)
