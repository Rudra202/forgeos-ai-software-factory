"""Configurable decision-engine selection.

* ``rules`` (default) — deterministic rule-based engine.
* ``mock``  — the keyword mock (``simulated=True``).
* ``jev``   — JEV adapter wrapped in timeout + fallback to rules. Without JEV config, rules are used and
  ``DecisionSelection.fallback_reason`` explains why.
"""

from __future__ import annotations

from dataclasses import dataclass

from forge_control.decisions.base import DecisionEngine
from forge_control.decisions.fallback import FallbackDecisionEngine
from forge_control.decisions.jev import JevDecisionEngine
from forge_control.decisions.mock import MockDecisionEngine
from forge_control.decisions.rules import RuleBasedDecisionEngine


@dataclass(frozen=True)
class DecisionSelection:
    engine: DecisionEngine
    requested: str
    active: str
    simulated: bool
    fallback_reason: str | None = None


def build_decision_engine(
    name: str, *, jev_base_url: str | None = None, jev_api_key: str | None = None, timeout_s: float = 5.0
) -> DecisionSelection:
    requested = (name or "rules").strip().lower()
    if requested == "rules":
        return DecisionSelection(RuleBasedDecisionEngine(), requested, "rules", simulated=False)
    if requested == "mock":
        return DecisionSelection(MockDecisionEngine(), requested, "mock", simulated=True)
    if requested == "jev":
        if not jev_base_url or not jev_api_key:
            return DecisionSelection(
                RuleBasedDecisionEngine(), requested, "rules", simulated=False,
                fallback_reason="FORGE_JEV_BASE_URL / FORGE_JEV_API_KEY not configured",
            )
        engine = FallbackDecisionEngine(
            JevDecisionEngine(jev_base_url, jev_api_key, timeout_s), RuleBasedDecisionEngine(), timeout_s
        )
        # The adapter is a documented boundary only, so every decision currently comes from the fallback.
        return DecisionSelection(engine, requested, "jev+rules", simulated=False,
                                 fallback_reason="JEV adapter pending API documentation; rules answer")
    return DecisionSelection(
        RuleBasedDecisionEngine(), requested, "rules", simulated=False,
        fallback_reason=f"unknown decision engine '{requested}'",
    )
