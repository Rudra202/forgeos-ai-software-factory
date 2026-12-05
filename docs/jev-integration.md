# JEV decision-engine integration

## Status

**Not connected.** No JEV documentation or credentials were available when this was written.
ForgeOS ships `MockDecisionEngine`, the deterministic `RuleBasedDecisionEngine` (the default since
Phase 3) and a `JevDecisionEngine` placeholder whose `decide()` always raises `DecisionError`. No JEV
endpoint, auth format or response schema has been assumed.

With `FORGE_DECISION_ENGINE=jev`, the factory wraps the placeholder in `FallbackDecisionEngine`, so every
decision comes from the rules engine and the reason is shown on the platform panel. If
`FORGE_JEV_BASE_URL` / `FORGE_JEV_API_KEY` are missing, rules are used directly.

## Boundary

```
forge-api settings (FORGE_DECISION_ENGINE, FORGE_JEV_BASE_URL, FORGE_JEV_API_KEY — server-side only)
        │
        ▼
JevDecisionEngine(DecisionEngine)        ← to be implemented from real JEV docs
        │  maps JEV response → forge_control.decisions.Decision
        ▼
FallbackDecisionEngine (implemented): on timeout (FORGE_DECISION_TIMEOUT_SECONDS) / error / invalid
decision → RuleBasedDecisionEngine, reason logged
```

## Contract a JEV adapter must satisfy

- Input: `DecisionRequest(task, project_summary, available_agents)`.
- Output: `Decision(task_type, complexity, risk, suggested_agents, rationale, source="jev", confidence)`.
- `suggested_agents` must be a subset of `available_agents`.
- Enforce a timeout; raise `DecisionError` on any failure so the fallback engages.
- Never log the API key or full request bodies containing repository content.

## Non-negotiable

Decisions are advisory. `Decision` has no field that can disable approval, bypass authorization or
change security controls, and a test enforces that. The application works with JEV absent.

## To complete the integration

Provide JEV API documentation (endpoints, auth, request/response schemas, rate limits, error codes)
and a non-production credential. Then implement `forge_control/decisions/jev.py` and its tests
against recorded responses.
