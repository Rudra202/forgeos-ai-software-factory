"""Repository analysis worker: runs the ``repository_intelligence`` workflow over one stored snapshot.

Same pattern as ingestion (database queue, atomic claim, startup recovery, single API process):
1. Claim a queued analysis (``queued`` -> ``running``, attempts + 1).
2. Build a ``BoundedSnapshotAccess`` over that analysis's own *completed* snapshot (``DbSnapshotReader``), wrap it
   in the ``repo_snapshot`` tool and run the six agents on the existing ``WorkflowEngine``. Progress (stage,
   percent) is committed after every step.
3. Verify every evidence item against the snapshot (path exists; line range within lines actually read) — invalid
   evidence is dropped and counted, never stored.
4. Optionally add an AI narrative (off by default).
5. In ONE transaction: replace any rows from an earlier attempt, store findings + evidence, mark ``completed``.

Nothing from the repository is executed; agents see redacted text only; audit entries hold counts, never content.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import uuid
from typing import Any

from forge_control.contracts import ExecutionContext, LogLevel, StepResult, StepStatus
from forge_control.decisions import DecisionEngine
from forge_control.execution import DisabledRunner
from forge_control.intelligence import (
    ANALYSIS_VERSION,
    INTELLIGENCE_WORKFLOW,
    AccessLimits,
    BoundedSnapshotAccess,
    RepoSnapshotTool,
    build_intelligence_registries,
    verify_evidence,
)
from forge_control.intelligence.narrative import narrate
from forge_control.providers import LLMProvider
from forge_control.workflows import StepDef, WorkflowEngine
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.models import AnalysisEvidence, AnalysisFinding, AuditLog, Project, RepositoryAnalysis
from app.services.snapshot_reader import DbSnapshotReader, SnapshotNotReady

log = logging.getLogger("forgeos.intelligence")

INTERRUPTED = "Interrupted: the API stopped during analysis. Retry to analyse this snapshot again."
_BATCH = 500


class _EventSink:
    """Keeps a bounded tail of engine/agent events (levels and short messages) for diagnostics; nothing stored."""

    def __init__(self) -> None:
        self.errors: list[str] = []

    def log(self, level: LogLevel, message: str, *, step_key: str | None = None) -> None:
        if level == "error" and len(self.errors) < 20:
            self.errors.append(f"{step_key or 'engine'}: {message[:200]}")


class _Hooks:
    def __init__(self, maker: sessionmaker[Session], analysis_id: uuid.UUID, total: int) -> None:
        self._maker, self._id, self._total = maker, analysis_id, total
        self.results: dict[str, tuple[StepDef, StepResult]] = {}

    def step_started(self, step: StepDef, attempt: int) -> None:
        done = len(self.results)
        with self._maker() as s:
            s.execute(update(RepositoryAnalysis).where(RepositoryAnalysis.id == self._id)
                      .values(stage=step.title[:64], progress=min(95, int(done * 100 / self._total))))
            s.commit()

    def step_finished(self, step: StepDef, result: StepResult, attempts: int) -> None:
        self.results[step.key] = (step, result)

    def cancel_requested(self) -> bool:
        return False


@dataclasses.dataclass
class AnalysisWorker:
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

    # -- lifecycle --------------------------------------------------------------------------------

    def start(self) -> dict[str, list[str]]:
        report = self.recover()
        if not self._threads:
            self._stopping = False
            self._threads = [threading.Thread(target=self._loop, name=f"forge-analysis-{i}", daemon=True)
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
            stale = list(s.scalars(update(RepositoryAnalysis).where(RepositoryAnalysis.status == "running")
                                   .values(status="failed", error=INTERRUPTED, finished_at=func.now())
                                   .returning(RepositoryAnalysis.id)))
            queued = list(s.scalars(select(RepositoryAnalysis.id).where(RepositoryAnalysis.status == "queued")))
            s.commit()
        if stale:
            log.warning("Analysis recovery: %d interrupted analysis(es) marked failed", len(stale))
        return {"interrupted": [str(i) for i in stale], "queued": [str(i) for i in queued]}

    # -- loop -------------------------------------------------------------------------------------

    def _loop(self) -> None:
        while True:
            with self._cond:
                if self._stopping:
                    return
            try:
                analysis_id = self._claim()
            except Exception:  # noqa: BLE001 - database briefly unavailable: back off
                log.exception("Could not claim an analysis")
                analysis_id = None
            if analysis_id is None:
                with self._cond:
                    if self._signals == 0 and not self._stopping:
                        self._cond.wait(self.poll_seconds)
                    self._signals = max(0, self._signals - 1)
                continue
            self.process(analysis_id)

    def _claim(self) -> uuid.UUID | None:
        with self.maker() as s:
            candidate = s.scalar(select(RepositoryAnalysis.id).where(RepositoryAnalysis.status == "queued")
                                 .order_by(RepositoryAnalysis.created_at).limit(1).with_for_update(skip_locked=True))
            if candidate is None:
                s.commit()
                return None
            s.execute(update(RepositoryAnalysis).where(RepositoryAnalysis.id == candidate).values(
                status="running", attempts=RepositoryAnalysis.attempts + 1, error=None, progress=0,
                stage="Starting", started_at=func.now(), finished_at=None))
            s.commit()
            return candidate

    # -- one analysis -----------------------------------------------------------------------------

    def process(self, analysis_id: uuid.UUID) -> None:
        try:
            self._analyze(analysis_id)
        except SnapshotNotReady:
            self._fail(analysis_id, "The snapshot is not available (not completed or deleted)")
        except Exception as exc:  # noqa: BLE001 - never leave an analysis stuck in 'running'
            log.exception("Analysis %s crashed", analysis_id)
            self._fail(analysis_id, f"Internal error: {type(exc).__name__}")

    def _analyze(self, analysis_id: uuid.UUID) -> None:
        with self.maker() as s:
            row = s.execute(select(RepositoryAnalysis.snapshot_id, RepositoryAnalysis.project_id, Project.workspace_id)
                            .join(Project, Project.id == RepositoryAnalysis.project_id)
                            .where(RepositoryAnalysis.id == analysis_id)).first()
        if row is None:
            return
        snapshot_id, project_id, workspace_id = row
        access = BoundedSnapshotAccess(DbSnapshotReader(self.maker, snapshot_id), self.limits)
        registries = build_intelligence_registries(RepoSnapshotTool(access))
        sink = _EventSink()
        hooks = _Hooks(self.maker, analysis_id, len(INTELLIGENCE_WORKFLOW.steps))
        ctx = ExecutionContext(run_id=str(analysis_id), project_id=str(project_id), task="Repository intelligence analysis",
                               events=sink, provider=self.provider, decisions=self.decisions, tools=registries.tools,
                               runner=DisabledRunner())
        WorkflowEngine(registries.agents).run(INTELLIGENCE_WORKFLOW, ctx, hooks)

        rows: list[tuple[str, dict[str, Any]]] = []
        agents: dict[str, Any] = {}
        rejected = 0
        overview: dict[str, Any] = {}
        for key, (step, result) in hooks.results.items():
            agents[step.agent_key] = {"status": str(result.status), "findings": 0,
                                      **({"error": (result.error or "")[:200]} if result.status is StepStatus.FAILED else {})}
            if result.status is not StepStatus.SUCCEEDED:
                continue
            if key == "explore":
                overview = dict(result.data.get("overview") or {})
            for finding in result.data.get("findings") or []:
                kept = []
                for item in finding.get("evidence") or []:
                    if verify_evidence(item, path_exists=access.exists, line_count=access.line_count) is None:
                        kept.append(item)
                    else:
                        rejected += 1
                rows.append((step.agent_key, {**finding, "evidence": kept}))
                agents[step.agent_key]["findings"] += 1
        if not any(a["status"] == str(StepStatus.SUCCEEDED) for a in agents.values()):
            self._fail(analysis_id, "Every analysis agent failed; see the per-agent errors and retry")
            return
        ai_used = False
        if self.use_llm:
            with self.maker() as s:
                s.execute(update(RepositoryAnalysis).where(RepositoryAnalysis.id == analysis_id).values(stage="AI overview"))
                s.commit()
            narrative = narrate(self.provider, [f for _a, f in rows], overview)
            if narrative is not None:
                rows.insert(0, ("narrative", narrative.to_dict()))
                ai_used = True
        stats = {"access": access.stats.to_dict(), "agents": agents, "evidence_rejected": rejected,
                 "engine_errors": sink.errors[:10], "findings": len(rows), "analysis_version": ANALYSIS_VERSION}
        self._store(analysis_id, workspace_id, snapshot_id, rows, overview, stats, ai_used)

    def _store(self, analysis_id, workspace_id, snapshot_id, rows, overview, stats, ai_used) -> None:
        with self.maker() as s:
            status = s.scalar(select(RepositoryAnalysis.status).where(RepositoryAnalysis.id == analysis_id).with_for_update())
            if status != "running":
                return
            s.execute(delete(AnalysisFinding).where(AnalysisFinding.analysis_id == analysis_id))
            for position, (agent, f) in enumerate(rows):
                finding_id = s.execute(insert(AnalysisFinding).values(
                    analysis_id=analysis_id, position=position, agent=agent[:64], category=str(f["category"])[:32],
                    kind=f["kind"], title=str(f["title"])[:300], detail=str(f.get("detail") or ""),
                    confidence=float(f["confidence"]), data=f.get("data") or {}).returning(AnalysisFinding.id)).scalar_one()
                evidence = [{"finding_id": finding_id, "analysis_id": analysis_id, "path": e.get("path"),
                             "line_start": e.get("line_start"), "line_end": e.get("line_end"),
                             "analysis_type": str(e.get("analysis_type"))[:64], "confidence": float(e.get("confidence", 1)),
                             "explanation": str(e.get("explanation") or "")[:500]} for e in f.get("evidence") or []]
                if evidence:
                    s.execute(insert(AnalysisEvidence), evidence)
            s.execute(update(RepositoryAnalysis).where(RepositoryAnalysis.id == analysis_id).values(
                status="completed", progress=100, stage="Completed", error=None, finished_at=func.now(),
                summary=overview, stats=stats, ai_used=ai_used))
            # Audit: counts only — never file contents or finding text.
            s.add(AuditLog(action="repository.analysis_complete", actor_id=None, ip=None, workspace_id=workspace_id,
                           target_type="repository_analysis", target_id=str(analysis_id),
                           details={"snapshot_id": str(snapshot_id), "findings": len(rows),
                                    "files_read": stats["access"]["files_read"], "bytes_read": stats["access"]["bytes_read"],
                                    "redactions": stats["access"]["redactions"], "ai_used": ai_used}))
            s.commit()

    def _fail(self, analysis_id: uuid.UUID, message: str) -> None:
        try:
            with self.maker() as s:
                s.execute(delete(AnalysisFinding).where(AnalysisFinding.analysis_id == analysis_id))
                s.execute(update(RepositoryAnalysis).where(RepositoryAnalysis.id == analysis_id)
                          .values(status="failed", error=message[:1000], finished_at=func.now(), stage="Failed"))
                s.commit()
        except Exception:  # noqa: BLE001 - DB unreachable: startup recovery marks it interrupted
            log.exception("Could not record failure of analysis %s", analysis_id)

