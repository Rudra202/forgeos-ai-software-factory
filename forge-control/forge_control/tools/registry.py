"""Tool registry with least-privilege resolution."""

from __future__ import annotations

from collections.abc import Iterable

from forge_control.registry.base import Registry, RegistryError
from forge_control.tools.base import Tool


class ToolPermissionError(RegistryError):
    """Raised when a caller requests a tool whose permissions were not granted."""


class ToolRegistry(Registry[Tool]):
    def __init__(self) -> None:
        super().__init__("tool")

    def add(self, tool: Tool, *, replace: bool = False) -> Tool:
        return self.register(tool.spec.key, tool, replace=replace)

    def resolve(self, keys: Iterable[str], *, granted: Iterable[str] | None = None) -> dict[str, Tool]:
        """Return only the requested tools.

        If ``granted`` is given, every resolved tool's permissions must be a subset of it.
        This is how an agent is prevented from reaching tools it did not declare, or tools
        a workflow step did not grant.
        """
        granted_set = None if granted is None else set(granted)
        resolved: dict[str, Tool] = {}
        for key in keys:
            tool = self.get(key)
            if granted_set is not None and not tool.spec.permissions <= granted_set:
                missing = sorted(tool.spec.permissions - granted_set)
                raise ToolPermissionError(f"Tool {key!r} needs permissions not granted: {missing}")
            resolved[key] = tool
        return resolved

    def scoped(self, keys: Iterable[str], *, granted: Iterable[str]) -> ToolRegistry:
        """A new registry holding only ``keys``, each checked against ``granted`` permissions.

        The workflow engine hands each agent such a registry, so an agent can never reach a tool it
        did not declare or whose permissions its workflow step did not grant.
        """
        scoped = ToolRegistry()
        for tool in self.resolve(keys, granted=granted).values():
            scoped.add(tool)
        return scoped
