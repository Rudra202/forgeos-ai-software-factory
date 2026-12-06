# Extending ForgeOS

Every extension is: **implement an interface → register it**. No API or engine edits.
Built-ins are registered in one place: `forge-control/forge_control/registry/bootstrap.py`.
`build_default_registries()` validates that every workflow references registered agents and every
agent's required tools exist; forge-api calls it at startup and serves the result at
`GET /api/v1/agents` and `/workflows`, so the UI picks up new entries automatically.

Worked example already in the repo: `SecurityAuditorAgent`
(`forge_control/agents/examples/security_auditor.py`) plus the `security_review` workflow
(`forge_control/workflows/builtin.py`) — added with one registration line each.

## Add an agent

```python
from forge_control.agents import Agent, AgentSpec
from forge_control.contracts import ExecutionContext, StepInputs, StepResult, StepStatus

class ChangelogAgent(Agent):
    spec = AgentSpec(
        key="changelog_writer",
        name="Changelog Writer",
        description="Drafts a changelog entry from the proposed diff.",
        capabilities=frozenset({"docs"}),
        required_tools=frozenset(),          # tool keys this agent may use
    )

    def run(self, ctx: ExecutionContext, inputs: StepInputs) -> StepResult:
        diff = inputs.previous["implement"].data.get("diff", "")
        ...
        return StepResult(status=StepStatus.SUCCEEDED, summary="Drafted changelog", data={...})

agents.add(ChangelogAgent)
```

Rules: agents don't import other agents; they read earlier results from `inputs.previous`.
Use `ctx.provider` for LLM calls (never a vendor SDK directly) and `ctx.events.log(...)` for logs.

## Add a workflow

```python
from forge_control.workflows import StepDef, WorkflowDefinition

workflows.add(WorkflowDefinition(
    key="docs_update",
    name="Docs update",
    description="Plan, write docs, review, approve.",
    steps=(
        StepDef(key="plan", agent_key="project_manager", title="Plan"),
        StepDef(key="write", agent_key="developer", title="Write docs",
                granted_permissions=frozenset({"repo:read"})),
        StepDef(key="review", agent_key="reviewer", title="Review", requires_approval=True),
    ),
))
```

Validate with `definition.missing_agents(agents)` before registering.

## Add an AI provider

```python
from forge_control.providers import Completion, CompletionRequest, LLMProvider, ProviderError

class MyProvider(LLMProvider):
    name = "my_provider"
    def __init__(self, api_key: str, model: str) -> None: ...
    def complete(self, request: CompletionRequest) -> Completion:
        # call the vendor, honour request.timeout_s, map errors to ProviderError
        return Completion(text=..., provider=self.name, model=self.model, usage={...})
```

Credentials come from forge-api settings (`FORGE_LLM_API_KEY`) via the constructor. Register the new
name in `forge_control/providers/factory.py::build_provider`. A missing credential must fall back to the
labelled `MockProvider` with a `fallback_reason`, never fail startup. Fallback behaviour is described in
[operations.md](operations.md#provider-fallback).

## Add a decision engine (e.g. replace the mock with JEV)

Subclass `DecisionEngine`, map the vendor response into `Decision`, raise `DecisionError` on
failure. Register it in `forge_control/decisions/factory.py::build_decision_engine`, wrapped in
`FallbackDecisionEngine(primary, RuleBasedDecisionEngine(), timeout_s)` so a slow or broken engine never
blocks a run. See `docs/jev-integration.md`.

## Add a tool

```python
from forge_control.tools import Tool, ToolResult, ToolSpec

class LineCountTool(Tool):
    spec = ToolSpec(key="line_count", description="Count lines in a repo file",
                    permissions=frozenset({"repo:read"}))
    def __init__(self, repo): self._repo = repo
    def invoke(self, args):
        path = args.get("path")
        if not isinstance(path, str):
            return ToolResult(ok=False, error="path required")
        return ToolResult(ok=True, output=len(self._repo.read_file(path).splitlines()))

tools.add(LineCountTool(repo))
```

An agent receives a tool only if it lists the key in `required_tools` and the workflow step grants
the tool's permissions.

## Wiring real external services

| Service | Where it plugs in | What's needed |
|---|---|---|
| Real LLM (Anthropic, OpenAI-compatible, …) | New `LLMProvider` in `forge_control/providers/`; forge-api picks it from `FORGE_LLM_PROVIDER` and passes `FORGE_LLM_API_KEY` to its constructor (Phase 3 provider factory) | A real **API key** from the vendor's developer console. A chat subscription (e.g. Claude Pro/Max or Claude Code login) is *not* an API key. |
| JEV decision engine | `JevDecisionEngine(DecisionEngine)` in `forge_control/decisions/jev.py`, wrapped by the rule-based fallback | JEV API documentation and a non-production credential — see `docs/jev-integration.md` |
| GitHub | Implemented in Phase 4: `forge-api/app/integrations/github/` (GitHub App provider + labelled mock); installation tokens encrypted with AES-256-GCM (`app/security/credentials.py`) | A GitHub App (read-only Contents + Metadata) and its credentials, plus `FORGE_CREDENTIAL_ENCRYPTION_KEY` — see `docs/github-integration.md`. Personal access tokens are deliberately not supported |

Until configured, the mocks stay active and the UI labels them as simulated.

## Add an integration

Integrations live in `forge-api/app/integrations/<name>/` and, where relevant, implement a
forge-control port (e.g. a GitLab `RepoReader`). They never live in forge-control.
