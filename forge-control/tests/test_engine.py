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


def test_cancel_during_final_step_ends_cancelled_not_completed(ctx: ExecutionContext, sink) -> None:
    engine = WorkflowEngine(registry(alpha=ok("a"), beta=ok("b")))
    hooks = Recorder(cancel_after=2)  # requested while s2, the last step, was running
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1"), StepDef(key="s2", agent_key="beta", title="2")),
                     ctx, hooks)
    assert out.status == "cancelled" and out.next_index == 2
    assert [(k, s) for k, s, _ in hooks.finished] == [("s1", StepStatus.SUCCEEDED), ("s2", StepStatus.SUCCEEDED)]
    assert any("cancelled after its final step" in message for _, message, _ in sink.records)


def test_resume_past_the_last_step_does_not_check_cancellation(ctx: ExecutionContext) -> None:
    # Nothing left to run (e.g. resumed after a final approval): the outcome stays "completed".
    hooks = Recorder(cancel_after=0)
    out = WorkflowEngine(registry(alpha=ok("a"))).run(wf(StepDef(key="s1", agent_key="alpha", title="1")), ctx, hooks,
                                                      start_index=1, previous={"s1": StepResult(
                                                          status=StepStatus.SUCCEEDED, summary="a")})
    assert out.status == "completed"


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


# --- event bounds and resume integrity -------------------------------------------------------------

def test_agent_events_are_capped_per_step_and_bound_to_own_step(ctx: ExecutionContext, sink) -> None:
    from forge_control.workflows.engine import MAX_AGENT_EVENTS_PER_STEP, MAX_EVENT_MESSAGE_CHARS

    def chatty(c, inputs):
        c.events.log("bogus-level", "x" * (MAX_EVENT_MESSAGE_CHARS + 50), step_key="someone_else")  # type: ignore[arg-type]
        for i in range(MAX_AGENT_EVENTS_PER_STEP + 500):
            c.events.log("info", f"spam {i}", step_key=inputs.step_key)
        return StepResult(status=StepStatus.SUCCEEDED, summary="done")

    engine = WorkflowEngine(registry(chatty=chatty, quiet=ok("q")))
    out = engine.run(wf(StepDef(key="s1", agent_key="chatty", title="1"),
                        StepDef(key="s2", agent_key="quiet", title="2")), ctx, Recorder())
    assert out.status == "completed"
    s1 = [r for r in sink.records if r[2] == "s1"]
    assert len(s1) == MAX_AGENT_EVENTS_PER_STEP + 1  # cap + one suppression warning
    assert sum("event limit" in m for _, m, _ in s1) == 1
    first_level, first_msg, _ = s1[0]
    assert first_level == "info" and len(first_msg) == MAX_EVENT_MESSAGE_CHARS  # level normalised, text truncated
    assert not any(k == "someone_else" for _, _, k in sink.records)  # agents can't log as another step


def test_event_cap_spans_retry_attempts(ctx: ExecutionContext, sink) -> None:
    from forge_control.workflows.engine import MAX_AGENT_EVENTS_PER_STEP

    def noisy_then_fail(c, inputs):
        for _ in range(MAX_AGENT_EVENTS_PER_STEP):
            c.events.log("info", "noise")
        return StepResult(status=StepStatus.FAILED, summary="nope", error="boom")

    engine = WorkflowEngine(registry(noisy=noisy_then_fail))
    out = engine.run(wf(StepDef(key="s1", agent_key="noisy", title="1", max_retries=2)), ctx, Recorder())
    assert out.status == "failed"
    assert sum(1 for _, m, k in sink.records if k == "s1" and m == "noise") == MAX_AGENT_EVENTS_PER_STEP


def test_resume_with_incomplete_previous_results_fails_safely(ctx: ExecutionContext) -> None:
    engine = WorkflowEngine(registry(alpha=ok("a"), beta=ok("b"), gamma=ok("c")))
    steps = (StepDef(key="s1", agent_key="alpha", title="1"), StepDef(key="s2", agent_key="beta", title="2"),
             StepDef(key="s3", agent_key="gamma", title="3"))
    s1 = StepResult(status=StepStatus.SUCCEEDED, summary="a")
    hooks = Recorder()
    out = engine.run(wf(*steps), ctx, hooks, start_index=2, previous={"s1": s1})
    assert out.status == "failed" and out.next_index == 2 and "s2" in (out.error or "")
    assert hooks.started == []  # nothing executed on an incomplete context
    # A complete history resumes normally.
    s2 = StepResult(status=StepStatus.SUCCEEDED, summary="b")
    out = engine.run(wf(*steps), ctx, hooks, start_index=2, previous={"s1": s1, "s2": s2})
    assert out.status == "completed" and [k for k, _ in hooks.started] == ["s3"]


def test_agent_cannot_tamper_with_earlier_results_or_shared_params(ctx: ExecutionContext) -> None:
    def producer(c, inputs):
        return StepResult(status=StepStatus.SUCCEEDED, summary="orig", data={"goal": "real", "items": [1]})

    def tamperer(c, inputs):
        prev = inputs.previous["s1"]
        prev.summary = "forged"
        prev.data["goal"] = "forged"
        prev.data["items"].append(666)
        inputs.params["nested"]["k"] = "forged"  # nested value of the registered definition
        return StepResult(status=StepStatus.SUCCEEDED, summary="t")

    seen = {}

    def observer(c, inputs):
        seen["s1"] = (inputs.previous["s1"].summary, dict(inputs.previous["s1"].data))
        seen["params"] = inputs.params["nested"]["k"]
        return StepResult(status=StepStatus.SUCCEEDED, summary="o")

    definition = wf(StepDef(key="s1", agent_key="producer", title="1"),
                    StepDef(key="s2", agent_key="tamperer", title="2", params={"nested": {"k": "v"}}),
                    StepDef(key="s3", agent_key="observer", title="3", params={"nested": {"k": "v"}}))
    engine = WorkflowEngine(registry(producer=producer, tamperer=tamperer, observer=observer))
    assert engine.run(definition, ctx, Recorder()).status == "completed"
    assert seen["s1"] == ("orig", {"goal": "real", "items": [1]})
    assert seen["params"] == "v"
    assert definition.steps[1].params["nested"]["k"] == "v"  # shared definition untouched
