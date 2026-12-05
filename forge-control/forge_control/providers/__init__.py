"""AI provider abstraction. Workflows and agents depend only on ``LLMProvider``."""

from forge_control.providers.base import (
    Completion,
    CompletionRequest,
    LLMProvider,
    Message,
    ProviderError,
)
from forge_control.providers.mock import MockProvider

__all__ = [
    "Completion",
    "CompletionRequest",
    "LLMProvider",
    "Message",
    "MockProvider",
    "ProviderError",
]
