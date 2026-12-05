"""Async SQLAlchemy engine and per-request sessions.

The engine is created in the app lifespan (one per app instance) so it is bound to the running event
loop. Each request gets its own ``AsyncSession``; services commit explicitly, and any exception rolls
the transaction back when the session closes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine


def build_engine(url: str) -> AsyncEngine:
    return create_async_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)


def build_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    maker: async_sessionmaker[AsyncSession] | None = getattr(request.app.state, "sessionmaker", None)
    if maker is None:
        raise HTTPException(status_code=503, detail="Database is not configured")
    async with maker() as session:
        yield session
