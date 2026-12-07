"""App Builder worker: turns queued ``app_versions`` rows into generated file sets with the agent pipeline.

Same pattern as the other workers (database queue, ``FOR UPDATE SKIP LOCKED`` claim, startup recovery, threads in
the single API process). For each queued version it calls ``forge_control.appbuilder.run_app_agent`` (understand →
plan → generate → inspect → review → improve → ready) with the configured provider, or with the labelled demo
pipeline when the provider is simulated. Then it stores the complete, validated file set in one transaction.

* Every agent event becomes an ``app_build_events`` row, committed on its own so pollers see it live, and updates
  the version's ``stage`` and ``progress``. At most ``MAX_EVENTS_PER_VERSION`` are kept: the last slot is a warning
  that later events were dropped.
* Cancellation: ``should_cancel`` reads ``cancel_requested``. The agent checks it between stages and the version
  ends ``cancelled``. A result that arrives after a cancel request is discarded.
* Stale guard: the version's ``base_version`` must still be the current succeeded version when the result is saved
  (the agent also polls ``latest_version``).
* Restart recovery: ``running`` → ``failed`` (interrupted; ``cancelled`` if a cancel had been requested) with an
  event, and live previews are stopped. The idle loop also expires previews past their TTL.

The worker only talks to the model and the database. It never writes generated files to disk and never runs them.
User-facing errors are the safe messages of ``GenerationError``/``ProviderError``; anything else is generic.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import time
import uuid
from typing import Any

from forge_control.appbuilder import (
    STAGES,
    AgentCancelled,
    AgentEvent,
    AgentOptions,
    AppFileError,
    GenerationError,
    files_from_json,
    run_app_agent,
)
from forge_control.providers import LLMProvider, ProviderError
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.models import AppBuildEvent, AppVersion, Project
from app.models.appbuilder import MAX_EVENTS_PER_VERSION

log = logging.getLogger("forgeos.appbuilder")

INTERRUPTED = "Interrupted: the API stopped while this version was being built. Request it again."
CANCELLED = "Cancelled by request."
EVENTS_DROPPED = "Event limit reached: further progress events of this build are not recorded."
SWEEP_SECONDS = 30.0
_LEVELS = ("info", "warning", "error")


class _Failed(Exception):
    pass


class _Stop(Exception):
    """Raised from ``on_event`` when the version row is gone or no longer running."""


#: User-facing next steps for provider failures that free-tier models hit most often (no secrets, no details).
PROVIDER_HINTS = {
    "truncated": "The model hit its output-token cap before finishing the project. Describe a smaller app (fewer "
                 "pages/features) or use a model with a larger output limit.",
    "too_large": "Free-tier token limit reached: try a smaller prompt or disable AI review "
                 "(FORGE_APP_BUILDER_AI_REVIEW=false).",
    "rate_limit": "Free-tier token/rate limit reached: wait a minute, try a smaller prompt or disable AI review "
                  "(FORGE_APP_BUILDER_AI_REVIEW=false).",
    "timeout": "The model did not answer in time. Free models can be slow; try again.",
    "auth": "The configured API key was rejected. Check the provider's API key and restart the API.",
    "paid_blocked": "The model could not be confirmed as free, so it was blocked. Rebuild with another provider/model.",
    "not_found": "The model is not available from this provider. Rebuild with another provider/model.",
    "permission": "This model needs paid access; paid usage is blocked. Rebuild with a free model.",
    "unavailable": "The provider is temporarily unavailable. Try again later or rebuild with another provider.",
    "server": "The provider returned a server error. Try again, or rebuild with another provider.",
    "invalid_output": "The model's answer was not a valid project. Try again, describe a simpler app, or rebuild "
                      "with another model.",
    "refusal": "The model declined this request. Rephrase the description or rebuild with another model.",
}


def stage_progress(stage: str, kind: str) -> int:
    """0..99 while building: a stage that started counts half, a finished one fully. ``ready`` done → 100."""
    if stage not in STAGES:
        return 0
    i = STAGES.index(stage)
    done = kind in ("stage_completed", "stage_skipped")
    if stage == STAGES[-1] and done:
        return 100
    return min(99, int(((i + (1.0 if done else 0.5)) / len(STAGES)) * 100))


def event_level(event: AgentEvent) -> str:
    """``data.level`` when the agent sets it (e.g. a failed AI review is a warning), else by kind."""
    data = event.data if isinstance(event.data, dict) else {}
    if data.get("level") in _LEVELS:
        return data["level"]
    if event.kind == "stage_failed":
        return "error"
    if event.kind == "finding":
        return {"error": "error", "warning": "warning"}.get(data.get("severity"), "info")
    return "info"


@dataclasses.dataclass
class AppBuilderWorker:
    maker: sessionmaker[Session]
    provider: LLMProvider
    simulated: bool
    max_tokens: int = 16_000
    timeout_s: float = 300.0
    workers: int = 1
    poll_seconds: float = 2.0
    ai_review: bool = True
    max_improve_rounds: int = 1
    preview_provider: Any = None
    #: ``ProviderPool`` (Phase 2) for per-version selections; None = only the server default provider.
    pool: Any = None
    _threads: list[threading.Thread] = dataclasses.field(default_factory=list)
    _cond: threading.Condition = dataclasses.field(default_factory=threading.Condition)
    _signals: int = 0
    _stopping: bool = False
    _last_sweep: float = 0.0

    def start(self) -> dict[str, list[str]]:
        report = self.recover()
        if not self._threads:
            self._stopping = False
            self._threads = [threading.Thread(target=self._loop, name=f"forge-appbuilder-{i}", daemon=True)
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

    def options(self) -> AgentOptions:
        return AgentOptions(max_tokens=self.max_tokens, timeout_s=self.timeout_s, ai_review=self.ai_review,
                            max_improve_rounds=self.max_improve_rounds)

    # --- recovery and sweeps ---------------------------------------------------------------------------------

    def recover(self) -> dict[str, list[str]]:
        with self.maker() as s:
            stale = list(s.execute(select(AppVersion.id, AppVersion.cancel_requested, AppVersion.stage)
                                   .where(AppVersion.status == "running").with_for_update()))
            for vid, cancel_requested, stage in stale:
                status, message = ("cancelled", CANCELLED) if cancel_requested else ("failed", INTERRUPTED)
                s.execute(update(AppVersion).where(AppVersion.id == vid)
                          .values(status=status, error=message, files=None, finished_at=func.now()))
                self._append_event(s, vid, stage if stage in STAGES else STAGES[0], "stage_failed", message,
                                   level="error" if status == "failed" else "warning", simulated=False)
            queued = list(s.scalars(select(AppVersion.id).where(AppVersion.status == "queued")))
            s.commit()
        previews: list[str] = []
        if self.preview_provider is not None:
            from app.services.appbuilder_preview import sweep
            with self.maker() as s:
                previews = sweep(s, self.preview_provider, restart=True)
        if stale:
            log.warning("App Builder recovery: %d interrupted build(s) ended", len(stale))
        return {"interrupted": [str(v[0]) for v in stale], "queued": [str(i) for i in queued],
                "previews_stopped": previews}

    def sweep_previews(self) -> list[str]:
        if self.preview_provider is None:
            return []
        from app.services.appbuilder_preview import sweep
        with self.maker() as s:
            return sweep(s, self.preview_provider)

    # --- queue -----------------------------------------------------------------------------------------------

    def _loop(self) -> None:
        while True:
            with self._cond:
                if self._stopping:
                    return
            try:
                version_id = self._claim()
            except Exception:  # noqa: BLE001 - database briefly unavailable: back off
                log.exception("Could not claim an App Builder version")
                version_id = None
            if version_id is None:
                if time.monotonic() - self._last_sweep >= SWEEP_SECONDS:
                    self._last_sweep = time.monotonic()
                    try:
                        self.sweep_previews()
                    except Exception:  # noqa: BLE001
                        log.exception("Preview expiry sweep failed")
                with self._cond:
                    if self._signals == 0 and not self._stopping:
                        self._cond.wait(self.poll_seconds)
                    self._signals = max(0, self._signals - 1)
                continue
            self.process(version_id)

    def _claim(self) -> uuid.UUID | None:
        with self.maker() as s:
            candidate = s.execute(text("SELECT id FROM app_versions WHERE status = 'queued' ORDER BY created_at "
                                       "LIMIT 1 FOR UPDATE SKIP LOCKED")).scalar()
            if candidate is not None:
                s.execute(update(AppVersion).where(AppVersion.id == candidate, AppVersion.status == "queued")
                          .values(status="running", started_at=func.now(), stage=STAGES[0], progress=0))
            s.commit()
            return candidate

    # --- events ----------------------------------------------------------------------------------------------

    @staticmethod
    def _append_event(s: Session, version_id: uuid.UUID, stage: str, kind: str, message: str, *, level: str,
                      simulated: bool, data: dict[str, Any] | None = None) -> bool:
        """Append one event with the next seq. Returns False once the per-version limit is reached."""
        last = s.scalar(select(func.max(AppBuildEvent.seq)).where(AppBuildEvent.version_id == version_id)) or 0
        if last >= MAX_EVENTS_PER_VERSION:
            return False
        if last == MAX_EVENTS_PER_VERSION - 1:
            stage, kind, message, level, data = stage, "message", EVENTS_DROPPED, "warning", {}
        s.add(AppBuildEvent(version_id=version_id, seq=last + 1, stage=stage[:16], kind=kind[:32], level=level,
                            message=message[:500], data=data or {}, simulated=simulated))
        return last + 1 < MAX_EVENTS_PER_VERSION

    def _record(self, version_id: uuid.UUID, event: AgentEvent) -> None:
        with self.maker() as s:
            row = s.get(AppVersion, version_id, with_for_update=True)
            if row is None or row.status != "running":
                s.commit()
                raise _Stop()
            data = event.data if isinstance(event.data, dict) else {}
            self._append_event(s, version_id, event.stage, event.kind, event.message, level=event_level(event),
                               simulated=bool(event.simulated), data=data)
            if event.stage in STAGES:
                row.stage = event.stage
                row.progress = max(row.progress or 0, stage_progress(event.stage, event.kind))
                if row.progress >= 100 and event.stage != STAGES[-1]:
                    row.progress = 99
            s.commit()

    def _cancel_requested(self, version_id: uuid.UUID) -> bool:
        with self.maker() as s:
            row = s.execute(select(AppVersion.status, AppVersion.cancel_requested)
                            .where(AppVersion.id == version_id)).first()
            return row is None or row.status != "running" or bool(row.cancel_requested)

    def _head(self, project_id: uuid.UUID) -> int | None:
        with self.maker() as s:
            return s.scalar(select(func.max(AppVersion.version)).where(AppVersion.project_id == project_id,
                                                                     AppVersion.status == "succeeded"))

    # --- processing ------------------------------------------------------------------------------------------

    def process(self, version_id: uuid.UUID) -> None:
        try:
            with self.maker() as s:
                row = s.get(AppVersion, version_id)
                if row is None or row.status != "running":
                    return
                project = s.get(Project, row.project_id)
                if project is None:
                    return
                name, prompt, project_id = project.name, row.prompt, row.project_id
                selection = (row.usage or {}).get("selection") if isinstance(row.usage, dict) else None
                provider, simulated = self._provider_for(selection)
                if not simulated:  # show which provider a build used, even if it fails
                    row.provider = str(getattr(provider, "name", "") or "")[:32] or None
                    row.model = (str(getattr(provider, "model", "") or "")[:100]) or None
                    s.commit()
                base_version = row.base_version
                source_version = row.source_version if row.source_version is not None else base_version
                base = None
                if source_version is not None:
                    source_row = s.scalars(select(AppVersion).where(AppVersion.project_id == project_id,
                                                                    AppVersion.version == source_version,
                                                                    AppVersion.status == "succeeded")).first()
                    if source_row is None or not source_row.files:
                        raise _Failed(f"Version {source_version} is not available")
                    try:
                        base = files_from_json(source_row.files)
                    except AppFileError:
                        raise _Failed(f"Version {source_version} failed validation") from None

            def latest_version() -> int | None:
                # The agent compares this with the version it builds on (source_version). It stays equal while the
                # app's head is still the version that was current at request time.
                head = self._head(project_id)
                return source_version if head == base_version else head

            result = run_app_agent(
                provider, prompt, name=name, simulated=simulated, base=base, base_version=source_version,
                options=self.options(), on_event=lambda e: self._record(version_id, e),
                should_cancel=lambda: self._cancel_requested(version_id), latest_version=latest_version)
            generation = result.generation
            with self.maker() as s:
                row = s.get(AppVersion, version_id, with_for_update=True)
                if row is None or row.status != "running":
                    s.commit()
                    return
                if row.cancel_requested:
                    raise AgentCancelled("cancelled")
                head = s.scalar(select(func.max(AppVersion.version)).where(
                    AppVersion.project_id == project_id, AppVersion.status == "succeeded"))
                if base_version is not None and head is not None and head != base_version:
                    raise _Failed("The app changed while this version was built; nothing was saved. Request it again.")
                row.status, row.files = "succeeded", [f.to_dict() for f in generation.files]
                row.changed_paths, row.deleted_paths = generation.changed, generation.deleted
                row.summary, row.provider, row.model = generation.summary, generation.provider, generation.model[:100]
                row.simulated, row.error = generation.simulated, None
                row.usage = {**(generation.usage or {}), **({"selection": selection} if selection else {})}
                row.requirements, row.plan = list(result.requirements), result.plan
                row.inspection, row.review = list(result.inspection), list(result.review)
                row.improved, row.model_calls = bool(result.improved), int(result.model_calls)
                row.stage, row.progress = STAGES[-1], 100
                row.finished_at = func.now()
                s.commit()
        except _Stop:
            return
        except AgentCancelled:
            self._end(version_id, "cancelled", CANCELLED)
        except (_Failed, GenerationError) as exc:
            self._end(version_id, "failed", str(exc))
        except ProviderError as exc:
            hint = PROVIDER_HINTS.get(exc.kind, "")
            self._end(version_id, "failed", (f"AI provider error ({exc.kind}): {exc}" + (f" {hint}" if hint else ""))[:500])
        except Exception as exc:  # noqa: BLE001 - never leave a build running; never leak details
            log.exception("App Builder version %s crashed", version_id)
            self._end(version_id, "failed", f"Internal error ({type(exc).__name__})")

    def _provider_for(self, selection: Any) -> tuple[LLMProvider, bool]:
        """(provider, simulated) for a version: the selected pool provider, else the server default."""
        if not isinstance(selection, dict) or not selection.get("provider"):
            return self.provider, self.simulated
        if self.pool is None:
            raise _Failed("The selected AI provider is not available on this server. Rebuild with the default provider.")
        try:
            return self.pool.get(str(selection["provider"]), selection.get("model")), False
        except ValueError as exc:  # ProviderUnavailable / paid model blocked: messages never contain keys
            raise _Failed(f"The selected AI provider is not available: {str(exc)[:200]} Rebuild with another provider.") from None

    def _end(self, version_id: uuid.UUID, status: str, message: str) -> None:
        with self.maker() as s:
            row = s.get(AppVersion, version_id, with_for_update=True)
            if row is None or row.status not in ("queued", "running"):
                s.commit()
                return
            # A failure that races with a cancel request still ends as the user asked.
            if status == "failed" and row.cancel_requested:
                status, message = "cancelled", CANCELLED
            last = s.execute(select(AppBuildEvent.kind, AppBuildEvent.data).where(AppBuildEvent.version_id == version_id)
                             .order_by(AppBuildEvent.seq.desc()).limit(1)).first()
            already = last is not None and (last.kind == "stage_failed" or (last.data or {}).get("status") == status)
            if not already:
                self._append_event(s, version_id, row.stage if row.stage in STAGES else STAGES[0],
                                   "stage_failed" if status == "failed" else "message", message[:500],
                                   level="error" if status == "failed" else "warning", simulated=self.simulated)
            row.status, row.error, row.files, row.finished_at = status, message[:1000], None, func.now()
            s.commit()
