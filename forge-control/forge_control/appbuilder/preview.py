"""Live-preview abstraction (coordination contract §3.4). **Nothing here runs generated code.**

Previewing a Next.js app means installing dependencies and running untrusted generated code. That is only
acceptable inside a validated isolated runtime that enforces every boundary in ``REQUIRED_PREVIEW_ISOLATION``.
No such runtime is implemented or validated, so every provider reports ``can_run() is False`` and ``start`` raises
``PreviewUnavailable``:

* ``DisabledPreviewProvider`` (default) never runs anything.
* ``ContainerPreviewProvider`` only *detects* whether a docker/podman CLI is on PATH (``shutil.which``; nothing is
  executed or connected to). It is not implemented, and enabling it needs a separate, approved implementation and
  validation.
"""

from __future__ import annotations

import shutil
import sys
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from forge_control.appbuilder.files import AppFile
from forge_control.execution.sandbox import REQUIRED_ISOLATION

REQUIRED_PREVIEW_ISOLATION = (*REQUIRED_ISOLATION, "network_egress_blocked", "loopback_only_port")


class PreviewUnavailable(Exception):
    """Preview cannot start. ``str(exc)`` is safe to show to users."""


@dataclass(frozen=True)
class PreviewCapabilities:
    provider: str
    available: bool
    validated: bool
    isolation: dict[str, bool]
    reason: str
    missing: list[str] = field(default_factory=list)
    detected: dict[str, Any] = field(default_factory=dict)

    def can_run(self) -> bool:
        return (self.available and self.validated
                and all(self.isolation.get(k, False) for k in REQUIRED_PREVIEW_ISOLATION))


def _no_isolation() -> dict[str, bool]:
    return {k: False for k in REQUIRED_PREVIEW_ISOLATION}


class PreviewProvider(ABC):
    key: str

    @abstractmethod
    def capabilities(self) -> PreviewCapabilities: ...

    def start(self, files: list[AppFile], *, preview_id: str, ttl_s: int) -> str:
        caps = self.capabilities()
        # No provider in this phase can run, so this always raises; nothing is written or executed.
        raise PreviewUnavailable(caps.reason)

    def stop(self, preview_id: str) -> None:
        """Nothing is ever started, so there is nothing to stop."""
        return None


class DisabledPreviewProvider(PreviewProvider):
    key = "disabled"

    def capabilities(self) -> PreviewCapabilities:
        return PreviewCapabilities(
            provider=self.key, available=False, validated=False, isolation=_no_isolation(),
            reason="Live preview is disabled: ForgeOS never runs generated code without a validated isolated "
                   "runtime.",
            missing=["isolated runtime (container/VM) not installed", "provider not implemented/validated",
                     "administrator approval to enable preview"])


class ContainerPreviewProvider(PreviewProvider):
    """Detection only: reports whether a container CLI exists. Never executes it."""

    key = "container"

    def capabilities(self) -> PreviewCapabilities:
        detected = {"platform": sys.platform, "docker_cli": shutil.which("docker") is not None,
                    "podman_cli": shutil.which("podman") is not None}
        missing = []
        if not (detected["docker_cli"] or detected["podman_cli"]):
            missing.append("isolated runtime (container/VM) not installed")
        missing += ["provider not implemented/validated", "administrator approval to enable preview"]
        return PreviewCapabilities(
            provider=self.key, available=False, validated=False, isolation=_no_isolation(),
            reason="Container preview is not implemented or validated; generated code is never run. Enabling it "
                   "needs an approved, validated isolated runtime.",
            missing=missing, detected=detected)


def build_preview_provider(name: str) -> PreviewProvider:
    if (name or "").strip().lower() == "container":
        return ContainerPreviewProvider()
    return DisabledPreviewProvider()
