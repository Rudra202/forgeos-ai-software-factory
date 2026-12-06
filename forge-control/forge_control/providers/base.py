"""Provider-independent LLM interface.

Adapters (mock, Anthropic, ...) implement ``LLMProvider``. Credentials are passed to an adapter's
constructor by forge-api from server-side settings; they never appear in requests, results or logs.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

Role = Literal["system", "user", "assistant"]
#: Structured-output field types understood by every provider.
FieldType = Literal["string", "string_list"]


class ProviderError(Exception):
    """Raised by adapters for timeouts, auth failures, rate limits, refusals or malformed output.

    ``kind`` is a stable, machine-readable category (auth, permission, not_found, rate_limit, timeout, unavailable,
    server, invalid_request, refusal, truncated, too_large, invalid_output, error); ``retryable`` says whether a later
    attempt may succeed. Messages never contain credentials or request content.
    """

    def __init__(self, message: str, *, kind: str = "error", retryable: bool = False) -> None:
        super().__init__(message)
        self.kind = kind
        self.retryable = retryable


@dataclass(frozen=True)
class Message:
    role: Role
    content: str

    def __post_init__(self) -> None:
        if self.role not in ("system", "user", "assistant"):
            raise ValueError(f"Invalid role: {self.role!r}")


@dataclass(frozen=True)
class CompletionRequest:
    messages: tuple[Message, ...]
    max_tokens: int = 1024
    #: Kept for providers that support it; adapters for models that reject sampling params ignore it.
    temperature: float = 0.0
    #: Ask the provider to return a single JSON object. Callers must still validate it.
    json_mode: bool = False
    #: Optional structured-output contract: field name -> type. Implies ``json_mode``.
    json_schema: Mapping[str, FieldType] | None = None
    timeout_s: float = 60.0

    def __post_init__(self) -> None:
        if not self.messages:
            raise ValueError("CompletionRequest needs at least one message")
        if not 1 <= self.max_tokens <= 64_000:
            raise ValueError("max_tokens must be between 1 and 64000")
        if not 0.0 <= self.temperature <= 2.0:
            raise ValueError("temperature must be between 0 and 2")
        if self.timeout_s <= 0:
            raise ValueError("timeout_s must be positive")
        if self.json_schema is not None:
            if not self.json_schema or any(t not in ("string", "string_list") for t in self.json_schema.values()):
                raise ValueError("json_schema must map field names to 'string' or 'string_list'")
            object.__setattr__(self, "json_mode", True)


@dataclass(frozen=True)
class Completion:
    text: str
    provider: str
    model: str
    usage: dict[str, int] = field(default_factory=dict)
    #: True when the text was not produced by a real model (mock/simulated output).
    simulated: bool = False


class LLMProvider(ABC):
    """Interface every AI provider adapter implements."""

    #: Registry key, e.g. ``"mock"`` or ``"anthropic"``.
    name: str

    @abstractmethod
    def complete(self, request: CompletionRequest) -> Completion:
        """Return a completion or raise ``ProviderError``."""
