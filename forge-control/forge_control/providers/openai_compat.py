"""OpenAI-compatible chat adapter for free-tier providers: Groq, OpenRouter and Gemini.

Uses only the standard library (forge-control core stays dependency-free). Endpoints are fixed constants per preset
(no configurable base URL). Contract: AI_SPRINT_COORDINATION.md §2-§3.

Paid-model policy (hard block, no override):
* ``groq``: only models on the built-in free-tier allowlist (``FREE_MODELS``).
* ``openrouter``: only pinned ``vendor/model:free`` variants; no ``models``/fallback list is ever sent.
  ``ProviderPool`` additionally proves $0 pricing from the live ``/models`` list before the first call.
* ``gemini``: only models on a small allowlist; ``ProviderPool`` requires the operator's free-tier attestation and
  confirms the model is live via the models API before the first call. ``build_provider`` does not offer it.
A model outside the policy raises ``PaidModelBlocked`` (a ``ValueError``) at construction. Nothing ever falls
back to another real model, and runtime failures are never replaced with mock output.
Note: the allowlist proves the *model* has a free tier; whether a key's account is billed is the account's setting.

Safety and limits:
* The API key stays in this object; it is never put into errors, results or logs.
* Every request has an explicit timeout. Retries are bounded (``max_retries``), only for 429/5xx/connection errors,
  with backoff that honours ``Retry-After``; total waiting across retries is capped at ``MAX_TOTAL_RETRY_WAIT_S``.
* JSON output is requested via instructions in the system prompt (no ``response_format``); callers validate it.
* Outbound text passes through secret redaction; oversized requests are refused before sending.
* Failures raise ``ProviderError`` with a structured ``kind`` and ``retryable``.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from forge_control.intelligence.redaction import redact
from forge_control.providers.base import Completion, CompletionRequest, LLMProvider, ProviderError
from forge_control.providers.structured import schema_instructions

DEFAULT_MAX_INPUT_CHARS = 400_000
#: Hard cap on max_tokens for free models (per-preset caps may be lower).
MAX_OUTPUT_TOKENS = 8_192
#: Rough token estimate used for pre-send budget checks.
CHARS_PER_TOKEN = 4
MAX_TOTAL_RETRY_WAIT_S = 10.0
MAX_RESPONSE_BYTES = 8 * 1024 * 1024

#: (status, lower-cased headers, body) returned by a transport.
Response = tuple[int, dict[str, str], bytes]
Transport = Callable[[str, dict[str, str], bytes, float], Response]


class PaidModelBlocked(ValueError):
    """The configured model is not known to be free; paid models are refused at build time."""


@dataclass(frozen=True)
class Preset:
    label: str
    endpoint: str
    default_model: str
    #: Cap on max_tokens sent.
    max_output_tokens: int = MAX_OUTPUT_TOKENS
    #: Refuse before sending when estimated input tokens + max_tokens exceed this (None: no check).
    request_token_budget: int | None = None


PRESETS: dict[str, Preset] = {
    # Groq free tier (console.groq.com/docs/rate-limits): 8K TPM, and max_tokens counts against it.
    "groq": Preset("Groq", "https://api.groq.com/openai/v1/chat/completions", "openai/gpt-oss-120b",
                   max_output_tokens=3_000, request_token_budget=7_500),
    # Conservative: Gemini 2.5 models think by default and thinking tokens count against max_tokens.
    "gemini": Preset("Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                     "gemini-2.5-flash", max_output_tokens=4_096),
    "openrouter": Preset("OpenRouter", "https://openrouter.ai/api/v1/chat/completions",
                         "google/gemma-4-31b-it:free"),  # was llama-3.3-70b:free (withdrawn 2026-12)
}

#: Models with a free tier. Anything else is refused (paid-model hard block).
FREE_MODELS: dict[str, frozenset[str]] = {
    # Only the models Groq's free-tier rate-limit table lists (verified by T1 against the live docs).
    "groq": frozenset({"openai/gpt-oss-120b", "openai/gpt-oss-20b"}),
    # Small allowlist; each ID must still be confirmed live via Google's models API before a real call (pool.py).
    "gemini": frozenset({"gemini-2.5-flash", "gemini-2.5-flash-lite"}),
}


def check_free_model(provider: str, model: str) -> None:
    """Raise ``PaidModelBlocked`` unless ``model`` is a known free model on ``provider``."""
    if provider == "openrouter":
        vendor, _, rest = model.partition("/")
        if vendor and rest.endswith(":free") and len(rest) > len(":free") and vendor != "openrouter":
            return
        raise PaidModelBlocked(f"Model '{model}' is not a free OpenRouter model (only 'vendor/model:free' is allowed)")
    allowed = FREE_MODELS.get(provider)
    if allowed is None or model not in allowed:
        raise PaidModelBlocked(f"Model '{model}' is not on the {provider} free-tier allowlist; paid models are blocked")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: urllib would forward the Authorization header to the new (possibly foreign) host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201
        return None  # the 3xx surfaces as an HTTPError and is reported, not followed


#: Opener without redirect following (and without proxy auth or cookie handlers).
OPENER = urllib.request.build_opener(_NoRedirect)


def urllib_transport(url: str, headers: dict[str, str], body: bytes, timeout: float) -> Response:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with OPENER.open(req, timeout=timeout) as resp:  # fixed https endpoints only; redirects are not followed
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, exc.read(MAX_RESPONSE_BYTES + 1)


class OpenAICompatProvider(LLMProvider):
    def __init__(self, provider: str, api_key: str, model: str | None = None, *, max_retries: int = 2,
                 transport: Transport | None = None, sleep: Callable[[float], None] = time.sleep,
                 max_input_chars: int = DEFAULT_MAX_INPUT_CHARS, max_output_tokens: int = MAX_OUTPUT_TOKENS) -> None:
        if provider not in PRESETS:
            raise ValueError(f"Unknown OpenAI-compatible provider: {provider!r}")
        if not 0 <= max_retries <= 5:
            raise ValueError("max_retries must be between 0 and 5")
        preset = PRESETS[provider]
        if not api_key:
            raise ValueError(f"{preset.label} requires an API key")
        self.name = provider
        self.label = preset.label
        self.model = (model or preset.default_model).strip()
        check_free_model(provider, self.model)
        self.endpoint = preset.endpoint
        self._api_key = api_key
        self.max_retries = max_retries
        self.max_input_chars = max_input_chars
        self.max_output_tokens = max(1, min(max_output_tokens, preset.max_output_tokens))
        self.request_token_budget = preset.request_token_budget
        self._transport = transport or urllib_transport
        self._sleep = sleep

    def __repr__(self) -> str:  # never show the key
        return f"OpenAICompatProvider(provider={self.name!r}, model={self.model!r})"

    def complete(self, request: CompletionRequest) -> Completion:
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
        messages: list[dict[str, str]] = [{"role": m.role, "content": clean(m.content)}
                                          for m in request.messages if m.role != "system"]
        if system_parts:
            messages.insert(0, {"role": "system", "content": "\n\n".join(system_parts)})
        if not any(m["role"] == "user" for m in messages):
            raise ProviderError("At least one user message is required", kind="invalid_request")
        size = sum(len(m["content"]) for m in messages)
        if size > self.max_input_chars:
            raise ProviderError(f"Request too large ({size} characters; limit {self.max_input_chars})", kind="too_large")
        max_tokens = min(request.max_tokens, self.max_output_tokens)
        if self.request_token_budget is not None:
            estimate = -(-size // CHARS_PER_TOKEN) + max_tokens
            if estimate > self.request_token_budget:
                raise ProviderError(f"Request too large for the {self.label} free tier (~{estimate} tokens incl. "
                                    f"max_tokens; limit {self.request_token_budget})", kind="too_large")

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": request.temperature,
            "stream": False,
        }
        headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "forge-control",
                   "Authorization": f"Bearer {self._api_key}"}
        body = json.dumps(payload).encode()

        status, _headers, raw = self._send(headers, body, request.timeout_s)
        return self._parse(status, raw, redactions)

    def _send(self, headers: dict[str, str], body: bytes, timeout: float) -> Response:
        attempt = 0
        waited = 0.0
        while True:
            try:
                status, resp_headers, raw = self._transport(self.endpoint, headers, body, timeout)
            except TimeoutError:
                error = ProviderError(f"{self.label} request timed out after {timeout}s", kind="timeout", retryable=True)
                wait = None
            except OSError:  # URLError, connection refused/reset, DNS
                error = ProviderError(f"Could not reach the {self.label} API", kind="unavailable", retryable=True)
                wait = None
            else:
                if status == 429 or status >= 500:
                    error = self._status_error(status, raw)
                    wait = _retry_after(resp_headers)
                else:
                    return status, resp_headers, raw
            if attempt >= self.max_retries:
                if error.kind == "rate_limit":
                    error = ProviderError(f"{self.label} rate limit reached after {attempt + 1} attempt(s)",
                                          kind="rate_limit", retryable=True)
                raise error
            delay = wait if wait is not None else 0.5 * 2 ** attempt
            if waited + delay > MAX_TOTAL_RETRY_WAIT_S:
                if error.kind == "rate_limit":
                    raise ProviderError(f"{self.label} rate limit: retry in {int(delay) or 1}s (beyond the retry wait "
                                        "budget)", kind="rate_limit", retryable=True)
                raise error
            self._sleep(delay)
            waited += delay
            attempt += 1

    def _status_error(self, status: int, raw: bytes) -> ProviderError:
        detail = _error_detail(raw)
        if self._api_key and len(self._api_key) >= 8:  # some APIs echo (part of) the key; never pass it on
            detail = detail.replace(self._api_key, "[REDACTED]")
        suffix = f": {detail}" if detail else ""
        if 300 <= status < 400:
            return ProviderError(f"{self.label} answered with an unexpected redirect (HTTP {status}); not followed",
                                 kind="unavailable")
        if status == 401:
            return ProviderError(f"{self.label} authentication failed (check FORGE_LLM_API_KEY)", kind="auth")
        if status == 402:
            return ProviderError(f"{self.label} requires payment for this request; paid usage is blocked",
                                 kind="permission")
        if status == 403:
            return ProviderError(f"{self.label} denied access to model {self.model}{suffix}", kind="permission")
        if status == 404:
            return ProviderError(f"{self.label} model not found: {self.model}", kind="not_found")
        if status == 413:
            return ProviderError(f"{self.label} rejected the request as too large", kind="too_large")
        if status == 429:
            return ProviderError(f"{self.label} rate limit reached{suffix}", kind="rate_limit", retryable=True)
        if status >= 500:
            return ProviderError(f"{self.label} API error (HTTP {status})", kind="server", retryable=True)
        return ProviderError(f"{self.label} rejected the request (HTTP {status}){suffix}", kind="invalid_request")

    def _parse(self, status: int, raw: bytes, redactions: int) -> Completion:
        if status != 200:
            raise self._status_error(status, raw)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ProviderError(f"{self.label} response too large", kind="invalid_output")
        try:
            data = json.loads(raw)
            choice = data["choices"][0]
            message = choice.get("message") or {}
            text = message.get("content") or ""  # never the reasoning field (gpt-oss)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ProviderError(f"{self.label} returned a malformed response", kind="invalid_output") from None
        if not isinstance(text, str):
            raise ProviderError(f"{self.label} returned non-text content", kind="invalid_output")
        finish = choice.get("finish_reason")
        if finish == "length":
            raise ProviderError("Model output was truncated (max_tokens reached)", kind="truncated")
        if finish == "content_filter" or (message.get("refusal") and not text):
            raise ProviderError("Model declined the request (content filter/refusal)", kind="refusal")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        return Completion(
            text=text,
            provider=self.name,
            model=str(data.get("model") or self.model),
            usage={
                "input_tokens": _int(usage.get("prompt_tokens")),
                "output_tokens": _int(usage.get("completion_tokens")),
                "redactions": redactions,
            },
            simulated=False,
        )


def _int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _retry_after(headers: dict[str, str]) -> float | None:
    value = headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _error_detail(raw: bytes) -> str:
    """Short provider error message (never echoes request content or headers)."""
    try:
        data = json.loads(raw)
    except ValueError:
        return ""
    err = data[0] if isinstance(data, list) and data else data
    err = err.get("error", err) if isinstance(err, dict) else err
    message = err.get("message") if isinstance(err, dict) else None
    return redact(message).text[:200] if isinstance(message, str) else ""
