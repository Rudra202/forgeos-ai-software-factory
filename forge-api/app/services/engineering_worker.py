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
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import uuid
from typing import Any

from forge_control.contracts import ExecutionContext, LogLevel, StepResult, StepStatus
from forge_control.decisions import DecisionEngine
from forge_control.engineering import (
    ENGINEERING_PLAN_WORKFLOW,
    ENGINEERING_REVIEW_WORKFLOW,
    ENGINEERING_VERSION,
    ProposalReader,
    ProposalStore,
    ProposalWorkspace,
    build_engineering_registries,
    patch_workflow,
)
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


class JobFailed(Exception):
    """Expected failure with a safe, user-facing message."""


class _Sink:
    def __init__(self) -> None:
        self.errors: list[str] = []

    def log(self, level: LogLevel, message: str, *, step_key: str | None = None) -> None:
        if level == "error" and len(self.errors) < 20:
            self.errors.append(f"{step_key or 'engine'}: {message[:200]}")


class _Hooks:
    def __init__(self, maker: sessionmaker[Session], job_id: uuid.UUID, total: int) -> None:
        self._maker, self._id, self._total = maker, job_id, total
        self.results: dict[str, StepResult] = {}
        self.steps: dict[str, Any] = {}

    def _save(self, **values: Any) -> None:
        with self._maker() as s:
            s.execute(update(EngineeringJob).where(EngineeringJob.id == self._id).values(steps=dict(self.steps), **values))
            s.commit()

    def step_started(self, step: StepDef, attempt: int) -> None:
        self.steps[step.key] = {"title": step.title, "status": "running", "attempt": attempt}
        self._save(stage=step.title[:64], progress=min(95, int(len(self.results) * 100 / self._total)))

    def step_finished(self, step: StepDef, result: StepResult, attempts: int) -> None:
        self.results[step.key] = result
        self.steps[step.key] = {"title": step.title, "status": str(result.status), "summary": result.summary[:300],
                                "error": (result.error or "")[:300] or None, "simulated": result.simulated}
        self._save()

    def cancel_requested(self) -> bool:
        return False


@dataclasses.dataclass
class EngineeringWorker:
    maker: sessionmaker[Session]
    provider: LLMProvider
    decisions: DecisionEngine
    limits: AccessLimits
    use_llm: bool = False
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
            access = BoundedSnapshotAccess(DbSnapshotReader(self.maker, snapshot_id), self.limits)
            if kind == "plan":
                self._plan(job_id, request, access)
            else:
                self._patch(job_id, kind, request, access)
        except JobFailed as exc:
            self._fail(job_id, str(exc))
        except SnapshotNotReady:
            self._fail(job_id, "The repository snapshot is not available (not completed or deleted)")
        except Exception as exc:  # noqa: BLE001 - never leave a job running; never leak details
            log.exception("Engineering job %s crashed", job_id)
            self._fail(job_id, f"Internal error ({type(exc).__name__})")

    def _ctx(self, request: str, tools: Any, job_id: uuid.UUID, project_id: str, sink: _Sink) -> ExecutionContext:
        return ExecutionContext(run_id=str(job_id), project_id=project_id, task=request[:10_000], events=sink,
                                provider=self.provider, decisions=self.decisions, tools=tools, runner=DisabledRunner())

    @staticmethod
    def _step_error(hooks: _Hooks, keys: tuple[str, ...]) -> str | None:
        for key in keys:
            r = hooks.results.get(key)
            if r is None:
                return f"Step '{key}' did not run"
            if r.status is StepStatus.FAILED:
                return f"{r.summary}: {r.error}"[:500]
        return None

    def _plan(self, job_id: uuid.UUID, request: str, access: BoundedSnapshotAccess) -> None:
        registries = build_engineering_registries(RepoSnapshotTool(access))
        hooks = _Hooks(self.maker, job_id, len(ENGINEERING_PLAN_WORKFLOW.steps))
        WorkflowEngine(registries.agents).run(ENGINEERING_PLAN_WORKFLOW, self._ctx(request, registries.tools, job_id, "", _Sink()), hooks)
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

    def _patch(self, job_id: uuid.UUID, kind: str, request: str, access: BoundedSnapshotAccess) -> None:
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
        registries = build_engineering_registries(RepoSnapshotTool(access), ProposalStore(ws, access), ProposalReader(ws))
        workflow = ENGINEERING_REVIEW_WORKFLOW if kind == "review" else patch_workflow(self.use_llm)
        hooks = _Hooks(self.maker, job_id, len(workflow.steps))
        WorkflowEngine(registries.agents).run(workflow, self._ctx(request, registries.tools, job_id, "", _Sink()), hooks,
                                              previous=seed)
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
