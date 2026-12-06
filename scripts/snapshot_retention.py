"""Apply the snapshot retention policy (dry run by default).

    python -m uv run python scripts/snapshot_retention.py                       # dry run: list what would go
    python -m uv run python scripts/snapshot_retention.py --apply --confirm-database forgeos

The policy comes from FORGE_SNAPSHOT_RETENTION_KEEP / FORGE_SNAPSHOT_RETENTION_MIN_AGE_DAYS (``--keep`` and
``--min-age-days`` override them). KEEP=0 (the default) disables retention: nothing is deleted. Deleting
requires ``--apply`` and ``--confirm-database`` equal to the name of the database actually connected to,
and the server must be PostgreSQL 19 with the ``forgeos_app`` role. Credentials are never printed.
See docs/github-integration.md#snapshot-retention.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "forge-api"))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.services import snapshot_retention as retention  # noqa: E402

EXPECTED_ROLE = "forgeos_app"
EXPECTED_MAJOR = "19"


def run(settings: Settings, argv: list[str] | None = None, *, out=print) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keep", type=int, default=None, help="Override FORGE_SNAPSHOT_RETENTION_KEEP")
    parser.add_argument("--min-age-days", type=int, default=None, help="Override FORGE_SNAPSHOT_RETENTION_MIN_AGE_DAYS")
    parser.add_argument("--apply", action="store_true", help="Actually delete (default: dry run)")
    parser.add_argument("--confirm-database", default=None, help="Required with --apply: the target database name")
    args = parser.parse_args(argv)
    keep = settings.snapshot_retention_keep if args.keep is None else args.keep
    min_age = settings.snapshot_retention_min_age_days if args.min_age_days is None else args.min_age_days
    if keep < 0 or min_age < 0:
        out("keep and min-age-days must not be negative")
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
            out(f"Policy: keep newest {keep} completed and {keep} failed snapshots per repository link; "
                f"never anything younger than {min_age} days" + ("" if keep else " -> retention DISABLED"))
            candidates = retention.plan(s, keep=keep, min_age_days=min_age)
            for c in candidates:
                out(f"  {'DELETE' if args.apply else 'would delete'} {c.snapshot_id} {c.repository}@{c.commit_sha[:7]} "
                    f"{c.status} created {c.created_at:%Y-%m-%d} files={c.file_count}")
            out(f"{len(candidates)} snapshot(s) selected.")
            if not args.apply:
                out("Dry run: nothing was deleted. Re-run with --apply --confirm-database <name> to delete.")
                return 0
            if args.confirm_database != db:
                out("Refusing to delete: --confirm-database does not match the connected database.")
                return 3
            if role != EXPECTED_ROLE or not str(version).startswith(EXPECTED_MAJOR):
                out(f"Refusing to delete: expected role {EXPECTED_ROLE} on PostgreSQL {EXPECTED_MAJOR}.")
                return 3
            deleted = retention.apply(s, candidates, keep=keep, min_age_days=min_age)
            out(f"Deleted {deleted} snapshot(s); each is recorded in the audit log.")
            return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(run(Settings(), sys.argv[1:]))
