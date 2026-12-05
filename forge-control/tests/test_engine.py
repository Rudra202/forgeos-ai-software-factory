"""Workflow engine: ordering, propagation, failure, retry, approval pause/resume, cancellation, permissions."""

from typing import Any, Mapping

import pytest

from forge_control.agents import Agent, AgentRegistry, AgentSpec
from forge_control.contracts import ExecutionContext, StepInputs, StepResult, StepStatus
from forge_control.tools import Tool, ToolRegistry, ToolResult, ToolSpec
from forge_control.workflows import StepDef, WorkflowDefinition, WorkflowEngine, validate_step_result


class Recorder:
    def __init__(self, cancel_after: int | None = None) -> None:
        self.started: list[tuple[str, int]] = []
        self.finished: list[tuple[str, StepStatus, int]] = []
        self.cancel_after = cancel_after

    def step_started(self, step, attempt):
        self.started.append((step.key, attempt))

    def step_finished(self, step, result, attempts):
        self.finished.append((step.key, result.status, attempts))

    def cancel_requested(self) -> bool:
        return self.cancel_after is not None and len(self.finished) >= self.cancel_after


def make_agent(key: str, behaviour):
    cls = type(f"Agent_{key}", (Agent,), {
        "spec": AgentSpec(key=key, name=key.title(), description="test"),
        "run": lambda self, ctx, inputs: behaviour(ctx, inputs),
    })
    return cls


def ok(tag):
    def run(ctx, inputs):
        seen = sorted(inputs.previous)
        return StepResult(status=StepStatus.SUCCEEDED, summary=tag, data={"tag": tag, "seen": seen})
    return run


def registry(**agents) -> AgentRegistry:
    reg = AgentRegistry()
    for key, behaviour in agents.items():
        reg.add(make_agent(key, behaviour))
    return reg


def wf(*steps: StepDef) -> WorkflowDefinition:
    return WorkflowDefinition(key="test_wf", name="Test", description="", steps=steps)


def test_runs_steps_in_order_and_propagates_outputs(ctx: ExecutionContext) -> None:
    engine = WorkflowEngine(registry(alpha=ok("a"), beta=ok("b"), gamma=ok("c")))
    hooks = Recorder()
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1"), StepDef(key="s2", agent_key="beta", title="2"),
                        StepDef(key="s3", agent_key="gamma", title="3")), ctx, hooks)
    assert out.status == "completed" and out.next_index == 3
    assert [k for k, _ in hooks.started] == ["s1", "s2", "s3"]
    assert [f[0] for f in hooks.finished] == ["s1", "s2", "s3"]


def test_each_step_sees_only_earlier_results(ctx: ExecutionContext) -> None:
    captured: dict[str, list[str]] = {}

    def spy(name):
        def run(ctx, inputs):
            captured[name] = sorted(inputs.previous)
            return StepResult(status=StepStatus.SUCCEEDED, summary=name, data={"from": name})
        return run

    engine = WorkflowEngine(registry(alpha=spy("s1"), beta=spy("s2"), gamma=spy("s3")))
    engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1"), StepDef(key="s2", agent_key="beta", title="2"),
                  StepDef(key="s3", agent_key="gamma", title="3")), ctx, Recorder())
    assert captured == {"s1": [], "s2": ["s1"], "s3": ["s1", "s2"]}


def test_previous_results_are_read_only(ctx: ExecutionContext) -> None:
    def tamper(ctx, inputs):
        inputs.previous["s1"] = StepResult(status=StepStatus.SUCCEEDED, summary="forged")  # type: ignore[index]
        return StepResult(status=StepStatus.SUCCEEDED, summary="x")

    engine = WorkflowEngine(registry(alpha=ok("a"), beta=tamper))
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1"), StepDef(key="s2", agent_key="beta", title="2")),
                     ctx, Recorder())
    assert out.status == "failed" and "TypeError" in out.error


def test_failure_stops_run_and_keeps_earlier_results(ctx: ExecutionContext) -> None:
    def boom(ctx, inputs):
        raise RuntimeError("agent exploded")

    engine = WorkflowEngine(registry(alpha=ok("a"), beta=boom, gamma=ok("c")))
    hooks = Recorder()
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1"), StepDef(key="s2", agent_key="beta", title="2"),
                        StepDef(key="s3", agent_key="gamma", title="3")), ctx, hooks)
    assert out.status == "failed" and out.failed_step == "s2" and "agent exploded" in out.error
    assert hooks.finished == [("s1", StepStatus.SUCCEEDED, 1), ("s2", StepStatus.FAILED, 1)]


def test_on_error_continue_proceeds(ctx: ExecutionContext) -> None:
    fail = lambda ctx, inputs: StepResult(status=StepStatus.FAILED, summary="nope", error="bad")  # noqa: E731
    engine = WorkflowEngine(registry(alpha=fail, beta=ok("b")))
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1", on_error="continue"),
                        StepDef(key="s2", agent_key="beta", title="2")), ctx, Recorder())
    assert out.status == "completed"


def test_retry_until_success(ctx: ExecutionContext) -> None:
    calls = {"n": 0}

    def flaky(ctx, inputs):
        calls["n"] += 1
        if calls["n"] < 2:
            return StepResult(status=StepStatus.FAILED, summary="flaky", error="transient")
        return StepResult(status=StepStatus.SUCCEEDED, summary="ok")

    engine = WorkflowEngine(registry(alpha=flaky))
    hooks = Recorder()
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1", max_retries=2)), ctx, hooks)
    assert out.status == "completed"
    assert hooks.started == [("s1", 1), ("s1", 2)] and hooks.finished == [("s1", StepStatus.SUCCEEDED, 2)]


def test_retries_exhausted(ctx: ExecutionContext) -> None:
    fail = lambda ctx, inputs: StepResult(status=StepStatus.FAILED, summary="nope", error="bad")  # noqa: E731
    engine = WorkflowEngine(registry(alpha=fail))
    hooks = Recorder()
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1", max_retries=1)), ctx, hooks)
    assert out.status == "failed" and hooks.finished == [("s1", StepStatus.FAILED, 2)]


def test_approval_pauses_and_resume_continues(ctx: ExecutionContext) -> None:
    engine = WorkflowEngine(registry(alpha=ok("a"), beta=ok("b")))
    definition = wf(StepDef(key="s1", agent_key="alpha", title="1", requires_approval=True),
                    StepDef(key="s2", agent_key="beta", title="2"))
    first = Recorder()
    out = engine.run(definition, ctx, first)
    assert out.status == "waiting_for_approval" and out.approval_step == "s1" and out.next_index == 1
    assert [f[0] for f in first.finished] == ["s1"]  # s2 not run before approval

    prev = {"s1": StepResult(status=StepStatus.SUCCEEDED, summary="a", data={"tag": "a"})}
    second = Recorder()
    resumed = engine.run(definition, ctx, second, start_index=out.next_index, previous=prev)
    assert resumed.status == "completed" and [f[0] for f in second.finished] == ["s2"]


def test_agent_cannot_request_or_grant_approval(ctx: ExecutionContext) -> None:
    sneaky = lambda ctx, inputs: StepResult(status=StepStatus.AWAITING_APPROVAL, summary="approve me")  # noqa: E731
    self_approve = lambda ctx, inputs: StepResult(status=StepStatus.SUCCEEDED, summary="x",  # noqa: E731
                                                  data={"approved": True, "requires_approval": False})
    engine = WorkflowEngine(registry(alpha=sneaky, beta=self_approve))
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1")), ctx, Recorder())
    assert out.status == "failed" and "may only return" in out.error
    # Data claiming approval has no effect: the definition still pauses.
    out2 = engine.run(wf(StepDef(key="s1", agent_key="beta", title="1", requires_approval=True),
                         StepDef(key="s2", agent_key="beta", title="2")), ctx, Recorder())
    assert out2.status == "waiting_for_approval"


def test_cancellation_checked_between_steps(ctx: ExecutionContext) -> None:
    engine = WorkflowEngine(registry(alpha=ok("a"), beta=ok("b")))
    hooks = Recorder(cancel_after=1)
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1"), StepDef(key="s2", agent_key="beta", title="2")),
                     ctx, hooks)
    assert out.status == "cancelled" and out.next_index == 1
    assert [f[0] for f in hooks.finished] == ["s1"]


def test_unknown_agent_fails_step(ctx: ExecutionContext) -> None:
    out = WorkflowEngine(AgentRegistry()).run(wf(StepDef(key="s1", agent_key="ghost", title="1")), ctx, Recorder())
    assert out.status == "failed" and "ghost" in out.error


class SecretTool(Tool):
    spec = ToolSpec(key="secret_tool", description="x", permissions=frozenset({"secrets:read"}))

    def invoke(self, args: Mapping[str, Any]) -> ToolResult:
        return ToolResult(ok=True)


def test_tool_permissions_enforced_and_tools_scoped(ctx: ExecutionContext) -> None:
    seen: dict[str, list[str]] = {}

    class NeedsTool(Agent):
        spec = AgentSpec(key="needs_tool", name="N", description="d", required_tools=frozenset({"secret_tool"}))

        def run(self, ctx, inputs):
            seen["tools"] = ctx.tools.keys()
            return StepResult(status=StepStatus.SUCCEEDED, summary="used")

    tools = ToolRegistry()
    tools.add(SecretTool())
    ctx.tools = tools
    agents = AgentRegistry()
    agents.add(NeedsTool)
    engine = WorkflowEngine(agents)

    denied = engine.run(wf(StepDef(key="s1", agent_key="needs_tool", title="1")), ctx, Recorder())
    assert denied.status == "failed" and "permissions not granted" in denied.error and "tools" not in seen

    granted = engine.run(wf(StepDef(key="s1", agent_key="needs_tool", title="1",
                                    granted_permissions=frozenset({"secrets:read"}))), ctx, Recorder())
    assert granted.status == "completed" and seen["tools"] == ["secret_tool"]


@pytest.mark.parametrize("bad, expected", [
    ("nope", "expected StepResult"),
    (StepResult(status=StepStatus.RUNNING, summary="x"), "may only return"),
    (StepResult(status=StepStatus.SUCCEEDED, summary="x", data={"obj": object()}), "JSON"),
    (StepResult(status=StepStatus.SUCCEEDED, summary="x", data={"big": "x" * 300_000}), "exceeds"),
])
def test_output_validation(bad, expected) -> None:
    assert expected in validate_step_result(bad)


def test_classify_never_raises(ctx: ExecutionContext) -> None:
    class Broken:
        name = "broken"

        def decide(self, request):
            raise RuntimeError("down")

    ctx.decisions = Broken()  # type: ignore[assignment]
    assert WorkflowEngine(AgentRegistry()).classify(wf(StepDef(key="s1", agent_key="a1", title="1")), ctx) is None


def test_empty_task_rejected(ctx: ExecutionContext) -> None:
    ctx.task = ""
    out = WorkflowEngine(registry(alpha=ok("a"))).run(wf(StepDef(key="s1", agent_key="alpha", title="1")), ctx, Recorder())
    assert out.status == "failed"
