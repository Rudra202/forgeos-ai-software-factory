"""Phase 4.1/4.2 (forgeos_test, mock GitHub): token refresh and rate limits, relinking with history,
signed webhooks, scalable tree pagination, snapshot retention and GitHub Enterprise configuration."""

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.integrations.github import GitHubAuthError, GitHubRateLimited
from app.integrations.github.mock import MOCK_INSTALLATION_ID, build_tarball
from app.security.credentials import generate_key_spec
from test_github import API, add_member, connect, gh, ingest, linked_project, project, wait_snapshot, workspace

WEBHOOK_SECRET = "test-webhook-secret-" + secrets.token_hex(8)


@pytest.fixture
def settings(test_db_url: str, clean_db) -> Settings:
    return Settings(_env_file=None, env="test", database_url=test_db_url, login_max_failures=5,
                    github_provider="mock", credential_encryption_key=generate_key_spec("test"),
                    github_webhook_secret=WEBHOOK_SECRET)


# --- token refresh and rate limits (Part B findings) -------------------------------------------------

def test_rejected_cached_token_is_reminted_once(app, user_a) -> None:
    ws = workspace(user_a)
    conn = connect(user_a, ws["id"])
    url = f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}/repositories"
    assert user_a.get(url).status_code == 200  # token minted and cached
    minted = gh(app).calls.count("create_installation_token")
    gh(app).fail_once["list_repositories"] = GitHubAuthError("revoked early", http_status=401)
    assert user_a.get(url).status_code == 200  # 401 -> cache dropped -> fresh token -> retried once
    assert gh(app).calls.count("create_installation_token") == minted + 1


def test_persistent_rejection_ends_in_revocation_not_a_loop(app, user_a) -> None:
    ws = workspace(user_a)
    conn = connect(user_a, ws["id"])
    url = f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}/repositories"
    assert user_a.get(url).status_code == 200
    gh(app).fail_once["list_repositories"] = GitHubAuthError("revoked", http_status=401)
    gh(app).fail["create_installation_token"] = GitHubAuthError("installation gone", http_status=404)
    res = user_a.get(url)
    assert res.status_code == 409 and "reconnect" in res.json()["detail"]
    assert user_a.get(f"{API}/workspaces/{ws['id']}/github/connections").json()[0]["status"] == "revoked"


def test_forbidden_without_401_is_not_retried(app, user_a) -> None:
    ws = workspace(user_a)
    conn = connect(user_a, ws["id"])
    url = f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}/repositories"
    user_a.get(url)
    minted = gh(app).calls.count("create_installation_token")
    gh(app).fail_once["list_repositories"] = GitHubAuthError("no access", http_status=403)
    assert user_a.get(url).status_code == 409
    assert gh(app).calls.count("create_installation_token") == minted


def test_rate_limit_while_minting_does_not_revoke_the_connection(app, user_a) -> None:
    ws = workspace(user_a)
    conn = connect(user_a, ws["id"])
    gh(app).fail_once["create_installation_token"] = GitHubRateLimited("secondary limit", retry_after=30, http_status=403)
    res = user_a.get(f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}/repositories")
    assert res.status_code == 429 and res.headers["Retry-After"] == "30"
    assert user_a.get(f"{API}/workspaces/{ws['id']}/github/connections").json()[0]["status"] == "active"


def test_ingestion_retries_once_after_a_401_download(app, user_a) -> None:
    _, _, proj = linked_project(user_a, "Download 401")
    gh(app).fail_once["download_tarball"] = GitHubAuthError("expired", http_status=401)
    snap = ingest(user_a, proj["id"])
    assert snap["status"] == "completed"


# --- relink / unlink with history ---------------------------------------------------------------------

def test_relink_requires_replace_and_keeps_history(user_a, sync_engine) -> None:
    ws, conn, proj = linked_project(user_a, "Relink")
    old = ingest(user_a, proj["id"])
    body = {"connection_id": conn["id"], "repository_id": 9002}
    refused = user_a.put(f"{API}/projects/{proj['id']}/repository", json=body)
    assert refused.status_code == 409 and "replace=true" in refused.json()["detail"]
    res = user_a.put(f"{API}/projects/{proj['id']}/repository", json={**body, "replace": True})
    assert res.status_code == 200 and res.json()["full_name"] == "forgeos-demo/internal-tools"
    history = user_a.get(f"{API}/projects/{proj['id']}/repository/snapshots").json()
    assert [(s["id"], s["repository_active"]) for s in history] == [(old["id"], False)]
    assert user_a.get(f"{API}/snapshots/{old['id']}/file", params={"path": "README.md"}).status_code == 200
    new = ingest(user_a, proj["id"])
    assert new["repository_full_name"] == "forgeos-demo/internal-tools" and new["repository_active"] is True
    with sync_engine.connect() as c:
        actions = list(c.execute(text("SELECT action FROM audit_logs WHERE action LIKE 'repository.%link%' ORDER BY id")).scalars())
        rows = c.execute(text("SELECT count(*) FROM project_repositories WHERE project_id = :p"), {"p": proj["id"]}).scalar_one()
    assert actions == ["repository.link", "repository.relink"] and rows == 2


def test_unlink_keeps_snapshots_and_blocks_new_ingestion(user_a, user_b) -> None:
    ws, conn, proj = linked_project(user_a, "Unlink")
    snap = ingest(user_a, proj["id"])
    add_member(user_a, ws["id"], "bob@example.com", "viewer")
    assert user_b.delete(f"{API}/projects/{proj['id']}/repository").status_code == 403
    assert user_a.delete(f"{API}/projects/{proj['id']}/repository").status_code == 204
    assert user_a.get(f"{API}/projects/{proj['id']}/repository").json() is None
    assert user_a.delete(f"{API}/projects/{proj['id']}/repository").status_code == 404
    assert user_a.get(f"{API}/snapshots/{snap['id']}/tree").status_code == 200  # history stays readable
    assert user_a.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={}).status_code == 409
    # Linking again creates a fresh link; history remains separate.
    again = user_a.put(f"{API}/projects/{proj['id']}/repository", json={"connection_id": conn["id"], "repository_id": 9001})
    assert again.status_code == 200
    listed = user_a.get(f"{API}/projects/{proj['id']}/repository/snapshots").json()
    assert [s["repository_active"] for s in listed] == [False]


def test_unlink_and_relink_refused_during_ingestion(app, user_a) -> None:
    _, conn, proj = linked_project(user_a, "Busy relink")
    app.state.ingestion_worker.stop()
    try:
        assert user_a.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={}).status_code == 202
        assert user_a.delete(f"{API}/projects/{proj['id']}/repository").status_code == 409
        res = user_a.put(f"{API}/projects/{proj['id']}/repository",
                         json={"connection_id": conn["id"], "repository_id": 9002, "replace": True})
        assert res.status_code == 409 and "being ingested" in res.json()["detail"]
    finally:
        app.state.ingestion_worker.start()


def test_retry_of_a_replaced_repositorys_snapshot_is_refused(app, user_a) -> None:
    gh(app).tarball_override = lambda name, sha: b"not a tarball"
    _, conn, proj = linked_project(user_a, "Old failure")
    failed = ingest(user_a, proj["id"])
    assert failed["status"] == "failed"
    gh(app).tarball_override = None
    user_a.put(f"{API}/projects/{proj['id']}/repository",
               json={"connection_id": conn["id"], "repository_id": 9002, "replace": True})
    res = user_a.post(f"{API}/snapshots/{failed['id']}/retry")
    assert res.status_code == 409 and "no longer linked" in res.json()["detail"]


def test_cross_workspace_cannot_unlink_or_toggle(user_a, user_b) -> None:
    _, _, proj = linked_project(user_a, "Foreign")
    assert user_b.delete(f"{API}/projects/{proj['id']}/repository").status_code == 404
    assert user_b.patch(f"{API}/projects/{proj['id']}/repository", json={"auto_ingest": True}).status_code == 404


def test_auto_ingest_toggle(user_a, user_b, sync_engine) -> None:
    ws, _, proj = linked_project(user_a, "Toggle")
    res = user_a.patch(f"{API}/projects/{proj['id']}/repository", json={"auto_ingest": True})
    assert res.status_code == 200 and res.json()["auto_ingest"] is True
    add_member(user_a, ws["id"], "bob@example.com", "viewer")
    assert user_b.patch(f"{API}/projects/{proj['id']}/repository", json={"auto_ingest": False}).status_code == 403
    with sync_engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM audit_logs WHERE action = 'repository.update'")).scalar_one() == 1


# --- webhooks ---------------------------------------------------------------------------------------------

def _post_hook(client, payload, *, event="push", delivery=None, secret=WEBHOOK_SECRET, signature=None, raw=None):
    body = raw if raw is not None else json.dumps(payload).encode()
    sig = signature if signature is not None else "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    headers = {"X-GitHub-Event": event, "X-GitHub-Delivery": delivery or str(uuid.uuid4()),
               "X-Hub-Signature-256": sig, "Content-Type": "application/json"}
    return client.post(f"{API}/github/webhook", content=body, headers=headers)


def _push(sha=None, *, ref="refs/heads/main", repository_id=9001, installation_id=MOCK_INSTALLATION_ID, deleted=False):
    return {"ref": ref, "after": sha or secrets.token_hex(20), "deleted": deleted,
            "repository": {"id": repository_id}, "installation": {"id": installation_id}}


@pytest.fixture
def hook(app):
    """An unauthenticated client without the CSRF header: exactly what GitHub sends."""
    with TestClient(app) as c:
        yield c


def _auto_linked(client, name):
    ws, conn, proj = linked_project(client, name)
    client.patch(f"{API}/projects/{proj['id']}/repository", json={"auto_ingest": True})
    return ws, conn, proj


def test_signed_push_queues_reingestion_once(user_a, hook, sync_engine) -> None:
    _, _, proj = _auto_linked(user_a, "Hooked")
    sha = secrets.token_hex(20)
    delivery = str(uuid.uuid4())
    res = _post_hook(hook, _push(sha), delivery=delivery)
    assert res.status_code == 202 and res.json() == {"status": "queued:1"}
    [snap] = user_a.get(f"{API}/projects/{proj['id']}/repository/snapshots").json()
    assert snap["commit_sha"] == sha and snap["branch"] == "main" and snap["requested_by"] is None
    assert wait_snapshot(user_a, snap["id"])["status"] == "completed"
    # The same delivery again (GitHub redelivery or a replay) is acknowledged and ignored.
    again = _post_hook(hook, _push(sha), delivery=delivery)
    assert again.status_code == 200 and again.json() == {"status": "duplicate"}
    # A new delivery for the same commit is idempotent too.
    assert _post_hook(hook, _push(sha)).json() == {"status": "skipped:1"}
    assert len(user_a.get(f"{API}/projects/{proj['id']}/repository/snapshots").json()) == 1
    with sync_engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM audit_logs WHERE action = 'repository.snapshot_webhook'")).scalar_one() == 1
        stored = c.execute(text("SELECT event, outcome FROM github_webhook_deliveries WHERE delivery_id = :d"),
                           {"d": delivery}).one()
    assert tuple(stored) == ("push", "queued:1")


@pytest.mark.parametrize("signature", ["", "sha256=", "sha256=" + "0" * 64, "sha1=abc", "garbage"])
def test_bad_signatures_are_rejected_without_processing(user_a, hook, sync_engine, signature) -> None:
    _auto_linked(user_a, "Unsigned")
    res = _post_hook(hook, _push(), signature=signature)
    assert res.status_code == 401
    with sync_engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM github_webhook_deliveries")).scalar_one() == 0
        assert c.execute(text("SELECT count(*) FROM repository_snapshots")).scalar_one() == 0


def test_signature_with_the_wrong_secret_is_rejected(user_a, hook) -> None:
    _auto_linked(user_a, "Wrong secret")
    assert _post_hook(hook, _push(), secret="another-secret-value-123").status_code == 401


def test_body_altered_after_signing_is_rejected(user_a, hook) -> None:
    _auto_linked(user_a, "Tampered")
    body = json.dumps(_push()).encode()
    sig = "sha256=" + hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    tampered = body.replace(b'"refs/heads/main"', b'"refs/heads/evil"')
    assert _post_hook(hook, None, raw=tampered, signature=sig).status_code == 401


@pytest.mark.parametrize(("payload", "outcome"), [
    (_push(ref="refs/heads/feature"), "skipped:1"),
    (_push(installation_id=999), "no_matching_link"),
    (_push(repository_id=12345), "no_matching_link"),
    (_push(deleted=True), "ignored_deleted_ref"),
    (_push(sha="0" * 40), "ignored_deleted_ref"),
    (_push(sha="not-a-sha"), "ignored_invalid_payload"),
    (_push(ref="refs/tags/v1"), "ignored_invalid_payload"),
    ({"zen": "ok"}, "ignored_invalid_payload"),
])
def test_pushes_that_must_not_ingest(user_a, hook, payload, outcome) -> None:
    _, _, proj = _auto_linked(user_a, "Filtered")
    res = _post_hook(hook, payload)
    assert res.status_code == 202 and res.json()["status"] == outcome
    assert user_a.get(f"{API}/projects/{proj['id']}/repository/snapshots").json() == []


def test_push_without_opt_in_does_not_ingest(user_a, hook) -> None:
    _, _, proj = linked_project(user_a, "Opted out")
    assert _post_hook(hook, _push()).json()["status"] == "no_matching_link"
    assert user_a.get(f"{API}/projects/{proj['id']}/repository/snapshots").json() == []


def test_push_ignored_for_archived_projects_and_revoked_connections(user_a, hook) -> None:
    ws, conn, proj = _auto_linked(user_a, "Archived hook")
    user_a.patch(f"{API}/projects/{proj['id']}", json={"status": "archived"})
    assert _post_hook(hook, _push()).json()["status"] == "no_matching_link"
    ws2, conn2, proj2 = _auto_linked(user_a, "Revoked hook")
    user_a.delete(f"{API}/workspaces/{ws2['id']}/github/connections/{conn2['id']}")
    assert _post_hook(hook, _push()).json()["status"] == "no_matching_link"


def test_installation_deleted_event_revokes_connections(user_a, hook, sync_engine) -> None:
    ws, conn, _ = linked_project(user_a, "Uninstalled")
    res = _post_hook(hook, {"action": "deleted", "installation": {"id": MOCK_INSTALLATION_ID}}, event="installation")
    assert res.status_code == 202 and res.json() == {"status": "revoked:1"}
    assert user_a.get(f"{API}/workspaces/{ws['id']}/github/connections").json()[0]["status"] == "revoked"
    with sync_engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM github_installation_tokens")).scalar_one() == 0


def test_ping_other_events_and_header_validation(hook) -> None:
    assert _post_hook(hook, {"zen": "x"}, event="ping").json() == {"status": "pong"}
    assert _post_hook(hook, {"action": "created"}, event="issues").json() == {"status": "ignored_event"}
    assert _post_hook(hook, {}, event="Push!").status_code == 400
    assert _post_hook(hook, {}, delivery="x").status_code == 400
    assert _post_hook(hook, None, raw=b"[1,2]").status_code == 400
    assert _post_hook(hook, None, raw=b"{not json").status_code == 400


def test_oversized_webhook_body_is_rejected(app, hook) -> None:
    app.state.settings.github_webhook_max_body_bytes = 1024
    res = _post_hook(hook, None, raw=b"{" + b" " * 2000 + b"}")
    assert res.status_code == 413


def test_webhook_disabled_without_a_secret(test_db_url, clean_db) -> None:
    from app.main import create_app

    app = create_app(Settings(_env_file=None, env="test", database_url=test_db_url, github_provider="mock",
                              credential_encryption_key=generate_key_spec()))
    with TestClient(app) as c:
        assert _post_hook(c, _push()).status_code == 404


def test_csrf_exemption_is_limited_to_the_webhook_path(app, hook, user_a) -> None:
    ws = workspace(user_a)
    hook.cookies = user_a.cookies  # even with a session cookie, other mutations still need the CSRF header
    assert hook.post(f"{API}/workspaces/{ws['id']}/github/connect").status_code == 403
    assert hook.post(f"{API}/github/webhook/").status_code in (403, 404, 405)
    assert hook.post(f"{API}/github/webhookx").status_code == 403


def test_short_webhook_secret_is_a_configuration_error() -> None:
    problems = Settings(_env_file=None, github_provider="mock", credential_encryption_key=generate_key_spec(),
                        github_webhook_secret="short").github_problems()
    assert any("FORGE_GITHUB_WEBHOOK_SECRET" in p for p in problems)


# --- scalable tree listing -------------------------------------------------------------------------------

def _walk(client, snapshot_id, path="", limit=500):
    dirs, files, pages, after = [], [], 0, None
    while True:
        params = {"path": path, "limit": limit, **({"after": after} if after else {})}
        page = client.get(f"{API}/snapshots/{snapshot_id}/tree", params=params).json()
        assert len(page["directories"]) + len(page["files"]) <= limit
        dirs += page["directories"]
        files += [f["path"] for f in page["files"]]
        pages += 1
        after = page["next_after"]
        if not after:
            return dirs, files, pages


def test_large_repository_tree_is_paginated(app, user_a) -> None:
    from app.services.ingestion_archive import Limits

    big = {f"src/f{i:05d}.py": b"x" for i in range(10_500)}  # more files than the old 10 000-row tree load
    big.update({f"pkg{i:03d}/mod.py": b"y" for i in range(120)})
    big["README.md"] = b"# big"
    app.state.ingestion_worker.limits = Limits(max_files=20_000, max_file_bytes=10_000, max_total_bytes=50_000_000)
    gh(app).tarball_override = lambda name, sha: build_tarball(big, "top")
    _, _, proj = linked_project(user_a, "Big")
    snap = ingest(user_a, proj["id"])
    assert snap["status"] == "completed" and snap["file_count"] == len(big)
    dirs, files, pages = _walk(user_a, snap["id"], limit=50)
    assert dirs == sorted(["src"] + [f"pkg{i:03d}" for i in range(120)]) and files == ["README.md"] and pages == 3
    src_dirs, src_files, src_pages = _walk(user_a, snap["id"], "src", limit=1000)
    assert src_dirs == [] and len(src_files) == 10_500 == len(set(src_files)) and src_pages == 11
    assert src_files == sorted(src_files)


def test_tree_pages_exactly_filled_by_directories(app, user_a) -> None:
    gh(app).tarball_override = lambda name, sha: build_tarball({"a/x.txt": b"1", "b/y.txt": b"2", "z.txt": b"3"}, "top")
    _, _, proj = linked_project(user_a, "Exact")
    snap = ingest(user_a, proj["id"])
    first = user_a.get(f"{API}/snapshots/{snap['id']}/tree", params={"limit": 2}).json()
    assert first["directories"] == ["a", "b"] and first["files"] == [] and first["next_after"] == "d:b"
    second = user_a.get(f"{API}/snapshots/{snap['id']}/tree", params={"limit": 2, "after": first["next_after"]}).json()
    assert second["directories"] == [] and [f["path"] for f in second["files"]] == ["z.txt"] and second["next_after"] is None
    nested = user_a.get(f"{API}/snapshots/{snap['id']}/tree", params={"path": "a"}).json()
    assert [f["path"] for f in nested["files"]] == ["a/x.txt"]


def test_tree_validation(user_a) -> None:
    _, _, proj = linked_project(user_a, "Tree validation")
    snap = ingest(user_a, proj["id"])
    base = f"{API}/snapshots/{snap['id']}/tree"
    assert user_a.get(base, params={"path": "missing"}).status_code == 404
    assert user_a.get(base, params={"path": "../x"}).status_code == 404
    assert user_a.get(base, params={"after": "x:bad"}).status_code == 422
    assert user_a.get(base, params={"limit": 5000}).status_code == 422


# --- retention -----------------------------------------------------------------------------------------

def _seed_snapshots(sync_engine, project_repository_id, specs):
    """specs: list of (status, age_days). Returns ids in the given order."""
    ids = []
    with sync_engine.begin() as c:
        for status, age in specs:
            sid = uuid.uuid4()
            created = datetime.now(UTC) - timedelta(days=age)
            c.execute(text("INSERT INTO repository_snapshots (id, project_repository_id, branch, commit_sha, status, "
                           "created_at) VALUES (:i, :r, 'main', :sha, :s, :c)"),
                      {"i": sid, "r": project_repository_id, "sha": secrets.token_hex(20), "s": status, "c": created})
            c.execute(text("INSERT INTO snapshot_files (snapshot_id, path, parent, size, sha256, content_status, content) "
                           "VALUES (:i, 'a/b.txt', 'a', 1, :h, 'stored', 'x')"), {"i": sid, "h": "0" * 64})
            ids.append(str(sid))
    return ids


def test_retention_policy_plan_and_apply(user_a, sync_engine) -> None:
    from app.services import snapshot_retention as retention

    _, _, proj = linked_project(user_a, "Retention")
    linked = user_a.get(f"{API}/projects/{proj['id']}/repository").json()
    ids = _seed_snapshots(sync_engine, linked["id"], [
        ("completed", 1), ("completed", 40), ("completed", 50), ("completed", 60), ("completed", 5),
        ("failed", 45), ("failed", 46), ("failed", 47),
        ("queued", 90), ("ingesting", 90),  # never deleted, however old
    ])
    with Session(sync_engine) as s:
        assert retention.plan(s, keep=0, min_age_days=0) == []  # disabled by default
        plan = retention.plan(s, keep=2, min_age_days=30)
        # Completed by recency: 1d, 5d (kept), 40d, 50d, 60d (deleted); failed: 45d, 46d (kept), 47d (deleted).
        assert {str(c.snapshot_id) for c in plan} == {ids[1], ids[2], ids[3], ids[7]}
        assert retention.plan(s, keep=2, min_age_days=55) and \
            {str(c.snapshot_id) for c in retention.plan(s, keep=2, min_age_days=55)} == {ids[3]}
        assert retention.apply(s, plan, keep=2, min_age_days=30) == 4
    with sync_engine.connect() as c:
        remaining = set(c.execute(text("SELECT id::text FROM repository_snapshots")).scalars())
        audits = c.execute(text("SELECT count(*) FROM audit_logs WHERE action = 'repository.snapshot_retention_delete'")).scalar_one()
        orphan_files = c.execute(text("SELECT count(*) FROM snapshot_files f LEFT JOIN repository_snapshots s "
                                      "ON s.id = f.snapshot_id WHERE s.id IS NULL")).scalar_one()
    assert remaining == {ids[0], ids[4], ids[5], ids[6], ids[8], ids[9]}
    assert audits == 4 and orphan_files == 0


def test_retention_script_is_dry_run_by_default_and_confirms_the_database(user_a, sync_engine, test_db_url) -> None:
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("snapshot_retention_script",
                                                  Path(__file__).resolve().parents[2] / "scripts" / "snapshot_retention.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    _, _, proj = linked_project(user_a, "Script")
    linked = user_a.get(f"{API}/projects/{proj['id']}/repository").json()
    _seed_snapshots(sync_engine, linked["id"], [("completed", 100), ("completed", 101), ("completed", 102)])
    cfg = Settings(_env_file=None, env="test", database_url=test_db_url, snapshot_retention_keep=1,
                   snapshot_retention_min_age_days=30)

    def count():
        with sync_engine.connect() as c:
            return c.execute(text("SELECT count(*) FROM repository_snapshots")).scalar_one()

    lines = []
    assert script.run(cfg, [], out=lines.append) == 0 and count() == 3
    assert any("Dry run" in line for line in lines) and any("would delete" in line for line in lines)
    assert any("database=forgeos_test" in line for line in lines)
    assert not any(test_db_url.split("@")[0].split(":")[-1] in line for line in lines)  # no password printed
    assert script.run(cfg, ["--apply"], out=lines.append) == 3 and count() == 3
    assert script.run(cfg, ["--apply", "--confirm-database", "forgeos"], out=lines.append) == 3 and count() == 3
    assert script.run(cfg, ["--apply", "--confirm-database", "forgeos_test"], out=lines.append) == 0 and count() == 1
    disabled = Settings(_env_file=None, env="test", database_url=test_db_url)
    assert script.run(disabled, ["--apply", "--confirm-database", "forgeos_test"], out=lines.append) == 0 and count() == 1


# --- GitHub Enterprise / authorization origin --------------------------------------------------------------

def test_status_exposes_the_authorization_origin(user_a) -> None:
    body = user_a.get(f"{API}/github/status").json()
    assert body["authorize_origin"] is None and body["webhooks_enabled"] is True  # mock: own callback


def test_enterprise_origin_is_reported_for_the_app_provider() -> None:
    from app.services.github import GitHubIntegration, status
    from app.integrations.github import GitHubSelection
    from app.security.rate_limit import RequestRateLimiter

    cfg = Settings(_env_file=None, github_provider="app", github_web_url="https://ghe.example.com",
                   github_api_url="https://ghe.example.com/api/v3")
    integration = GitHubIntegration(selection=GitHubSelection(object(), "app", False), tokens=object(),  # type: ignore[arg-type]
                                    limiter=RequestRateLimiter(1, 60))
    assert status(integration, cfg)["authorize_origin"] == "https://ghe.example.com"

