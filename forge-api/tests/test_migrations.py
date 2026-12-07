"""Migration consistency on forgeos_test: models match migrations, and every revision round-trips.

The ``test_db_url`` fixture enforces the ``_test`` database-name guard and upgrades to head first.
The round-trip test drops every table, so it must not run while another process uses forgeos_test.
It always restores the schema to head before finishing.
"""

from __future__ import annotations

import pytest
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
PHASE42_TABLES = {"snapshot_directories", "github_webhook_deliveries"}
PHASE5_TABLES = {"repository_analyses", "analysis_findings", "analysis_evidence"}
PHASE6_TABLES = {"engineering_tasks", "engineering_jobs", "engineering_task_events", "task_plan_versions",
                 "task_requirements", "implementation_steps", "proposed_patches", "patch_files",
                 "patch_review_findings", "patch_validation_results", "approval_records"}
PHASE7_TABLES = {"execution_environments", "execution_policies", "working_copies", "working_copy_files",
                 "patch_applications", "applied_files", "rollback_records", "execution_jobs", "execution_logs"}
APPBUILDER_TABLES = {"app_versions"}
#: Tables added by 0012 (agent build events, preview lifecycle) and the columns it adds to app_versions.
APPBUILDER2_TABLES = {"app_build_events", "app_previews"}
APPBUILDER2_COLUMNS = {"source_version", "stage", "progress", "requirements", "plan", "inspection", "review",
                       "improved", "model_calls", "cancel_requested"}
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


def test_0006_is_additive_and_downgrade_keeps_existing_data(test_db_url: str, clean_db) -> None:
    cfg = _config(test_db_url)
    marker = "migration-0006-marker@example.com"
    try:
        _scalar(test_db_url, "INSERT INTO users (id, email, display_name, password_hash) "
                             "VALUES (gen_random_uuid(), :e, 'Marker', 'x') RETURNING id", e=marker)
        assert PHASE4_TABLES | PHASE42_TABLES | PHASE5_TABLES | PHASE6_TABLES | PHASE7_TABLES <= _tables(test_db_url)
        command.downgrade(cfg, "0005")
        assert _tables(test_db_url) == PHASE2_TABLES | PHASE3_TABLES  # exactly the Phase 4 tables removed
        assert _scalar(test_db_url, "SELECT count(*) FROM users WHERE email = :e", e=marker) == 1
        command.upgrade(cfg, "0006")
        assert _tables(test_db_url) == PHASE2_TABLES | PHASE3_TABLES | PHASE4_TABLES
        assert _scalar(test_db_url, "SELECT count(*) FROM users WHERE email = :e", e=marker) == 1
    finally:
        command.upgrade(cfg, "head")
        _scalar(test_db_url, "DELETE FROM users WHERE email = :e RETURNING 1", e=marker)


def test_every_revision_downgrades_and_upgrades(test_db_url: str, clean_db) -> None:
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
        assert _tables(test_db_url) == (PHASE2_TABLES | PHASE3_TABLES | PHASE4_TABLES | PHASE42_TABLES | PHASE5_TABLES
                                        | PHASE6_TABLES | PHASE7_TABLES | APPBUILDER_TABLES | APPBUILDER2_TABLES)
        assert _rev3_columns(test_db_url) == REV3_COLUMNS and _rev4_indexes(test_db_url) == REV4_INDEXES
    finally:
        command.upgrade(cfg, "head")  # never leave forgeos_test below head for later tests


def _exec(url: str, sql: str) -> None:
    engine = create_engine(url, poolclass=pool.NullPool)
    try:
        with engine.begin() as conn:
            conn.execute(text(sql))
    finally:
        engine.dispose()


def _seed_0006_snapshot(url: str) -> None:
    """Rows shaped like 0006 data: one project, one linked repository, one snapshot with nested files."""
    for sql in (
        "INSERT INTO users (id, email, display_name, password_hash) VALUES ('00000000-0000-0000-0000-000000000001', "
        "'mig7@example.com', 'M', 'x')",
        "INSERT INTO workspaces (id, name, owner_id) VALUES ('00000000-0000-0000-0000-000000000002', 'W', "
        "'00000000-0000-0000-0000-000000000001')",
        "INSERT INTO projects (id, workspace_id, name) VALUES ('00000000-0000-0000-0000-000000000003', "
        "'00000000-0000-0000-0000-000000000002', 'P')",
        "INSERT INTO project_repositories (id, project_id, github_repository_id, owner, name, default_branch, private, "
        "html_url) VALUES ('00000000-0000-0000-0000-000000000004', '00000000-0000-0000-0000-000000000003', 1, 'o', 'r', "
        "'main', false, '')",
        "INSERT INTO repository_snapshots (id, project_repository_id, branch, commit_sha, status) VALUES "
        "('00000000-0000-0000-0000-000000000005', '00000000-0000-0000-0000-000000000004', 'main', repeat('a', 40), 'completed')",
        "INSERT INTO snapshot_files (snapshot_id, path, size, sha256, content_status) VALUES "
        "('00000000-0000-0000-0000-000000000005', 'README.md', 1, repeat('0', 64), 'stored'), "
        "('00000000-0000-0000-0000-000000000005', 'a/b/c.txt', 1, repeat('0', 64), 'stored'), "
        "('00000000-0000-0000-0000-000000000005', 'a/d.txt', 1, repeat('0', 64), 'stored')",
    ):
        _exec(url, sql)


def test_0007_backfills_parents_and_directories(test_db_url: str, clean_db) -> None:
    cfg = _config(test_db_url)
    try:
        command.downgrade(cfg, "0006")
        _seed_0006_snapshot(test_db_url)
        command.upgrade(cfg, "0007")
        engine = create_engine(test_db_url, poolclass=pool.NullPool)
        try:
            with engine.connect() as conn:
                parents = dict(conn.execute(text("SELECT path, parent FROM snapshot_files")).all())
                dirs = dict(conn.execute(text("SELECT path, parent FROM snapshot_directories")).all())
        finally:
            engine.dispose()
        assert parents == {"README.md": "", "a/b/c.txt": "a/b", "a/d.txt": "a"}
        assert dirs == {"a": "", "a/b": "a"}
    finally:
        command.upgrade(cfg, "head")


def test_0007_downgrade_refuses_to_destroy_link_history(test_db_url: str, clean_db) -> None:
    cfg = _config(test_db_url)
    try:
        _seed_0006_snapshot(test_db_url)
        _scalar(test_db_url, "UPDATE project_repositories SET unlinked_at = now() RETURNING 1")
        _scalar(test_db_url, "INSERT INTO project_repositories (project_id, id, github_repository_id, owner, name, "
                             "default_branch, private, html_url) VALUES ('00000000-0000-0000-0000-000000000003', "
                             "gen_random_uuid(), 2, 'o', 'r2', 'main', false, '') RETURNING 1")
        import pytest
        with pytest.raises(RuntimeError, match="link history"):
            command.downgrade(cfg, "0006")
        assert _scalar(test_db_url, "SELECT count(*) FROM project_repositories") == 2  # nothing deleted
    finally:
        command.upgrade(cfg, "head")


def test_0008_is_additive(test_db_url: str, clean_db) -> None:
    cfg = _config(test_db_url)
    try:
        assert PHASE5_TABLES <= _tables(test_db_url)
        command.downgrade(cfg, "0007")
        assert _tables(test_db_url) == PHASE2_TABLES | PHASE3_TABLES | PHASE4_TABLES | PHASE42_TABLES
        command.upgrade(cfg, "0008")
        assert PHASE5_TABLES <= _tables(test_db_url)
    finally:
        command.upgrade(cfg, "head")


def test_0009_is_additive_and_downgrade_keeps_existing_data(test_db_url: str, clean_db) -> None:
    cfg = _config(test_db_url)
    marker = "migration-0009-marker@example.com"
    try:
        _scalar(test_db_url, "INSERT INTO users (id, email, display_name, password_hash) "
                             "VALUES (gen_random_uuid(), :e, 'Marker', 'x') RETURNING id", e=marker)
        assert PHASE6_TABLES <= _tables(test_db_url)
        command.downgrade(cfg, "0008")
        assert _tables(test_db_url) == PHASE2_TABLES | PHASE3_TABLES | PHASE4_TABLES | PHASE42_TABLES | PHASE5_TABLES
        assert not PHASE7_TABLES & _tables(test_db_url)
        assert _scalar(test_db_url, "SELECT count(*) FROM users WHERE email = :e", e=marker) == 1
        command.upgrade(cfg, "0009")
        assert PHASE6_TABLES <= _tables(test_db_url)
        # The database itself refuses a validation result claiming code was executed.
        with pytest.raises(Exception, match="never_executed"):
            _scalar(test_db_url, "INSERT INTO patch_validation_results (patch_id, position, kind, status, summary, details, executed_code) "
                                 "VALUES (gen_random_uuid(), 0, 'x', 'passed', '', '{}', true) RETURNING id")
    finally:
        command.upgrade(cfg, "head")
        _scalar(test_db_url, "DELETE FROM users WHERE email = :e RETURNING 1", e=marker)


def test_0010_is_additive_and_constrains_network_installs_and_execution(test_db_url: str, clean_db) -> None:
    cfg = _config(test_db_url)
    marker = "migration-0010-marker@example.com"
    try:
        _scalar(test_db_url, "INSERT INTO users (id, email, display_name, password_hash) "
                             "VALUES (gen_random_uuid(), :e, 'Marker', 'x') RETURNING id", e=marker)
        assert PHASE7_TABLES <= _tables(test_db_url)
        command.downgrade(cfg, "0009")
        assert not PHASE7_TABLES & _tables(test_db_url) and PHASE6_TABLES <= _tables(test_db_url)
        assert _scalar(test_db_url, "SELECT count(*) FROM users WHERE email = :e", e=marker) == 1
        command.upgrade(cfg, "0010")
        for sql, constraint in (
            ("INSERT INTO execution_policies (id, project_id, version, policy, network, dependency_install) "
             "VALUES (gen_random_uuid(), gen_random_uuid(), 1, '{}', 'internet', false) RETURNING 1", "network_disabled"),
            ("INSERT INTO execution_policies (id, project_id, version, policy, network, dependency_install) "
             "VALUES (gen_random_uuid(), gen_random_uuid(), 1, '{}', 'none', true) RETURNING 1", "dependency_install_disabled"),
            ("INSERT INTO execution_jobs (id, task_id, project_id, workspace_id, working_copy_id, kind, status, policy, "
             "timeout_s, cancel_requested, executed_code, resource_usage, log_bytes, attempts) VALUES (gen_random_uuid(), "
             "gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), 'apply', 'queued', '{}', 60, false, "
             "true, '{}', 0, 0) RETURNING 1", "only_tests_execute"),
        ):
            with pytest.raises(Exception, match=constraint):
                _scalar(test_db_url, sql)
    finally:
        command.upgrade(cfg, "head")
        _scalar(test_db_url, "DELETE FROM users WHERE email = :e RETURNING 1", e=marker)


def test_0011_is_additive_and_downgrade_keeps_existing_data(test_db_url: str, clean_db) -> None:
    cfg = _config(test_db_url)
    marker = "migration-0011-marker@example.com"
    try:
        _scalar(test_db_url, "INSERT INTO users (id, email, display_name, password_hash) "
                             "VALUES (gen_random_uuid(), :e, 'Marker', 'x') RETURNING id", e=marker)
        assert APPBUILDER_TABLES <= _tables(test_db_url)
        command.downgrade(cfg, "0010")
        assert not APPBUILDER_TABLES & _tables(test_db_url) and PHASE7_TABLES <= _tables(test_db_url)
        assert _scalar(test_db_url, "SELECT count(*) FROM users WHERE email = :e", e=marker) == 1
        command.upgrade(cfg, "0011")
        assert APPBUILDER_TABLES <= _tables(test_db_url)
    finally:
        command.upgrade(cfg, "head")
        _scalar(test_db_url, "DELETE FROM users WHERE email = :e RETURNING 1", e=marker)


def _columns(url: str, table: str) -> set[str]:
    engine = create_engine(url, poolclass=pool.NullPool)
    try:
        return {c["name"] for c in inspect(engine).get_columns(table)}
    finally:
        engine.dispose()


def test_0012_is_additive_and_downgrade_keeps_versions(test_db_url: str, clean_db) -> None:
    """0012 adds columns with defaults and two tables; downgrade keeps every version row (cancelled -> failed)."""
    cfg = _config(test_db_url)
    marker = "migration-0012-marker@example.com"
    try:
        command.downgrade(cfg, "0011")
        assert not APPBUILDER2_TABLES & _tables(test_db_url) and APPBUILDER_TABLES <= _tables(test_db_url)
        assert not APPBUILDER2_COLUMNS & _columns(test_db_url, "app_versions")
        uid = _scalar(test_db_url, "INSERT INTO users (id, email, display_name, password_hash) "
                                   "VALUES (gen_random_uuid(), :e, 'Marker', 'x') RETURNING id", e=marker)
        wid = _scalar(test_db_url, "INSERT INTO workspaces (id, name, description, owner_id) "
                                   "VALUES (gen_random_uuid(), 'migration-0012-marker', '', :u) RETURNING id", u=uid)
        pid = _scalar(test_db_url, "INSERT INTO projects (id, workspace_id, name, description, status, created_by) "
                                   "VALUES (gen_random_uuid(), :w, 'M', '', 'active', :u) RETURNING id", w=wid, u=uid)
        _scalar(test_db_url, "INSERT INTO app_versions (id, project_id, version, kind, status, stack, prompt) "
                             "VALUES (gen_random_uuid(), :p, 1, 'generate', 'succeeded', 's', 'old row') RETURNING 1",
                p=pid)
        command.upgrade(cfg, "0012")
        assert APPBUILDER2_TABLES <= _tables(test_db_url)
        assert APPBUILDER2_COLUMNS <= _columns(test_db_url, "app_versions")
        # The pre-existing row got the defaults and is untouched otherwise.
        assert _scalar(test_db_url, "SELECT count(*) FROM app_versions WHERE project_id = :p AND status = 'succeeded' "
                                    "AND progress = 0 AND model_calls = 0 AND NOT improved AND NOT cancel_requested "
                                    "AND requirements = '[]'::jsonb AND plan IS NULL AND stage IS NULL "
                                    "AND source_version IS NULL", p=pid) == 1
        _scalar(test_db_url, "INSERT INTO app_versions (id, project_id, version, kind, status, stack, prompt) "
                             "VALUES (gen_random_uuid(), :p, 2, 'modify', 'cancelled', 's', 'x') RETURNING 1", p=pid)
        with pytest.raises(Exception):
            _scalar(test_db_url, "UPDATE app_versions SET progress = 101 WHERE project_id = :p RETURNING 1", p=pid)
        command.downgrade(cfg, "0011")
        assert not APPBUILDER2_TABLES & _tables(test_db_url)
        assert _scalar(test_db_url, "SELECT count(*) FROM app_versions WHERE project_id = :p", p=pid) == 2
        assert _scalar(test_db_url, "SELECT error FROM app_versions WHERE project_id = :p AND version = 2", p=pid)             == "Cancelled"
        assert _scalar(test_db_url, "SELECT status FROM app_versions WHERE project_id = :p AND version = 2", p=pid)             == "failed"
        assert _scalar(test_db_url, "SELECT count(*) FROM users WHERE email = :e", e=marker) == 1
    finally:
        command.upgrade(cfg, "head")
        _scalar(test_db_url, "DELETE FROM workspaces WHERE name = 'migration-0012-marker' RETURNING 1")
        _scalar(test_db_url, "DELETE FROM users WHERE email = :e RETURNING 1", e=marker)
