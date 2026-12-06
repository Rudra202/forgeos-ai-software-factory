"""Apply the working-copy and execution-log retention policy (dry run by default).

    python -m uv run python scripts/working_copy_retention.py                       # dry run
    python -m uv run python scripts/working_copy_retention.py --apply --confirm-database forgeos

Policy: FORGE_WORKING_COPY_RETENTION_DAYS (0 = disabled, the default) discards abandoned working copies (active, no
running job, unchanged for N days): their overlay rows are deleted, history is kept, snapshots are never touched.
FORGE_EXECUTION_LOG_RETENTION_DAYS (default 30) deletes log lines of jobs finished longer ago; job records stay.
``--days`` / ``--log-days`` override. Changing anything requires ``--apply`` plus ``--confirm-database`` equal to the
connected database, PostgreSQL 19 and the ``forgeos_app`` role. Credentials are never printed.
See docs/execution-operations.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "forge-api"))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.services import working_copy_retention as retention  # noqa: E402

EXPECTED_ROLE = "forgeos_app"
EXPECTED_MAJOR = "19"


def run(settings: Settings, argv: list[str] | None = None, *, out=print) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, default=None, help="Override FORGE_WORKING_COPY_RETENTION_DAYS")
    parser.add_argument("--log-days", type=int, default=None, help="Override FORGE_EXECUTION_LOG_RETENTION_DAYS")
    parser.add_argument("--apply", action="store_true", help="Actually discard/delete (default: dry run)")
    parser.add_argument("--confirm-database", default=None, help="Required with --apply: the target database name")
    args = parser.parse_args(argv)
    days = settings.working_copy_retention_days if args.days is None else args.days
    log_days = settings.execution_log_retention_days if args.log_days is None else args.log_days
    if days < 0 or log_days < 0:
        out("days and log-days must not be negative")
        return 2
    if settings.database_url is None:
        out("FORGE_DATABASE_URL is not set")
        return 2
    engine = create_engine(settings.database_url.get_secret_value())
    try:
        with Session(engine) as s:
            db, role, version = s.execute(text("SELECT current_database(), current_user, "
                                               "current_setting('server_version')")).one()
            out(f"Target: database={db} role={role} PostgreSQL {version}")
            out(f"Policy: discard working copies unchanged for {days} day(s)" + ("" if days else " -> DISABLED")
                + f"; delete execution logs of jobs finished over {log_days} day(s) ago" + ("" if log_days else " -> DISABLED"))
            candidates = retention.plan(s, days=days)
            for c in candidates:
                out(f"  {'DISCARD' if args.apply else 'would discard'} working copy {c.working_copy_id} (task {c.task_id}) "
                    f"updated {c.updated_at:%Y-%m-%d} overlay files={c.files}")
            out(f"{len(candidates)} working cop{'y' if len(candidates) == 1 else 'ies'} selected.")
            if not args.apply:
                out("Dry run: nothing was changed. Re-run with --apply --confirm-database <name>.")
                return 0
            if args.confirm_database != db:
                out("Refusing: --confirm-database does not match the connected database.")
                return 3
            if role != EXPECTED_ROLE or not str(version).startswith(EXPECTED_MAJOR):
                out(f"Refusing: expected role {EXPECTED_ROLE} on PostgreSQL {EXPECTED_MAJOR}.")
                return 3
            discarded = retention.apply(s, candidates, days=days)
            pruned = retention.prune_logs(s, log_days=log_days)
            out(f"Discarded {discarded} working cop{'y' if discarded == 1 else 'ies'} (audited); deleted {pruned} log line(s).")
            return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(run(Settings(), sys.argv[1:]))
