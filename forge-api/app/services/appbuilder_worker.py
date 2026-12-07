"""App Builder worker: turns queued ``app_versions`` rows into generated file sets.

Same pattern as the other workers (database queue, ``FOR UPDATE SKIP LOCKED`` claim, startup recovery, threads in
the single API process). For each queued version it calls ``forge_control.appbuilder.generate_app`` with the
configured provider (or the labelled demo template when the provider is simulated), validates the result, and stores
the complete file set in one transaction. The worker only talks to the model and the database: it never writes
generated files to disk and never executes them.

User-facing errors are the safe messages of ``GenerationError``/``ProviderError``; anything else is generic.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import uuid

from forge_control.appbuilder import AppFileError, GenerationError, files_from_json, generate_app
from forge_control.providers import LLMProvider, ProviderError
from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.models import AppVersion, Project

log = logging.getLogger("forgeos.appbuilder")

INTERRUPTED = "Interrupted: the API stopped while this version was being built. Request it again."


class _Failed(Exception):
    pass


@dataclasses.dataclass
class AppBuilderWorker:
    maker: sessionmaker[Session]
    provider: LLMProvider
    simulated: bool
    max_tokens: int = 16_000
    timeout_s: float = 300.0
    workers: int = 1
    poll_seconds: float = 2.0
    _threads: list[threading.Thread] = dataclasses.field(default_factory=list)
    _cond: threading.Condition = dataclasses.field(default_factory=threading.Condition)
    _signals: int = 0
    _stopping: bool = False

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

    def recover(self) -> dict[str, list[str]]:
        with self.maker() as s:
            stale = list(s.scalars(update(AppVersion).where(AppVersion.status == "running")
                                   .values(status="failed", error=INTERRUPTED, finished_at=func.now())
                                   .returning(AppVersion.id)))
            queued = list(s.scalars(select(AppVersion.id).where(AppVersion.status == "queued")))
            s.commit()
        if stale:
            log.warning("App Builder recovery: %d interrupted build(s) marked failed", len(stale))
        return {"interrupted": [str(i) for i in stale], "queued": [str(i) for i in queued]}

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
                          .values(status="running", started_at=func.now()))
            s.commit()
            return candidate

    def process(self, version_id: uuid.UUID) -> None:
        try:
            with self.maker() as s:
                row = s.get(AppVersion, version_id)
                if row is None or row.status != "running":
                    return
                project = s.get(Project, row.project_id)
                if project is None:
                    return
                name, prompt, base_version, project_id = project.name, row.prompt, row.base_version, row.project_id
                base = None
                if base_version is not None:
                    base_row = s.scalars(select(AppVersion).where(AppVersion.project_id == project_id,
                                                                  AppVersion.version == base_version,
                                                                  AppVersion.status == "succeeded")).first()
                    if base_row is None or not base_row.files:
                        raise _Failed(f"Base version {base_version} is not available")
                    try:
                        base = files_from_json(base_row.files)
                    except AppFileError:
                        raise _Failed(f"Base version {base_version} failed validation") from None
            result = generate_app(self.provider, prompt, name=name, simulated=self.simulated, base=base,
                                  base_version=base_version, max_tokens=self.max_tokens, timeout_s=self.timeout_s)
            with self.maker() as s:
                row = s.get(AppVersion, version_id, with_for_update=True)
                if row is None or row.status != "running":
                    s.commit()
                    return
                newer = s.scalar(select(func.max(AppVersion.version)).where(
                    AppVersion.project_id == project_id, AppVersion.status == "succeeded"))
                if base_version is not None and newer is not None and newer != base_version:
                    raise _Failed("The app changed while this version was built; nothing was saved. Request it again.")
                row.status, row.files = "succeeded", [f.to_dict() for f in result.files]
                row.changed_paths, row.deleted_paths = result.changed, result.deleted
                row.summary, row.provider, row.model = result.summary, result.provider, result.model[:100]
                row.simulated, row.usage, row.error = result.simulated, result.usage, None
                row.finished_at = func.now()
                s.commit()
        except (_Failed, GenerationError) as exc:
            self._fail(version_id, str(exc))
        except ProviderError as exc:
            self._fail(version_id, f"AI provider error ({exc.kind}): {exc}"[:500])
        except Exception as exc:  # noqa: BLE001 - never leave a build running; never leak details
            log.exception("App Builder version %s crashed", version_id)
            self._fail(version_id, f"Internal error ({type(exc).__name__})")

    def _fail(self, version_id: uuid.UUID, message: str) -> None:
        with self.maker() as s:
            s.execute(update(AppVersion).where(AppVersion.id == version_id, AppVersion.status.in_(("queued", "running")))
                      .values(status="failed", error=message[:1000], files=None, finished_at=func.now()))
            s.commit()
