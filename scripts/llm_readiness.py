"""Offline readiness check for the AI provider configuration. Never contacts a model API; never prints the key.

    python -m uv run python scripts/llm_readiness.py

Reports which provider would actually be used (and why it falls back to the mock), the model, the retry and
token limits, whether the SDK is installed, and whether engineering patch generation would call the model at all.
Exit code 0 means a real provider is selected and patch generation is enabled; 1 means NOT READY for live AI.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "forge-api"))
sys.path.insert(0, str(ROOT / "forge-control"))

from forge_control.providers.factory import build_provider  # noqa: E402

from app.core.config import Settings  # noqa: E402


def check(settings: Settings, *, out=print) -> int:
    key = settings.llm_api_key.get_secret_value() if settings.llm_api_key else ""
    out(f"FORGE_LLM_PROVIDER     = {settings.llm_provider}")
    out(f"FORGE_LLM_MODEL        = {settings.llm_model or '(provider default)'}")
    out(f"FORGE_LLM_API_KEY      = {'set' if key else 'NOT SET'}")  # presence only, never the value
    out(f"FORGE_LLM_MAX_RETRIES  = {settings.llm_max_retries}; max output tokens = {settings.llm_max_output_tokens}")
    sdk = importlib.util.find_spec("anthropic") is not None
    out(f"anthropic SDK          = {'installed' if sdk else 'NOT INSTALLED'}")
    # Building the provider only constructs a client object; no request is sent.
    selection = build_provider(settings.llm_provider, api_key=key or None, model=settings.llm_model,
                               max_retries=settings.llm_max_retries, max_output_tokens=settings.llm_max_output_tokens)
    model = None if selection.simulated else getattr(selection.provider, "model", None)
    out(f"Selected provider      = {selection.active}{' (SIMULATED - no real AI)' if selection.simulated else ''}"
        f"{f', model {model}' if model else ''}")
    if selection.fallback_reason:
        out(f"Mock fallback reason   = {selection.fallback_reason}")
    out(f"AI patch generation    = {'ON' if settings.engineering_use_llm else 'OFF (FORGE_ENGINEERING_USE_LLM)'}")
    out(f"AI repository analysis = {'ON' if settings.intelligence_use_llm else 'OFF (FORGE_INTELLIGENCE_USE_LLM)'}")
    ready = not selection.simulated and settings.engineering_use_llm
    if ready:
        out("READY: a real provider is configured. The first live request will verify the key and model.")
    else:
        todo = []
        if selection.simulated:
            todo.append("set FORGE_LLM_PROVIDER=anthropic and FORGE_LLM_API_KEY" + ("" if sdk else ", install 'anthropic'"))
        if not settings.engineering_use_llm:
            todo.append("set FORGE_ENGINEERING_USE_LLM=true")
        out("NOT READY for live AI: " + "; ".join(todo) + ". Until then output is clearly labelled simulated/placeholder.")
    return 0 if ready else 1


if __name__ == "__main__":
    sys.exit(check(Settings()))
