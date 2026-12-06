"""Repository ingestion worker: turns a queued snapshot into stored, read-only file records.

Pipeline per snapshot (all in this process; nothing from the repository is ever executed):
1. Claim a queued snapshot atomically (``queued`` -> ``ingesting``, attempts + 1).
2. Get an installation token for its (still active) GitHub connection.
3. Download the tarball for the snapshot's exact commit SHA, capped at ``ingest_max_archive_bytes``.
4. Parse it in memory with ``parse_archive`` (path, link, size, count and content checks; filtering).
5. In ONE transaction: delete any partial rows from an earlier attempt, insert all files, mark the
   snapshot ``completed`` with its counts. A snapshot is either complete or has no files.

Failures mark the snapshot ``failed`` with a safe message; an editor can retry it. On startup, snapshots
left ``ingesting`` by a previous process are marked failed (interrupted) and queued ones are picked up.
Single API process, like the run dispatcher.
"""

from __future__ import annotations

import dataclasses
import logging
import threading
import uuid
from typing import Any

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.integrations.github import (
    GitHubArchiveTooLarge,
    GitHubAuthError,
    GitHubError,
    GitHubNotFound,
    GitHubProvider,
    GitHubRateLimited,
)
from app.models import ProjectRepository, RepositorySnapshot, SnapshotDirectory, SnapshotFile
from app.services.github_tokens import ConnectionRevoked, InstallationTokens
from app.services.ingestion_archive import IngestionFailed, Limits, parse_archive

log = logging.getLogger("forgeos.ingestion")

def directory_rows(paths) -> set[str]:
    """Every ancestor directory of the given file paths ("a/b/c.txt" -> {"a", "a/b"})."""
    dirs: set[str] = set()
    for path in paths:
        parts = path.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            dirs.add("/".join(parts[:i]))
    return dirs


INTERRUPTED = "Interrupted: the API stopped during ingestion. Retry to ingest this commit again."
_INSERT_BATCH = 500


@dataclasses.dataclass
class IngestionWorker:
    maker: sessionmaker[Session]
    provider: GitHubProvider
    tokens: InstallationTokens
    limits: Limits
    max_archive_bytes: int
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
            self._threads = [threading.Thread(target=self._loop, name=f"forge-ingest-{i}", daemon=True)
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
            stale = list(s.scalars(
                update(RepositorySnapshot).where(RepositorySnapshot.status == "ingesting")
                .values(status="failed", error=INTERRUPTED, finished_at=func.now()).returning(RepositorySnapshot.id)))
            queued = list(s.scalars(select(RepositorySnapshot.id).where(RepositorySnapshot.status == "queued")))
            s.commit()
        if stale:
            log.warning("Ingestion recovery: %d interrupted snapshot(s) marked failed", len(stale))
        return {"interrupted": [str(i) for i in stale], "queued": [str(i) for i in queued]}

    # -- worker loop ------------------------------------------------------------------------------

    def _loop(self) -> None:
        while True:
            with self._cond:
                if self._stopping:
                    return
            try:
                snapshot_id = self._claim()
            except Exception:  # noqa: BLE001 - database briefly unavailable: back off
                log.exception("Could not claim a snapshot")
                snapshot_id = None
            if snapshot_id is None:
                with self._cond:
                    if self._signals == 0 and not self._stopping:
                        self._cond.wait(self.poll_seconds)
                    self._signals = max(0, self._signals - 1)
                continue
            self.process(snapshot_id)

    def _claim(self) -> uuid.UUID | None:
        with self.maker() as s:
            candidate = s.scalar(select(RepositorySnapshot.id).where(RepositorySnapshot.status == "queued")
                                 .order_by(RepositorySnapshot.created_at).limit(1).with_for_update(skip_locked=True))
            if candidate is None:
                s.commit()
                return None
            s.execute(update(RepositorySnapshot).where(RepositorySnapshot.id == candidate)
                      .values(status="ingesting", attempts=RepositorySnapshot.attempts + 1, error=None,
                              started_at=func.now(), finished_at=None))
            s.commit()
            return candidate

    # -- one snapshot -----------------------------------------------------------------------------

    def process(self, snapshot_id: uuid.UUID) -> None:
        try:
            self._ingest(snapshot_id)
        except (IngestionFailed, ConnectionRevoked) as exc:
            self._fail(snapshot_id, str(exc))
        except GitHubArchiveTooLarge:
            self._fail(snapshot_id, f"Repository archive is larger than the {self.max_archive_bytes}-byte limit")
        except GitHubRateLimited:
            self._fail(snapshot_id, "GitHub rate limit reached; retry later")
        except GitHubNotFound:
            self._fail(snapshot_id, "The repository or commit is no longer accessible to this GitHub connection")
        except GitHubAuthError:
            self._fail(snapshot_id, "GitHub refused access during ingestion; reconnect GitHub, then retry")
        except GitHubError:
            self._fail(snapshot_id, "GitHub was unavailable during ingestion; retry later")
        except Exception as exc:  # noqa: BLE001 - never leave a snapshot stuck in 'ingesting'
            log.exception("Ingestion of snapshot %s crashed", snapshot_id)
            self._fail(snapshot_id, f"Internal error: {type(exc).__name__}")

    def _ingest(self, snapshot_id: uuid.UUID) -> None:
        with self.maker() as s:
            row = s.execute(select(RepositorySnapshot.commit_sha, ProjectRepository.owner, ProjectRepository.name,
                                   ProjectRepository.connection_id)
                            .join(ProjectRepository, ProjectRepository.id == RepositorySnapshot.project_repository_id)
                            .where(RepositorySnapshot.id == snapshot_id)).first()
            if row is None:
                return  # deleted (project removed) meanwhile
            sha, owner, name, connection_id = row
            if connection_id is None:
                raise ConnectionRevoked("The GitHub connection for this repository was removed; reconnect GitHub")
            token = self.tokens.get_sync(s, connection_id)
        try:
            archive = self.provider.download_tarball(token, f"{owner}/{name}", sha, max_bytes=self.max_archive_bytes)
        except GitHubAuthError as exc:
            if exc.http_status != 401:
                raise
            # Cached token rejected early (e.g. revoked): drop it, mint a fresh one, retry once.
            with self.maker() as s:
                self.tokens.forget_sync(s, connection_id)
                token = self.tokens.get_sync(s, connection_id)
            archive = self.provider.download_tarball(token, f"{owner}/{name}", sha, max_bytes=self.max_archive_bytes)
        del token
        result = parse_archive(archive, self.limits)
        rows: list[dict[str, Any]] = [
            {"snapshot_id": snapshot_id, "path": f.path, "parent": f.path.rpartition("/")[0], "size": f.size,
             "sha256": f.sha256, "content_status": f.content_status, "content": f.content}
            for f in result.files
        ]
        directories = sorted(directory_rows(f.path for f in result.files))
        dir_rows = [{"snapshot_id": snapshot_id, "path": d, "parent": d.rpartition("/")[0]} for d in directories]
        with self.maker() as s:
            still_ours = s.scalar(select(RepositorySnapshot.status).where(RepositorySnapshot.id == snapshot_id)
                                  .with_for_update())
            if still_ours != "ingesting":
                return
            s.execute(delete(SnapshotFile).where(SnapshotFile.snapshot_id == snapshot_id))
            s.execute(delete(SnapshotDirectory).where(SnapshotDirectory.snapshot_id == snapshot_id))
            for i in range(0, len(rows), _INSERT_BATCH):
                s.execute(insert(SnapshotFile), rows[i:i + _INSERT_BATCH])
            for i in range(0, len(dir_rows), _INSERT_BATCH):
                s.execute(insert(SnapshotDirectory), dir_rows[i:i + _INSERT_BATCH])
            s.execute(update(RepositorySnapshot).where(RepositorySnapshot.id == snapshot_id).values(
                status="completed", error=None, finished_at=func.now(), file_count=len(rows),
                stored_bytes=result.stored_bytes, archive_bytes=len(archive), skipped=dict(result.skipped)))
            s.commit()

    def _fail(self, snapshot_id: uuid.UUID, message: str) -> None:
        try:
            with self.maker() as s:
                s.execute(delete(SnapshotFile).where(SnapshotFile.snapshot_id == snapshot_id))
                s.execute(delete(SnapshotDirectory).where(SnapshotDirectory.snapshot_id == snapshot_id))
                s.execute(update(RepositorySnapshot).where(RepositorySnapshot.id == snapshot_id)
                          .values(status="failed", error=message[:1000], finished_at=func.now()))
                s.commit()
        except Exception:  # noqa: BLE001 - DB unreachable: startup recovery will mark it interrupted
            log.exception("Could not record failure of snapshot %s", snapshot_id)
