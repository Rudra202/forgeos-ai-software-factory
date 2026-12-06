"""Claude adapter using the official ``anthropic`` SDK (optional extra: ``forge-control[anthropic]``).

Only constructed when ``FORGE_LLM_PROVIDER=anthropic`` and an API key are configured. The SDK is
imported lazily so forge-control's core stays dependency-free.

Notes for current Claude models:
* No ``temperature`` is sent (current models reject sampling parameters).
* Server-side refusal fallbacks are enabled (``fallbacks="default"``); a final ``refusal`` or a
  truncated (``max_tokens``) reply is reported as ``ProviderError`` so the step fails visibly
  rather than passing on partial output.

Safety and limits:
* The API key stays server-side in the SDK client; it is never included in errors, results or logs.
* Retries are bounded (``max_retries``, SDK exponential backoff on 408/409/429/5xx and connection errors); every
  request has an explicit timeout.
* Outbound message text passes through secret redaction, and requests above ``max_input_chars`` are refused
  before sending. ``max_tokens`` is capped by ``max_output_tokens``.
* Failures raise ``ProviderError`` with a structured ``kind`` and ``retryable``; nothing falls back to mock output.
"""

from __future__ import annotations

from typing import Any

from forge_control.intelligence.redaction import redact
from forge_control.providers.base import Completion, CompletionRequest, LLMProvider, ProviderError
from forge_control.providers.structured import schema_instructions

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
DEFAULT_MAX_INPUT_CHARS = 600_000
DEFAULT_MAX_OUTPUT_TOKENS = 16_000


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, api_key: str, model: str | None = None, *, max_retries: int = 2, client: Any = None,
                 max_input_chars: int = DEFAULT_MAX_INPUT_CHARS, max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS) -> None:
        if not api_key and client is None:
            raise ValueError("AnthropicProvider requires an API key")
        if not 0 <= max_retries <= 5:
            raise ValueError("max_retries must be between 0 and 5")
        self.model = model or DEFAULT_MODEL
        self.max_input_chars = max_input_chars
        self.max_output_tokens = max_output_tokens
        if client is None:
            import anthropic  # optional dependency

            client = anthropic.Anthropic(api_key=api_key, max_retries=max_retries)
        self._client = client

    def complete(self, request: CompletionRequest) -> Completion:
        import anthropic

        redactions = 0

        def clean(text: str) -> str:
            nonlocal redactions
            result = redact(text)
            redactions += result.count
            return result.text

        system_parts = [clean(m.content) for m in request.messages if m.role == "system"]
        if request.json_schema:
            system_parts.append(schema_instructions(request.json_schema))
        elif request.json_mode:
            system_parts.append("Respond with exactly one JSON object and nothing else.")
        messages = [{"role": m.role, "content": clean(m.content)} for m in request.messages if m.role != "system"]
        if not messages:
            raise ProviderError("At least one user message is required", kind="invalid_request")
        size = sum(len(m["content"]) for m in messages) + sum(len(p) for p in system_parts)
        if size > self.max_input_chars:
            raise ProviderError(f"Request too large ({size} characters; limit {self.max_input_chars})", kind="too_large")

        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": min(request.max_tokens, self.max_output_tokens),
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
            raise ProviderError("Anthropic authentication failed (check FORGE_LLM_API_KEY)", kind="auth") from None
        except anthropic.PermissionDeniedError:
            raise ProviderError("Anthropic API key lacks permission for this model", kind="permission") from None
        except anthropic.NotFoundError:
            raise ProviderError(f"Anthropic model not found: {self.model}", kind="not_found") from None
        except anthropic.RateLimitError:
            raise ProviderError("Anthropic rate limit reached after retries", kind="rate_limit", retryable=True) from None
        except anthropic.APITimeoutError:
            raise ProviderError(f"Anthropic request timed out after {request.timeout_s}s", kind="timeout",
                                retryable=True) from None
        except anthropic.BadRequestError:
            raise ProviderError("Anthropic rejected the request (HTTP 400)", kind="invalid_request") from None
        except anthropic.APIStatusError as exc:
            status = getattr(exc, "status_code", 0) or 0
            raise ProviderError(f"Anthropic API error (HTTP {status})", kind="server" if status >= 500 else "error",
                                retryable=status >= 500) from None
        except anthropic.APIConnectionError:
            raise ProviderError("Could not reach the Anthropic API", kind="unavailable", retryable=True) from None

        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise ProviderError(f"Model declined the request (refusal, category={category})", kind="refusal")
        if response.stop_reason == "max_tokens":
            raise ProviderError("Model output was truncated (max_tokens reached)", kind="truncated")

        text = "".join(block.text for block in response.content if getattr(block, "type", None) == "text")
        usage = getattr(response, "usage", None)
        return Completion(
            text=text,
            provider=self.name,
            model=getattr(response, "model", self.model),
            usage={
                "input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
                "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
                "redactions": redactions,
            },
            simulated=False,
        )
