"""Agent registry.

Agents are registered as *classes* (factories), not instances, so every run gets a fresh agent
and no state leaks between concurrent runs of different users.
"""

from __future__ import annotations

from forge_control.agents.base import Agent, AgentSpec
from forge_control.registry.base import Registry
from forge_control.tools.registry import ToolRegistry


class AgentRegistry(Registry[type[Agent]]):
    def __init__(self) -> None:
        super().__init__("agent")

    def add(self, agent_cls: type[Agent], *, replace: bool = False) -> type[Agent]:
        spec = getattr(agent_cls, "spec", None)
        if not isinstance(spec, AgentSpec):
            raise TypeError(f"{agent_cls.__name__} must define a class attribute 'spec: AgentSpec'")
        return self.register(spec.key, agent_cls, replace=replace)

    def create(self, key: str) -> Agent:
        return self.get(key)()

    def specs(self) -> list[AgentSpec]:
        return [self.get(k).spec for k in self.keys()]

    def missing_tools(self, tools: ToolRegistry) -> dict[str, list[str]]:
        """Map agent key -> required tool keys that are not registered (empty if all is well)."""
        problems: dict[str, list[str]] = {}
        for spec in self.specs():
            missing = sorted(t for t in spec.required_tools if t not in tools)
            if missing:
                problems[spec.key] = missing
        return problems
