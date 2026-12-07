"""Failure diagnosis: every failed or blocked node gets a kind, a retryable flag and a short reason.

Kinds: ``model`` (provider/model call failed), ``timeout`` (attempt or model call timed out), ``validation`` (agent
output broke the contract, or an edge exceeded its bound), ``dependency`` (an upstream node did not succeed) and
``internal`` (agent bug, setup failure, or a failure the agent reported without a model cause).
Reasons are built from fixed templates plus bounded, already-public text (step summaries); raw exception messages
are never copied, so a diagnosis cannot leak secrets or request content.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from forge_control.contracts import StepResult
from forge_control.providers.base import ProviderError

FailureKind = Literal["model", "validation", "dependency", "timeout", "internal"]
FAILURE_KINDS: frozenset[str] = frozenset({"model", "validation", "dependency", "timeout", "internal"})
MAX_REASON_CHARS = 200


@dataclass(frozen=True)
class Diagnosis:
    kind: FailureKind
    retryable: bool
    reason: str
    #: The provider's ``ProviderError.kind`` when a model call failed (e.g. rate_limit), else None.
    error_kind: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in FAILURE_KINDS:
            raise ValueError(f"unknown failure kind {self.kind!r}")
        object.__setattr__(self, "reason", _short(self.reason))

    def to_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "retryable": self.retryable, "reason": self.reason, "error_kind": self.error_kind}

    @classmethod
    def from_json(cls, payload: Mapping[str, Any]) -> Diagnosis:
        if not isinstance(payload, Mapping) or set(payload) != {"kind", "retryable", "reason", "error_kind"}:
            raise ValueError("diagnosis has unexpected fields")
        if not isinstance(payload["retryable"], bool) or not isinstance(payload["reason"], str):
            raise ValueError("diagnosis fields have the wrong type")
        if payload["error_kind"] is not None and not isinstance(payload["error_kind"], str):
            raise ValueError("diagnosis error_kind must be a string or null")
        return cls(kind=payload["kind"], retryable=payload["retryable"], reason=payload["reason"],
                   error_kind=payload["error_kind"])


def _short(text: str) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= MAX_REASON_CHARS else text[: MAX_REASON_CHARS - 1] + "…"


def from_exception(exc: BaseException, node_id: str) -> Diagnosis:
    if isinstance(exc, ProviderError):
        kind: FailureKind = "timeout" if exc.kind == "timeout" else "model"
        return Diagnosis(kind, bool(exc.retryable), f"'{node_id}': model call failed ({exc.kind})", exc.kind)
    if isinstance(exc, TimeoutError):
        return Diagnosis("timeout", True, f"'{node_id}': attempt timed out")
    return Diagnosis("internal", False, f"'{node_id}': agent raised {type(exc).__name__}")


def timed_out(node_id: str, seconds: float) -> Diagnosis:
    return Diagnosis("timeout", True, f"'{node_id}': attempt exceeded {seconds:g} s and was abandoned")


def invalid_output(node_id: str, problem: str) -> Diagnosis:
    return Diagnosis("validation", False, f"'{node_id}': invalid agent output ({problem})")


def setup_failed(node_id: str) -> Diagnosis:
    return Diagnosis("internal", False, f"'{node_id}': could not start (unknown agent or tool permission not granted)")


def blocked_by(node_id: str, upstream: str) -> Diagnosis:
    return Diagnosis("dependency", False, f"'{node_id}': dependency '{upstream}' did not succeed")


def _model_trace(data: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The failed-model-call trace agents record (``reasoning`` for evidence agents, ``trace`` for prompted ones)."""
    for key in ("reasoning", "trace"):
        trace = data.get(key)
        if isinstance(trace, Mapping) and isinstance(trace.get("error_kind"), str):
            return trace
    return None


def from_result(result: StepResult, node_id: str) -> Diagnosis:
    """Diagnose a FAILED ``StepResult`` returned by an agent."""
    trace = _model_trace(result.data if isinstance(result.data, Mapping) else {})
    if trace is not None:
        error_kind = str(trace["error_kind"])[:40]
        kind: FailureKind = "timeout" if error_kind == "timeout" else "model"
        return Diagnosis(kind, trace.get("retryable") is True, f"'{node_id}': model call failed ({error_kind})", error_kind)
    summary = result.summary[:120] if isinstance(result.summary, str) else ""
    return Diagnosis("internal", False, f"'{node_id}': agent reported failure: {summary}" if summary
                     else f"'{node_id}': agent reported failure")
