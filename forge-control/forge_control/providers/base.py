"""Provider-independent LLM interface.

Adapters (mock, Anthropic, OpenAI-compatible, ...) implement ``LLMProvider``. Credentials
are passed to an adapter's constructor by forge-api from server-side settings; they never
appear in requests, results or logs produced by this layer.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal

Role = Literal["system", "user", "assistant"]


class ProviderError(Exception):
    """Raised by adapters for timeouts, auth failures, rate limits or malformed output."""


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
    temperature: float = 0.0
    #: Ask the provider to return a single JSON object. Callers must still validate it.
    json_mode: bool = False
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
