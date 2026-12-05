"""Provider-independent decision interface.

The shapes here are ForgeOS's own vocabulary. A JEV adapter (or any other engine) must map
its native responses *into* these types; nothing in ForgeOS depends on a vendor schema.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum


class DecisionError(Exception):
    """Raised by engines on timeout, transport error or unusable response."""


class TaskType(StrEnum):
    FEATURE = "feature"
    BUGFIX = "bugfix"
    REFACTOR = "refactor"
    TEST = "test"
    DOCS = "docs"
    CHORE = "chore"
    UNKNOWN = "unknown"


class Complexity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Risk(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass(frozen=True)
class DecisionRequest:
    task: str
    project_summary: str = ""
    available_agents: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.task or not self.task.strip():
            raise ValueError("task must not be empty")
        if len(self.task) > 10_000:
            raise ValueError("task is too long (max 10000 chars)")


@dataclass(frozen=True)
class Decision:
    task_type: TaskType
    complexity: Complexity
    risk: Risk
    #: Ordered agent keys the engine recommends. Always a subset of ``available_agents``.
    suggested_agents: tuple[str, ...]
    rationale: str
    #: Engine that produced the decision, e.g. ``"mock"``, ``"rules"``, ``"jev"``.
    source: str
    confidence: float
    #: True when produced by a mock rather than a real decision service.
    simulated: bool = False

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")


class DecisionEngine(ABC):
    """Interface every decision engine implements."""

    name: str

    @abstractmethod
    def decide(self, request: DecisionRequest) -> Decision:
        """Return a decision or raise ``DecisionError``."""
