"""Migration consistency on forgeos_test: models match migrations, and every revision round-trips.

The ``test_db_url`` fixture enforces the ``_test`` database-name guard and upgrades to head first.
The round-trip test drops every table, so it must not run while another process uses forgeos_test.
It always restores the schema to head before finishing.
"""

from __future__ import annotations

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, pool, text

from app.core.config import REPO_ROOT
from app.models import Base

PHASE2_TABLES = {"users", "user_sessions", "workspaces", "workspace_members", "projects", "audit_logs"}
PHASE3_TABLES = {"workflow_runs", "step_runs", "run_events", "approvals"}
PHASE4_TABLES = {"github_oauth_states", "github_connections", "github_installation_tokens", "project_repositories",
                 "repository_snapshots", "snapshot_files"}
#: Columns added by 0003 (step input snapshots, run retry metadata).
REV3_COLUMNS = {("step_runs", "input"), ("workflow_runs", "retry_count"), ("workflow_runs", "last_retried_at")}
#: Composite indexes added by 0004 (run-history paging, event polling).
REV4_INDEXES = {("workflow_runs", "ix_workflow_runs_project_id_created_at_id"), ("run_events", "ix_run_events_run_id_id")}


def _config(url: str) -> Config:
    cfg = Config(str(REPO_ROOT / "forge-api" / "alembic.ini"))
    cfg.attributes["url"] = url
    return cfg


def _tables(url: str) -> set[str]:
    engine = create_engine(url, poolclass=pool.NullPool)
    try:
        return set(inspect(engine).get_table_names()) - {"alembic_version"}
    finally:
        engine.dispose()


def _rev3_columns(url: str) -> set[tuple[str, str]]:
    engine = create_engine(url, poolclass=pool.NullPool)
    try:
        insp = inspect(engine)
        return {(t, c) for t, c in REV3_COLUMNS if c in {col["name"] for col in insp.get_columns(t)}}
    finally:
        engine.dispose()


def _rev4_indexes(url: str) -> set[tuple[str, str]]:
    engine = create_engine(url, poolclass=pool.NullPool)
    try:
        insp = inspect(engine)
        return {(t, i) for t, i in REV4_INDEXES if i in {ix["name"] for ix in insp.get_indexes(t)}}
    finally:
        engine.dispose()


def test_single_linear_head(test_db_url: str) -> None:
    script = ScriptDirectory.from_config(_config(test_db_url))
    assert len(script.get_heads()) == 1, "migrations have diverged into multiple heads"


def test_models_match_migrations_at_head(test_db_url: str) -> None:
    engine = create_engine(test_db_url, poolclass=pool.NullPool)
    try:
        with engine.connect() as conn:
            diffs = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    finally:
        engine.dispose()
    assert diffs == [], f"models and migrations disagree: {diffs}"


def _scalar(url: str, sql: str, **params):
    engine = create_engine(url, poolclass=pool.NullPool)
    try:
        with engine.begin() as conn:
            return conn.execute(text(sql), params).scalar()
    finally:
        engine.dispose()


def test_0006_is_additive_and_downgrade_keeps_existing_data(test_db_url: str) -> None:
    cfg = _config(test_db_url)
    marker = "migration-0006-marker@example.com"
    try:
        _scalar(test_db_url, "INSERT INTO users (id, email, display_name, password_hash) "
                             "VALUES (gen_random_uuid(), :e, 'Marker', 'x') RETURNING id", e=marker)
        assert PHASE4_TABLES <= _tables(test_db_url)
        command.downgrade(cfg, "0005")
        assert _tables(test_db_url) == PHASE2_TABLES | PHASE3_TABLES  # exactly the Phase 4 tables removed
        assert _scalar(test_db_url, "SELECT count(*) FROM users WHERE email = :e", e=marker) == 1
        command.upgrade(cfg, "0006")
        assert _tables(test_db_url) == PHASE2_TABLES | PHASE3_TABLES | PHASE4_TABLES
        assert _scalar(test_db_url, "SELECT count(*) FROM users WHERE email = :e", e=marker) == 1
    finally:
        command.upgrade(cfg, "head")
        _scalar(test_db_url, "DELETE FROM users WHERE email = :e RETURNING 1", e=marker)


def test_every_revision_downgrades_and_upgrades(test_db_url: str) -> None:
    cfg = _config(test_db_url)
    try:
        assert _rev4_indexes(test_db_url) == REV4_INDEXES
        command.downgrade(cfg, "0003")
        assert _rev4_indexes(test_db_url) == set() and _rev3_columns(test_db_url) == REV3_COLUMNS
        command.downgrade(cfg, "0002")
        assert _tables(test_db_url) == PHASE2_TABLES | PHASE3_TABLES and _rev3_columns(test_db_url) == set()
        command.downgrade(cfg, "0001")
        assert _tables(test_db_url) == PHASE2_TABLES  # 0002 removes only the run tables
        command.downgrade(cfg, "base")
        assert _tables(test_db_url) == set()
        command.upgrade(cfg, "0001")
        assert _tables(test_db_url) == PHASE2_TABLES
        command.upgrade(cfg, "0002")
        assert _tables(test_db_url) == PHASE2_TABLES | PHASE3_TABLES and _rev3_columns(test_db_url) == set()
        command.upgrade(cfg, "head")
        assert _tables(test_db_url) == PHASE2_TABLES | PHASE3_TABLES | PHASE4_TABLES
        assert _rev3_columns(test_db_url) == REV3_COLUMNS and _rev4_indexes(test_db_url) == REV4_INDEXES
    finally:
        command.upgrade(cfg, "head")  # never leave forgeos_test below head for later tests
