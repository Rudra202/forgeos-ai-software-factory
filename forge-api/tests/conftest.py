"""Test fixtures for forge-api.

Database tests run against FORGE_TEST_DATABASE_URL (from the environment or repo-root .env). If it is
not configured the DB tests FAIL rather than skip, so a missing database can never make security tests
silently disappear. A guard refuses any database whose name does not end in ``_test``.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Iterator
from urllib.parse import urlsplit

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.core.config import REPO_ROOT, Settings
from app.main import create_app

if sys.platform == "win32":
    # psycopg async needs a selector loop; TestClient/anyio create loops via the default policy.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from api_helpers import CSRF, register

TABLES = ("app_previews, app_build_events, app_versions, execution_logs, execution_jobs, rollback_records, applied_files, working_copy_files, patch_applications, "
          "working_copies, execution_policies, execution_environments, approval_records, patch_validation_results, patch_review_findings, patch_files, proposed_patches, "
          "implementation_steps, task_requirements, task_plan_versions, engineering_jobs, engineering_task_events, "
          "engineering_tasks, analysis_evidence, analysis_findings, repository_analyses, github_webhook_deliveries, snapshot_directories, snapshot_files, repository_snapshots, project_repositories, github_installation_tokens, "
          "github_connections, github_oauth_states, approvals, run_events, step_runs, workflow_runs, audit_logs, "
          "projects, workspace_members, workspaces, user_sessions, users")


def _test_db_url() -> str:
    url = Settings().test_database_url
    if url is None:
        pytest.fail("FORGE_TEST_DATABASE_URL is not configured; run scripts/db_setup.py", pytrace=False)
    value = url.get_secret_value()
    db_name = urlsplit(value).path.lstrip("/")
    if not db_name.endswith("_test"):
        pytest.fail(f"Refusing to run tests against non-test database {db_name!r}", pytrace=False)
    return value


@pytest.fixture(scope="session")
def test_db_url() -> str:
    url = _test_db_url()
    cfg = Config(str(REPO_ROOT / "forge-api" / "alembic.ini"))
    cfg.attributes["url"] = url
    command.upgrade(cfg, "head")
    return url


@pytest.fixture(scope="session")
def sync_engine(test_db_url: str):
    engine = create_engine(test_db_url)
    yield engine
    engine.dispose()


@pytest.fixture
def clean_db(sync_engine) -> None:
    with sync_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))


@pytest.fixture
def settings(test_db_url: str, clean_db) -> Settings:
    return Settings(_env_file=None, env="test", database_url=test_db_url, login_max_failures=5)


@pytest.fixture
def app(settings: Settings):
    return create_app(settings)


@pytest.fixture
def make_client(app) -> Iterator:
    """Factory for independent browser-like clients (separate cookie jars) sharing one app."""
    clients: list[TestClient] = []

    def _make() -> TestClient:
        client = TestClient(app, headers=CSRF)
        client.__enter__()
        clients.append(client)
        return client

    yield _make
    for c in clients:
        c.__exit__(None, None, None)


@pytest.fixture
def user_a(make_client) -> TestClient:
    c = make_client()
    assert register(c, "alice@example.com", "Alice").status_code == 201
    return c


@pytest.fixture
def user_b(make_client) -> TestClient:
    c = make_client()
    assert register(c, "bob@example.com", "Bob").status_code == 201
    return c
