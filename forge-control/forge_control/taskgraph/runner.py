"""Specialist coordination: run a ``TaskGraph`` through the existing agent registry and contracts.

Each node is dispatched to ``AgentRegistry.create(node.agent)`` exactly like a workflow step (least-privilege tool
scope, bounded event sink, private deep copies of inputs, ``validate_step_result``). Dependencies hand on only their
*declared* outputs, each edge bounded in size. Execution is deterministic: batches of at most ``max_concurrency``
ready nodes (stable topological order), outcomes applied in that order once the whole batch is done.

Failures are diagnosed (see ``diagnosis``), retried only when the node's policy and the diagnosis both allow it, and
block every dependent. The runner never repairs anything: see ``repair`` for proposals that need explicit approval.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal, Protocol

from forge_control.agents.registry import AgentRegistry
from forge_control.contracts import ExecutionContext, StepInputs, StepResult, StepStatus
from forge_control.registry.base import RegistryError
from forge_control.taskgraph import diagnosis as diag
from forge_control.taskgraph.diagnosis import Diagnosis
from forge_control.taskgraph.model import TaskGraph, TaskNode
from forge_control.taskgraph.scheduler import NodeStatus, block_dependents, next_batch, validate_concurrency
from forge_control.taskgraph.state import CheckpointError, GraphState, NodeRecord
from forge_control.workflows.engine import MAX_SUMMARY_CHARS, BoundedEventSink, validate_step_result

MAX_EDGE_BYTES = 32_000


class GraphHooks(Protocol):
    def node_started(self, node_id: str, attempt: int) -> None: ...

    def node_finished(self, node_id: str, record: NodeRecord) -> None: ...

    def cancel_requested(self) -> bool: ...


@dataclass
class GraphRun:
    status: Literal["completed", "failed", "cancelled"]
    state: GraphState
    #: Node ids in dispatch order, and the batches they were dispatched in.
    executed: list[str] = field(default_factory=list)
    batches: list[tuple[str, ...]] = field(default_factory=list)

    @property
    def simulated(self) -> bool:
        """True if any succeeded node's output came from a mock provider: never present this run as real."""
        return any(rec.result is not None and rec.result.simulated for rec in self.state.nodes.values()
                   if rec.status is NodeStatus.SUCCEEDED)

    @property
    def failures(self) -> dict[str, Diagnosis]:
        return {nid: rec.diagnosis for nid, rec in self.state.nodes.items() if rec.diagnosis is not None}


@dataclass(frozen=True)
class _Attempt:
    result: StepResult | None
    diagnosis: Diagnosis | None


class GraphRunner:
    def __init__(self, agents: AgentRegistry, *, max_concurrency: int = 1, fail_fast: bool = False,
                 max_edge_bytes: int = MAX_EDGE_BYTES) -> None:
        self.agents = agents
        self.max_concurrency = validate_concurrency(max_concurrency)
        self.fail_fast = fail_fast
        self.max_edge_bytes = max_edge_bytes

    def run(self, graph: TaskGraph, ctx: ExecutionContext, *, resume_from: GraphState | None = None,
            hooks: GraphHooks | None = None) -> GraphRun:
        """Run ``graph``. With ``resume_from`` (a validated checkpoint), only nodes that did not succeed run again."""
        if resume_from is None:
            state = GraphState.fresh(graph)
        else:
            if resume_from.digest != graph.digest or set(resume_from.nodes) != set(graph.ids):
                raise CheckpointError("checkpoint belongs to a different or changed graph")
            state = resume_from.for_resume()
        run = GraphRun(status="completed", state=state)

        while True:
            batch = next_batch(graph, state.statuses, self.max_concurrency)
            if not batch:
                break
            if hooks is not None and hooks.cancel_requested():
                run.status = "cancelled"
                break
            run.batches.append(batch)
            run.executed.extend(batch)
            records = self._run_batch(graph, ctx, state, batch, hooks)
            stop = False
            for nid in batch:  # stable order, whatever order the threads finished in
                rec = records[nid]
                state.nodes[nid] = rec
                if hooks is not None:
                    hooks.node_finished(nid, rec)
                if rec.status is NodeStatus.FAILED:
                    self._block(graph, state, nid, hooks)
                    stop = stop or self.fail_fast
            if stop:
                for nid, rec in state.nodes.items():
                    if rec.status is NodeStatus.PENDING:
                        rec.status = NodeStatus.SKIPPED
                break

        if run.status != "cancelled" and not state.completed:
            run.status = "failed"
        return run

    # --- internals -----------------------------------------------------------------------------------------------
    def _block(self, graph: TaskGraph, state: GraphState, failed: str, hooks: GraphHooks | None) -> None:
        statuses = state.statuses
        for nid in block_dependents(graph, statuses, failed):
            upstream = next(d for d in graph.node(nid).depends_on if statuses[d] is not NodeStatus.SUCCEEDED)
            state.nodes[nid] = NodeRecord(NodeStatus.BLOCKED, 0, None, diag.blocked_by(nid, upstream))
            if hooks is not None:
                hooks.node_finished(nid, state.nodes[nid])

    def _run_batch(self, graph: TaskGraph, ctx: ExecutionContext, state: GraphState, batch: tuple[str, ...],
                   hooks: GraphHooks | None) -> dict[str, NodeRecord]:
        jobs: dict[str, Callable[[], NodeRecord]] = {}
        for nid in batch:
            node = graph.node(nid)
            previous = {d: _edge(graph.node(d), state.nodes[d].result) for d in node.depends_on}
            jobs[nid] = (lambda node=node, previous=previous: self._run_node(node, ctx, previous, hooks))
        if len(jobs) == 1:
            nid, job = next(iter(jobs.items()))
            return {nid: job()}
        with ThreadPoolExecutor(max_workers=len(jobs), thread_name_prefix="taskgraph") as pool:
            futures = {nid: pool.submit(job) for nid, job in jobs.items()}
            return {nid: futures[nid].result() for nid in batch}

    def _run_node(self, node: TaskNode, ctx: ExecutionContext, previous: dict[str, StepResult],
                  hooks: GraphHooks | None) -> NodeRecord:
        try:
            agent = self.agents.create(node.agent)
            scoped = ctx.tools.scoped(agent.spec.required_tools, granted=node.granted_permissions)
        except RegistryError:
            if hooks is not None:
                hooks.node_started(node.id, 1)
            return NodeRecord(NodeStatus.FAILED, 1, None, diag.setup_failed(node.id))
        node_ctx = dataclasses.replace(ctx, tools=scoped, events=BoundedEventSink(ctx.events, node.id))

        attempt_no, outcome = 0, _Attempt(None, None)
        for attempt_no in range(1, node.retry.max_attempts + 1):
            if hooks is not None:
                hooks.node_started(node.id, attempt_no)
            inputs = StepInputs(step_key=node.id,
                                previous=MappingProxyType({k: copy.deepcopy(v) for k, v in previous.items()}),
                                params=MappingProxyType(copy.deepcopy(dict(node.inputs))))
            outcome = self._attempt(node, agent, node_ctx, inputs)
            d = outcome.diagnosis
            if d is None:
                return NodeRecord(NodeStatus.SUCCEEDED, attempt_no, outcome.result, None)
            if not (d.retryable and d.kind in node.retry.retry_on and attempt_no < node.retry.max_attempts):
                break
            ctx.events.log("warning", f"Attempt {attempt_no} failed ({d.kind}); retrying", step_key=node.id)
        return NodeRecord(NodeStatus.FAILED, attempt_no, outcome.result, outcome.diagnosis)

    def _attempt(self, node: TaskNode, agent: object, ctx: ExecutionContext, inputs: StepInputs) -> _Attempt:
        box: dict[str, object] = {}

        def target() -> None:
            try:
                box["raw"] = agent.run(ctx, inputs)  # type: ignore[attr-defined]
            except BaseException as exc:  # noqa: BLE001 - an agent bug must not crash the graph
                box["exc"] = exc

        # A daemon thread per attempt so a hung agent can be abandoned at the deadline; its late result is discarded.
        worker = threading.Thread(target=target, name=f"taskgraph-{node.id}", daemon=True)
        worker.start()
        worker.join(node.retry.timeout_s)
        if worker.is_alive():
            return _Attempt(None, diag.timed_out(node.id, node.retry.timeout_s))
        if "exc" in box:
            return _Attempt(None, diag.from_exception(box["exc"], node.id))  # type: ignore[arg-type]
        raw = box.get("raw")
        problem = validate_step_result(raw)
        if problem:
            return _Attempt(None, diag.invalid_output(node.id, problem))
        result: StepResult = raw  # type: ignore[assignment]
        result.summary = result.summary[:MAX_SUMMARY_CHARS]
        if result.status is StepStatus.FAILED:
            return _Attempt(result, diag.from_result(result, node.id))
        if result.status is not StepStatus.SUCCEEDED:
            return _Attempt(None, diag.invalid_output(node.id, f"a task-graph node must succeed or fail, got '{result.status}'"))
        missing = [o for o in node.outputs if o not in result.data]
        if missing:
            return _Attempt(None, diag.invalid_output(node.id, f"missing declared outputs: {', '.join(missing)}"))
        edge_bytes = len(json.dumps({o: result.data[o] for o in node.outputs}).encode())
        if edge_bytes > self.max_edge_bytes:
            return _Attempt(None, diag.invalid_output(node.id, f"declared outputs exceed {self.max_edge_bytes} bytes"))
        return _Attempt(result, None)


def _edge(producer: TaskNode, result: StepResult | None) -> StepResult:
    """What a dependent sees of ``producer``: its declared outputs only (size checked when it succeeded)."""
    assert result is not None and result.status is StepStatus.SUCCEEDED
    return StepResult(status=StepStatus.SUCCEEDED, summary=result.summary,
                      data={o: copy.deepcopy(result.data[o]) for o in producer.outputs}, simulated=result.simulated)
