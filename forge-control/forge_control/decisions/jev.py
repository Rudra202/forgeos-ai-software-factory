"""JEV decision-engine adapter boundary.

No JEV API documentation or credentials are available, so this adapter deliberately does NOT invent
endpoints, authentication or payload formats. ``decide`` raises ``DecisionError`` and the factory
always wraps it in ``FallbackDecisionEngine`` so the deterministic rules answer instead.

To implement: map ``DecisionRequest`` to the documented JEV request, call it with ``timeout_s``,
and map the documented response into ``Decision`` (``source="jev"``), raising ``DecisionError`` on
any transport, auth or schema problem. See docs/jev-integration.md.
"""

from __future__ import annotations

from forge_control.decisions.base import Decision, DecisionEngine, DecisionError, DecisionRequest


class JevDecisionEngine(DecisionEngine):
    name = "jev"

    def __init__(self, base_url: str, api_key: str, timeout_s: float = 5.0) -> None:
        if not base_url or not api_key:
            raise ValueError("JevDecisionEngine requires base_url and api_key")
        self.base_url = base_url
        self._api_key = api_key  # never logged or returned
        self.timeout_s = timeout_s

    def __repr__(self) -> str:
        return f"JevDecisionEngine(base_url={self.base_url!r}, api_key=***)"

    def decide(self, request: DecisionRequest) -> Decision:
        raise DecisionError("JEV adapter not implemented: JEV API documentation is required")
