"""Tool interface.

A tool is a narrow capability (read a repo file, run static checks, ...). Tools receive their
dependencies at construction time (for example a ``RepoReader`` built by forge-api), so
``invoke`` only takes validated, JSON-like arguments.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from forge_control.registry.base import validate_key


@dataclass(frozen=True)
class ToolSpec:
    key: str
    description: str
    #: Permission labels this tool exercises, e.g. ``{"repo:read"}`` or ``{"exec:sandboxed"}``.
    #: Surfaced in the UI and checked against what a workflow step is granted.
    permissions: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        validate_key(self.key)


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    output: Any = None
    error: str | None = None


class Tool(ABC):
    spec: ToolSpec

    @abstractmethod
    def invoke(self, args: Mapping[str, Any]) -> ToolResult:
        """Run the tool. Must validate ``args`` and never raise for expected failures."""
