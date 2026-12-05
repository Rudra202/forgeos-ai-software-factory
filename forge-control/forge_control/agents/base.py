"""Agent interface.

An agent is one specialised role (PM, architect, developer, ...). It receives an
``ExecutionContext`` plus ``StepInputs`` and returns a ``StepResult``. Agents must not import
each other: they communicate only through step results, which keeps every agent
independently replaceable.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import ClassVar

from forge_control.contracts import ExecutionContext, StepInputs, StepResult
from forge_control.registry.base import validate_key


@dataclass(frozen=True)
class AgentSpec:
    key: str
    name: str
    description: str
    #: Free-form capability labels used for routing and display, e.g. {"plan", "code"}.
    capabilities: frozenset[str] = field(default_factory=frozenset)
    #: Tool keys this agent needs; the engine hands it only these tools.
    required_tools: frozenset[str] = field(default_factory=frozenset)
    version: str = "1"

    def __post_init__(self) -> None:
        validate_key(self.key)
        if not self.name.strip():
            raise ValueError("Agent name must not be empty")


class Agent(ABC):
    """Base class for all agents. Subclasses set ``spec`` and implement ``run``."""

    spec: ClassVar[AgentSpec]

    @abstractmethod
    def run(self, ctx: ExecutionContext, inputs: StepInputs) -> StepResult:
        """Perform this agent's step. Expected failures should return a FAILED result."""
