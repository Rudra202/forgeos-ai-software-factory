"""Execution worker: applies approved patches to working copies, rolls them back, and runs tests in a sandbox.

Same pattern as the other workers (database queue, ``FOR UPDATE SKIP LOCKED`` claim, startup recovery, threads in
the single API process), plus:

* **Fairness:** a job is only claimed while its workspace has fewer than ``max_running_per_workspace`` running jobs,
  so one workspace can't occupy every worker.
* **Re-verification:** the API checked the approval, fingerprint, freshness and base when queueing; the worker
  checks all of it *again*, under row locks, immediately before writing (``forge_control.engineering.application``).
* **All-or-nothing:** results are written in one transaction, after re-checking ``cancel_requested``; a cancelled or
  failed job leaves the working copy exactly as it was.
* **Execution:** ``test`` jobs run only if the sandbox provider reports a validated sandbox. The default provider
  never does, so they end ``blocked`` with ``executed_code = false``. Nothing runs on the host.
* **Logs:** every line is secret-redacted and capped (line length, and total bytes per the job's policy).
* **Timeouts and recovery:** jobs running past their timeout are marked ``timed_out``; jobs running when the API
  stopped are marked ``interrupted`` on startup (nothing was written, so a retry is safe).
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import time
import uuid
from typing import Any

from forge_control.engineering.application import ApplicationRefused, OverlayEntry, apply_patch, rollback
from forge_control.engineering.diffs import sha256_text
from forge_control.execution.sandbox import CancelToken, ExecutionPolicy, SandboxProvider, SandboxRequest
from forge_control.intelligence import AccessLimits, BoundedSnapshotAccess
from forge_control.intelligence.redaction import redact
from forge_control.engineering.application import AppliedFile as AppliedFileData
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.models import (
    AppliedFile,
    AuditLog,
    ExecutionEnvironment,
    EngineeringTask,
    ExecutionJob,
    ExecutionLog,
    PatchApplication,
    PatchFile,
    ProposedPatch,
    RollbackRecord,
    WorkingCopy,
    WorkingCopyFile,
)
from app.services import engineering_state as state
from app.services.snapshot_reader import DbSnapshotReader, SnapshotNotReady

log = logging.getLogger("forgeos.execution")

INTERRUPTED = "Interrupted: the API stopped while this job ran. Nothing was written; retry it."
MAX_LINE = 4000
TIMEOUT_GRACE_S = 60
MAX_MATERIALIZED_BYTES = 64 * 1024 * 1024


class JobFailed(Exception):
    """Expected failure with a safe, user-facing message."""


class _Logs:
    """Bounded, redacted log lines for one job (buffered; written with the job's result)."""

    def __init__(self, max_bytes: int, start_seq: int = 0) -> None:
        self.max_bytes, self.seq, self.used, self.lines, self.truncated = max_bytes, start_seq, 0, [], False

    def add(self, stream: str, message: str) -> None:
        if self.truncated:
            return
        for line in (message or "").splitlines() or [""]:
            text_ = redact(line[:MAX_LINE]).text + (" …[line truncated]" if len(line) > MAX_LINE else "")
            size = len(text_.encode("utf-8"))
            if self.used + size > self.max_bytes:
                self.seq += 1
                self.lines.append((self.seq, "system", f"[log truncated at {self.max_bytes} bytes]"))
                self.truncated = True
                return
            self.seq += 1
            self.used += size
            self.lines.append((self.seq, stream, text_))


@dataclasses.dataclass
class ExecutionWorker:
    maker: sessionmaker[Session]
    provider: SandboxProvider
    limits: AccessLimits
    workers: int = 1
    max_running_per_workspace: int = 1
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
            self._threads = [threading.Thread(target=self._loop, name=f"forge-execution-{i}", daemon=True)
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

    @property
    def alive(self) -> int:
        return sum(1 for t in self._threads if t.is_alive())

    def recover(self) -> dict[str, list[str]]:
        with self.maker() as s:
            stale = list(s.execute(update(ExecutionJob).where(ExecutionJob.status == "running")
                                   .values(status="interrupted", error=INTERRUPTED, finished_at=func.now())
                                   .returning(ExecutionJob.id, ExecutionJob.task_id, ExecutionJob.kind)).all())
            for job_id, task_id, kind in stale:
                s.add(state.event(task_id, "execution_interrupted", None, job_id=str(job_id), job_kind=kind))
            queued = list(s.scalars(select(ExecutionJob.id).where(ExecutionJob.status == "queued")))
            s.commit()
        if stale:
            log.warning("Execution recovery: %d interrupted job(s)", len(stale))
        return {"interrupted": [str(j) for j, _t, _k in stale], "queued": [str(i) for i in queued]}

    def reap_timeouts(self) -> list[str]:
        """Mark jobs that run past their timeout (plus grace) as timed out. Their results will be discarded."""
        with self.maker() as s:
            rows = list(s.execute(update(ExecutionJob).where(
                ExecutionJob.status == "running",
                ExecutionJob.started_at < func.now() - func.make_interval(0, 0, 0, 0, 0, 0, ExecutionJob.timeout_s + TIMEOUT_GRACE_S))
                .values(status="timed_out", error="Timed out", finished_at=func.now())
                .returning(ExecutionJob.id, ExecutionJob.task_id)).all())
            for job_id, task_id in rows:
                s.add(state.event(task_id, "execution_timed_out", None, job_id=str(job_id)))
            s.commit()
        return [str(r[0]) for r in rows]

    # -- loop ------------------------------------------------------------------------------------------------

    def _loop(self) -> None:
        while True:
            with self._cond:
                if self._stopping:
                    return
            try:
                self.reap_timeouts()
                job_id = self._claim()
            except Exception:  # noqa: BLE001 - database briefly unavailable: back off
                log.exception("Could not claim an execution job")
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
            candidate = s.execute(text(
                "SELECT j.id FROM execution_jobs j WHERE j.status = 'queued' AND "
                "(SELECT count(*) FROM execution_jobs r WHERE r.workspace_id = j.workspace_id AND r.status = 'running') < :cap "
                "ORDER BY j.created_at LIMIT 1 FOR UPDATE SKIP LOCKED"), {"cap": self.max_running_per_workspace}).scalar()
            if candidate is None:
                s.commit()
                return None
            s.execute(update(ExecutionJob).where(ExecutionJob.id == candidate).values(
                status="running", attempts=ExecutionJob.attempts + 1, error=None, started_at=func.now(), finished_at=None))
            s.commit()
            return candidate

    # -- one job ---------------------------------------------------------------------------------------------

    def process(self, job_id: uuid.UUID) -> None:
        started = time.monotonic()
        with self.maker() as s:
            job = s.get(ExecutionJob, job_id)
            if job is None:
                return
            kind = job.kind
            policy = ExecutionPolicy.from_dict(job.policy or {})
            start_seq = s.scalar(select(func.coalesce(func.max(ExecutionLog.seq), 0)).where(ExecutionLog.job_id == job_id)) or 0
        logs = _Logs(policy.max_log_bytes, start_seq)
        logs.add("system", f"{kind} job started (attempt by worker)")
        try:
            if kind == "apply":
                self._apply(job_id, logs, started)
            elif kind == "rollback":
                self._rollback(job_id, logs, started)
            else:
                self._test(job_id, policy, logs, started)
        except JobFailed as exc:
            logs.add("system", str(exc))
            self._finish(job_id, "failed", logs, error=str(exc))
        except SnapshotNotReady:
            self._finish(job_id, "failed", logs, error="The repository snapshot is not available")
        except Exception as exc:  # noqa: BLE001 - never leave a job running; never leak details
            log.exception("Execution job %s crashed", job_id)
            self._finish(job_id, "failed", logs, error=f"Internal error ({type(exc).__name__})")

    # apply --------------------------------------------------------------------------------------------------------

    def _load_copy(self, s: Session, job: ExecutionJob) -> tuple[WorkingCopy, BoundedSnapshotAccess, dict[str, OverlayEntry]]:
        copy = s.get(WorkingCopy, job.working_copy_id, with_for_update=True)
        if copy is None or copy.status != "active" or copy.snapshot_id is None:
            raise JobFailed("The working copy is no longer active")
        overlay = {r.path: OverlayEntry(r.content) for r in s.scalars(
            select(WorkingCopyFile).where(WorkingCopyFile.working_copy_id == copy.id))}
        access = BoundedSnapshotAccess(DbSnapshotReader(self.maker, copy.snapshot_id), self.limits)
        return copy, access, overlay

    def _lock_job(self, s: Session, job_id: uuid.UUID) -> ExecutionJob:
        job = s.get(ExecutionJob, job_id, with_for_update=True)
        if job is None or job.status != "running":
            raise JobFailed("The job is no longer running")
        return job

    def _apply(self, job_id: uuid.UUID, logs: _Logs, started: float) -> None:
        with self.maker() as s:
            job = self._lock_job(s, job_id)
            app_row = s.get(PatchApplication, job.application_id, with_for_update=True) if job.application_id else None
            task = s.get(EngineeringTask, job.task_id, with_for_update=True)
            if app_row is None or task is None:
                raise JobFailed("The application no longer exists")
            # Re-verify the human decision: still the current, valid approval for exactly this patch.
            decision = s.scalars(state.current_decision_stmt(task)).first()
            patch = s.get(ProposedPatch, app_row.patch_id)
            if task.status != "approved" or decision is None or decision.decision != "approved" \
                    or decision.id != app_row.approval_id or patch is None or task.current_patch_version != patch.version:
                self._refuse(s, job, app_row, logs, "The approval is no longer valid for this patch", [], started)
                return
            logs.add("system", f"Approval {decision.id} re-verified for plan v{decision.plan_version}, patch v{patch.version}")
            files = list(s.scalars(select(PatchFile).where(PatchFile.patch_id == patch.id)))
            fresh = self._freshness(s, task, patch, files)
            if fresh["status"] == "stale":
                self._refuse(s, job, app_row, logs, f"The patch is stale: {fresh['reason']}", fresh.get("conflicts", []), started)
                return
            copy, access, overlay = self._load_copy(s, job)
            index = access.index()
            rows = [{"path": f.path, "change_type": f.change_type, "base_sha256": f.base_sha256, "new_sha256": f.new_sha256,
                     "diff": f.diff, "new_content": f.new_content} for f in files]
            try:
                result = apply_patch(patch_files=rows, approved_digest=decision.patch_digest, patch_digest_stored=patch.digest,
                                     patch_commit=patch.base_commit_sha, copy_commit=copy.commit_sha, files=index.files,
                                     directories=index.directories(), overlay=overlay, read_snapshot=access.read_raw)
            except ApplicationRefused as exc:
                self._refuse(s, job, app_row, logs, exc.reason, exc.problems, started)
                return
            for check in result.checks:
                logs.add("system", f"check {check['check']}: {check['status']}")
            s.refresh(job)
            if job.cancel_requested:
                app_row.status = "cancelled"
                self._close(s, job, "cancelled", logs, error="Cancelled before anything was written", started=started)
                return
            s.execute(delete(WorkingCopyFile).where(WorkingCopyFile.working_copy_id == copy.id,
                                                    WorkingCopyFile.path.in_(list(result.overlay))))
            for path, entry in result.overlay.items():
                if path in index.files and entry.content is not None and sha256_text(entry.content) == index.files[path].sha256:
                    continue  # identical to the snapshot: no overlay row needed
                s.add(WorkingCopyFile(working_copy_id=copy.id, path=path, content=entry.content, sha256=entry.sha256,
                                      application_id=app_row.id))
            for f in result.files:
                s.add(AppliedFile(application_id=app_row.id, path=f.path, change_type=f.change_type,
                                  before_sha256=f.before_sha256, before_source=f.before_source, after_sha256=f.after_sha256))
            app_row.status, app_row.applied_at, app_row.checks, app_row.error = "applied", func.now(), result.checks, None
            copy.version += 1
            logs.add("system", f"Applied {len(result.files)} file(s) to working copy v{copy.version}; the snapshot is unchanged")
            job.resource_usage = {"duration_ms": int((time.monotonic() - started) * 1000), "files": len(result.files),
                                  "bytes_written": sum(len((e.content or "").encode()) for e in result.overlay.values())}
            job.summary = f"Applied patch v{patch.version} ({len(result.files)} file(s)) to the working copy"
            s.add(state.event(task.id, "patch_applied", job.requested_by, patch_version=patch.version, files=len(result.files),
                              working_copy_version=copy.version))
            s.add(AuditLog(action="execution.patch_applied", actor_id=job.requested_by, ip=None,
                           workspace_id=job.workspace_id, target_type="patch_application", target_id=str(app_row.id),
                           details={"patch_version": patch.version, "digest": patch.digest, "files": len(result.files)}))
            self._close(s, job, "completed", logs, started=started)

    def _refuse(self, s: Session, job: ExecutionJob, app_row: PatchApplication, logs: _Logs, reason: str,
                problems: list[Any], started: float) -> None:
        app_row.status, app_row.error, app_row.problems = "failed", reason[:1000], list(problems)[:100]
        logs.add("system", f"Refused: {reason}")
        for p in list(problems)[:20]:
            logs.add("system", f"  {p.get('path', '')}: {p.get('problem', '')}")
        s.add(state.event(job.task_id, "application_refused", job.requested_by, reason=reason[:200]))
        s.add(AuditLog(action="execution.patch_refused", actor_id=job.requested_by, ip=None, workspace_id=job.workspace_id,
                       target_type="patch_application", target_id=str(app_row.id), details={"problems": len(problems)}))
        self._close(s, job, "failed", logs, error=reason, started=started)

    # rollback -----------------------------------------------------------------------------------------------------

    def _rollback(self, job_id: uuid.UUID, logs: _Logs, started: float) -> None:
        with self.maker() as s:
            job = self._lock_job(s, job_id)
            record = s.get(RollbackRecord, job.rollback_id, with_for_update=True) if job.rollback_id else None
            app_row = s.get(PatchApplication, job.application_id, with_for_update=True) if job.application_id else None
            if record is None or app_row is None:
                raise JobFailed("The rollback request no longer exists")
            if app_row.status != "applied":
                raise JobFailed(f"The application is not applied (status: {app_row.status})")
            copy, _access, overlay = self._load_copy(s, job)
            applied = [AppliedFileData(path=f.path, change_type=f.change_type, before_sha256=f.before_sha256,
                                       before_source=f.before_source, after_sha256=f.after_sha256)
                       for f in s.scalars(select(AppliedFile).where(AppliedFile.application_id == app_row.id))]
            try:
                paths = rollback(applied=applied, overlay=overlay)
            except ApplicationRefused as exc:
                record.status, record.reason, record.problems, record.finished_at = "refused", exc.reason, exc.problems, func.now()
                logs.add("system", f"Refused: {exc.reason}")
                for p in exc.problems[:20]:
                    logs.add("system", f"  {p['path']}: {p['problem']}")
                s.add(state.event(job.task_id, "rollback_refused", job.requested_by, problems=len(exc.problems)))
                s.add(AuditLog(action="execution.rollback_refused", actor_id=job.requested_by, ip=None,
                               workspace_id=job.workspace_id, target_type="patch_application", target_id=str(app_row.id),
                               details={"problems": len(exc.problems)}))
                self._close(s, job, "failed", logs, error=exc.reason, started=started)
                return
            s.refresh(job)
            if job.cancel_requested:
                record.status, record.finished_at = "cancelled", func.now()
                self._close(s, job, "cancelled", logs, error="Cancelled before anything was written", started=started)
                return
            s.execute(delete(WorkingCopyFile).where(WorkingCopyFile.working_copy_id == copy.id, WorkingCopyFile.path.in_(paths)))
            app_row.status, app_row.rolled_back_at = "rolled_back", func.now()
            record.status, record.finished_at = "completed", func.now()
            copy.version += 1
            logs.add("system", f"Restored {len(paths)} file(s) to the snapshot state (working copy v{copy.version})")
            job.summary = f"Rolled back patch v{app_row.patch_version} ({len(paths)} file(s))"
            job.resource_usage = {"duration_ms": int((time.monotonic() - started) * 1000), "files": len(paths)}
            s.add(state.event(job.task_id, "patch_rolled_back", job.requested_by, patch_version=app_row.patch_version,
                              files=len(paths)))
            s.add(AuditLog(action="execution.rollback", actor_id=job.requested_by, ip=None, workspace_id=job.workspace_id,
                           target_type="patch_application", target_id=str(app_row.id), details={"files": len(paths)}))
            self._close(s, job, "completed", logs, started=started)

    # test (sandbox only) -------------------------------------------------------------------------------------------

    def _test(self, job_id: uuid.UUID, policy: ExecutionPolicy, logs: _Logs, started: float) -> None:
        caps = self.provider.capabilities()
        if not caps.can_execute:
            logs.add("system", f"Execution BLOCKED: {caps.reason}")
            self._finish(job_id, "blocked", logs, error=None, summary=f"Execution BLOCKED: {caps.reason}"[:500])
            return
        with self.maker() as s:
            job = s.get(ExecutionJob, job_id)
            command = policy.command(job.command_key or "")
            copy, access, overlay = self._load_copy(s, job)
            s.commit()
        files: dict[str, str] = {}
        total = 0
        for path in access.index().paths():
            entry = overlay.get(path)
            content = entry.content if entry is not None else access.read_raw(path)
            if content is None:
                continue
            total += len(content.encode("utf-8"))
            if total > min(MAX_MATERIALIZED_BYTES, policy.disk_mb * 1024 * 1024):
                raise JobFailed("The working copy exceeds the policy's disk limit")
            files[path] = content
        for path, entry in overlay.items():
            if path not in files and entry.content is not None:
                files[path] = entry.content
        token = CancelToken()
        watcher = threading.Thread(target=self._watch_cancel, args=(job_id, token), daemon=True)
        watcher.start()
        try:
            result = self.provider.run(SandboxRequest(files=files, command=command, policy=policy), token)
        finally:
            token.cancel()  # also stops the watcher
        if result.status == "blocked" or not result.executed_code:
            status = "blocked" if result.status == "blocked" else ("cancelled" if result.status == "cancelled" else "failed")
        else:
            status = {"passed": "completed", "failed": "failed", "error": "failed", "timed_out": "timed_out",
                      "cancelled": "cancelled"}.get(result.status, "failed")
        logs.add("stdout", result.stdout)
        logs.add("stderr", result.stderr)
        with self.maker() as s:
            job = self._lock_job(s, job_id)
            job.exit_code = result.exit_code
            job.executed_code = bool(result.executed_code and caps.can_execute)
            job.resource_usage = {**result.resource_usage, "duration_s": round(result.duration_s, 3)}
            job.summary = result.summary[:500]
            s.add(state.event(job.task_id, "execution_finished", job.requested_by, job_id=str(job.id), status=status,
                              exit_code=result.exit_code))
            self._close(s, job, status, logs, error=None if status == "completed" else result.summary[:500], started=started)

    def _watch_cancel(self, job_id: uuid.UUID, token: CancelToken) -> None:
        while not token.cancelled:
            try:
                with self.maker() as s:
                    if s.scalar(select(ExecutionJob.cancel_requested).where(ExecutionJob.id == job_id)):
                        token.cancel()
                        return
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.5)

    # bookkeeping ------------------------------------------------------------------------------------------------------

    @staticmethod
    def _freshness(s: Session, task: EngineeringTask, patch: ProposedPatch, files: list[PatchFile]) -> dict[str, Any]:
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
    def _write_logs(s: Session, job: ExecutionJob, logs: _Logs) -> None:
        for seq, stream, message in logs.lines:
            s.add(ExecutionLog(job_id=job.id, seq=seq, stream=stream, message=message))
        job.log_bytes = (job.log_bytes or 0) + logs.used
        logs.lines = []

    def _close(self, s: Session, job: ExecutionJob, status: str, logs: _Logs, *, error: str | None = None,
               started: float | None = None) -> None:
        job.status, job.finished_at, job.error = status, func.now(), (error or None) and error[:1000]
        if started is not None and "duration_ms" not in (job.resource_usage or {}):
            job.resource_usage = {**(job.resource_usage or {}), "duration_ms": int((time.monotonic() - started) * 1000)}
        self._write_logs(s, job, logs)
        s.commit()

    def _finish(self, job_id: uuid.UUID, status: str, logs: _Logs, *, error: str | None,
                summary: str | None = None) -> None:
        try:
            with self.maker() as s:
                job = s.get(ExecutionJob, job_id, with_for_update=True)
                if job is None or job.status != "running":
                    return  # cancelled/timed out meanwhile: keep that outcome
                if job.kind == "apply" and job.application_id and status != "completed":
                    app_row = s.get(PatchApplication, job.application_id)
                    if app_row is not None and app_row.status == "queued":
                        app_row.status, app_row.error = "failed", (error or status)[:1000]
                if job.kind == "rollback" and job.rollback_id and status != "completed":
                    record = s.get(RollbackRecord, job.rollback_id)
                    if record is not None and record.status == "queued":
                        record.status, record.reason, record.finished_at = "failed", (error or status)[:1000], func.now()
                if summary:
                    job.summary = summary
                if status == "blocked":
                    s.add(state.event(job.task_id, "execution_blocked", job.requested_by, job_id=str(job.id)))
                self._close(s, job, status, logs, error=error)
        except Exception:  # noqa: BLE001 - DB unreachable: startup recovery marks it interrupted
            log.exception("Could not record the outcome of execution job %s", job_id)


def record_environment(maker: sessionmaker[Session], provider: SandboxProvider, keep: int = 20) -> None:
    """Store the startup capability detection (presence facts only) and keep the last ``keep`` rows."""
    caps = provider.capabilities().to_dict()
    try:
        with maker() as s:
            s.add(ExecutionEnvironment(provider=caps["provider"], available=caps["available"], validated=caps["validated"],
                                       capabilities=caps))
            s.flush()
            old = s.scalars(select(ExecutionEnvironment.id).order_by(ExecutionEnvironment.id.desc()).offset(keep)).all()
            if old:
                s.execute(delete(ExecutionEnvironment).where(ExecutionEnvironment.id.in_(old)))
            s.commit()
        log.info("Sandbox provider %s: can_execute=%s", caps["provider"], caps["can_execute"])
    except Exception:  # noqa: BLE001 - informational only
        log.exception("Could not record the execution environment")
