"""Engineering worker: runs plan, patch and review jobs on the existing ``WorkflowEngine``.

Same pattern as ingestion and analysis (database queue, ``FOR UPDATE SKIP LOCKED`` claim, startup recovery,
threads in the single API process). For each job:

1. Build a ``BoundedSnapshotAccess`` over the job's own *completed* snapshot and bind the tools for this job only
   (``repo_snapshot``; for patch jobs a fresh ``ProposalWorkspace`` behind ``proposal_store``/``proposal_reader``).
2. Run the workflow with a ``DisabledRunner``: nothing can execute code. Progress is committed after each step.
3. Store everything in ONE transaction, after re-checking the task under a row lock: if the task was edited,
   cancelled or moved on while the job ran (its version changed), the results are discarded instead of
   overwriting newer work.

Nothing is ever applied to a repository or working tree. Errors stored for users are generic.

Provider selection and failed-step recovery (Phase 2, Contract C; no migration):

* ``job.steps["_selection"]`` = ``{"provider", "model"}`` chosen for the job (validated by the API); the worker gets
  the provider from ``pool`` (``ProviderPool``), else uses the server default ``provider``.
* When a step fails because of the MODEL (its trace carries ``error_kind``), the run stops after that step and the
  job PAUSES: status ``failed``, stage ``awaiting_provider``, and ``job.steps["_checkpoint"]`` holds the failed step,
  the serialized results of every earlier step and (patch jobs) a bounded snapshot of the proposal workspace as it
  was before the failed step. ``retry_job`` re-queues it, optionally with another provider, and the worker resumes at
  the failed step: completed steps never re-run. Results are stored exactly as for an uninterrupted run (approval
  gate unchanged; nothing is applied).
"""

from __future__ import annotations

import dataclasses
import logging
import json
import threading
import uuid
from typing import Any

from forge_control.contracts import ExecutionContext, LogLevel, StepResult, StepStatus
from forge_control.decisions import DecisionEngine
from forge_control.engineering import (
    ENGINEERING_REVIEW_WORKFLOW,
    ENGINEERING_VERSION,
    ProposalReader,
    ProposalStore,
    ProposalWorkspace,
    build_engineering_registries,
    patch_workflow,
)
from forge_control.engineering.workflow import plan_workflow
from forge_control.engineering.proposals import ProposedFile
from forge_control.engineering.understanding import requirement_items
from forge_control.execution import DisabledRunner
from forge_control.intelligence import AccessLimits, BoundedSnapshotAccess, RepoSnapshotTool
from forge_control.providers import LLMProvider
from forge_control.workflows import StepDef, WorkflowEngine
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.models import (
    EngineeringJob,
    EngineeringTask,
    ImplementationStep,
    PatchFile,
    PatchReviewFinding,
    PatchValidationResult,
    ProposedPatch,
    RepositorySnapshot,
    TaskPlanVersion,
    TaskRequirement,
)
from app.services import engineering_state as state
from app.services.snapshot_reader import DbSnapshotReader, SnapshotNotReady

log = logging.getLogger("forgeos.engineering")

INTERRUPTED = "Interrupted: the API stopped while this job ran. Retry it."
DISCARDED = "The task changed while this job ran; its results were discarded. Request it again."
AWAITING_PROVIDER = "awaiting_provider"
#: Upper bound of a stored checkpoint (serialized step results + proposal snapshot). Larger → not resumable.
MAX_CHECKPOINT_BYTES = 2_000_000


def _validate_resume(workflow: Any, start: int, resumed: dict[str, StepResult]) -> None:
    """A checkpoint may only seed exactly the steps before the failed one, each truly finished: succeeded/skipped, or
    failed where that step is allowed to continue. Anything else is inconsistent (tampered or stale) → ValueError."""
    if start < 1:
        raise ValueError("checkpoint names the first step: nothing to resume")
    before = workflow.steps[:start]
    if set(resumed) != {st.key for st in before}:
        raise ValueError("checkpoint steps do not match the steps before the failed step")
    for st in before:
        status = resumed[st.key].status
        if status in (StepStatus.SUCCEEDED, StepStatus.SKIPPED):
            continue
        if status == StepStatus.FAILED and st.on_error == "continue":
            continue
        raise ValueError(f"checkpoint step '{st.key}' is not finished ({status})")


def _checkpoint_codec() -> tuple[Any, Any] | None:
    """T3's ``serialize_result``/``deserialize_result`` (Contract B), wherever they live; None if unavailable."""
    for module in ("forge_control.checkpoint", "forge_control.contracts"):
        try:
            mod = __import__(module, fromlist=["serialize_result", "deserialize_result"])
        except ImportError:
            continue
        ser, de = getattr(mod, "serialize_result", None), getattr(mod, "deserialize_result", None)
        if callable(ser) and callable(de):
            return ser, de
    return None


def _proposal_json(ws: ProposalWorkspace) -> dict[str, Any]:
    """Proposal state without ``originals`` (re-read from the snapshot on resume)."""
    return {"files": [dataclasses.asdict(f) for f in ws.files.values()], "rejected": list(ws.rejected),
            "generator": ws.generator, "simulated": ws.simulated, "summary": ws.summary, "notes": list(ws.notes)}


def _proposal_from_json(data: dict[str, Any], access: BoundedSnapshotAccess) -> ProposalWorkspace:
    ws = ProposalWorkspace(generator=str(data.get("generator", "placeholder")), simulated=bool(data.get("simulated", True)),
                           summary=str(data.get("summary", "")), notes=list(data.get("notes") or []),
                           rejected=list(data.get("rejected") or []))
    for raw in data.get("files") or []:
        f = ProposedFile(**{**raw, "requirement_keys": tuple(raw.get("requirement_keys") or ()),
                            "unit_keys": tuple(raw.get("unit_keys") or ())})
        ws.files[f.path] = f
        ws.originals[f.path] = access.read_raw(f.path) if f.change_type != "add" else None
    return ws


class _Paused(Exception):
    def __init__(self, checkpoint: dict[str, Any], message: str) -> None:
        super().__init__(message)
        self.checkpoint = checkpoint


class JobFailed(Exception):
    """Expected failure with a safe, user-facing message."""


class _Sink:
    def __init__(self) -> None:
        self.errors: list[str] = []

    def log(self, level: LogLevel, message: str, *, step_key: str | None = None) -> None:
        if level == "error" and len(self.errors) < 20:
            self.errors.append(f"{step_key or 'engine'}: {message[:200]}")


_REASONING_KEYS = ("status", "trace_id", "agent", "provider", "model", "simulated", "duration_ms", "error_kind",
                   "retryable", "evidence_truncated")
MAX_REASONING_OUTPUT_CHARS = 2_000


def _reasoning_summary(trace: Any) -> dict[str, Any] | None:
    """Bounded copy of a step's AI reasoning trace for display (model output is untrusted text, never executed)."""
    if not isinstance(trace, dict):
        return None
    out = {k: trace[k] for k in _REASONING_KEYS if k in trace and isinstance(trace[k], (str, int, float, bool, type(None)))}
    usage = trace.get("usage")
    if isinstance(usage, dict):
        out["usage"] = {k: v for k, v in usage.items() if isinstance(k, str) and isinstance(v, int)}
    if trace.get("error"):
        out["error"] = str(trace["error"])[:300]
    if trace.get("output") is not None:
        out["output"] = json.dumps(trace["output"], default=str)[:MAX_REASONING_OUTPUT_CHARS]
    return out


_PROMPTED_NON_OUTPUT = frozenset({"provider", "model", "simulated", "trace", "reasoning", "diff_excerpt", "diff_truncated"})


def _trace_of(result: StepResult) -> dict[str, Any] | None:
    """``data["reasoning"]`` (deterministic agents with model reasoning) or, for prompted agents, ``data["trace"]``
    combined with their top-level provider/model/simulated fields."""
    data = result.data if isinstance(result.data, dict) else {}
    if isinstance(data.get("reasoning"), dict):
        return data["reasoning"]
    if isinstance(data.get("trace"), dict):
        meta = {k: data[k] for k in ("provider", "model", "simulated") if k in data}
        succeeded = str(result.status) == "succeeded"
        # A prompted agent's validated output fields sit at the top level of ``data`` beside its trace.
        output = {k: v for k, v in data.items() if k not in _PROMPTED_NON_OUTPUT} if succeeded else None
        return {**data["trace"], **meta, "status": "succeeded" if succeeded else "failed", "output": output or None,
                "error": result.error if not succeeded else None}
    return None


class _Hooks:
    def __init__(self, maker: sessionmaker[Session], job_id: uuid.UUID, total: int, *,
                 steps: dict[str, Any] | None = None, snapshot: Any = None) -> None:
        self._maker, self._id, self._total = maker, job_id, total
        self.results: dict[str, StepResult] = {}
        #: Existing entries to keep (``_selection``; completed steps' entries on a resume). Never ``_checkpoint``.
        self.steps: dict[str, Any] = {k: v for k, v in (steps or {}).items() if k != "_checkpoint"}
        self._snapshot = snapshot
        self.before_step: dict[str, Any] | None = None
        #: (step key, error kind) of the first step that failed because of the model: the run stops there.
        self.paused: tuple[str, str] | None = None

    def _save(self, **values: Any) -> None:
        with self._maker() as s:
            s.execute(update(EngineeringJob).where(EngineeringJob.id == self._id).values(steps=dict(self.steps), **values))
            s.commit()

    def step_started(self, step: StepDef, attempt: int) -> None:
        if self._snapshot is not None and attempt == 1:
            self.before_step = self._snapshot()
        self.steps[step.key] = {"title": step.title, "status": "running", "attempt": attempt}
        self._save(stage=step.title[:64], progress=min(95, int(len(self.results) * 100 / self._total)))

    def step_finished(self, step: StepDef, result: StepResult, attempts: int) -> None:
        self.results[step.key] = result
        entry = {"title": step.title, "status": str(result.status), "summary": result.summary[:300],
                 "error": (result.error or "")[:300] or None, "simulated": result.simulated}
        trace = _trace_of(result)
        if reasoning := _reasoning_summary(trace):
            entry["reasoning"] = reasoning
        self.steps[step.key] = entry
        if result.status is StepStatus.FAILED and isinstance(trace, dict) and trace.get("error_kind") and self.paused is None:
            self.paused = (step.key, str(trace["error_kind"])[:32])
        self._save()

    def cancel_requested(self) -> bool:
        # A model failure stops the run before the next step (the job pauses for a provider switch).
        return self.paused is not None


@dataclasses.dataclass
class _Run:
    """Per-job execution inputs: the provider to use, the job's stored ``steps`` and a resumable checkpoint."""

    provider: LLMProvider
    steps: dict[str, Any] = dataclasses.field(default_factory=dict)
    checkpoint: dict[str, Any] | None = None


@dataclasses.dataclass
class EngineeringWorker:
    maker: sessionmaker[Session]
    provider: LLMProvider
    decisions: DecisionEngine
    limits: AccessLimits
    use_llm: bool = False
    #: ``ProviderPool`` (Contract A) for per-job selections; None = only the server default provider.
    pool: Any = None
    workers: int = 1
    poll_seconds: float = 2.0
    _threads: list[threading.Thread] = dataclasses.field(default_factory=list)
    _cond: threading.Condition = dataclasses.field(default_factory=threading.Condition)
    _signals: int = 0
    _stopping: bool = False

    # -- lifecycle ---------------------------------------------------------------------------------------

    def start(self) -> dict[str, list[str]]:
        report = self.recover()
        if not self._threads:
            self._stopping = False
            self._threads = [threading.Thread(target=self._loop, name=f"forge-engineering-{i}", daemon=True)
                             for i in range(self.workers)]
            for t in self._threads:
                t.start()
        return report

    def stop(self) -> None:
        with self._cond:
            self._stopping = True
            self._cond.notify_all()
        for t in self._threads:
            t.join()
        self._threads = []

    def wake(self) -> None:
        with self._cond:
            self._signals += 1
            self._cond.notify()

    def recover(self) -> dict[str, list[str]]:
        with self.maker() as s:
            stale = list(s.execute(update(EngineeringJob).where(EngineeringJob.status == "running")
                                   .values(status="failed", error=INTERRUPTED, finished_at=func.now())
                                   .returning(EngineeringJob.id, EngineeringJob.task_id)).all())
            for _job, task_id in stale:
                task = s.get(EngineeringTask, task_id, with_for_update=True)
                if task is not None:
                    self._refresh(s, task)
                    s.add(state.event(task.id, "job_failed", None, reason="interrupted"))
            queued = list(s.scalars(select(EngineeringJob.id).where(EngineeringJob.status == "queued")))
            s.commit()
        if stale:
            log.warning("Engineering recovery: %d interrupted job(s) marked failed", len(stale))
        return {"interrupted": [str(j) for j, _t in stale], "queued": [str(i) for i in queued]}

    # -- loop ----------------------------------------------------------------------------------------------

    def _loop(self) -> None:
        while True:
            with self._cond:
                if self._stopping:
                    return
            try:
                job_id = self._claim()
            except Exception:  # noqa: BLE001 - database briefly unavailable: back off
                log.exception("Could not claim an engineering job")
                job_id = None
            if job_id is None:
                with self._cond:
                    if self._signals == 0 and not self._stopping:
                        self._cond.wait(self.poll_seconds)
                    self._signals = max(0, self._signals - 1)
                continue
            self.process(job_id)

    def _claim(self) -> uuid.UUID | None:
        with self.maker() as s:
            # Fair across workspaces: serve the workspace that started an engineering job least recently first
            # (round-robin), oldest job first within it. Row lock + SKIP LOCKED keeps claiming idempotent.
            candidate = s.execute(text(
                "SELECT j.id FROM engineering_jobs j JOIN engineering_tasks t ON t.id = j.task_id "
                "JOIN projects p ON p.id = t.project_id WHERE j.status = 'queued' "
                "ORDER BY (SELECT max(j2.started_at) FROM engineering_jobs j2 "
                "JOIN engineering_tasks t2 ON t2.id = j2.task_id JOIN projects p2 ON p2.id = t2.project_id "
                "WHERE p2.workspace_id = p.workspace_id) ASC NULLS FIRST, j.created_at "
                "LIMIT 1 FOR UPDATE OF j SKIP LOCKED")).scalar()
            if candidate is None:
                s.commit()
                return None
            s.execute(update(EngineeringJob).where(EngineeringJob.id == candidate, EngineeringJob.status == "queued").values(
                status="running", attempts=EngineeringJob.attempts + 1, error=None, progress=0, stage="Starting",
                started_at=func.now(), finished_at=None))
            s.commit()
            return candidate

    # -- one job -----------------------------------------------------------------------------------------------

    def process(self, job_id: uuid.UUID) -> None:
        try:
            with self.maker() as s:
                job = s.get(EngineeringJob, job_id)
                if job is None:
                    return
                kind, task_id = job.kind, job.task_id
                snapshot = s.get(RepositorySnapshot, job.snapshot_id) if job.snapshot_id else None
                if snapshot is None or snapshot.status != "completed":
                    raise JobFailed("The repository snapshot is not available (not completed or deleted)")
                task = s.get(EngineeringTask, task_id)
                if task is None or task.status == "cancelled":
                    raise JobFailed("The task was cancelled")
                request = f"{task.title}\n\n{task.description}"
                snapshot_id = snapshot.id
                steps = dict(job.steps or {})
            provider = self._provider_for(steps.get("_selection"))
            checkpoint = steps.get("_checkpoint") if isinstance(steps.get("_checkpoint"), dict) else None
            if not (checkpoint and checkpoint.get("resumable") is True):
                checkpoint = None
                steps = {k: v for k, v in steps.items() if k.startswith("_") and k != "_checkpoint"}
            access = BoundedSnapshotAccess(DbSnapshotReader(self.maker, snapshot_id), self.limits)
            run = _Run(provider=provider, steps=steps, checkpoint=checkpoint)
            if kind == "plan":
                self._plan(job_id, request, access, run)
            else:
                self._patch(job_id, kind, request, access, run)
        except _Paused as exc:
            self._pause(job_id, exc.checkpoint, str(exc))
        except JobFailed as exc:
            self._fail(job_id, str(exc))
        except SnapshotNotReady:
            self._fail(job_id, "The repository snapshot is not available (not completed or deleted)")
        except Exception as exc:  # noqa: BLE001 - never leave a job running; never leak details
            log.exception("Engineering job %s crashed", job_id)
            self._fail(job_id, f"Internal error ({type(exc).__name__})")

    def _provider_for(self, selection: Any) -> LLMProvider:
        if not isinstance(selection, dict) or not selection.get("provider"):
            return self.provider
        if self.pool is None:
            raise JobFailed("The selected AI provider is not available on this server. Retry with the default provider.")
        try:
            return self.pool.get(str(selection["provider"]), selection.get("model"))
        except ValueError as exc:  # ProviderUnavailable / PaidModelBlocked / unknown: messages never contain keys
            raise JobFailed(f"The selected AI provider is not available: {str(exc)[:200]}") from None

    def _ctx(self, request: str, tools: Any, job_id: uuid.UUID, project_id: str, sink: _Sink,
             provider: LLMProvider | None = None) -> ExecutionContext:
        return ExecutionContext(run_id=str(job_id), project_id=project_id, task=request[:10_000], events=sink,
                                provider=provider or self.provider, decisions=self.decisions, tools=tools,
                                runner=DisabledRunner())

    @staticmethod
    def _resume_point(job_id: uuid.UUID, workflow: Any, run: "_Run") -> tuple[int, dict[str, StepResult]]:
        """(index of the step to start at, restored results of the steps before it); (0, {}) = run from the start."""
        keys = [st.key for st in workflow.steps]
        codec = _checkpoint_codec()
        cp = run.checkpoint
        if cp is None or codec is None or cp.get("failed_step") not in keys:
            return 0, {}
        try:
            resumed = {k: codec[1](v) for k, v in (cp.get("completed") or {}).items()}
            start = keys.index(cp["failed_step"])
            _validate_resume(workflow, start, resumed)
        except Exception:  # noqa: BLE001 - unreadable/inconsistent checkpoint: run the whole workflow again
            log.warning("Engineering job %s: checkpoint unreadable; running from the start", job_id)
            return 0, {}
        return start, resumed

    def _execute(self, job_id: uuid.UUID, workflow: Any, registries: Any, request: str, run: "_Run", *,
                 seed: dict[str, StepResult] | None = None, snapshot: Any = None,
                 resume: tuple[int, dict[str, StepResult]] | None = None) -> _Hooks:
        """Run (or resume) the workflow. Raises ``_Paused`` when a step failed because of the model. ``resume`` is a
        precomputed ``_resume_point`` (the patch path needs it before building its workspace)."""
        previous: dict[str, StepResult] = dict(seed or {})
        start, resumed = resume if resume is not None else self._resume_point(job_id, workflow, run)
        codec = _checkpoint_codec()
        previous.update(resumed)
        steps = run.steps if start else {k: v for k, v in run.steps.items() if k.startswith("_")}
        hooks = _Hooks(self.maker, job_id, len(workflow.steps), steps=steps, snapshot=snapshot)
        hooks.results.update(resumed)
        ctx = self._ctx(request, registries.tools, job_id, "", _Sink(), run.provider)
        WorkflowEngine(registries.agents).run(workflow, ctx, hooks, start_index=start, previous=previous or None)
        if hooks.paused is not None:
            raise self._paused(hooks, workflow, codec, run)
        return hooks

    @staticmethod
    def _paused(hooks: _Hooks, workflow: Any, codec: Any, run: "_Run") -> _Paused:
        step_key, kind = hooks.paused
        keys = [st.key for st in workflow.steps]
        title = next((st.title for st in workflow.steps if st.key == step_key), step_key)
        selection = run.steps.get("_selection") if isinstance(run.steps.get("_selection"), dict) else {}
        failed = hooks.steps.get(step_key) if isinstance(hooks.steps.get(step_key), dict) else {}
        checkpoint: dict[str, Any] = {"failed_step": step_key, "error_kind": kind, "resumable": False,
                                      "provider": getattr(run.provider, "name", None) or selection.get("provider"),
                                      "model": getattr(run.provider, "model", None),
                                      # The step's own error (already bounded; never model output or code), kept so a
                                      # later retry that overwrites the step does not erase why the job paused.
                                      "error": (str(failed.get("error") or "")[:200] or None)}
        if codec is not None:
            before = keys[:keys.index(step_key)]
            try:
                checkpoint["completed"] = {k: codec[0](hooks.results[k]) for k in before if k in hooks.results}
                checkpoint["proposal"] = hooks.before_step
                checkpoint["resumable"] = len(json.dumps(checkpoint, default=str)) <= MAX_CHECKPOINT_BYTES
            except Exception:  # noqa: BLE001 - not serialisable: the retry re-runs everything
                log.warning("Could not checkpoint step results; the retry will start over")
            if not checkpoint["resumable"]:
                checkpoint.pop("completed", None)
                checkpoint.pop("proposal", None)
        return _Paused(checkpoint, f"Paused at '{title}': the AI model failed ({kind}). Choose another provider and "
                                   "resume; completed steps will not run again.")

    @staticmethod
    def _step_error(hooks: _Hooks, keys: tuple[str, ...]) -> str | None:
        for key in keys:
            r = hooks.results.get(key)
            if r is None:
                return f"Step '{key}' did not run"
            if r.status is StepStatus.FAILED:
                return f"{r.summary}: {r.error}"[:500]
        return None

    def _plan(self, job_id: uuid.UUID, request: str, access: BoundedSnapshotAccess, run: "_Run | None" = None) -> None:
        run = run or _Run(provider=self.provider)
        registries = build_engineering_registries(RepoSnapshotTool(access))
        workflow = plan_workflow(self.use_llm)
        hooks = self._execute(job_id, workflow, registries, request, run)
        error = self._step_error(hooks, ("understand", "decompose", "context", "plan"))
        if error:
            raise JobFailed(error)
        understanding = hooks.results["understand"].data["understanding"]
        plan = hooks.results["plan"].data["plan"]
        review_result = hooks.results.get("plan_review")
        plan_review = review_result.data.get("plan_review", []) if review_result and review_result.status is StepStatus.SUCCEEDED else \
            [{"severity": "medium", "status": "confirmed", "title": "Plan review could not run", "detail": "", "ref": None}]
        info = access.info()
        with self.maker() as s:
            job, task = self._lock(s, job_id)
            version = (s.scalar(select(func.max(TaskPlanVersion.version)).where(TaskPlanVersion.task_id == task.id)) or 0) + 1
            row = TaskPlanVersion(task_id=task.id, version=version, snapshot_id=uuid.UUID(info.snapshot_id),
                                  commit_sha=info.commit_sha, task_version=task.version, understanding=understanding,
                                  plan=plan, plan_review=plan_review, engine_version=ENGINEERING_VERSION,
                                  created_by=job.requested_by)
            s.add(row)
            s.flush()
            for i, item in enumerate(requirement_items(understanding)):
                s.add(TaskRequirement(plan_version_id=row.id, task_id=task.id, position=i, key=item["key"][:8],
                                      kind=item["kind"], origin=item["origin"], text=item["text"], source=item.get("source") or {}))
            for i, unit in enumerate(plan.get("units", [])):
                s.add(ImplementationStep(plan_version_id=row.id, position=i, key=unit["key"], title=unit["title"],
                                         layer=unit["layer"], complexity=unit["complexity"],
                                         requirement_keys=unit["requirement_keys"], depends_on=unit["depends_on"],
                                         files=unit["files"], risks=unit["risks"], tests=unit["tests"],
                                         completion_criteria=unit["completion_criteria"],
                                         dependency_evidence=unit["dependency_evidence"]))
            task.current_plan_version, task.current_patch_version = version, None
            task.version += 1
            s.execute(state.invalidate_stmt(task.id, f"New plan version {version}"))
            self._finish(s, job, task, plan_version=version)
            s.add(state.event(task.id, "plan_created", job.requested_by, plan_version=version,
                              file_changes=len(plan.get("file_changes", [])),
                              requirements=len(understanding.get("functional", []))))
            s.commit()

    def _patch(self, job_id: uuid.UUID, kind: str, request: str, access: BoundedSnapshotAccess,
               run: "_Run | None" = None) -> None:
        run = run or _Run(provider=self.provider)
        with self.maker() as s:
            job = s.get(EngineeringJob, job_id)
            plan_row = s.scalar(select(TaskPlanVersion).where(TaskPlanVersion.task_id == job.task_id,
                                                              TaskPlanVersion.version == job.plan_version))
            if plan_row is None:
                raise JobFailed("The plan version no longer exists")
            seed = {"planned": StepResult(StepStatus.SUCCEEDED, "plan", data={"understanding": plan_row.understanding,
                                                                                 "plan": plan_row.plan})}
            plan_id = plan_row.id
            ws = ProposalWorkspace()
            existing: ProposedPatch | None = None
            if kind == "review":
                existing = s.scalar(select(ProposedPatch).where(ProposedPatch.task_id == job.task_id,
                                                                ProposedPatch.version == job.patch_version))
                if existing is None:
                    raise JobFailed("The patch version no longer exists")
                files = s.scalars(select(PatchFile).where(PatchFile.patch_id == existing.id).order_by(PatchFile.position)).all()
                ws = self._workspace(existing, files, access)
        workflow = ENGINEERING_REVIEW_WORKFLOW if kind == "review" else patch_workflow(self.use_llm)
        resume = self._resume_point(job_id, workflow, run)
        # Restore the partial proposal only when the run really resumes; a run from the start begins with no files.
        if kind == "patch" and resume[0] and run.checkpoint and isinstance(run.checkpoint.get("proposal"), dict):
            ws = _proposal_from_json(run.checkpoint["proposal"], access)
        registries = build_engineering_registries(RepoSnapshotTool(access), ProposalStore(ws, access), ProposalReader(ws))
        hooks = self._execute(job_id, workflow, registries, request, run, seed=seed,
                              snapshot=(lambda: _proposal_json(ws)) if kind == "patch" else None, resume=resume)
        if kind == "patch":
            error = self._step_error(hooks, ("patch",))
            if error:
                raise JobFailed(error)
        review = hooks.results.get("code_review")
        checks = hooks.results.get("validation")
        findings = review.data.get("review") if review and review.status is StepStatus.SUCCEEDED else None
        validation = list(checks.data.get("validation") or []) if checks and checks.status is StepStatus.SUCCEEDED else []
        if findings is None:
            findings = [{"category": "maintainability", "severity": "medium", "status": "confirmed",
                         "title": "Automated code review could not run", "detail": "Review the diff manually."}]
        if not validation:
            validation = [{"kind": "validation", "status": "failed", "summary": "Validation could not run", "details": {}}]
        info = access.info()
        with self.maker() as s:
            job, task = self._lock(s, job_id)
            if kind == "patch":
                version = (s.scalar(select(func.max(ProposedPatch.version)).where(ProposedPatch.task_id == task.id)) or 0) + 1
                patch, rows = state.patch_rows(ws, task_id=task.id, plan_version_id=plan_id, version=version,
                                               snapshot_id=uuid.UUID(info.snapshot_id), commit_sha=info.commit_sha,
                                               user=job.requested_by)
                s.add(patch)
                s.flush()
                s.add_all(rows)
                task.current_patch_version = version
                task.version += 1
                s.execute(state.invalidate_stmt(task.id, f"New patch version {version}"))
            else:
                patch = s.get(ProposedPatch, existing.id)
                s.execute(delete(PatchReviewFinding).where(PatchReviewFinding.patch_id == patch.id))
                s.execute(delete(PatchValidationResult).where(PatchValidationResult.patch_id == patch.id))
                rows = s.scalars(select(PatchFile).where(PatchFile.patch_id == patch.id)).all()
                version = patch.version
            fresh = self._freshness(s, task, patch, rows)
            review_objs, check_objs = state.review_rows(patch.id, findings, validation + [state.freshness_result(fresh)])
            s.add_all(review_objs + check_objs)
            failed = sum(1 for c in check_objs if c.status == "failed")
            patch.review_status = "failed" if failed else "completed"
            self._finish(s, job, task, patch_version=version)
            s.add(state.event(task.id, "patch_created" if kind == "patch" else "review_completed", job.requested_by,
                              patch_version=version, files=len(rows), findings=len(review_objs), failed_checks=failed,
                              generator=patch.generator, simulated=patch.simulated))
            s.commit()

    # -- helpers --------------------------------------------------------------------------------------------

    @staticmethod
    def _workspace(patch: ProposedPatch, files: list[PatchFile], access: BoundedSnapshotAccess) -> ProposalWorkspace:
        ws = ProposalWorkspace(generator=patch.generator, simulated=patch.simulated, summary=patch.summary)
        for f in files:
            original = access.read_raw(f.path) if f.change_type != "add" else None
            ws.files[f.path] = ProposedFile(path=f.path, change_type=f.change_type, base_sha256=f.base_sha256,
                                            new_sha256=f.new_sha256, line_ending=f.line_ending, diff=f.diff,
                                            additions=f.additions, deletions=f.deletions, new_content=f.new_content,
                                            reason=f.reason, requirement_keys=tuple(f.requirement_keys),
                                            unit_keys=tuple(f.unit_keys))
            ws.originals[f.path] = original
        return ws

    @staticmethod
    def _freshness(s: Session, task: EngineeringTask, patch: ProposedPatch, files: Any) -> dict[str, Any]:
        if patch.snapshot_id is None:
            return state.freshness(None, None, None, {}, [])
        own_stmt, latest_stmt = state.freshness_inputs_stmts(patch.snapshot_id, task.project_id)
        own = s.scalar(own_stmt)
        latest = s.execute(latest_stmt).first()
        newer: dict[str, str] = {}
        if latest is not None and latest[1] is not None and latest[1] != patch.snapshot_id:
            newer = dict(s.execute(state.newer_files_stmt(latest[1], [f.path for f in files])).all())
        return state.freshness(patch.snapshot_id, own, latest, newer, [(f.path, f.change_type, f.base_sha256) for f in files])

    @staticmethod
    def _lock(s: Session, job_id: uuid.UUID) -> tuple[EngineeringJob, EngineeringTask]:
        job = s.get(EngineeringJob, job_id, with_for_update=True)
        task = s.get(EngineeringTask, job.task_id, with_for_update=True) if job else None
        if job is None or task is None or job.status != "running":
            raise JobFailed("The job was cancelled")
        if task.status == "cancelled" or task.version != job.task_version:
            raise JobFailed(DISCARDED)
        return job, task

    def _finish(self, s: Session, job: EngineeringJob, task: EngineeringTask, **versions: Any) -> None:
        job.status, job.progress, job.stage, job.finished_at, job.error = "completed", 100, "Completed", func.now(), None
        for key, value in versions.items():
            setattr(job, key, value)
        s.flush()
        self._refresh(s, task)

    @staticmethod
    def _refresh(s: Session, task: EngineeringTask) -> None:
        active = s.scalars(state.active_job_stmt(task.id)).first()
        decision = None
        if task.current_patch_version is not None:
            record = s.scalars(state.current_decision_stmt(task)).first()
            decision = record.decision if record else None
        task.status = state.derive_status(task, active.kind if active else None, decision)

    def _fail(self, job_id: uuid.UUID, message: str) -> None:
        try:
            with self.maker() as s:
                job = s.get(EngineeringJob, job_id, with_for_update=True)
                if job is None or job.status != "running":
                    return
                job.status, job.error, job.finished_at, job.stage = "failed", message[:1000], func.now(), "Failed"
                s.flush()
                task = s.get(EngineeringTask, job.task_id, with_for_update=True)
                if task is not None:
                    self._refresh(s, task)
                    s.add(state.event(task.id, "job_failed", None, job_kind=job.kind, job_id=str(job.id)))
                s.commit()
        except Exception:  # noqa: BLE001 - DB unreachable: startup recovery marks it interrupted
            log.exception("Could not record failure of engineering job %s", job_id)

    def _pause(self, job_id: uuid.UUID, checkpoint: dict[str, Any], message: str) -> None:
        """Model failure: end the job ``failed`` at stage ``awaiting_provider`` with a resumable checkpoint."""
        try:
            with self.maker() as s:
                job = s.get(EngineeringJob, job_id, with_for_update=True)
                if job is None or job.status != "running":
                    return
                task = s.get(EngineeringTask, job.task_id, with_for_update=True)
                checkpoint = {**checkpoint, "task_version": job.task_version}
                job.steps = {**(job.steps or {}), "_checkpoint": checkpoint}
                job.status, job.error, job.finished_at, job.stage = "failed", message[:1000], func.now(), AWAITING_PROVIDER
                s.flush()
                if task is not None:
                    self._refresh(s, task)
                    s.add(state.event(task.id, "job_paused", None, job_kind=job.kind, job_id=str(job.id),
                                      failed_step=checkpoint.get("failed_step"), error_kind=checkpoint.get("error_kind"),
                                      error=checkpoint.get("error"), provider=checkpoint.get("provider"),
                                      resumable=bool(checkpoint.get("resumable"))))
                s.commit()
        except Exception:  # noqa: BLE001
            log.exception("Could not record pause of engineering job %s", job_id)
