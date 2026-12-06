"""Pluggable execution sandbox: policies, capability detection and providers.

**A subprocess is not isolation, and a separate directory is not isolation.** A provider may only report
``validated=True`` when it enforces every boundary in ``REQUIRED_ISOLATION`` with a mechanism that has been
reviewed and tested on the host (a container/VM runtime with no network, no host mounts, no credentials and
resource limits). Nothing in this module runs repository code:

* ``DisabledSandboxProvider`` (default): never executes; every request is ``blocked``.
* ``DockerSandboxProvider``: *detection only*. It reports whether a Docker CLI/engine endpoint exists, but it is
  not implemented or validated in this phase, so it also returns ``blocked``.

``ExecutionPolicy`` is the only source of commands: fixed argument vectors chosen from ``COMMAND_TEMPLATES``.
Commands proposed by a model or found in repository files are never executed. Dependency installation and network
access are off and cannot be switched on in this phase.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import threading
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from forge_control.execution.base import ResourceLimits, _validate_relative_path

SandboxStatus = Literal["passed", "failed", "error", "timed_out", "cancelled", "blocked"]

#: Boundaries a provider must enforce before it may claim ``validated=True``.
REQUIRED_ISOLATION = ("filesystem", "network", "cpu", "memory", "pids", "disk", "no_host_credentials",
                      "no_container_socket", "ephemeral_workspace")

#: The only commands a policy may enable (argument vectors; never a shell string). Test selection is added by
#: ForgeOS from validated working-copy paths, never from model output or repository instructions.
COMMAND_TEMPLATES: dict[str, tuple[str, ...]] = {
    "pytest": ("python", "-m", "pytest", "-q", "-p", "no:cacheprovider"),
    "unittest": ("python", "-m", "unittest", "-q"),
    "node_test": ("node", "--test"),
    "vitest": ("node", "node_modules/vitest/vitest.mjs", "run"),
    "go_test": ("go", "test", "./..."),
    "cargo_test": ("cargo", "test", "--offline"),
}
#: Environment variables a policy may pass. Values come from ForgeOS (fixed, harmless), never from the host.
ENV_ALLOWLIST: dict[str, str] = {"CI": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0", "LANG": "C.UTF-8",
                                 "TZ": "UTC", "NO_COLOR": "1"}
_REGISTRY = re.compile(r"^https://[a-z0-9.-]+(?::\d+)?(/[\w./-]*)?$")


class PolicyError(ValueError):
    """An execution policy is invalid. ``str(exc)`` is user-facing."""


@dataclass(frozen=True)
class DependencyPolicy:
    #: Installing dependencies runs package hooks and fetches code: disabled until a validated sandbox with a
    #: restricted, cached registry mirror exists.
    install: bool = False
    allow_install_scripts: bool = False
    require_lockfile: bool = True
    #: For a future validated sandbox: the only registries a mirror may proxy. Not used while install is off.
    registries: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.install or self.allow_install_scripts:
            raise PolicyError("Dependency installation is disabled in this phase (no validated sandbox)")
        for url in self.registries:
            if not _REGISTRY.match(url):
                raise PolicyError(f"Registry must be an https URL: {url[:80]}")
        if len(self.registries) > 10:
            raise PolicyError("At most 10 registries")


@dataclass(frozen=True)
class ExecutionPolicy:
    commands: tuple[str, ...] = ("pytest",)
    limits: ResourceLimits = field(default_factory=lambda: ResourceLimits(timeout_s=300, memory_mb=1024, cpus=1.0, pids=256))
    disk_mb: int = 512
    max_log_bytes: int = 256 * 1024
    network: Literal["none"] = "none"
    env: tuple[str, ...] = ("CI", "PYTHONDONTWRITEBYTECODE", "LANG", "TZ")
    dependencies: DependencyPolicy = field(default_factory=DependencyPolicy)

    def __post_init__(self) -> None:
        if not self.commands or len(self.commands) > len(COMMAND_TEMPLATES):
            raise PolicyError("Choose at least one command template")
        unknown = [c for c in self.commands if c not in COMMAND_TEMPLATES]
        if unknown:
            raise PolicyError(f"Unknown command template(s): {', '.join(sorted(unknown))[:200]}")
        if self.network != "none":
            raise PolicyError("Network access is disabled in this phase")
        if self.limits.network:
            raise PolicyError("Network access is disabled in this phase")
        if not 16 <= self.disk_mb <= 8192:
            raise PolicyError("disk_mb must be between 16 and 8192")
        if not 4096 <= self.max_log_bytes <= 4 * 1024 * 1024:
            raise PolicyError("max_log_bytes must be between 4 KiB and 4 MiB")
        bad_env = [e for e in self.env if e not in ENV_ALLOWLIST]
        if bad_env:
            raise PolicyError(f"Environment variables not on the allowlist: {', '.join(sorted(bad_env))[:200]}")

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["commands"] = list(self.commands)
        d["env"] = list(self.env)
        d["dependencies"]["registries"] = list(self.dependencies.registries)
        return d

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ExecutionPolicy:
        try:
            limits = data.get("limits") or {}
            deps = data.get("dependencies") or {}
            defaults = cls()
            return cls(
                # Only *missing* keys take defaults: an explicit empty list means "nothing", and is rejected.
                commands=tuple(data["commands"]) if "commands" in data else defaults.commands,
                limits=ResourceLimits(timeout_s=int(limits.get("timeout_s", 300)), memory_mb=int(limits.get("memory_mb", 1024)),
                                      cpus=float(limits.get("cpus", 1.0)), pids=int(limits.get("pids", 256)),
                                      network=bool(limits.get("network", False))),
                disk_mb=int(data.get("disk_mb", 512)), max_log_bytes=int(data.get("max_log_bytes", 256 * 1024)),
                network=data.get("network", "none"), env=tuple(data["env"]) if "env" in data else defaults.env,
                dependencies=DependencyPolicy(install=bool(deps.get("install", False)),
                                              allow_install_scripts=bool(deps.get("allow_install_scripts", False)),
                                              require_lockfile=bool(deps.get("require_lockfile", True)),
                                              registries=tuple(deps.get("registries") or ())))
        except (TypeError, ValueError) as exc:
            if isinstance(exc, PolicyError):
                raise
            raise PolicyError(f"Invalid policy: {exc}") from None

    def environment(self) -> dict[str, str]:
        """The complete environment a sandboxed process gets: allowlisted names with ForgeOS-chosen values only."""
        return {name: ENV_ALLOWLIST[name] for name in self.env}

    def command(self, key: str) -> tuple[str, ...]:
        if key not in self.commands:
            raise PolicyError("This command is not enabled by the project's execution policy")
        return COMMAND_TEMPLATES[key]


@dataclass(frozen=True)
class SandboxCapabilities:
    provider: str
    available: bool
    validated: bool
    reason: str
    isolation: Mapping[str, bool] = field(default_factory=dict)
    #: Facts about the host runtime (presence only; never paths, versions of secrets or configuration).
    detected: Mapping[str, Any] = field(default_factory=dict)

    @property
    def can_execute(self) -> bool:
        return self.available and self.validated and all(self.isolation.get(k) for k in REQUIRED_ISOLATION)

    def to_dict(self) -> dict[str, Any]:
        return {"provider": self.provider, "available": self.available, "validated": self.validated,
                "can_execute": self.can_execute, "reason": self.reason, "isolation": dict(self.isolation),
                "detected": dict(self.detected), "required_isolation": list(REQUIRED_ISOLATION)}


@dataclass(frozen=True)
class SandboxRequest:
    #: Relative POSIX path -> content: the materialized working copy (validated paths only).
    files: Mapping[str, str]
    command: tuple[str, ...]
    policy: ExecutionPolicy

    def __post_init__(self) -> None:
        for path in self.files:
            _validate_relative_path(path)


@dataclass
class SandboxResult:
    status: SandboxStatus
    executed_code: bool
    summary: str
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    duration_s: float = 0.0
    resource_usage: dict[str, Any] = field(default_factory=dict)


class CancelToken:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


class SandboxProvider(ABC):
    key: str

    @abstractmethod
    def capabilities(self) -> SandboxCapabilities: ...

    @abstractmethod
    def run(self, request: SandboxRequest, cancel: CancelToken) -> SandboxResult:
        """Execute inside the sandbox, or return ``blocked``. Must never execute on the host."""


def _blocked(reason: str) -> SandboxResult:
    return SandboxResult(status="blocked", executed_code=False, summary=f"Execution BLOCKED: {reason}")


def detect_host() -> dict[str, Any]:
    """Presence checks only: nothing is executed, connected to or installed."""
    windows = sys.platform == "win32"
    return {
        "platform": "windows" if windows else sys.platform,
        "docker_cli": shutil.which("docker") is not None,
        "podman_cli": shutil.which("podman") is not None,
        "docker_endpoint": os.path.exists(r"\\.\pipe\docker_engine") if windows else os.path.exists("/var/run/docker.sock"),
        "wsl_launcher": windows and shutil.which("wsl") is not None,
    }


class DisabledSandboxProvider(SandboxProvider):
    key = "disabled"

    def __init__(self, detected: Mapping[str, Any] | None = None) -> None:
        self._detected = dict(detected) if detected is not None else detect_host()

    def capabilities(self) -> SandboxCapabilities:
        return SandboxCapabilities(
            provider=self.key, available=False, validated=False, isolation={k: False for k in REQUIRED_ISOLATION},
            detected=self._detected,
            reason="Code execution is disabled: no validated sandbox runtime is configured. Only static validation "
                   "is supported; tests are not run.")

    def run(self, request: SandboxRequest, cancel: CancelToken) -> SandboxResult:
        return _blocked("no validated sandbox runtime is configured")


class DockerSandboxProvider(SandboxProvider):
    """Placeholder for a future container runtime. Detection only; never runs anything in this phase."""

    key = "docker"

    def __init__(self, detected: Mapping[str, Any] | None = None) -> None:
        self._detected = dict(detected) if detected is not None else detect_host()

    def capabilities(self) -> SandboxCapabilities:
        present = bool(self._detected.get("docker_cli")) and bool(self._detected.get("docker_endpoint"))
        reason = ("A Docker CLI and engine endpoint were found, but the Docker provider is not implemented or validated "
                  "in this phase; execution stays BLOCKED." if present else
                  "No Docker CLI or engine endpoint was found on this host; execution is BLOCKED.")
        return SandboxCapabilities(provider=self.key, available=False, validated=False,
                                   isolation={k: False for k in REQUIRED_ISOLATION}, detected=self._detected, reason=reason)

    def run(self, request: SandboxRequest, cancel: CancelToken) -> SandboxResult:
        return _blocked("the Docker provider is not implemented or validated")


def build_sandbox_provider(name: str) -> SandboxProvider:
    if name == "docker":
        return DockerSandboxProvider()
    return DisabledSandboxProvider()
