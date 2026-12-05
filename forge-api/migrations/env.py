"""Alembic environment.

URL resolution (first match wins):
  1. ``config.attributes["url"]`` — set programmatically (the test suite targets forgeos_test this way)
  2. ``FORGE_DATABASE_URL`` via app Settings (repo-root .env)

Migrations run synchronously with psycopg; the same URL also works for the async runtime engine.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

from app.core.config import Settings
from app.models import Base

config = context.config
target_metadata = Base.metadata


def _url() -> str:
    url = config.attributes.get("url")
    if url:
        return url
    settings = Settings()
    if settings.database_url is None:
        raise RuntimeError("FORGE_DATABASE_URL is not configured (see .env.example / scripts/db_setup.py)")
    return settings.database_url.get_secret_value()


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
