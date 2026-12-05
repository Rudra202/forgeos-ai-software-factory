"""Execution adapter interface.

Repository code is untrusted. Runners must never execute it directly on the application host.
Planned runners:

* ``DisabledRunner`` (here): executes nothing, reports ``skipped``.
* ``StaticRunner`` (Phase 4): parses/validates files without executing them.
* ``DockerRunner`` (later): sandboxed execution; unvalidated on the current dev machine.

``ExecutionResult.executed_code`` tells the UI truthfully whether any code actually ran.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Literal

ExecutionStatus = Literal["passed", "failed", "error", "skipped"]

MAX_FILES = 500
MAX_FILE_BYTES = 1_000_000


class ExecutionMode(StrEnum):
    DISABLED = "disabled"
    STATIC = "static"
    DOCKER = "docker"


@dataclass(frozen=True)
class ResourceLimits:
    timeout_s: int = 120
    memory_mb: int = 1024
    cpus: float = 1.0
    pids: int = 256
    #: Network is off unless a runner explicitly supports and is configured for it.
    network: bool = False

    def __post_init__(self) -> None:
        if not 1 <= self.timeout_s <= 1800:
            raise ValueError("timeout_s must be between 1 and 1800")
        if not 64 <= self.memory_mb <= 8192:
            raise ValueError("memory_mb must be between 64 and 8192")
        if not 0.1 <= self.cpus <= 4:
            raise ValueError("cpus must be between 0.1 and 4")
        if not 16 <= self.pids <= 4096:
            raise ValueError("pids must be between 16 and 4096")


def _validate_relative_path(path: str) -> None:
    """Reject anything that could escape the isolated working directory."""
    # ':' is rejected outright: it covers Windows drive paths ("C:/x", drive-relative "c:x")
    # and NTFS alternate data streams ("file:stream").
    if not path or "\x00" in path or "\\" in path or ":" in path:
        raise ValueError(f"Invalid file path: {path!r}")
    p = PurePosixPath(path)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError(f"File path must be relative and stay inside the workdir: {path!r}")


@dataclass(frozen=True)
class ExecutionRequest:
    #: Argument vector (never a shell string), interpreted by the runner.
    command: tuple[str, ...]
    #: Relative POSIX path -> file content, materialised in an isolated working directory.
    files: Mapping[str, str] = field(default_factory=dict)
    limits: ResourceLimits = field(default_factory=ResourceLimits)

    def __post_init__(self) -> None:
        if len(self.files) > MAX_FILES:
            raise ValueError(f"Too many files (max {MAX_FILES})")
        for path, content in self.files.items():
            _validate_relative_path(path)
            if len(content.encode("utf-8")) > MAX_FILE_BYTES:
                raise ValueError(f"File too large: {path}")


@dataclass(frozen=True)
class ExecutionResult:
    status: ExecutionStatus
    mode: ExecutionMode
    #: False whenever no repository code was executed (disabled/static modes).
    executed_code: bool
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    duration_s: float = 0.0
    summary: str = ""


class ExecutionRunner(ABC):
    mode: ExecutionMode

    @abstractmethod
    def run(self, request: ExecutionRequest) -> ExecutionResult:
        """Run the request within ``request.limits``; must clean up its workdir."""


class DisabledRunner(ExecutionRunner):
    """Default runner: executes nothing and says so."""

    mode = ExecutionMode.DISABLED

    def run(self, request: ExecutionRequest) -> ExecutionResult:
        return ExecutionResult(
            status="skipped",
            mode=self.mode,
            executed_code=False,
            summary="Execution is disabled; no code was run.",
        )
