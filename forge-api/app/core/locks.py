"""PostgreSQL advisory-lock keys and helpers.

Transaction-scoped advisory locks (``pg_advisory_xact_lock``) serialise short critical sections that
span many rows (quota counts, registration limits, scheduling). They are released automatically at
commit or rollback, so a crashed request can never leave one held.

Lock order (deadlock freedom): row locks are always taken first (project -> run), advisory locks last,
and no code path waits for a row lock while holding an advisory lock, except the scheduler, which
holds ``SCHEDULER`` and then claims a *queued* run row (never one an API transaction holds while it waits
for an advisory lock: those are waiting/failed runs being re-queued, or new runs).
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

# Arbitrary, distinct 64-bit keys ("FORGE" prefix in hex + purpose).
REGISTRATION = 0x464F524745_0001
MEMBER_LOOKUP = 0x464F524745_0002
RUN_ADMISSION = 0x464F524745_0003
SCHEDULER = 0x464F524745_0004


async def advisory_xact_lock(db: AsyncSession, key: int) -> None:
    await db.execute(select(func.pg_advisory_xact_lock(key)))


def advisory_xact_lock_sync(db: Session, key: int) -> None:
    db.execute(select(func.pg_advisory_xact_lock(key)))
