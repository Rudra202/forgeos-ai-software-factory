"""QA gap tests for the workflow engine (complements test_engine.py; does not repeat it).

Covers: guard rails on start index and task, propagation across an approval resume, retry-style
resume from a failed step, approval steps that fail, cancellation before the first step, exceptions
inside retried steps, step params, and on_error=continue propagation.
"""

import dataclasses

from forge_control.agents import Agent, AgentRegistry, AgentSpec
from forge_control.contracts import ExecutionContext, StepResult, StepStatus
from forge_control.workflows import StepDef, WorkflowDefinition, WorkflowEngine

# Small local helpers (pytest runs with --import-mode=importlib, so test modules can't import each other).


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


def registry(**agents) -> AgentRegistry:
    reg = AgentRegistry()
    for key, behaviour in agents.items():
        reg.add(type(f"QA_{key}", (Agent,), {
            "spec": AgentSpec(key=key, name=key.title(), description="qa"),
            "run": lambda self, ctx, inputs, _b=behaviour: _b(ctx, inputs),
        }))
    return reg


def wf(*steps: StepDef) -> WorkflowDefinition:
    return WorkflowDefinition(key="qa_wf", name="QA", description="", steps=steps)


def ok(tag):
    return lambda ctx, inputs: StepResult(status=StepStatus.SUCCEEDED, summary=tag, data={"tag": tag})


def capture(store: dict, tag: str):
    """Agent that records the inputs it was given and returns a tagged result."""
    def run(ctx, inputs):
        store[inputs.step_key] = {"previous": dict(inputs.previous), "params": dict(inputs.params)}
        return StepResult(status=StepStatus.SUCCEEDED, summary=tag, data={"tag": tag})
    return run


def three_steps(approval_on: str | None = None) -> tuple:
    return tuple(StepDef(key=k, agent_key=a, title=k, requires_approval=(k == approval_on))
                 for k, a in (("s1", "alpha"), ("s2", "beta"), ("s3", "gamma")))


# --- guard rails --------------------------------------------------------------------------------

def test_invalid_start_index_fails_without_running_agents(ctx: ExecutionContext) -> None:
    engine = WorkflowEngine(registry(alpha=ok("a")))
    definition = wf(StepDef(key="s1", agent_key="alpha", title="1"))
    for bad in (-1, 2):
        hooks = Recorder()
        out = engine.run(definition, ctx, hooks, start_index=bad)
        assert out.status == "failed" and "Invalid start index" in out.error
        assert hooks.started == [] and hooks.finished == []


def test_start_index_at_end_completes_without_running_agents(ctx: ExecutionContext) -> None:
    engine = WorkflowEngine(registry(alpha=ok("a")))
    hooks = Recorder()
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1")), ctx, hooks, start_index=1)
    assert out.status == "completed" and hooks.started == []


def test_oversized_task_rejected_before_any_step(ctx: ExecutionContext) -> None:
    engine = WorkflowEngine(registry(alpha=ok("a")))
    hooks = Recorder()
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1")),
                     dataclasses.replace(ctx, task="x" * 10_001), hooks)
    assert out.status == "failed" and hooks.started == []


# --- propagation across pauses and retries --------------------------------------------------------

def test_outputs_propagate_across_approval_resume(ctx: ExecutionContext) -> None:
    seen: dict = {}
    engine = WorkflowEngine(registry(alpha=capture(seen, "a"), beta=capture(seen, "b"), gamma=capture(seen, "c")))
    definition = wf(*three_steps(approval_on="s1"))

    first = engine.run(definition, ctx, Recorder())
    assert first.status == "waiting_for_approval" and first.next_index == 1
    # The API persists s1's result and passes it back in on resume.
    persisted = {"s1": StepResult(status=StepStatus.SUCCEEDED, summary="a", data={"tag": "a"})}
    resumed = engine.run(definition, ctx, Recorder(), start_index=first.next_index, previous=persisted)

    assert resumed.status == "completed"
    assert seen["s2"]["previous"]["s1"].data == {"tag": "a"}
    assert set(seen["s3"]["previous"]) == {"s1", "s2"} and seen["s3"]["previous"]["s2"].data == {"tag": "b"}


def test_resume_from_failed_step_reruns_only_that_step_onwards(ctx: ExecutionContext) -> None:
    """Mirrors run retry: earlier results are supplied, the failed step and later ones run again."""
    broken = {"on": True}

    def flaky_beta(ctx, inputs):
        if broken["on"]:
            return StepResult(status=StepStatus.FAILED, summary="down", error="dependency down")
        return StepResult(status=StepStatus.SUCCEEDED, summary="b", data={"from_s1": inputs.previous["s1"].data})

    engine = WorkflowEngine(registry(alpha=ok("a"), beta=flaky_beta, gamma=ok("c")))
    definition = wf(*three_steps())
    first_hooks = Recorder()
    failed = engine.run(definition, ctx, first_hooks)
    assert failed.status == "failed" and failed.failed_step == "s2" and failed.next_index == 1

    broken["on"] = False
    s1 = StepResult(status=StepStatus.SUCCEEDED, summary="a", data={"tag": "a"})
    retry_hooks = Recorder()
    out = engine.run(definition, ctx, retry_hooks, start_index=failed.next_index, previous={"s1": s1})
    assert out.status == "completed"
    assert [s[0] for s in retry_hooks.started] == ["s2", "s3"]  # s1 not executed again
    assert retry_hooks.finished[0] == ("s2", StepStatus.SUCCEEDED, 1)


def test_failed_approval_step_fails_run_instead_of_pausing(ctx: ExecutionContext) -> None:
    fail = lambda ctx, inputs: StepResult(status=StepStatus.FAILED, summary="no", error="bad")  # noqa: E731
    engine = WorkflowEngine(registry(alpha=ok("a"), beta=fail, gamma=ok("c")))
    out = engine.run(wf(*three_steps(approval_on="s2")), ctx, Recorder())
    assert out.status == "failed" and out.failed_step == "s2" and out.approval_step is None


def test_cancel_before_first_step_runs_nothing(ctx: ExecutionContext) -> None:
    engine = WorkflowEngine(registry(alpha=ok("a")))
    hooks = Recorder(cancel_after=0)
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1")), ctx, hooks)
    assert out.status == "cancelled" and out.next_index == 0 and hooks.started == []


def test_cancel_on_resume_reports_resume_index(ctx: ExecutionContext) -> None:
    engine = WorkflowEngine(registry(alpha=ok("a"), beta=ok("b"), gamma=ok("c")))
    out = engine.run(wf(*three_steps()), ctx, Recorder(cancel_after=0), start_index=2)
    assert out.status == "cancelled" and out.next_index == 2


# --- retries, params, on_error -------------------------------------------------------------------

def test_exception_in_agent_is_retried_and_reported(ctx: ExecutionContext, sink) -> None:
    calls = {"n": 0}

    def explodes_once(ctx, inputs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError("transient boom")
        return StepResult(status=StepStatus.SUCCEEDED, summary="ok")

    engine = WorkflowEngine(registry(alpha=explodes_once))
    hooks = Recorder()
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1", max_retries=1)), ctx, hooks)
    assert out.status == "completed" and hooks.finished == [("s1", StepStatus.SUCCEEDED, 2)]
    assert any("ValueError: transient boom" in message for _level, message, _step in sink.records)


def test_invalid_output_counts_as_failed_attempt_and_is_retried(ctx: ExecutionContext) -> None:
    calls = {"n": 0}

    def bad_then_good(ctx, inputs):
        calls["n"] += 1
        return "not a StepResult" if calls["n"] == 1 else StepResult(status=StepStatus.SUCCEEDED, summary="ok")

    engine = WorkflowEngine(registry(alpha=bad_then_good))
    hooks = Recorder()
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1", max_retries=1)), ctx, hooks)
    assert out.status == "completed" and hooks.finished == [("s1", StepStatus.SUCCEEDED, 2)]


def test_step_params_reach_agent(ctx: ExecutionContext) -> None:
    seen: dict = {}
    engine = WorkflowEngine(registry(alpha=capture(seen, "a")))
    engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1", params={"depth": 3})), ctx, Recorder())
    assert seen["s1"]["params"] == {"depth": 3}


def test_continued_failure_is_visible_to_later_steps(ctx: ExecutionContext) -> None:
    seen: dict = {}
    fail = lambda ctx, inputs: StepResult(status=StepStatus.FAILED, summary="no", error="bad")  # noqa: E731
    engine = WorkflowEngine(registry(alpha=fail, beta=capture(seen, "b")))
    out = engine.run(wf(StepDef(key="s1", agent_key="alpha", title="1", on_error="continue"),
                        StepDef(key="s2", agent_key="beta", title="2")), ctx, Recorder())
    assert out.status == "completed"
    assert seen["s2"]["previous"]["s1"].status is StepStatus.FAILED
