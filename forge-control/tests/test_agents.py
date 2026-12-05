from typing import Any, Mapping

import pytest

from forge_control.agents import Agent, AgentRegistry, AgentSpec
from forge_control.contracts import ExecutionContext, StepInputs, StepResult, StepStatus
from forge_control.registry import DuplicateKeyError
from forge_control.tools import Tool, ToolRegistry, ToolResult, ToolSpec


class EchoAgent(Agent):
    """Minimal custom agent: proves a new agent only needs a spec + run()."""

    spec = AgentSpec(
        key="echo",
        name="Echo Agent",
        description="Echoes the task back.",
        capabilities=frozenset({"test"}),
        required_tools=frozenset({"noop"}),
    )

    def run(self, ctx: ExecutionContext, inputs: StepInputs) -> StepResult:
        ctx.events.log("info", "echoing", step_key=inputs.step_key)
        return StepResult(status=StepStatus.SUCCEEDED, summary=ctx.task, data={"echo": ctx.task})


class NoopTool(Tool):
    spec = ToolSpec(key="noop", description="does nothing")

    def invoke(self, args: Mapping[str, Any]) -> ToolResult:
        return ToolResult(ok=True)


def test_register_and_run_agent(ctx: ExecutionContext, sink) -> None:
    agents = AgentRegistry()
    agents.add(EchoAgent)
    agent = agents.create("echo")
    result = agent.run(ctx, StepInputs(step_key="s1"))
    assert result.status is StepStatus.SUCCEEDED
    assert result.data == {"echo": ctx.task}
    assert sink.records == [("info", "echoing", "s1")]


def test_create_returns_fresh_instances() -> None:
    agents = AgentRegistry()
    agents.add(EchoAgent)
    assert agents.create("echo") is not agents.create("echo")


def test_duplicate_agent_rejected_unless_replace() -> None:
    agents = AgentRegistry()
    agents.add(EchoAgent)
    with pytest.raises(DuplicateKeyError):
        agents.add(EchoAgent)
    agents.add(EchoAgent, replace=True)


def test_agent_without_spec_rejected() -> None:
    class NoSpec(Agent):
        def run(self, ctx, inputs):  # type: ignore[override]
            raise NotImplementedError

    with pytest.raises(TypeError):
        AgentRegistry().add(NoSpec)


def test_missing_tools_reported() -> None:
    agents = AgentRegistry()
    agents.add(EchoAgent)
    tools = ToolRegistry()
    assert agents.missing_tools(tools) == {"echo": ["noop"]}
    tools.add(NoopTool())
    assert agents.missing_tools(tools) == {}


def test_abstract_agent_cannot_be_instantiated() -> None:
    with pytest.raises(TypeError):
        Agent()  # type: ignore[abstract]
