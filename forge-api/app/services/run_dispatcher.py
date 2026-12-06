"""Executes workflow runs in background worker threads and persists every transition.

Design:
* The forge-control ``WorkflowEngine`` owns orchestration. This module only supplies persistence
  (``RunHooks``, ``EventSink``) backed by a *synchronous* SQLAlchemy engine, because the engine and
  agents are synchronous and run in worker threads.
* The database is the queue. Each worker repeatedly *claims* the next queued run and executes it.
  Claiming is atomic (``queued`` -> ``running`` with a conditional UPDATE), so a run never executes twice.
* Fair scheduling: claims happen under the ``SCHEDULER`` advisory lock and pick the queued run of the
  workspace with the fewest runs executing (oldest first within that), skipping workspaces already at
  ``max_running_per_workspace`` and archived projects. With the default cap (workers - 1) one workspace
  can never occupy every worker, so another tenant's run always finds one.
* Each step transition commits immediately, so progress is visible live and earlier results survive
  any later failure.
* Resuming after approval re-queues the run; a worker continues from ``current_step_index``.
* Cancellation: the engine checks ``cancel_requested`` before every step and after the last one, and
  finishing a run is conditional on it, so a cancel requested during the final step is never lost.
* Events are capped per run (``max_events_per_run``); lifecycle events are always written.
* On startup, runs left ``running`` by a previous process are marked failed/interrupted (or cancelled,
  if cancellation had been requested) and never silently re-executed; ``queued`` runs are picked up again.

POC limitation: one API process. Multiple processes would need leases instead of startup recovery.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import threading
import uuid
from datetime import UTC, datetime
from typing import Any

from forge_control.contracts import ExecutionContext, LogLevel, StepResult, StepStatus
from forge_control.decisions import DecisionEngine
from forge_control.execution import ExecutionRunner
from forge_control.providers import LLMProvider
from forge_control.registry.bootstrap import Registries
from forge_control.workflows import EngineOutcome, StepDef, WorkflowEngine
from sqlalchemy import case, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core import locks
from app.models import Project, RunEvent, StepRun, WorkflowRun

log = logging.getLogger("forgeos.runs")

INTERRUPTED_MESSAGE = ("Interrupted: the API stopped while this run was executing. "
                       "Retry resumes it from the interrupted step.")
INTERRUPTED_CANCEL_MESSAGE = "Cancelled: the API stopped while this run was executing and cancellation had been requested."
FINAL_STEP_CANCEL_MESSAGE = ("Cancellation was requested while the final step ran: the run is marked cancelled. "
                             "Completed step outputs are kept.")
#: Step statuses whose output feeds later steps.
_RESULT_STATUSES = {"succeeded": StepStatus.SUCCEEDED, "approved": StepStatus.SUCCEEDED,
                    "skipped": StepStatus.SKIPPED, "failed": StepStatus.FAILED}
MAX_EVENT_CHARS = 4000
_CLAIM_ATTEMPTS = 3


def _now() -> datetime:
    return datetime.now(UTC)


def _json_safe(value: Any) -> Any:
    """Workflow params are author-defined; coerce anything JSON can't hold (sets, enums...) to text."""
    return json.loads(json.dumps(value, default=str))


class DbEventSink:
    """Persists run events, at most ``limit`` per run across all executions of it.

    Past the limit one warning is written per execution and further events are dropped, except
    ``essential`` (lifecycle) events, which are always written. The count is read once per execution.
    """

    def __init__(self, maker: sessionmaker[Session], run_id: uuid.UUID, limit: int | None = None) -> None:
        self._maker, self._run_id, self._limit = maker, run_id, limit
        self._count: int | None = None
        self._suppressed = False

    def _insert(self, level: str, message: str, step_key: str | None) -> None:
        with self._maker() as s:
            s.add(RunEvent(run_id=self._run_id, step_key=step_key, level=level, message=message[:MAX_EVENT_CHARS]))
            s.commit()
        if self._count is not None:
            self._count += 1

    def log(self, level: LogLevel, message: str, *, step_key: str | None = None, essential: bool = False) -> None:
        if self._limit is not None and not essential:
            if self._count is None:
                with self._maker() as s:
                    self._count = s.scalar(select(func.count()).select_from(RunEvent)
                                           .where(RunEvent.run_id == self._run_id)) or 0
            if self._count >= self._limit:
                if not self._suppressed:
                    self._suppressed = True
                    self._insert("warning", f"Event limit ({self._limit}) for this run reached; further events "
                                            "are suppressed (lifecycle events are still recorded)", None)
                return
        self._insert(level, message, step_key)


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
    #: Runs of one workspace executing at once (fairness; see module docstring).
    max_running_per_workspace: int = 1
    #: Events stored per run; None disables the cap.
    max_events_per_run: int | None = 5000
    #: Idle workers re-check the queue this often even without a wake-up (safety net).
    poll_seconds: float = 2.0
    _threads: list[threading.Thread] = dataclasses.field(default_factory=list)
    _cond: threading.Condition = dataclasses.field(default_factory=threading.Condition)
    _signals: int = 0
    _stopping: bool = False

    # -- lifecycle --------------------------------------------------------------------------------

    @property
    def started(self) -> bool:
        return bool(self._threads)

    def start(self) -> dict[str, list[str]]:
        # Recover before any worker exists, so recovery can never mistake a freshly claimed run for a stale one.
        report = self.recover()
        if not self._threads:
            self._stopping = False
            self._threads = [threading.Thread(target=self._worker, name=f"forge-run-{i}", daemon=True)
                             for i in range(self.workers)]
            for t in self._threads:
                t.start()
        return report

    def stop(self) -> None:
        """Stop the workers. A run being executed finishes first; queued runs stay queued for the next start."""
        with self._cond:
            self._stopping = True
            self._cond.notify_all()
        for t in self._threads:
            t.join()
        self._threads = []

    def submit(self, run_id: uuid.UUID) -> None:
        """Signal that ``run_id`` (or any run) was queued. The scheduler decides which run runs next."""
        if not self._threads:
            raise RuntimeError("Run dispatcher is not started")
        self._wake(1)

    def _wake(self, n: int) -> None:
        if n <= 0:
            return
        with self._cond:
            self._signals += n
            self._cond.notify(n)

    # -- recovery ---------------------------------------------------------------------------------

    def recover(self) -> dict[str, list[str]]:
        with self.maker() as s:
            stale = s.execute(select(WorkflowRun.id, WorkflowRun.cancel_requested)
                              .where(WorkflowRun.status == "running")).all()
            for run_id, cancel_requested in stale:
                message = INTERRUPTED_CANCEL_MESSAGE if cancel_requested else INTERRUPTED_MESSAGE
                s.execute(update(StepRun).where(StepRun.run_id == run_id, StepRun.status == "running")
                          .values(status="interrupted", error=message, finished_at=func.now()))
                if cancel_requested:
                    # The person asked to stop: honour it rather than offering a retry of unwanted work.
                    s.execute(update(StepRun).where(StepRun.run_id == run_id, StepRun.status == "pending")
                              .values(status="cancelled"))
                s.execute(update(WorkflowRun).where(WorkflowRun.id == run_id)
                          .values(status="cancelled" if cancel_requested else "failed", error=message,
                                  finished_at=func.now()))
                s.add(RunEvent(run_id=run_id, level="error" if not cancel_requested else "warning", message=message))
            queued = list(s.scalars(
                select(WorkflowRun.id).join(Project, Project.id == WorkflowRun.project_id)
                .where(WorkflowRun.status == "queued", Project.status == "active")
            ))
            s.commit()
        if self._threads:
            self._wake(len(queued))
        if stale or queued:
            log.warning("Run recovery: %d interrupted, %d re-queued", len(stale), len(queued))
        return {"interrupted": [str(r) for r, _ in stale], "requeued": [str(r) for r in queued]}

    # -- scheduling -------------------------------------------------------------------------------

    def _worker(self) -> None:
        while True:
            with self._cond:
                if self._stopping:
                    return
            try:
                run_id = self._claim_next()
            except Exception:  # noqa: BLE001 - e.g. database briefly unreachable: back off and retry
                log.exception("Could not claim the next run")
                run_id = None
            if run_id is None:
                self._wait_for_work()
                continue
            self._run(run_id)

    def _wait_for_work(self) -> None:
        with self._cond:
            if self._signals == 0 and not self._stopping:
                self._cond.wait(self.poll_seconds)
            if self._signals > 0:
                self._signals -= 1

    def _claim_next(self) -> uuid.UUID | None:
        """Atomically claim the fairest queued run, or return None if there is nothing this worker may run."""
        for _ in range(_CLAIM_ATTEMPTS):
            with self.maker() as s:
                locks.advisory_xact_lock_sync(s, locks.SCHEDULER)
                running = (
                    select(Project.workspace_id.label("workspace_id"), func.count().label("n"))
                    .select_from(WorkflowRun).join(Project, Project.id == WorkflowRun.project_id)
                    .where(WorkflowRun.status == "running").group_by(Project.workspace_id).subquery()
                )
                load = func.coalesce(running.c.n, 0)
                candidate = s.scalar(
                    select(WorkflowRun.id)
                    .join(Project, Project.id == WorkflowRun.project_id)
                    .outerjoin(running, running.c.workspace_id == Project.workspace_id)
                    .where(WorkflowRun.status == "queued", Project.status == "active",
                           load < self.max_running_per_workspace)
                    .order_by(load, WorkflowRun.created_at, WorkflowRun.id)
                    .limit(1)
                )
                if candidate is None:
                    s.commit()
                    return None
                claimed = s.execute(
                    update(WorkflowRun)
                    .where(WorkflowRun.id == candidate, WorkflowRun.status == "queued")
                    .values(status="running", started_at=func.coalesce(WorkflowRun.started_at, func.now()))
                    .returning(WorkflowRun.id)
                ).first()
                s.commit()
            if claimed:
                return candidate
            # Lost a race (e.g. cancelled between selection and claim): look again.
        return None

    # -- execution --------------------------------------------------------------------------------

    def _run(self, run_id: uuid.UUID) -> None:
        try:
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

        sink = DbEventSink(self.maker, run_id, self.max_events_per_run)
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

        sink.log("info", "Run started" if start_index == 0 else f"Run resumed at step {start_index + 1}",
                 essential=True)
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
                sink.log("warning", "Run cancelled at approval checkpoint", essential=True)
            return
        if outcome.status == "cancelled":
            self._finish(run_id, "cancelled", index=outcome.next_index)
            sink.log("warning", "Run cancelled", essential=True)
            return
        final, cancel_requested = self._finish(run_id, outcome.status, error=outcome.error, index=outcome.next_index)
        if final == "cancelled":
            sink.log("warning", FINAL_STEP_CANCEL_MESSAGE, essential=True)
            return
        sink.log("error" if final == "failed" else "info", f"Run {final}"
                 + (f": {outcome.error}" if outcome.error else ""), essential=True)
        if final == "failed" and cancel_requested:
            sink.log("warning", "Cancellation was requested, but the run failed before it could stop", essential=True)

    def _finish(self, run_id: uuid.UUID, status: str, *, error: str | None = None,
                index: int | None = None) -> tuple[str | None, bool]:
        """Record a terminal status. Returns (final status, cancel_requested).

        "completed" is conditional: if cancellation was requested meanwhile (e.g. during the final step), the
        run ends "cancelled" instead. The cancel endpoint locks the run row, so the two are serialised and a
        cancel request can never be silently dropped.
        """
        values: dict[str, Any] = {"error": error, "finished_at": func.now()}
        values["status"] = (case((WorkflowRun.cancel_requested.is_(True), "cancelled"), else_="completed")
                            if status == "completed" else status)
        if index is not None:
            values["current_step_index"] = index
        with self.maker() as s:
            row = s.execute(update(WorkflowRun).where(WorkflowRun.id == run_id).values(**values)
                            .returning(WorkflowRun.status, WorkflowRun.cancel_requested)).first()
            final = row[0] if row else None
            if final == "cancelled":
                s.execute(update(StepRun).where(StepRun.run_id == run_id, StepRun.status == "pending")
                          .values(status="cancelled"))
            s.commit()
        return final, bool(row[1]) if row else False
