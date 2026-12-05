"""Timeout + fallback wrapper for decision engines.

The primary engine runs in a worker thread with a hard timeout. On timeout, any exception, or an
invalid decision (e.g. suggesting agents that are not available), the fallback engine decides and the
rationale records why. Decisions remain advisory either way.
"""

from __future__ import annotations

import concurrent.futures
import dataclasses

from forge_control.decisions.base import Decision, DecisionEngine, DecisionError, DecisionRequest

# Shared, small pool: a hung primary call can't block callers beyond the timeout.
_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="forge-decision")


class FallbackDecisionEngine(DecisionEngine):
    def __init__(self, primary: DecisionEngine, fallback: DecisionEngine, timeout_s: float = 5.0) -> None:
        if timeout_s <= 0:
            raise ValueError("timeout_s must be positive")
        self.primary = primary
        self.fallback = fallback
        self.timeout_s = timeout_s
        self.name = f"{primary.name}+{fallback.name}"

    def decide(self, request: DecisionRequest) -> Decision:
        future = _POOL.submit(self.primary.decide, request)
        try:
            decision = future.result(timeout=self.timeout_s)
            problem = _validate(decision, request)
            if problem is None:
                return decision
            reason = f"invalid decision from {self.primary.name}: {problem}"
        except concurrent.futures.TimeoutError:
            future.cancel()
            reason = f"{self.primary.name} timed out after {self.timeout_s}s"
        except DecisionError as exc:
            reason = f"{self.primary.name} error: {exc}"
        except Exception as exc:  # noqa: BLE001 - any primary failure must fall back, never crash a run
            reason = f"{self.primary.name} failed: {type(exc).__name__}"

        result = self.fallback.decide(request)
        return dataclasses.replace(
            result,
            source=f"{result.source} (fallback)",
            rationale=f"Fallback used — {reason}. {result.rationale}",
        )


def _validate(decision: object, request: DecisionRequest) -> str | None:
    if not isinstance(decision, Decision):
        return "not a Decision"
    if request.available_agents and not set(decision.suggested_agents) <= set(request.available_agents):
        return "suggested agents outside the available set"
    return None
