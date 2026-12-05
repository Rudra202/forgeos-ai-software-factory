"""Claude adapter using the official ``anthropic`` SDK (optional extra: ``forge-control[anthropic]``).

Only constructed when ``FORGE_LLM_PROVIDER=anthropic`` and an API key are configured. The SDK is
imported lazily so forge-control's core stays dependency-free.

Notes for current Claude models:
* No ``temperature`` is sent (current models reject sampling parameters).
* Server-side refusal fallbacks are enabled (``fallbacks="default"``); a final ``refusal`` or a
  truncated (``max_tokens``) reply is reported as ``ProviderError`` so the step fails visibly
  rather than passing on partial output.
"""

from __future__ import annotations

from typing import Any

from forge_control.providers.base import Completion, CompletionRequest, LLMProvider, ProviderError
from forge_control.providers.structured import schema_instructions

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, api_key: str, model: str | None = None, *, max_retries: int = 2, client: Any = None) -> None:
        if not api_key and client is None:
            raise ValueError("AnthropicProvider requires an API key")
        self.model = model or DEFAULT_MODEL
        if client is None:
            import anthropic  # optional dependency

            client = anthropic.Anthropic(api_key=api_key, max_retries=max_retries)
        self._client = client

    def complete(self, request: CompletionRequest) -> Completion:
        import anthropic

        system_parts = [m.content for m in request.messages if m.role == "system"]
        if request.json_schema:
            system_parts.append(schema_instructions(request.json_schema))
        elif request.json_mode:
            system_parts.append("Respond with exactly one JSON object and nothing else.")
        messages = [{"role": m.role, "content": m.content} for m in request.messages if m.role != "system"]
        if not messages:
            raise ProviderError("At least one user message is required")

        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": request.max_tokens,
            "messages": messages,
            "betas": [FALLBACK_BETA],
            "fallbacks": "default",
            "timeout": request.timeout_s,
        }
        if system_parts:
            params["system"] = "\n\n".join(system_parts)

        try:
            response = self._client.beta.messages.create(**params)
        except anthropic.AuthenticationError:
            raise ProviderError("Anthropic authentication failed (check FORGE_LLM_API_KEY)") from None
        except anthropic.PermissionDeniedError:
            raise ProviderError("Anthropic API key lacks permission for this model") from None
        except anthropic.NotFoundError:
            raise ProviderError(f"Anthropic model not found: {self.model}") from None
        except anthropic.RateLimitError:
            raise ProviderError("Anthropic rate limit reached after retries") from None
        except anthropic.APITimeoutError:
            raise ProviderError(f"Anthropic request timed out after {request.timeout_s}s") from None
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Anthropic API error (HTTP {exc.status_code})") from None
        except anthropic.APIConnectionError:
            raise ProviderError("Could not reach the Anthropic API") from None

        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise ProviderError(f"Model declined the request (refusal, category={category})")
        if response.stop_reason == "max_tokens":
            raise ProviderError("Model output was truncated (max_tokens reached)")

        text = "".join(block.text for block in response.content if getattr(block, "type", None) == "text")
        usage = getattr(response, "usage", None)
        return Completion(
            text=text,
            provider=self.name,
            model=getattr(response, "model", self.model),
            usage={
                "input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
                "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
            },
            simulated=False,
        )
