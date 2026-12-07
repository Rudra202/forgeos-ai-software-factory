"""Phase 5 task graphs: model validation, deterministic scheduling, coordination, diagnosis, checkpoints, repair.

Fake agents and providers only: no network, no real model calls.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable

import pytest

from forge_control.agents.base import Agent, AgentSpec
from forge_control.agents.examples.security_auditor import SecurityAuditorAgent
from forge_control.agents.registry import AgentRegistry
from forge_control.contracts import ExecutionContext, StepInputs, StepResult, StepStatus
from forge_control.decisions import MockDecisionEngine
from forge_control.providers import MockProvider, ProviderError
from forge_control.taskgraph import (
    MAX_NODES,
    CheckpointError,
    GraphRunner,
    GraphValidationError,
    NodeStatus,
    RepairApproval,
    RepairError,
    RepairNotApproved,
    RetryPolicy,
    TaskGraph,
    TaskNode,
    apply_repair,
    graph_from_json,
    load_checkpoint,
    next_batch,
    propose_repairs,
    topological_order,
)
from forge_control.taskgraph.state import GraphState

Behaviour = Callable[[ExecutionContext, StepInputs], StepResult]


class Sink:
    def __init__(self) -> None:
        self.records: list[tuple[str, str, str | None]] = []

    def log(self, level: str, message: str, *, step_key: str | None = None) -> None:
        self.records.append((level, message, step_key))


def ok(**data: object) -> StepResult:
    return StepResult(status=StepStatus.SUCCEEDED, summary="done", data=dict(data))


class Fakes:
    """Registry of fake specialists; each agent key's behaviour and calls are recorded per node."""

    def __init__(self) -> None:
        self.registry = AgentRegistry()
        self.behaviour: dict[str, Behaviour] = {}
        self.calls: list[str] = []
        self.seen: dict[str, StepInputs] = {}
        self._lock = threading.Lock()

    def add(self, key: str, behaviour: Behaviour | None = None) -> None:
        fakes = self

        class _Fake(Agent):
            spec = AgentSpec(key=key, name=key.title(), description="fake specialist")

            def run(self, ctx: ExecutionContext, inputs: StepInputs) -> StepResult:
                with fakes._lock:
                    fakes.calls.append(inputs.step_key)
                    fakes.seen[inputs.step_key] = inputs
                fn = fakes.behaviour.get(inputs.step_key) or fakes.behaviour.get(key)
                return fn(ctx, inputs) if fn else ok(out=inputs.step_key)

        self.registry.add(_Fake)
        if behaviour:
            self.behaviour[key] = behaviour

    def on(self, node_id: str, behaviour: Behaviour) -> None:
        self.behaviour[node_id] = behaviour


def ctx() -> ExecutionContext:
    return ExecutionContext(run_id="r", project_id="pp", task="t", events=Sink(), provider=MockProvider(),
                            decisions=MockDecisionEngine())


def node(nid: str, *deps: str, agent: str = "worker", outputs: tuple[str, ...] = ("out",), **kw: object) -> TaskNode:
    return TaskNode(id=nid, agent=agent, depends_on=deps, outputs=outputs, **kw)  # type: ignore[arg-type]


def fakes() -> Fakes:
    f = Fakes()
    f.add("worker")
    return f


# A diamond plus an independent branch: a -> (b, c) -> d ; e independent.
def diamond(**kw: object) -> TaskGraph:
    return TaskGraph("demo", (node("aa", **kw), node("bb", "aa", **kw), node("cc", "aa", **kw),  # type: ignore[arg-type]
                              node("dd", "bb", "cc", **kw), node("ee", **kw)))  # type: ignore[arg-type]


# --- (1) model validation ---------------------------------------------------------------------------------------
class TestValidation:
    def test_rejects_cycles_with_the_cycle_path(self) -> None:
        with pytest.raises(GraphValidationError, match=r"cycle: aa -> cc -> bb -> aa|cycle: aa -> bb -> cc -> aa"):
            TaskGraph("gg", (node("aa", "cc"), node("bb", "aa"), node("cc", "bb")))

    @pytest.mark.parametrize("nodes, message", [
        ((node("aa"), node("aa")), "duplicate node ids: aa"),
        ((node("aa", "missing"),), "unknown node"),
        ((), "at least one node"),
    ])
    def test_rejects_bad_structure(self, nodes: tuple[TaskNode, ...], message: str) -> None:
        with pytest.raises(GraphValidationError, match=message):
            TaskGraph("gg", nodes)

    def test_rejects_self_dependency_bad_ids_and_oversized_inputs(self) -> None:
        with pytest.raises(GraphValidationError, match="depends on itself"):
            node("aa", "aa")
        with pytest.raises(GraphValidationError):
            node("Bad Id")
        with pytest.raises(GraphValidationError, match="exceed"):
            TaskNode(id="aa", agent="worker", inputs={"blob": "x" * 20_000})
        with pytest.raises(GraphValidationError, match="JSON"):
            TaskNode(id="aa", agent="worker", inputs={"x": object()})
        with pytest.raises(GraphValidationError):
            RetryPolicy(max_attempts=0)
        with pytest.raises(GraphValidationError, match="retry_on"):
            RetryPolicy(retry_on=frozenset({"validation"}))

    def test_rejects_graphs_over_the_size_cap(self) -> None:
        TaskGraph("gg", tuple(node(f"n{i}") for i in range(MAX_NODES)))
        with pytest.raises(GraphValidationError, match="limit"):
            TaskGraph("gg", tuple(node(f"n{i}") for i in range(MAX_NODES + 1)))

    def test_inputs_are_frozen_copies_and_json_round_trips(self) -> None:
        params = {"k": [1]}
        g = TaskGraph("gg", (TaskNode(id="aa", agent="worker", inputs=params),))
        params["k"].append(2)
        assert g.node("aa").inputs == {"k": [1]}
        assert graph_from_json(json.loads(json.dumps(g.to_json()))).digest == g.digest
        with pytest.raises(GraphValidationError):
            graph_from_json({**g.to_json(), "extra": 1})


# --- (2) deterministic scheduling -------------------------------------------------------------------------------
class TestScheduling:
    def test_topological_order_is_stable(self) -> None:
        assert topological_order(diamond()) == ("aa", "bb", "cc", "dd", "ee")
        statuses = dict.fromkeys(diamond().ids, NodeStatus.PENDING)
        assert next_batch(diamond(), statuses, 8) == ("aa", "ee")

    def test_same_graph_same_execution_order(self) -> None:
        runs = [GraphRunner(fakes().registry, max_concurrency=2).run(diamond(), ctx()) for _ in range(3)]
        assert {tuple(r.executed) for r in runs} == {("aa", "ee", "bb", "cc", "dd")}
        assert runs[0].batches == [("aa", "ee"), ("bb", "cc"), ("dd",)]
        assert all(r.status == "completed" for r in runs)

    def test_concurrency_cap_is_respected_and_used(self) -> None:
        f = fakes()
        lock, live, peak = threading.Lock(), [0], [0]

        def slow(_c: ExecutionContext, inputs: StepInputs) -> StepResult:
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            time.sleep(0.05)
            with lock:
                live[0] -= 1
            return ok(out=inputs.step_key)

        f.behaviour["worker"] = slow
        graph = TaskGraph("gg", tuple(node(f"n{i}") for i in range(5)))
        run = GraphRunner(f.registry, max_concurrency=2).run(graph, ctx())
        assert run.status == "completed"
        assert [len(b) for b in run.batches] == [2, 2, 1]
        assert peak[0] == 2
        with pytest.raises(ValueError):
            GraphRunner(f.registry, max_concurrency=0)


# --- (3) specialist coordination --------------------------------------------------------------------------------
class TestCoordination:
    def test_dependents_receive_only_declared_outputs(self) -> None:
        f = fakes()
        f.on("aa", lambda _c, _i: ok(out="A", secret_scratch="hidden"))
        g = TaskGraph("gg", (node("aa"), TaskNode(id="bb", agent="worker", depends_on=("aa",), inputs={"mode": "x"})))
        run = GraphRunner(f.registry).run(g, ctx())
        assert run.status == "completed"
        seen = f.seen["bb"]
        assert dict(seen.previous["aa"].data) == {"out": "A"}
        assert set(seen.previous) == {"aa"}
        assert dict(seen.params) == {"mode": "x"}

    def test_missing_or_oversized_outputs_fail_the_producer(self) -> None:
        f = fakes()
        f.on("aa", lambda _c, _i: ok(other=1))
        run = GraphRunner(f.registry).run(TaskGraph("gg", (node("aa"), node("bb", "aa"))), ctx())
        assert run.failures["aa"].kind == "validation" and "missing declared outputs" in run.failures["aa"].reason
        assert run.state.nodes["bb"].status is NodeStatus.BLOCKED

        f.on("aa", lambda _c, _i: ok(out="x" * 50_000))
        run = GraphRunner(f.registry).run(TaskGraph("gg", (node("aa"),)), ctx())
        assert run.failures["aa"].kind == "validation" and "exceed" in run.failures["aa"].reason

    def test_dispatches_registered_specialists_and_flags_mock_output(self) -> None:
        reg = AgentRegistry()
        reg.add(SecurityAuditorAgent)
        g = TaskGraph("gg", (TaskNode(id="audit", agent=SecurityAuditorAgent.spec.key, outputs=()),))
        run = GraphRunner(reg).run(g, ctx())
        assert run.status == "completed"
        assert run.simulated is True  # MockProvider: must never be presented as real model output

    def test_unknown_agent_is_an_internal_setup_failure(self) -> None:
        run = GraphRunner(fakes().registry).run(TaskGraph("gg", (node("aa", agent="nobody"),)), ctx())
        assert run.failures["aa"].kind == "internal" and "could not start" in run.failures["aa"].reason


# --- (4) diagnosis, retries and failure propagation -------------------------------------------------------------
def fail_with_trace(kind: str, retryable: bool) -> Behaviour:
    return lambda _c, _i: StepResult(status=StepStatus.FAILED, summary="model call failed",
                                     data={"trace": {"error_kind": kind, "retryable": retryable}})


class TestFailures:
    def test_failure_blocks_dependents_but_not_independent_branches(self) -> None:
        f = fakes()
        f.on("bb", lambda _c, _i: StepResult(status=StepStatus.FAILED, summary="tests failed"))
        run = GraphRunner(f.registry).run(diamond(), ctx())
        st = run.state.statuses
        assert run.status == "failed"
        assert (st["aa"], st["bb"], st["cc"], st["dd"], st["ee"]) == (
            NodeStatus.SUCCEEDED, NodeStatus.FAILED, NodeStatus.SUCCEEDED, NodeStatus.BLOCKED, NodeStatus.SUCCEEDED)
        assert run.failures["bb"].kind == "internal" and "tests failed" in run.failures["bb"].reason
        assert run.failures["dd"].kind == "dependency" and "'bb'" in run.failures["dd"].reason
        assert "dd" not in f.calls

    def test_fail_fast_skips_unstarted_work(self) -> None:
        f = fakes()
        f.on("aa", lambda _c, _i: StepResult(status=StepStatus.FAILED, summary="no"))
        g = TaskGraph("gg", (node("aa"), node("bb", "aa"), node("ee")))
        run = GraphRunner(f.registry, fail_fast=True).run(g, ctx())
        assert run.state.statuses == {"aa": NodeStatus.FAILED, "bb": NodeStatus.BLOCKED, "ee": NodeStatus.SKIPPED}
        assert f.calls == ["aa"]

    def test_retryable_model_failure_is_retried_within_policy(self) -> None:
        f = fakes()
        attempts = iter([fail_with_trace("rate_limit", True), fail_with_trace("rate_limit", True), None])

        def flaky(c: ExecutionContext, i: StepInputs) -> StepResult:
            fn = next(attempts)
            return fn(c, i) if fn else ok(out=1)

        f.on("aa", flaky)
        run = GraphRunner(f.registry).run(TaskGraph("gg", (node("aa", retry=RetryPolicy(max_attempts=3)),)), ctx())
        assert run.status == "completed" and run.state.nodes["aa"].attempts == 3

    @pytest.mark.parametrize("behaviour, kind, retryable", [
        (fail_with_trace("auth", False), "model", False),
        (fail_with_trace("timeout", True), "timeout", True),
        (lambda _c, _i: "not a result", "validation", False),
    ])
    def test_classification_and_no_retry_unless_allowed(self, behaviour: Behaviour, kind: str, retryable: bool) -> None:
        f = fakes()
        f.on("aa", behaviour)
        policy = RetryPolicy(max_attempts=3, retry_on=frozenset({"model"}))  # timeout not in retry_on
        run = GraphRunner(f.registry).run(TaskGraph("gg", (node("aa", retry=policy),)), ctx())
        d = run.failures["aa"]
        assert (d.kind, d.retryable) == (kind, retryable)
        assert f.calls == ["aa"]

    def test_raised_errors_are_classified_without_leaking_messages(self) -> None:
        f = fakes()

        def raise_provider(_c: ExecutionContext, _i: StepInputs) -> StepResult:
            raise ProviderError("key sk-secret rejected", kind="rate_limit", retryable=True)

        def raise_bug(_c: ExecutionContext, _i: StepInputs) -> StepResult:
            raise KeyError("sk-secret-in-message")

        f.on("pp", raise_provider)
        f.on("qq", raise_bug)
        run = GraphRunner(f.registry).run(TaskGraph("gg", (node("pp"), node("qq"))), ctx())
        assert (run.failures["pp"].kind, run.failures["pp"].retryable, run.failures["pp"].error_kind) == ("model", True, "rate_limit")
        assert (run.failures["qq"].kind, run.failures["qq"].retryable) == ("internal", False)
        assert "sk-secret" not in json.dumps(run.state.to_json())

    def test_hung_attempt_times_out_and_is_abandoned(self) -> None:
        f = fakes()
        release = threading.Event()
        f.on("aa", lambda _c, _i: (release.wait(2), ok(out=1))[1])
        policy = RetryPolicy(max_attempts=1, timeout_s=0.05)
        started = time.monotonic()
        run = GraphRunner(f.registry).run(TaskGraph("gg", (node("aa", retry=policy), node("bb", "aa"))), ctx())
        release.set()
        assert time.monotonic() - started < 1.5
        assert run.failures["aa"].kind == "timeout" and run.failures["aa"].retryable
        assert run.state.nodes["bb"].status is NodeStatus.BLOCKED

    def test_cancellation_stops_before_the_next_batch(self) -> None:
        class Hooks:
            def __init__(self) -> None:
                self.finished: list[str] = []

            def node_started(self, node_id: str, attempt: int) -> None: ...

            def node_finished(self, node_id: str, record: object) -> None:
                self.finished.append(node_id)

            def cancel_requested(self) -> bool:
                return bool(self.finished)

        hooks = Hooks()
        run = GraphRunner(fakes().registry).run(diamond(), ctx(), hooks=hooks)
        assert run.status == "cancelled" and run.executed == ["aa"]


# --- (5) checkpoint and resume ----------------------------------------------------------------------------------
def failed_run() -> tuple[TaskGraph, Fakes, dict]:
    f = fakes()
    f.on("bb", fail_with_trace("rate_limit", True))
    graph = diamond()
    run = GraphRunner(f.registry).run(graph, ctx())
    return graph, f, json.loads(json.dumps(run.state.to_json()))


class TestCheckpoint:
    def test_resume_runs_only_failed_and_unfinished_nodes(self) -> None:
        graph, f, payload = failed_run()
        state = load_checkpoint(payload, graph)
        assert state.statuses["dd"] is NodeStatus.BLOCKED
        f.calls.clear()
        f.behaviour.pop("bb")
        run = GraphRunner(f.registry).run(graph, ctx(), resume_from=state)
        assert run.status == "completed"
        assert f.calls == ["bb", "dd"]  # a, c, e kept from the checkpoint
        assert dict(f.seen["dd"].previous["cc"].data) == {"out": "cc"}

    def corrupt(self, mutate: Callable[[dict], None]) -> dict:
        _graph, _f, payload = failed_run()
        mutate(payload)
        return payload

    @pytest.mark.parametrize("mutate, message", [
        (lambda p: p.update(digest="0" * 64), "different or changed graph"),
        (lambda p: p.update(v=2), "version"),
        (lambda p: p.update(extra=True), "unexpected fields"),
        (lambda p: p["nodes"].pop("ee"), "do not match"),
        (lambda p: p["nodes"]["aa"].update(status="done"), "invalid status"),
        (lambda p: p["nodes"]["aa"].update(attempts=True), "attempt count"),
        (lambda p: p["nodes"]["aa"].update(result=None), "without a succeeded result"),
        (lambda p: p["nodes"]["aa"]["result"].update(status="failed"), "without a succeeded result"),
        (lambda p: p["nodes"]["aa"]["result"].update(data={}), "declared outputs"),
        (lambda p: p["nodes"]["dd"].update(status="succeeded", attempts=1,
                                          result=p["nodes"]["aa"]["result"], diagnosis=None), "before its dependencies"),
        (lambda p: p["nodes"]["bb"].update(diagnosis=None), "failure record"),
        (lambda p: p["nodes"]["dd"].update(diagnosis=None), "blocked record"),
        (lambda p: p["nodes"]["dd"].update(status="pending"), "not started"),
        (lambda p: p["nodes"]["bb"]["diagnosis"].update(kind="cosmic"), "unknown failure kind"),
        (lambda p: p["nodes"]["aa"]["result"].update(sneaky=1), "unexpected fields"),
    ])
    def test_corrupt_checkpoints_are_rejected(self, mutate: Callable[[dict], None], message: str) -> None:
        graph = diamond()
        with pytest.raises(CheckpointError, match=message):
            load_checkpoint(self.corrupt(mutate), graph)

    def test_checkpoint_of_a_changed_graph_or_non_json_is_rejected(self) -> None:
        _graph, _f, payload = failed_run()
        changed = TaskGraph("demo", diamond().nodes[:-1] + (node("ee", retry=RetryPolicy(max_attempts=2)),))
        with pytest.raises(CheckpointError, match="different or changed graph"):
            load_checkpoint(payload, changed)
        with pytest.raises(CheckpointError, match="JSON"):
            load_checkpoint({"v": float("nan")}, diamond())
        with pytest.raises(CheckpointError):
            GraphRunner(fakes().registry).run(changed, ctx(), resume_from=GraphState.fresh(diamond()))


# --- (6) controlled repair --------------------------------------------------------------------------------------
class TestRepair:
    def test_proposals_are_advice_and_never_applied_by_the_runner(self) -> None:
        graph, f, payload = failed_run()
        state = load_checkpoint(payload, graph)
        before = (graph.digest, json.dumps(state.to_json(), sort_keys=True))
        proposals = propose_repairs(graph, state)
        assert [p.node_id for p in proposals] == ["bb"]
        p = proposals[0]
        assert p.applied is False and p.to_json()["applied"] is False
        assert p.change.kind == "raise_attempts" and p.change.value == 3
        assert p.affected_nodes == ("bb", "dd")
        assert (graph.digest, json.dumps(state.to_json(), sort_keys=True)) == before
        # Resuming without applying anything keeps the original policy (one attempt, still failing).
        run = GraphRunner(f.registry).run(graph, ctx(), resume_from=state)
        assert run.state.nodes["bb"].attempts == 1 and graph.node("bb").retry.max_attempts == 1

    @pytest.mark.parametrize("approval", [
        None,
        "yes",
        RepairApproval(proposal_id="repair-bb-000000000000", proposal_digest="x", approved_by="lead"),
    ])
    def test_apply_without_a_matching_approval_is_refused(self, approval: object) -> None:
        graph, _f, payload = failed_run()
        state = load_checkpoint(payload, graph)
        with pytest.raises(RepairNotApproved):
            apply_repair(graph, state, propose_repairs(graph, state)[0], approval)  # type: ignore[arg-type]

    def test_unsigned_or_declined_approvals_are_refused(self) -> None:
        graph, _f, payload = failed_run()
        state = load_checkpoint(payload, graph)
        p = propose_repairs(graph, state)[0]
        for approval in (RepairApproval(p.id, p.digest, approved_by=" "), RepairApproval(p.id, p.digest, "lead", approved=False)):
            with pytest.raises(RepairNotApproved):
                apply_repair(graph, state, p, approval)

    def test_approved_repair_changes_only_the_retry_policy_and_resumes(self) -> None:
        graph, f, payload = failed_run()
        state = load_checkpoint(payload, graph)
        p = propose_repairs(graph, state)[0]
        new_graph, resumed = apply_repair(graph, state, p, RepairApproval(p.id, p.digest, approved_by="lead"))
        assert new_graph.node("bb").retry.max_attempts == 3
        assert [n.to_json() for n in new_graph.nodes if n.id != "bb"] == [n.to_json() for n in graph.nodes if n.id != "bb"]
        assert graph.node("bb").retry.max_attempts == 1  # the original is untouched
        # The resumed state checkpoints and reloads against the repaired graph.
        resumed = load_checkpoint(json.loads(json.dumps(resumed.to_json())), new_graph)
        outcomes = iter([fail_with_trace("rate_limit", True), None])
        f.on("bb", lambda c, i: (fn(c, i) if (fn := next(outcomes)) else ok(out="B")))
        f.calls.clear()
        run = GraphRunner(f.registry).run(new_graph, ctx(), resume_from=resumed)
        assert run.status == "completed" and f.calls == ["bb", "bb", "dd"]

    def test_stale_proposals_are_refused(self) -> None:
        graph, _f, payload = failed_run()
        state = load_checkpoint(payload, graph)
        p = propose_repairs(graph, state)[0]
        approval = RepairApproval(p.id, p.digest, approved_by="lead")
        new_graph, resumed = apply_repair(graph, state, p, approval)
        with pytest.raises(RepairError):
            apply_repair(new_graph, resumed, p, approval)  # proposal was for the old graph

    @pytest.mark.parametrize("behaviour, change", [
        (fail_with_trace("auth", False), "manual"),
        (lambda _c, _i: ok(), "manual"),  # missing declared output -> validation
        (fail_with_trace("timeout", True), "raise_timeout"),
    ])
    def test_suggestions_follow_the_diagnosis(self, behaviour: Behaviour, change: str) -> None:
        f = fakes()
        f.on("aa", behaviour)
        graph = TaskGraph("gg", (node("aa"),))
        run = GraphRunner(f.registry).run(graph, ctx())
        [p] = propose_repairs(graph, run.state)
        assert p.change.kind == change and p.rationale
