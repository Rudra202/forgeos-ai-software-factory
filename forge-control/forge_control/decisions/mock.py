"""Deterministic mock decision engine.

SIMULATED: keyword heuristics only, marked ``simulated=True`` and ``source="mock"``. It exists
so ForgeOS works end-to-end without JEV, and as the reference for how a real engine maps
into ``Decision``.
"""

from __future__ import annotations

from forge_control.decisions.base import (
    Complexity,
    Decision,
    DecisionEngine,
    DecisionRequest,
    Risk,
    TaskType,
)

# Order matters: the first matching group wins.
_TYPE_KEYWORDS: tuple[tuple[TaskType, tuple[str, ...]], ...] = (
    (TaskType.BUGFIX, ("bug", "fix", "error", "crash", "broken", "regression")),
    (TaskType.TEST, ("test", "coverage", "pytest", "unit test")),
    (TaskType.DOCS, ("doc", "readme", "comment", "documentation")),
    (TaskType.REFACTOR, ("refactor", "cleanup", "clean up", "rename", "simplify")),
    (TaskType.CHORE, ("bump", "upgrade", "dependency", "ci ", "lint")),
    (TaskType.FEATURE, ("add", "implement", "create", "feature", "support", "build")),
)

_HIGH_RISK_KEYWORDS = ("auth", "password", "security", "payment", "migration", "delete", "secret", "token")

_DEFAULT_PIPELINE = ("project_manager", "architect", "developer", "tester", "reviewer")


class MockDecisionEngine(DecisionEngine):
    name = "mock"

    def decide(self, request: DecisionRequest) -> Decision:
        text = request.task.lower()
        task_type = next(
            (t for t, words in _TYPE_KEYWORDS if any(w in text for w in words)),
            TaskType.UNKNOWN,
        )

        words = len(text.split())
        complexity = Complexity.LOW if words < 15 else Complexity.MEDIUM if words < 60 else Complexity.HIGH

        if any(w in text for w in _HIGH_RISK_KEYWORDS):
            risk = Risk.HIGH
        elif complexity is Complexity.HIGH:
            risk = Risk.MEDIUM
        else:
            risk = Risk.LOW

        available = set(request.available_agents)
        suggested = tuple(a for a in _DEFAULT_PIPELINE if a in available)

        return Decision(
            task_type=task_type,
            complexity=complexity,
            risk=risk,
            suggested_agents=suggested,
            rationale=f"[MOCK] keyword heuristics: type={task_type}, words={words}",
            source=self.name,
            confidence=0.5,
            simulated=True,
        )
