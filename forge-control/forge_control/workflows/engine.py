"""Workflow execution engine.

Runs a ``WorkflowDefinition`` step by step against an ``ExecutionContext``. It is persistence-agnostic:
callers (forge-api) supply ``RunHooks`` to record progress and signal cancellation, and resume a paused
run by calling ``run`` again with ``start_index`` and the earlier results.

Guarantees:
* Steps run strictly in order; each sees only results of steps before it, as private copies.
* Each agent gets a tool registry scoped to its declared tools and its step's granted permissions.
* Agent exceptions and invalid outputs become FAILED results (never crash the run); retries honour
  ``StepDef.max_retries``.
* Pausing for approval is decided only by the workflow definition. An agent cannot request, grant or
  skip approval: an agent returning AWAITING_APPROVAL (or any non-terminal status) is an invalid output.
* Cancellation is checked before every step and once more after the last one, so a cancel requested
  during the final step ends the run ``cancelled`` (the step's result is kept).
* Agent logging is bounded: each step may emit at most ``MAX_AGENT_EVENTS_PER_STEP`` events (across
  all attempts), each at most ``MAX_EVENT_MESSAGE_CHARS`` characters, so an agent cannot flood the
  event store. Engine-level events are not counted.
* A resume that supplies ``previous`` must supply a result for every step before ``start_index``;
  otherwise the run fails instead of executing later steps on an incomplete context.
"""

from __future__ import annotations

import copy
import dataclasses
import json
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Protocol

from forge_control.agents.registry import AgentRegistry
from forge_control.contracts import EventSink, ExecutionContext, LogLevel, StepInputs, StepResult, StepStatus
from forge_control.decisions.base import Decision, DecisionRequest
from forge_control.registry.base import RegistryError
from forge_control.workflows.definition import StepDef, WorkflowDefinition

MAX_OUTPUT_BYTES = 256_000
MAX_SUMMARY_CHARS = 500
MAX_TASK_CHARS = 10_000
_AGENT_STATUSES = frozenset({StepStatus.SUCCEEDED, StepStatus.FAILED, StepStatus.SKIPPED})
MAX_AGENT_EVENTS_PER_STEP = 200
MAX_EVENT_MESSAGE_CHARS = 2_000
_LOG_LEVELS = frozenset({"debug", "info", "warning", "error"})


class BoundedEventSink:
    """Wraps the run's ``EventSink`` for one step's agent: caps count and size, normalises input.

    After the cap, one warning is emitted and further agent events are dropped. Errors from the
    underlying sink (e.g. the database) propagate: they are infrastructure failures, not agent output.
    """

    def __init__(self, inner: EventSink, step_key: str, limit: int = MAX_AGENT_EVENTS_PER_STEP) -> None:
        self._inner, self._step_key, self._limit = inner, step_key, limit
        self.emitted = 0
        self.dropped = 0

    def log(self, level: LogLevel, message: str, *, step_key: str | None = None) -> None:
        if self.emitted >= self._limit:
            if self.dropped == 0:
                self._inner.log("warning", f"Agent event limit ({self._limit}) reached; further agent events "
                                           "for this step are suppressed", step_key=self._step_key)
            self.dropped += 1
            return
        self.emitted += 1
        text = message if isinstance(message, str) else repr(message)
        if len(text) > MAX_EVENT_MESSAGE_CHARS:
            text = text[: MAX_EVENT_MESSAGE_CHARS - 1] + "…"
        safe_level: LogLevel = level if level in _LOG_LEVELS else "info"
        # Agents may only log against their own step.
        self._inner.log(safe_level, text, step_key=self._step_key)


class RunHooks(Protocol):
    def step_started(self, step: StepDef, attempt: int) -> None: ...

    def step_finished(self, step: StepDef, result: StepResult, attempts: int) -> None: ...

    def cancel_requested(self) -> bool: ...


@dataclass(frozen=True)
class EngineOutcome:
    status: Literal["completed", "failed", "waiting_for_approval", "cancelled"]
    #: Index of the next step to run when resumed (len(steps) when finished).
    next_index: int
    error: str | None = None
    failed_step: str | None = None
    approval_step: str | None = None


def validate_step_result(result: object) -> str | None:
    """Return a description of what is wrong with an agent's output, or None if valid."""
    if not isinstance(result, StepResult):
        return f"agent returned {type(result).__name__}, expected StepResult"
    if result.status not in _AGENT_STATUSES:
        return f"agents may only return succeeded/failed/skipped, got '{result.status}'"
    if not isinstance(result.summary, str):
        return "summary must be a string"
    if result.error is not None and not isinstance(result.error, str):
        return "error must be a string or null"
    if not isinstance(result.data, dict):
        return "data must be an object"
    try:
        encoded = json.dumps(result.data)
    except (TypeError, ValueError) as exc:
        return f"data is not JSON-serialisable ({exc})"
    if len(encoded.encode("utf-8")) > MAX_OUTPUT_BYTES:
        return f"data exceeds {MAX_OUTPUT_BYTES} bytes"
    return None


class WorkflowEngine:
    def __init__(self, agents: AgentRegistry) -> None:
        self.agents = agents

    # -- classification ---------------------------------------------------------------------------

    def classify(self, definition: WorkflowDefinition, ctx: ExecutionContext) -> Decision | None:
        """Advisory task classification. Never raises; returns None if the engine fails."""
        try:
            request = DecisionRequest(task=ctx.task, available_agents=tuple(s.agent_key for s in definition.steps))
            return ctx.decisions.decide(request)
        except Exception as exc:  # noqa: BLE001
            ctx.events.log("warning", f"Task classification unavailable: {type(exc).__name__}: {exc}")
            return None

    # -- execution --------------------------------------------------------------------------------

    def run(
        self,
        definition: WorkflowDefinition,
        ctx: ExecutionContext,
        hooks: RunHooks,
        *,
        start_index: int = 0,
        previous: Mapping[str, StepResult] | None = None,
    ) -> EngineOutcome:
        if not ctx.task or len(ctx.task) > MAX_TASK_CHARS:
            return EngineOutcome("failed", start_index, error="Task is empty or too long")
        if not 0 <= start_index <= len(definition.steps):
            return EngineOutcome("failed", start_index, error=f"Invalid start index {start_index}")
        results: dict[str, StepResult] = dict(previous or {})
        if previous is not None:
            missing = [s.key for s in definition.steps[:start_index] if s.key not in results]
            if missing:
                return EngineOutcome("failed", start_index,
                                     error=f"Cannot resume: no stored result for earlier step(s) {', '.join(missing)}")

        for index in range(start_index, len(definition.steps)):
            step = definition.steps[index]
            if hooks.cancel_requested():
                ctx.events.log("warning", "Run cancelled before step started", step_key=step.key)
                return EngineOutcome("cancelled", index)

            result, attempts = self.execute_step(step, ctx, results, hooks)
            hooks.step_finished(step, result, attempts)
            results[step.key] = result

            if result.status is StepStatus.FAILED:
                if step.on_error == "fail":
                    return EngineOutcome("failed", index, error=result.error or result.summary, failed_step=step.key)
                ctx.events.log("warning", "Step failed; continuing (on_error=continue)", step_key=step.key)
                continue
            if step.requires_approval:
                ctx.events.log("info", "Waiting for human approval", step_key=step.key)
                return EngineOutcome("waiting_for_approval", index + 1, approval_step=step.key)

        # A cancel requested while the last step ran must not vanish into "completed".
        if start_index < len(definition.steps) and hooks.cancel_requested():
            ctx.events.log("warning", "Run cancelled after its final step finished")
            return EngineOutcome("cancelled", len(definition.steps))
        return EngineOutcome("completed", len(definition.steps))

    def execute_step(
        self, step: StepDef, ctx: ExecutionContext, previous: Mapping[str, StepResult], hooks: RunHooks | None = None
    ) -> tuple[StepResult, int]:
        try:
            agent = self.agents.create(step.agent_key)
            scoped_tools = ctx.tools.scoped(agent.spec.required_tools, granted=step.granted_permissions)
        except RegistryError as exc:  # unknown agent/tool or permission not granted: not retryable
            ctx.events.log("error", f"Step setup failed: {exc}", step_key=step.key)
            if hooks:
                hooks.step_started(step, 1)
            return StepResult(status=StepStatus.FAILED, summary="Step could not start", error=str(exc)), 1

        step_ctx = dataclasses.replace(ctx, tools=scoped_tools, events=BoundedEventSink(ctx.events, step.key))
        # Each step gets private deep copies: an agent can neither alter what later steps receive from
        # earlier ones nor mutate nested values of the shared (registered) workflow definition.
        inputs = StepInputs(step_key=step.key,
                            previous=MappingProxyType({k: copy.deepcopy(v) for k, v in previous.items()}),
                            params=MappingProxyType(copy.deepcopy(dict(step.params))))
        result = StepResult(status=StepStatus.FAILED, summary="not run")
        attempts = 0
        for attempt in range(1, step.max_retries + 2):
            attempts = attempt
            if hooks:
                hooks.step_started(step, attempt)
            try:
                raw = agent.run(step_ctx, inputs)
            except Exception as exc:  # noqa: BLE001 - agent bugs must not crash the run
                raw = StepResult(status=StepStatus.FAILED, summary=f"{agent.spec.name} raised an error",
                                 error=f"{type(exc).__name__}: {exc}")
            problem = validate_step_result(raw)
            if problem:
                ctx.events.log("error", f"Invalid agent output: {problem}", step_key=step.key)
                result = StepResult(status=StepStatus.FAILED, summary="Invalid agent output", error=problem)
            else:
                result = raw  # type: ignore[assignment]
                result.summary = result.summary[:MAX_SUMMARY_CHARS]
            if result.status is not StepStatus.FAILED:
                break
            if attempt <= step.max_retries:
                ctx.events.log("warning", f"Attempt {attempt} failed ({result.error}); retrying", step_key=step.key)
        return result, attempts
