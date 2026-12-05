import dataclasses

import pytest

from forge_control.decisions import (
    Complexity,
    Decision,
    DecisionEngine,
    DecisionRequest,
    MockDecisionEngine,
    Risk,
    TaskType,
)

AGENTS = ("project_manager", "architect", "developer", "tester", "reviewer")


def test_mock_engine_classifies_and_is_labelled() -> None:
    engine = MockDecisionEngine()
    assert isinstance(engine, DecisionEngine)
    d = engine.decide(DecisionRequest(task="Fix the crash on startup", available_agents=AGENTS))
    assert d.task_type is TaskType.BUGFIX
    assert d.complexity is Complexity.LOW
    assert d.source == "mock" and d.simulated is True


def test_security_sensitive_tasks_are_high_risk() -> None:
    d = MockDecisionEngine().decide(DecisionRequest(task="Change password hashing", available_agents=AGENTS))
    assert d.risk is Risk.HIGH


def test_suggested_agents_limited_to_available() -> None:
    d = MockDecisionEngine().decide(DecisionRequest(task="add feature", available_agents=("developer", "other")))
    assert d.suggested_agents == ("developer",)


def test_deterministic() -> None:
    req = DecisionRequest(task="Refactor the parser module", available_agents=AGENTS)
    assert MockDecisionEngine().decide(req) == MockDecisionEngine().decide(req)


def test_long_task_is_high_complexity() -> None:
    d = MockDecisionEngine().decide(DecisionRequest(task="implement " + "word " * 80))
    assert d.complexity is Complexity.HIGH


def test_request_validation() -> None:
    with pytest.raises(ValueError):
        DecisionRequest(task="   ")
    with pytest.raises(ValueError):
        DecisionRequest(task="x" * 10_001)


def test_decision_cannot_express_approval_bypass() -> None:
    # Architectural guard: decisions are advisory and must never carry approval/auth overrides.
    names = {f.name for f in dataclasses.fields(Decision)}
    assert not any(word in n for n in names for word in ("approv", "auth", "permission", "skip"))
