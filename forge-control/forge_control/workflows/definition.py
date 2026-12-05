"""Declarative workflow definitions.

A workflow is data: an ordered list of steps, each naming an agent by key. Adding a workflow
means registering a new ``WorkflowDefinition``; neither the API nor the engine changes.
Workflows name agents, never AI providers, so they stay provider-independent.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal

from forge_control.agents.registry import AgentRegistry
from forge_control.registry.base import Registry, validate_key

OnError = Literal["fail", "continue"]


@dataclass(frozen=True)
class StepDef:
    key: str
    agent_key: str
    title: str
    #: When True the engine pauses after this step until a project member approves.
    requires_approval: bool = False
    on_error: OnError = "fail"
    #: Permission labels granted to tools used in this step (least privilege).
    granted_permissions: frozenset[str] = field(default_factory=frozenset)
    params: Mapping[str, Any] = field(default_factory=dict)
    #: Extra attempts after a failed attempt (0 = no retry).
    max_retries: int = 0

    def __post_init__(self) -> None:
        validate_key(self.key)
        validate_key(self.agent_key)
        if self.on_error not in ("fail", "continue"):
            raise ValueError(f"on_error must be 'fail' or 'continue', got {self.on_error!r}")
        if not 0 <= self.max_retries <= 3:
            raise ValueError("max_retries must be between 0 and 3")
        # Freeze params so a shared definition can't be mutated by one run.
        object.__setattr__(self, "params", MappingProxyType(dict(self.params)))


@dataclass(frozen=True)
class WorkflowDefinition:
    key: str
    name: str
    description: str
    steps: tuple[StepDef, ...]
    version: str = "1"

    def __post_init__(self) -> None:
        validate_key(self.key)
        if not self.steps:
            raise ValueError("A workflow needs at least one step")
        keys = [s.key for s in self.steps]
        if len(keys) != len(set(keys)):
            raise ValueError(f"Duplicate step keys in workflow {self.key!r}")

    @property
    def approval_steps(self) -> tuple[str, ...]:
        return tuple(s.key for s in self.steps if s.requires_approval)

    def missing_agents(self, agents: AgentRegistry) -> list[str]:
        """Agent keys referenced by this workflow that are not registered."""
        return sorted({s.agent_key for s in self.steps if s.agent_key not in agents})


class WorkflowRegistry(Registry[WorkflowDefinition]):
    def __init__(self) -> None:
        super().__init__("workflow")

    def add(self, definition: WorkflowDefinition, *, replace: bool = False) -> WorkflowDefinition:
        return self.register(definition.key, definition, replace=replace)
