"""Phase 4 API tests (forgeos_test, mock GitHub provider): connection flow and state validation, token
encryption and redaction, authorization and workspace isolation, discovery, linking, ingestion, filtering,
retry, duplicates, revoked connections, GitHub errors, rate limits and recovery."""

import json
import time
import uuid
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import text

from api_helpers import register
from app.core.config import Settings
from app.integrations.github import GitHubAuthError, GitHubRateLimited, GitHubUnavailable
from app.integrations.github.mock import MOCK_INSTALLATION_ID, SAMPLE_FILES, build_tarball
from app.security.credentials import generate_key_spec

API = "/api/v1"


@pytest.fixture
def settings(test_db_url: str, clean_db) -> Settings:
    """Overrides conftest: the same app fixtures, with the labelled mock GitHub provider enabled."""
    return Settings(_env_file=None, env="test", database_url=test_db_url, login_max_failures=5,
                    github_provider="mock", credential_encryption_key=generate_key_spec("test"))


def gh(app):
    return app.state.github.selection.provider


def workspace(client, name="GH"):
    return client.post(f"{API}/workspaces", json={"name": name}).json()


def project(client, ws_id, name="Repo project"):
    return client.post(f"{API}/workspaces/{ws_id}/projects", json={"name": name}).json()


def start_url(client, ws_id) -> str:
    res = client.post(f"{API}/workspaces/{ws_id}/github/connect")
    assert res.status_code == 200, res.text
    return res.json()["authorize_url"]


def follow_callback(client, url: str, **overrides):
    parts = urlsplit(url)
    params = {k: v[0] for k, v in parse_qs(parts.query).items()}
    params.update(overrides)
    params = {k: v for k, v in params.items() if v is not None}
    return client.get(parts.path, params=params, follow_redirects=False)


def connect(client, ws_id) -> dict:
    res = follow_callback(client, start_url(client, ws_id))
    assert res.status_code == 303 and res.headers["location"] == f"/workspaces/{ws_id}?github=connected", res.headers
    [conn] = [c for c in client.get(f"{API}/workspaces/{ws_id}/github/connections").json() if c["status"] == "active"]
    return conn


def linked_project(client, name="Linked"):
    ws = workspace(client, f"WS {name}")
    conn = connect(client, ws["id"])
    proj = project(client, ws["id"], name)
    res = client.put(f"{API}/projects/{proj['id']}/repository", json={"connection_id": conn["id"], "repository_id": 9001})
    assert res.status_code == 200, res.text
    return ws, conn, proj


def wait_snapshot(client, snapshot_id, statuses=("completed", "failed"), timeout=20.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snap = client.get(f"{API}/snapshots/{snapshot_id}").json()
        if snap["status"] in statuses:
            return snap
        time.sleep(0.05)
    raise AssertionError(f"snapshot stuck in {snap['status']}")


def ingest(client, project_id, **body):
    res = client.post(f"{API}/projects/{project_id}/repository/snapshots", json=body)
    assert res.status_code in (200, 202), res.text
    return wait_snapshot(client, res.json()["id"])


def add_member(client, ws_id, email, role):
    assert client.post(f"{API}/workspaces/{ws_id}/members", json={"email": email, "role": role}).status_code == 201


# --- status and disabled mode -----------------------------------------------------------------------

def test_status_reports_mock_mode_and_read_only_permissions(user_a) -> None:
    body = user_a.get(f"{API}/github/status").json()
    assert body["mode"] == "mock" and body["enabled"] is True and body["simulated"] is True
    assert body["permissions"] == {"contents": "read", "metadata": "read"}


def test_disabled_by_default(test_db_url, clean_db, make_client) -> None:
    from fastapi.testclient import TestClient

    from api_helpers import CSRF
    from app.main import create_app

    app = create_app(Settings(_env_file=None, env="test", database_url=test_db_url))
    with TestClient(app, headers=CSRF) as c:
        register(c, "off@example.com")
        assert c.get(f"{API}/github/status").json()["enabled"] is False
        ws = workspace(c)
        assert c.post(f"{API}/workspaces/{ws['id']}/github/connect").status_code == 409


# --- connection flow and state validation -----------------------------------------------------------

def test_connect_flow_verifies_installation_and_records_connection(app, user_a, sync_engine) -> None:
    ws = workspace(user_a)
    conn = connect(user_a, ws["id"])
    assert conn["installation_id"] == MOCK_INSTALLATION_ID and conn["account_login"] == "forgeos-demo"
    assert conn["simulated"] is True
    assert "user" in gh(app).revoked_tokens  # the short-lived user token is revoked right away
    with sync_engine.connect() as c:
        actions = list(c.execute(text("SELECT action FROM audit_logs WHERE action LIKE 'github.%' ORDER BY id")).scalars())
        hashes = list(c.execute(text("SELECT state_hash FROM github_oauth_states")).scalars())
    assert actions == ["github.connect_start", "github.connect"]
    assert all(len(h) == 64 for h in hashes)  # only hashes of states are stored


def test_state_is_single_use(user_a) -> None:
    ws = workspace(user_a)
    url = start_url(user_a, ws["id"])
    assert follow_callback(user_a, url).headers["location"].endswith("github=connected")
    again = follow_callback(user_a, url)
    assert again.status_code == 303 and again.headers["location"] == "/dashboard?github=error&reason=invalid_state"


def test_expired_state_is_rejected(user_a, sync_engine) -> None:
    ws = workspace(user_a)
    url = start_url(user_a, ws["id"])
    with sync_engine.begin() as c:
        c.execute(text("UPDATE github_oauth_states SET expires_at = now() - interval '1 minute'"))
    assert follow_callback(user_a, url).headers["location"].endswith("reason=invalid_state")
    assert user_a.get(f"{API}/workspaces/{ws['id']}/github/connections").json() == []


@pytest.mark.parametrize("state", [None, "", "short", "x" * 100, "!" * 43, "A" * 43])
def test_missing_malformed_or_unknown_state_is_rejected(user_a, state) -> None:
    res = user_a.get(f"{API}/github/callback", params={k: v for k, v in {
        "state": state, "code": "mock-code-x", "installation_id": str(MOCK_INSTALLATION_ID)}.items() if v is not None},
        follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"] == "/dashboard?github=error&reason=invalid_state"


def test_state_is_bound_to_the_user_who_started_the_flow(user_a, user_b) -> None:
    ws = workspace(user_a)
    url = start_url(user_a, ws["id"])
    assert follow_callback(user_b, url).headers["location"].endswith("reason=invalid_state")  # B replays A's URL
    assert user_a.get(f"{API}/workspaces/{ws['id']}/github/connections").json() == []
    assert follow_callback(user_a, url).headers["location"].endswith("github=connected")  # still usable by A once


def test_callback_without_session_redirects_to_login(app, user_a) -> None:
    from fastapi.testclient import TestClient

    ws = workspace(user_a)
    url = start_url(user_a, ws["id"])
    with TestClient(app) as anonymous:
        res = follow_callback(anonymous, url)
    assert res.status_code == 303 and res.headers["location"] == "/login?github=signin"


def test_forged_installation_id_is_not_trusted(user_a, sync_engine) -> None:
    ws = workspace(user_a)
    res = follow_callback(user_a, start_url(user_a, ws["id"]), installation_id="999999")
    assert res.headers["location"] == f"/workspaces/{ws['id']}?github=error&reason=installation_not_accessible"
    assert user_a.get(f"{API}/workspaces/{ws['id']}/github/connections").json() == []
    with sync_engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM audit_logs WHERE action = 'github.connect_failed'")).scalar_one() == 1


@pytest.mark.parametrize(("override", "reason"), [
    ({"code": "not-a-mock-code"}, "authorization_failed"),
    ({"code": None}, "invalid_request"),
    ({"installation_id": "abc"}, "invalid_request"),
    ({"code": "bad code with spaces"}, "invalid_request"),
])
def test_bad_codes_and_parameters_fail_with_fixed_reasons(user_a, override, reason) -> None:
    ws = workspace(user_a)
    res = follow_callback(user_a, start_url(user_a, ws["id"]), **override)
    assert res.headers["location"] == f"/workspaces/{ws['id']}?github=error&reason={reason}"


def test_redirect_never_reflects_request_input(user_a) -> None:
    ws = workspace(user_a)
    res = follow_callback(user_a, start_url(user_a, ws["id"]), installation_id="1", setup_action="https://evil.example.com")
    assert res.headers["location"].startswith(f"/workspaces/{ws['id']}?github=error") and "evil" not in res.headers["location"]


def test_only_owners_can_connect_and_disconnect(user_a, user_b) -> None:
    ws = workspace(user_a)
    add_member(user_a, ws["id"], "bob@example.com", "editor")
    assert user_b.post(f"{API}/workspaces/{ws['id']}/github/connect").status_code == 403
    conn = connect(user_a, ws["id"])
    assert user_b.delete(f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}").status_code == 403
    assert user_b.get(f"{API}/workspaces/{ws['id']}/github/connections").status_code == 200  # members can see


def test_connect_requires_csrf_header(app, user_a) -> None:
    from fastapi.testclient import TestClient

    ws = workspace(user_a)
    with TestClient(app) as raw:
        raw.cookies = user_a.cookies
        assert raw.post(f"{API}/workspaces/{ws['id']}/github/connect").status_code == 403


# --- workspace isolation ---------------------------------------------------------------------------

def test_other_workspaces_cannot_see_or_use_a_connection(user_a, user_b) -> None:
    ws_a, conn_a, proj_a = linked_project(user_a, "Isolated")
    ws_b = workspace(user_b, "B")
    proj_b = project(user_b, ws_b["id"], "B project")
    # Not a member: everything is 404.
    assert user_b.get(f"{API}/workspaces/{ws_a['id']}/github/connections").status_code == 404
    assert user_b.get(f"{API}/workspaces/{ws_a['id']}/github/connections/{conn_a['id']}/repositories").status_code == 404
    assert user_b.post(f"{API}/workspaces/{ws_a['id']}/github/connect").status_code == 404
    assert user_b.get(f"{API}/projects/{proj_a['id']}/repository").status_code == 404
    # B can't link A's connection to B's project, even knowing its id.
    res = user_b.put(f"{API}/projects/{proj_b['id']}/repository", json={"connection_id": conn_a["id"], "repository_id": 9001})
    assert res.status_code == 404
    # ... or reach A's connection through B's own workspace path.
    assert user_b.get(f"{API}/workspaces/{ws_b['id']}/github/connections/{conn_a['id']}/repositories").status_code == 404
    snap = ingest(user_a, proj_a["id"])
    for path in (f"/snapshots/{snap['id']}", f"/snapshots/{snap['id']}/tree", f"/snapshots/{snap['id']}/files",
                 f"/snapshots/{snap['id']}/file?path=README.md", f"/projects/{proj_a['id']}/repository/snapshots"):
        assert user_b.get(f"{API}{path}").status_code == 404, path
    assert user_b.post(f"{API}/snapshots/{snap['id']}/retry").status_code == 404


def test_viewer_reads_but_cannot_discover_link_or_ingest(user_a, user_b) -> None:
    ws, conn, proj = linked_project(user_a, "Viewer")
    add_member(user_a, ws["id"], "bob@example.com", "viewer")
    snap = ingest(user_a, proj["id"])
    assert user_b.get(f"{API}/snapshots/{snap['id']}/file", params={"path": "README.md"}).status_code == 200
    assert user_b.get(f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}/repositories").status_code == 403
    assert user_b.put(f"{API}/projects/{proj['id']}/repository",
                      json={"connection_id": conn["id"], "repository_id": 9001}).status_code == 403
    assert user_b.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={}).status_code == 403


# --- discovery and linking --------------------------------------------------------------------------

def test_repository_discovery_and_paging(user_a) -> None:
    ws = workspace(user_a)
    conn = connect(user_a, ws["id"])
    page = user_a.get(f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}/repositories",
                      params={"per_page": 1}).json()
    assert page["total_count"] == 2 and page["has_more"] is True and len(page["repositories"]) == 1
    repo = page["repositories"][0]
    assert set(repo) >= {"owner", "name", "full_name", "default_branch", "private", "updated_at"}
    assert user_a.get(f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}/repositories",
                      params={"per_page": 500}).status_code == 422


def test_linking_requires_github_to_confirm_access(user_a) -> None:
    ws = workspace(user_a)
    conn = connect(user_a, ws["id"])
    proj = project(user_a, ws["id"])
    res = user_a.put(f"{API}/projects/{proj['id']}/repository", json={"connection_id": conn["id"], "repository_id": 424})
    assert res.status_code == 404  # not accessible to the installation: no proof, no link
    assert user_a.get(f"{API}/projects/{proj['id']}/repository").json() is None
    ok = user_a.put(f"{API}/projects/{proj['id']}/repository", json={"connection_id": conn["id"], "repository_id": 9002})
    assert ok.status_code == 200 and ok.json()["full_name"] == "forgeos-demo/internal-tools" and ok.json()["private"]
    again = user_a.put(f"{API}/projects/{proj['id']}/repository", json={"connection_id": conn["id"], "repository_id": 9002})
    assert again.status_code == 200 and again.json()["id"] == ok.json()["id"]  # idempotent
    other = user_a.put(f"{API}/projects/{proj['id']}/repository", json={"connection_id": conn["id"], "repository_id": 9001})
    assert other.status_code == 409


@pytest.mark.parametrize("body", [
    {"connection_id": "not-a-uuid", "repository_id": 9001},
    {"connection_id": str(uuid.uuid4()), "repository_id": -1},
    {"connection_id": str(uuid.uuid4()), "repository_id": 9001, "owner": "forgeos-demo"},
    {"connection_id": str(uuid.uuid4()), "repository_id": 9001, "url": "https://github.com/x/y"},
])
def test_link_input_is_strict(user_a, body) -> None:
    ws = workspace(user_a)
    proj = project(user_a, ws["id"])
    assert user_a.put(f"{API}/projects/{proj['id']}/repository", json=body).status_code == 422


# --- ingestion --------------------------------------------------------------------------------------

def test_ingestion_creates_a_reproducible_filtered_snapshot(app, user_a) -> None:
    _, _, proj = linked_project(user_a, "Ingest")
    res = user_a.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={})
    assert res.status_code == 202 and res.json()["status"] in ("queued", "ingesting", "completed")
    snap = wait_snapshot(user_a, res.json()["id"])
    assert snap["status"] == "completed" and snap["branch"] == "main" and len(snap["commit_sha"]) == 40
    assert snap["repository_full_name"] == "forgeos-demo/sample-service" and snap["simulated"] is True
    assert snap["skipped"] == {"secret": 2, "excluded_dir": 1} and snap["file_count"] == 8
    files = {f["path"]: f for f in user_a.get(f"{API}/snapshots/{snap['id']}/files").json()}
    assert ".env" not in files and "deploy/server.pem" not in files and not any(p.startswith("node_modules") for p in files)
    assert files["assets/logo.png"]["content_status"] == "binary"
    readme = user_a.get(f"{API}/snapshots/{snap['id']}/file", params={"path": "README.md"}).json()
    assert readme["content"] == SAMPLE_FILES["README.md"].decode()
    tree = user_a.get(f"{API}/snapshots/{snap['id']}/tree").json()
    assert tree["directories"] == ["assets", "docs", "src", "tests"]
    assert [f["path"] for f in user_a.get(f"{API}/snapshots/{snap['id']}/tree", params={"path": "src/sample_service"}).json()["files"]] \
        == ["src/sample_service/__init__.py", "src/sample_service/app.py"]
    # Same commit again: the existing snapshot is returned, nothing is re-ingested.
    dup = user_a.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={"branch": "main"})
    assert dup.status_code == 200 and dup.json()["id"] == snap["id"]
    assert gh(app).calls.count("download_tarball") == 1


def test_file_and_tree_paths_are_validated(user_a) -> None:
    _, _, proj = linked_project(user_a, "Paths")
    snap = ingest(user_a, proj["id"])
    for path in ("../README.md", "/etc/passwd", "src/../../x", "a\\b", "C:/x", ".env", "nope.txt"):
        assert user_a.get(f"{API}/snapshots/{snap['id']}/file", params={"path": path}).status_code == 404, path
    assert user_a.get(f"{API}/snapshots/{snap['id']}/tree", params={"path": "../.."}).status_code == 404
    files = user_a.get(f"{API}/snapshots/{snap['id']}/files", params={"prefix": "src", "limit": 1}).json()
    assert [f["path"] for f in files] == ["src/sample_service/__init__.py"]
    nxt = user_a.get(f"{API}/snapshots/{snap['id']}/files", params={"prefix": "src", "after": files[0]["path"]}).json()
    assert [f["path"] for f in nxt] == ["src/sample_service/app.py"]


def test_branch_names_are_validated_and_resolved(user_a) -> None:
    _, _, proj = linked_project(user_a, "Branches")
    for bad in ("../main", "-x", "a..b", "with space", "x" * 300, "refs/heads/", "main.lock"):
        assert user_a.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={"branch": bad}).status_code == 422, bad
    assert user_a.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={"branch": "missing"}).status_code == 404
    dev = ingest(user_a, proj["id"], branch="develop")
    main = ingest(user_a, proj["id"])
    assert dev["branch"] == "develop" and dev["commit_sha"] != main["commit_sha"]


def _fail_then_fix(app, user_a, tarball: bytes, expected_error: str, project_name: str):
    gh(app).tarball_override = lambda name, sha: tarball
    _, _, proj = linked_project(user_a, project_name)
    snap = ingest(user_a, proj["id"])
    assert snap["status"] == "failed" and expected_error in snap["error"], snap
    assert user_a.get(f"{API}/snapshots/{snap['id']}/files").status_code == 409  # nothing readable
    gh(app).tarball_override = None
    res = user_a.post(f"{API}/snapshots/{snap['id']}/retry")
    assert res.status_code == 202
    fixed = wait_snapshot(user_a, snap["id"])
    assert fixed["status"] == "completed" and fixed["attempts"] == 2 and fixed["file_count"] == 8
    return fixed


def test_path_traversal_archive_fails_and_retry_recovers(app, user_a) -> None:
    import io
    import tarfile

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in ("top/ok.txt", "top/../../evil.txt"):
            info = tarfile.TarInfo(name)
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
    _fail_then_fix(app, user_a, buf.getvalue(), "unsafe path", "Traversal")


def test_malformed_archive_fails_and_retry_recovers(app, user_a) -> None:
    _fail_then_fix(app, user_a, b"\x1f\x8bnot really gzip", "malformed", "Malformed")


def test_oversized_archive_fails(app, user_a) -> None:
    app.state.ingestion_worker.max_archive_bytes = 100
    _, _, proj = linked_project(user_a, "Oversized")
    snap = ingest(user_a, proj["id"])
    assert snap["status"] == "failed" and "larger than the 100-byte limit" in snap["error"]


def test_too_many_files_fails(app, user_a) -> None:
    from app.services.ingestion_archive import Limits

    app.state.ingestion_worker.limits = Limits(max_files=3, max_file_bytes=10_000, max_total_bytes=1_000_000)
    _, _, proj = linked_project(user_a, "Many files")
    snap = ingest(user_a, proj["id"])
    assert snap["status"] == "failed" and "more than 3 files" in snap["error"]


def test_symlinks_in_the_archive_are_skipped(app, user_a) -> None:
    gh(app).tarball_override = lambda name, sha: build_tarball({"a.txt": b"a"}, "top",
                                                               symlinks={"link": "/etc/passwd", "up": "../../x"})
    _, _, proj = linked_project(user_a, "Symlinks")
    snap = ingest(user_a, proj["id"])
    assert snap["status"] == "completed" and snap["skipped"] == {"symlink": 2} and snap["file_count"] == 1


def test_one_ingestion_at_a_time_per_repository(app, user_a, sync_engine) -> None:
    _, _, proj = linked_project(user_a, "Busy")
    app.state.ingestion_worker.stop()  # keep the first request queued
    first = user_a.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={"branch": "main"})
    assert first.status_code == 202
    second = user_a.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={"branch": "develop"})
    assert second.status_code == 409 and "being ingested" in second.json()["detail"]
    same = user_a.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={"branch": "main"})
    assert same.status_code == 200 and same.json()["id"] == first.json()["id"]
    app.state.ingestion_worker.start()
    assert wait_snapshot(user_a, first.json()["id"])["status"] == "completed"


def test_retry_only_for_failed_snapshots(user_a) -> None:
    _, _, proj = linked_project(user_a, "Retry")
    snap = ingest(user_a, proj["id"])
    assert user_a.post(f"{API}/snapshots/{snap['id']}/retry").status_code == 409


def test_recovery_marks_interrupted_ingestion_failed(app, user_a, sync_engine) -> None:
    _, _, proj = linked_project(user_a, "Crash")
    snap = ingest(user_a, proj["id"])
    with sync_engine.begin() as c:
        c.execute(text("UPDATE repository_snapshots SET status='ingesting' WHERE id = :s"), {"s": snap["id"]})
    report = app.state.ingestion_worker.recover()
    assert report["interrupted"] == [snap["id"]]
    after = user_a.get(f"{API}/snapshots/{snap['id']}").json()
    assert after["status"] == "failed" and after["error"].startswith("Interrupted")
    assert user_a.post(f"{API}/snapshots/{snap['id']}/retry").status_code == 202
    assert wait_snapshot(user_a, snap["id"])["status"] == "completed"


def test_archived_projects_cannot_link_or_ingest(user_a) -> None:
    _, _, proj = linked_project(user_a, "Archived")
    user_a.patch(f"{API}/projects/{proj['id']}", json={"status": "archived"})
    assert user_a.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={}).status_code == 409


def test_snapshot_request_limit_per_user(app, user_a) -> None:
    app.state.settings.ingest_max_requests_per_hour = 1
    _, _, proj = linked_project(user_a, "Limited")
    ingest(user_a, proj["id"])
    res = user_a.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={"branch": "develop"})
    assert res.status_code == 429 and int(res.headers["Retry-After"]) > 0


# --- tokens, revocation and GitHub errors ------------------------------------------------------------

def test_installation_tokens_are_encrypted_bound_and_never_returned(app, user_a, sync_engine) -> None:
    ws, conn, proj = linked_project(user_a, "Tokens")
    snap = ingest(user_a, proj["id"])
    plaintext = f"mock-installation-token-{MOCK_INSTALLATION_ID}"
    with sync_engine.connect() as c:
        row = c.execute(text("SELECT ciphertext, key_id FROM github_installation_tokens WHERE connection_id = :c"),
                        {"c": conn["id"]}).one()
        audit = c.execute(text("SELECT string_agg(details::text, ' ') FROM audit_logs")).scalar_one()
    assert plaintext not in row.ciphertext and row.ciphertext.startswith("v1.test.") and row.key_id == "test"
    cipher = app.state.github.tokens.cipher
    assert cipher.decrypt(row.ciphertext, context=f"github_installation_token:{conn['id']}") == plaintext
    from app.security.credentials import CredentialError
    with pytest.raises(CredentialError):
        cipher.decrypt(row.ciphertext, context=f"github_installation_token:{uuid.uuid4()}")
    responses = [user_a.get(f"{API}{p}").text for p in (
        f"/workspaces/{ws['id']}/github/connections", f"/workspaces/{ws['id']}/github/connections/{conn['id']}/repositories",
        f"/projects/{proj['id']}/repository", f"/projects/{proj['id']}/repository/snapshots", f"/snapshots/{snap['id']}",
        "/github/status")]
    for body in responses + [audit]:
        assert "mock-installation-token" not in body and "mock-user-token" not in body and "ciphertext" not in body


def test_tampered_token_cache_is_replaced_not_trusted(app, user_a, sync_engine) -> None:
    ws, conn, proj = linked_project(user_a, "Tamper")
    with sync_engine.begin() as c:
        c.execute(text("UPDATE github_installation_tokens SET ciphertext = 'v1.test.AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'"))
    before = gh(app).calls.count("create_installation_token")
    assert user_a.get(f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}/repositories").status_code == 200
    assert gh(app).calls.count("create_installation_token") == before + 1  # re-minted, garbage ignored


def test_disconnect_revokes_and_blocks_use_until_reconnected(app, user_a, sync_engine) -> None:
    ws, conn, proj = linked_project(user_a, "Disconnect")
    snap = ingest(user_a, proj["id"])
    res = user_a.delete(f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}")
    assert res.status_code == 200 and res.json()["status"] == "revoked" and res.json()["revoked_at"]
    assert "installation" in gh(app).revoked_tokens
    with sync_engine.connect() as c:
        assert c.execute(text("SELECT count(*) FROM github_installation_tokens")).scalar_one() == 0
    assert user_a.get(f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}/repositories").status_code == 409
    assert user_a.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={"branch": "develop"}).status_code == 409
    # Stored snapshots stay readable history.
    assert user_a.get(f"{API}/snapshots/{snap['id']}/file", params={"path": "README.md"}).status_code == 200
    assert user_a.delete(f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}").status_code == 200  # idempotent
    again = connect(user_a, ws["id"])
    assert again["id"] == conn["id"] and again["status"] == "active"  # same installation reactivated
    assert user_a.get(f"{API}/projects/{proj['id']}/repository").json()["connection_status"] == "active"


def test_installation_removed_on_github_marks_connection_revoked(app, user_a, sync_engine) -> None:
    ws, conn, proj = linked_project(user_a, "Removed")
    with sync_engine.begin() as c:
        c.execute(text("DELETE FROM github_installation_tokens"))
    gh(app).fail["create_installation_token"] = GitHubAuthError("revoked")
    res = user_a.post(f"{API}/projects/{proj['id']}/repository/snapshots", json={})
    assert res.status_code == 409 and "reconnect" in res.json()["detail"]
    statuses = [c["status"] for c in user_a.get(f"{API}/workspaces/{ws['id']}/github/connections").json()]
    assert statuses == ["revoked"]


@pytest.mark.parametrize(("error", "status", "detail"), [
    (GitHubRateLimited("limited", retry_after=42), 429, "rate limit"),
    (GitHubUnavailable("upstream secret detail"), 503, "GitHub is unavailable"),
])
def test_github_errors_are_mapped_and_generic(app, user_a, error, status, detail) -> None:
    ws = workspace(user_a)
    conn = connect(user_a, ws["id"])
    gh(app).fail["list_repositories"] = error
    res = user_a.get(f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}/repositories")
    assert res.status_code == status and detail in res.json()["detail"] and "secret" not in res.text
    if status == 429:
        assert res.headers["Retry-After"] == "42"


def test_github_errors_during_ingestion_fail_the_snapshot_safely(app, user_a) -> None:
    _, _, proj = linked_project(user_a, "Upstream")
    gh(app).fail["download_tarball"] = GitHubUnavailable("internal detail")
    snap = ingest(user_a, proj["id"])
    assert snap["status"] == "failed" and "unavailable" in snap["error"] and "internal detail" not in snap["error"]


def test_github_requests_are_rate_limited_per_user(test_db_url, clean_db) -> None:
    from fastapi.testclient import TestClient

    from api_helpers import CSRF
    from app.main import create_app

    app = create_app(Settings(_env_file=None, env="test", database_url=test_db_url, github_provider="mock",
                              credential_encryption_key=generate_key_spec(), github_requests_per_minute=3))
    with TestClient(app, headers=CSRF) as c:
        register(c, "ratelimited@example.com")
        ws = workspace(c)
        conn = connect(c, ws["id"])  # connect start + callback = 2 requests
        url = f"{API}/workspaces/{ws['id']}/github/connections/{conn['id']}/repositories"
        assert c.get(url).status_code == 200
        res = c.get(url)
        assert res.status_code == 429 and int(res.headers["Retry-After"]) > 0


def test_github_responses_carry_no_secret_fields(user_a) -> None:
    ws, conn, proj = linked_project(user_a, "Fields")
    payload = json.dumps([user_a.get(f"{API}/workspaces/{ws['id']}/github/connections").json(),
                          user_a.get(f"{API}/projects/{proj['id']}/repository").json()])
    for forbidden in ("token", "secret", "private_key", "ciphertext", "state_hash"):
        assert forbidden not in payload


# --- agent contract: database-backed snapshot reader ------------------------------------------------

def test_db_snapshot_reader_implements_the_read_only_contract(app, user_a, sync_engine) -> None:
    from forge_control.contracts import RepoReader
    from forge_control.repository import RepositorySnapshotReader, SnapshotFileNotFound, SnapshotFileUnavailable
    from sqlalchemy.orm import sessionmaker

    from app.services.snapshot_reader import DbSnapshotReader, SnapshotNotReady

    _, _, proj = linked_project(user_a, "Reader")
    snap = ingest(user_a, proj["id"])
    maker = sessionmaker(sync_engine)
    reader = DbSnapshotReader(maker, uuid.UUID(snap["id"]))
    assert isinstance(reader, RepositorySnapshotReader) and isinstance(reader, RepoReader)
    info = reader.info()
    assert info.commit_sha == snap["commit_sha"] and info.repository.full_name == "forgeos-demo/sample-service"
    assert info.simulated is True and info.skipped == {"secret": 2, "excluded_dir": 1}
    assert reader.list_dir().directories == ("assets", "docs", "src", "tests")
    assert reader.read_file("README.md").startswith("# Sample service")
    assert [f.path for f in reader.list_files("src")] == ["src/sample_service/__init__.py", "src/sample_service/app.py"]
    with pytest.raises(SnapshotFileUnavailable):
        reader.read_file("assets/logo.png")
    with pytest.raises(SnapshotFileNotFound):
        reader.read_file(".env")  # never indexed
    with sync_engine.begin() as c:
        c.execute(text("UPDATE repository_snapshots SET status='failed' WHERE id = :s"), {"s": snap["id"]})
    with pytest.raises(SnapshotNotReady):
        DbSnapshotReader(maker, uuid.UUID(snap["id"]))
