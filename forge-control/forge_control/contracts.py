"""Cross-cutting contracts between forge-api and forge-control.

forge-control defines *ports* (``RepoReader``, ``EventSink``) as Protocols; forge-api supplies
the adapters (GitHub-backed reader, DB-backed event sink). This keeps the dependency arrow
pointing one way: forge-api -> forge-control, never the reverse.

``ExecutionContext`` intentionally carries no user identity, session or credential. By the
time a context exists, forge-api has already authorized the caller for the project.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal, Protocol, runtime_checkable

from forge_control.decisions.base import DecisionEngine
from forge_control.execution.base import DisabledRunner, ExecutionRunner
from forge_control.providers.base import LLMProvider
from forge_control.tools.registry import ToolRegistry

LogLevel = Literal["debug", "info", "warning", "error"]


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    AWAITING_APPROVAL = "awaiting_approval"


@dataclass(frozen=True)
class FileEntry:
    path: str
    kind: Literal["file", "dir"]
    size: int | None = None


@runtime_checkable
class RepoReader(Protocol):
    """Read-only view of a repository, implemented by forge-api (e.g. via the GitHub API)."""

    def list_tree(self) -> list[FileEntry]: ...

    def read_file(self, path: str, max_bytes: int = 200_000) -> str: ...


@runtime_checkable
class EventSink(Protocol):
    """Receives run logs; implemented by forge-api (persisted to run_logs)."""

    def log(self, level: LogLevel, message: str, *, step_key: str | None = None) -> None: ...


@dataclass
class StepInputs:
    step_key: str
    #: Results of earlier steps in this run, keyed by step key.
    previous: Mapping[str, StepResult] = field(default_factory=dict)
    #: Static parameters from the workflow step definition.
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass
class StepResult:
    status: StepStatus
    summary: str
    #: JSON-serialisable structured output, persisted by forge-api.
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    #: True when the step's output came from mock/simulated components.
    simulated: bool = False


@dataclass
class ExecutionContext:
    run_id: str
    project_id: str
    task: str
    events: EventSink
    provider: LLMProvider
    decisions: DecisionEngine
    tools: ToolRegistry = field(default_factory=ToolRegistry)
    runner: ExecutionRunner = field(default_factory=DisabledRunner)
    repo: RepoReader | None = None
