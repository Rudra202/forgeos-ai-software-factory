"""Deterministic rule-based decision engine.

Real (not simulated) logic: transparent, explainable rules with no external calls. It is the default
engine and the fallback whenever another engine (e.g. JEV) fails or times out.
"""

from __future__ import annotations

import re

from forge_control.decisions.base import Complexity, Decision, DecisionEngine, DecisionRequest, Risk, TaskType

_TYPE_RULES: tuple[tuple[TaskType, re.Pattern[str]], ...] = (
    (TaskType.BUGFIX, re.compile(r"\b(bug|fix(es|ed)?|error|crash(es)?|broken|regression|exception|fails?)\b")),
    (TaskType.TEST, re.compile(r"\b(tests?|coverage|pytest|vitest|unit tests?|e2e)\b")),
    (TaskType.DOCS, re.compile(r"\b(docs?|readme|documentation|docstrings?|comments?)\b")),
    (TaskType.REFACTOR, re.compile(r"\b(refactor|clean ?up|rename|simplify|restructure|extract)\b")),
    (TaskType.CHORE, re.compile(r"\b(bump|upgrade|dependenc(y|ies)|ci|lint|format)\b")),
    (TaskType.FEATURE, re.compile(r"\b(add|implement|create|feature|support|build|introduce|new)\b")),
)

_HIGH_RISK = re.compile(
    r"\b(auth\w*|password\w*|secret\w*|token\w*|security|permission\w*|payment\w*|billing|migrat\w*|"
    r"delete|drop|encrypt\w*|credential\w*|production|deploy\w*)\b"
)
_MEDIUM_RISK = re.compile(r"\b(database|schema|api|config\w*|concurren\w*|cache|performance)\b")
_SCOPE_WORDS = re.compile(r"\b(all|every|entire|whole|across|system-wide|multiple|many)\b")

_PIPELINE = ("project_manager", "architect", "developer", "tester", "reviewer", "security_auditor")


class RuleBasedDecisionEngine(DecisionEngine):
    name = "rules"

    def decide(self, request: DecisionRequest) -> Decision:
        text = request.task.lower()
        task_type = next((t for t, rx in _TYPE_RULES if rx.search(text)), TaskType.UNKNOWN)

        words = len(text.split())
        score = words // 25 + 2 * len(_SCOPE_WORDS.findall(text)) + text.count("\n- ")
        complexity = Complexity.LOW if score <= 1 else Complexity.MEDIUM if score <= 4 else Complexity.HIGH

        high_hits = sorted(set(_HIGH_RISK.findall(text)))
        if high_hits:
            risk = Risk.HIGH
        elif _MEDIUM_RISK.search(text) or complexity is Complexity.HIGH:
            risk = Risk.MEDIUM
        else:
            risk = Risk.LOW

        available = set(request.available_agents)
        suggested = [a for a in _PIPELINE if a in available]
        if risk is not Risk.HIGH and "security_auditor" in suggested and task_type is not TaskType.UNKNOWN:
            suggested.remove("security_auditor")

        reasons = [f"type={task_type} (keyword rules)", f"complexity score={score}"]
        if high_hits:
            reasons.append(f"high-risk terms: {', '.join(high_hits[:5])}")
        return Decision(
            task_type=task_type,
            complexity=complexity,
            risk=risk,
            suggested_agents=tuple(suggested),
            rationale="; ".join(reasons),
            source=self.name,
            confidence=0.7 if task_type is not TaskType.UNKNOWN else 0.4,
            simulated=False,
        )
