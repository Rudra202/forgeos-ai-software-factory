"""JSON checkpointing of step results (Phase 2, Contract B).

forge-api stores completed steps of a failed job (``engineering_jobs.steps["_checkpoint"]["completed"]``) and later
resumes the workflow with them as ``previous``, so completed steps never re-run. ``serialize_result`` produces a plain
JSON object; ``deserialize_result`` validates it strictly (a tampered or malformed checkpoint raises ``ValueError``
rather than resuming with bad state).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from forge_control.contracts import StepResult, StepStatus

CHECKPOINT_VERSION = 1
_KEYS = {"v", "status", "summary", "data", "error", "simulated"}


def serialize_result(result: StepResult) -> dict[str, Any]:
    """Return a JSON-safe dict (a deep copy). Raises ``ValueError`` if ``data`` is not JSON-serialisable."""
    try:
        data = json.loads(json.dumps(result.data, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"step data is not JSON-serialisable ({type(exc).__name__})") from None
    return {"v": CHECKPOINT_VERSION, "status": str(result.status), "summary": str(result.summary), "data": data,
            "error": result.error, "simulated": bool(result.simulated)}


def deserialize_result(payload: Mapping[str, Any]) -> StepResult:
    """Rebuild a ``StepResult``; raises ``ValueError`` on anything unexpected."""
    if not isinstance(payload, Mapping) or set(payload) != _KEYS:
        raise ValueError("checkpoint entry has unexpected fields")
    if payload["v"] != CHECKPOINT_VERSION:
        raise ValueError(f"unsupported checkpoint version {payload['v']!r}")
    try:
        status = StepStatus(payload["status"])
    except ValueError:
        raise ValueError(f"invalid step status {payload['status']!r}") from None
    if not isinstance(payload["summary"], str) or not isinstance(payload["data"], dict):
        raise ValueError("checkpoint summary/data have the wrong type")
    if payload["error"] is not None and not isinstance(payload["error"], str):
        raise ValueError("checkpoint error must be a string or null")
    if not isinstance(payload["simulated"], bool):
        raise ValueError("checkpoint simulated must be a boolean")
    return StepResult(status=status, summary=payload["summary"], data=json.loads(json.dumps(payload["data"])),
                      error=payload["error"], simulated=payload["simulated"])


def serialize_results(results: Mapping[str, StepResult]) -> dict[str, dict[str, Any]]:
    return {key: serialize_result(r) for key, r in results.items()}


def deserialize_results(payload: Mapping[str, Any]) -> dict[str, StepResult]:
    if not isinstance(payload, Mapping):
        raise ValueError("checkpoint 'completed' must be an object")
    return {str(key): deserialize_result(value) for key, value in payload.items()}
