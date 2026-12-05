"""Executes workflow runs in background threads and persists every transition.

Design:
* The forge-control ``WorkflowEngine`` owns orchestration. This module only supplies persistence
  (``RunHooks``, ``EventSink``) backed by a *synchronous* SQLAlchemy engine, because the engine and
  agents are synchronous and run in worker threads.
* A run is claimed atomically (``queued`` -> ``running``) so it can never execute twice concurrently.
* Each step transition commits immediately, so progress is visible live and earlier results survive
  any later failure.
* Resuming after approval re-queues the run; the worker continues from ``current_step_index``.
* On startup, runs left ``running`` by a previous process are marked failed/interrupted (never silently
  re-executed), and ``queued`` runs are dispatched again.

POC limitation: one API process. Multiple processes would need a shared queue and leases.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from forge_control.contracts import ExecutionContext, LogLevel, StepResult, StepStatus
from forge_control.decisions import DecisionEngine
from forge_control.execution import ExecutionRunner
from forge_control.providers import LLMProvider
from forge_control.registry.bootstrap import Registries
from forge_control.workflows import EngineOutcome, StepDef, WorkflowEngine
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.models import RunEvent, StepRun, WorkflowRun

log = logging.getLogger("forgeos.runs")

INTERRUPTED_MESSAGE = ("Interrupted: the API stopped while this run was executing. "
                       "Retry resumes it from the interrupted step.")
#: Step statuses whose output feeds later steps.
_RESULT_STATUSES = {"succeeded": StepStatus.SUCCEEDED, "approved": StepStatus.SUCCEEDED,
                    "skipped": StepStatus.SKIPPED, "failed": StepStatus.FAILED}
MAX_EVENT_CHARS = 4000


def _now() -> datetime:
    return datetime.now(UTC)


def _json_safe(value: Any) -> Any:
    """Workflow params are author-defined; coerce anything JSON can't hold (sets, enums...) to text."""
    return json.loads(json.dumps(value, default=str))


class DbEventSink:
    def __init__(self, maker: sessionmaker[Session], run_id: uuid.UUID) -> None:
        self._maker, self._run_id = maker, run_id

    def log(self, level: LogLevel, message: str, *, step_key: str | None = None) -> None:
        with self._maker() as s:
            s.add(RunEvent(run_id=self._run_id, step_key=step_key, level=level, message=message[:MAX_EVENT_CHARS]))
            s.commit()


class DbRunHooks:
    def __init__(self, maker: sessionmaker[Session], run_id: uuid.UUID, sink: DbEventSink) -> None:
        self._maker, self._run_id, self._sink = maker, run_id, sink

    def _update_step(self, step_key: str, **values: Any) -> None:
        with self._maker() as s:
            s.execute(update(StepRun).where(StepRun.run_id == self._run_id, StepRun.step_key == step_key).values(**values))
            s.commit()

    def step_started(self, step: StepDef, attempt: int) -> None:
        with self._maker() as s:
            position = s.execute(
                select(StepRun.position).where(StepRun.run_id == self._run_id, StepRun.step_key == step.key)
            ).scalar_one()
            # The engine hands a step its params plus every earlier result; those results are already
            # committed (step_finished runs before the next step_started), so the snapshot is exact.
            previous = s.execute(
                select(StepRun.step_key, StepRun.status)
                .where(StepRun.run_id == self._run_id, StepRun.position < position,
                       StepRun.status.in_(tuple(_RESULT_STATUSES)))
                .order_by(StepRun.position)
            ).all()
            step_input = {
                "params": _json_safe(dict(step.params)),
                "previous_steps": [{"step_key": key, "status": status} for key, status in previous],
            }
            s.execute(
                update(StepRun).where(StepRun.run_id == self._run_id, StepRun.step_key == step.key)
                .values(status="running", attempts=attempt, error=None, input=step_input,
                        started_at=func.coalesce(StepRun.started_at, func.now()))
            )
            # Track the step in flight so a crash/restart retry resumes here, not at the last checkpoint.
            s.execute(update(WorkflowRun).where(WorkflowRun.id == self._run_id).values(current_step_index=position))
            s.commit()
        self._sink.log("info", f"Step started (attempt {attempt})" if attempt > 1 else "Step started", step_key=step.key)

    def step_finished(self, step: StepDef, result: StepResult, attempts: int) -> None:
        if result.status is StepStatus.FAILED:
            status = "failed"
        elif step.requires_approval:
            status = "awaiting_approval"
        else:
            status = "succeeded" if result.status is StepStatus.SUCCEEDED else "skipped"
        self._update_step(step.key, status=status, attempts=attempts, summary=result.summary, output=result.data,
                          error=result.error, simulated=result.simulated, finished_at=func.now())
        level: LogLevel = "error" if status == "failed" else "info"
        self._sink.log(level, f"Step {status}: {result.summary}" + (f" — {result.error}" if result.error else ""),
                       step_key=step.key)

    def cancel_requested(self) -> bool:
        with self._maker() as s:
            return bool(s.scalar(select(WorkflowRun.cancel_requested).where(WorkflowRun.id == self._run_id)))


@dataclasses.dataclass
class RunDispatcher:
    maker: sessionmaker[Session]
    registries: Registries
    engine: WorkflowEngine
    provider: LLMProvider
    decisions: DecisionEngine
    runner: ExecutionRunner
    workers: int = 2
    _executor: ThreadPoolExecutor | None = None

    # -- lifecycle --------------------------------------------------------------------------------

    def start(self) -> dict[str, list[str]]:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="forge-run")
        return self.recover()

    def stop(self) -> None:
        if self._executor is not None:
            self._executor.shutdown(wait=True, cancel_futures=True)
            self._executor = None

    def submit(self, run_id: uuid.UUID) -> None:
        if self._executor is None:
            raise RuntimeError("Run dispatcher is not started")
        self._executor.submit(self.process, run_id)

    # -- recovery ---------------------------------------------------------------------------------

    def recover(self) -> dict[str, list[str]]:
        with self.maker() as s:
            stale = list(s.scalars(select(WorkflowRun.id).where(WorkflowRun.status == "running")))
            for run_id in stale:
                s.execute(update(StepRun).where(StepRun.run_id == run_id, StepRun.status == "running")
                          .values(status="interrupted", error=INTERRUPTED_MESSAGE, finished_at=func.now()))
                s.execute(update(WorkflowRun).where(WorkflowRun.id == run_id)
                          .values(status="failed", error=INTERRUPTED_MESSAGE, finished_at=func.now()))
                s.add(RunEvent(run_id=run_id, level="error", message=INTERRUPTED_MESSAGE))
            queued = list(s.scalars(select(WorkflowRun.id).where(WorkflowRun.status == "queued")))
            s.commit()
        for run_id in queued:
            self.submit(run_id)
        if stale or queued:
            log.warning("Run recovery: %d interrupted, %d re-queued", len(stale), len(queued))
        return {"interrupted": [str(r) for r in stale], "requeued": [str(r) for r in queued]}

    # -- execution --------------------------------------------------------------------------------

    def process(self, run_id: uuid.UUID) -> None:
        try:
            with self.maker() as s:
                claimed = s.execute(
                    update(WorkflowRun)
                    .where(WorkflowRun.id == run_id, WorkflowRun.status == "queued")
                    .values(status="running", started_at=func.coalesce(WorkflowRun.started_at, func.now()))
                    .returning(WorkflowRun.id)
                ).first()
                s.commit()
            if claimed:
                self._execute(run_id)
        except Exception as exc:  # noqa: BLE001 - never leave a run stuck in 'running'
            log.exception("Run %s crashed", run_id)
            # Only the exception type reaches the run: messages can carry SQL or internal detail.
            error = f"Internal error: {type(exc).__name__}"
            try:
                with self.maker() as s:
                    s.execute(update(StepRun).where(StepRun.run_id == run_id, StepRun.status == "running")
                              .values(status="interrupted", error=error, finished_at=func.now()))
                    s.add(RunEvent(run_id=run_id, level="error", message=f"Run failed: {error}"))
                    s.commit()
                self._finish(run_id, "failed", error=error)
            except Exception:  # noqa: BLE001 - DB unreachable: startup recovery will mark the run interrupted
                log.exception("Could not record failure of run %s", run_id)

    def _execute(self, run_id: uuid.UUID) -> None:
        with self.maker() as s:
            run = s.get(WorkflowRun, run_id)
            assert run is not None
            steps = list(s.scalars(select(StepRun).where(StepRun.run_id == run_id).order_by(StepRun.position)))
            task, project_id, start_index = run.task, run.project_id, run.current_step_index
            needs_decision, workflow_key = run.decision is None, run.workflow_key
            previous = {
                st.step_key: StepResult(status=_RESULT_STATUSES[st.status], summary=st.summary or "",
                                        data=st.output or {}, error=st.error, simulated=st.simulated)
                for st in steps if st.status in _RESULT_STATUSES
            }

        sink = DbEventSink(self.maker, run_id)
        if workflow_key not in self.registries.workflows:
            self._finish(run_id, "failed", error=f"Workflow '{workflow_key}' is no longer registered")
            return
        definition = self.registries.workflows.get(workflow_key)
        if [s.key for s in definition.steps] != [st.step_key for st in steps]:
            self._finish(run_id, "failed", error="Workflow definition changed since this run was created")
            return

        ctx = ExecutionContext(run_id=str(run_id), project_id=str(project_id), task=task, events=sink,
                               provider=self.provider, decisions=self.decisions, runner=self.runner)
        if needs_decision:
            decision = self.engine.classify(definition, ctx)
            if decision is not None:
                payload = {**dataclasses.asdict(decision), "task_type": str(decision.task_type),
                           "complexity": str(decision.complexity), "risk": str(decision.risk),
                           "suggested_agents": list(decision.suggested_agents)}
                with self.maker() as s:
                    s.execute(update(WorkflowRun).where(WorkflowRun.id == run_id).values(decision=payload))
                    s.commit()
                sink.log("info", f"Task classified by {decision.source}: {decision.task_type}, "
                                 f"complexity {decision.complexity}, risk {decision.risk}")

        sink.log("info", "Run started" if start_index == 0 else f"Run resumed at step {start_index + 1}")
        outcome = self.engine.run(definition, ctx, DbRunHooks(self.maker, run_id, sink),
                                  start_index=start_index, previous=previous)
        self._apply_outcome(run_id, outcome, sink)

    def _apply_outcome(self, run_id: uuid.UUID, outcome: EngineOutcome, sink: DbEventSink) -> None:
        if outcome.status == "waiting_for_approval":
            # Pause only if nobody asked to cancel while the step was running; otherwise honour the cancel.
            with self.maker() as s:
                paused = s.execute(
                    update(WorkflowRun)
                    .where(WorkflowRun.id == run_id, WorkflowRun.cancel_requested.is_(False))
                    .values(status="waiting_for_approval", current_step_index=outcome.next_index)
                    .returning(WorkflowRun.id)
                ).first()
                if not paused and outcome.approval_step:
                    s.execute(update(StepRun).where(StepRun.run_id == run_id, StepRun.step_key == outcome.approval_step,
                                                    StepRun.status == "awaiting_approval").values(status="cancelled"))
                s.commit()
            if not paused:
                self._finish(run_id, "cancelled", index=outcome.next_index)
                sink.log("warning", "Run cancelled at approval checkpoint")
            return
        if outcome.status == "cancelled":
            self._finish(run_id, "cancelled", index=outcome.next_index)
            sink.log("warning", "Run cancelled")
            return
        self._finish(run_id, outcome.status, error=outcome.error, index=outcome.next_index)
        sink.log("error" if outcome.status == "failed" else "info", f"Run {outcome.status}"
                 + (f": {outcome.error}" if outcome.error else ""))

    def _finish(self, run_id: uuid.UUID, status: str, *, error: str | None = None, index: int | None = None) -> None:
        values: dict[str, Any] = {"status": status, "error": error, "finished_at": func.now()}
        if index is not None:
            values["current_step_index"] = index
        with self.maker() as s:
            s.execute(update(WorkflowRun).where(WorkflowRun.id == run_id).values(**values))
            if status == "cancelled":
                s.execute(update(StepRun).where(StepRun.run_id == run_id, StepRun.status == "pending")
                          .values(status="cancelled"))
            s.commit()
