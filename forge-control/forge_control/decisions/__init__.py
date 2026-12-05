"""Decision-engine abstraction (task classification, complexity, risk, agent routing).

Decisions are advisory. They may influence how a run is labelled and which agents are suggested, but
they can never relax authorization, security controls or human-approval requirements; that is why
``Decision`` deliberately has no field that could disable approval.
"""

from forge_control.decisions.base import (
    Complexity,
    Decision,
    DecisionEngine,
    DecisionError,
    DecisionRequest,
    Risk,
    TaskType,
)
from forge_control.decisions.factory import DecisionSelection, build_decision_engine
from forge_control.decisions.fallback import FallbackDecisionEngine
from forge_control.decisions.jev import JevDecisionEngine
from forge_control.decisions.mock import MockDecisionEngine
from forge_control.decisions.rules import RuleBasedDecisionEngine

__all__ = [
    "Complexity",
    "Decision",
    "DecisionEngine",
    "DecisionError",
    "DecisionRequest",
    "DecisionSelection",
    "FallbackDecisionEngine",
    "JevDecisionEngine",
    "MockDecisionEngine",
    "Risk",
    "RuleBasedDecisionEngine",
    "TaskType",
    "build_decision_engine",
]
