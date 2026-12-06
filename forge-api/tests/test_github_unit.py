"""Phase 4 unit tests without a database: credential encryption, archive safety, the real GitHub App
provider against a mocked transport, and GitHub configuration rules."""

import base64
import gzip
import io
import json
import tarfile
import time

import httpx2
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.core.config import Settings
from app.integrations.github import (
    READ_ONLY_PERMISSIONS,
    GitHubArchiveTooLarge,
    GitHubAuthError,
    GitHubNotFound,
    GitHubRateLimited,
    GitHubUnavailable,
)
from app.integrations.github.app_provider import GitHubAppProvider
from app.integrations.github.mock import SAMPLE_FILES, build_tarball
from app.main import UnsafeConfiguration, create_app
from app.security.credentials import CredentialCipher, CredentialError, generate_key_spec, parse_key_spec
from app.services.ingestion_archive import IngestionFailed, Limits, parse_archive

LIMITS = Limits(max_files=100, max_file_bytes=10_000, max_total_bytes=1_000_000)


# --- credential encryption ------------------------------------------------------------------------

def test_encrypt_decrypt_round_trip_and_format() -> None:
    cipher = CredentialCipher(generate_key_spec("k1"))
    sealed = cipher.encrypt("ghs_secret-token-value", context="github_installation_token:abc")
    assert sealed.startswith("v1.k1.") and "ghs_secret" not in sealed
    assert cipher.decrypt(sealed, context="github_installation_token:abc") == "ghs_secret-token-value"
    assert cipher.encrypt("same", context="c") != cipher.encrypt("same", context="c")  # random nonce


@pytest.mark.parametrize("mutate", [
    lambda t: t[:-2] + ("A" if t[-2] != "A" else "B") + t[-1],  # flip ciphertext/tag bytes
    lambda t: t.replace("v1.", "v2.", 1),
    lambda t: t.rsplit(".", 1)[0] + ".AAAA",
    lambda t: "garbage",
])
def test_tampered_ciphertext_is_rejected(mutate) -> None:
    cipher = CredentialCipher(generate_key_spec())
    sealed = cipher.encrypt("token", context="ctx")
    with pytest.raises(CredentialError):
        cipher.decrypt(mutate(sealed), context="ctx")


def test_ciphertext_is_bound_to_its_context_and_key() -> None:
    cipher = CredentialCipher(generate_key_spec("k1"))
    sealed = cipher.encrypt("token", context="github_installation_token:row-1")
    with pytest.raises(CredentialError):
        cipher.decrypt(sealed, context="github_installation_token:row-2")  # copied onto another row
    with pytest.raises(CredentialError):
        CredentialCipher(generate_key_spec("k1")).decrypt(sealed, context="github_installation_token:row-1")


def test_key_rotation_with_retired_keys() -> None:
    old_spec, new_spec = generate_key_spec("old"), generate_key_spec("new")
    sealed_old = CredentialCipher(old_spec).encrypt("token", context="c")
    rotated = CredentialCipher(new_spec, [old_spec])
    assert rotated.decrypt(sealed_old, context="c") == "token"
    assert rotated.needs_reencryption(sealed_old) is True
    assert rotated.needs_reencryption(rotated.encrypt("token", context="c")) is False
    with pytest.raises(CredentialError, match="no decryption key"):
        CredentialCipher(new_spec).decrypt(sealed_old, context="c")


@pytest.mark.parametrize("spec", ["", "k1", "k1:", "bad id!:" + "A" * 43, "k1:" + base64.urlsafe_b64encode(b"x" * 16).decode(),
                                  "k1:not base64!!"])
def test_invalid_key_specs_rejected(spec) -> None:
    with pytest.raises(CredentialError):
        parse_key_spec(spec)


def test_duplicate_key_ids_rejected_and_repr_hides_keys() -> None:
    spec = generate_key_spec("k1")
    with pytest.raises(CredentialError):
        CredentialCipher(spec, [generate_key_spec("k1")])
    assert spec.split(":", 1)[1] not in repr(CredentialCipher(spec))


def test_errors_never_contain_plaintext() -> None:
    cipher = CredentialCipher(generate_key_spec())
    sealed = cipher.encrypt("very-secret-token", context="a")
    with pytest.raises(CredentialError) as exc:
        cipher.decrypt(sealed, context="b")
    assert "very-secret-token" not in str(exc.value)


# --- archive safety -------------------------------------------------------------------------------

def _tar(members, top="owner-repo-abc1234", *, raw_names=False) -> bytes:
    """members: list of (name, data | ('symlink'|'hardlink'|'fifo'|'dir', target))."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.PAX_FORMAT) as tar:
        root = tarfile.TarInfo(top)
        root.type = tarfile.DIRTYPE
        tar.addfile(root)
        for name, data in members:
            info = tarfile.TarInfo(name if raw_names else f"{top}/{name}")
            if isinstance(data, tuple):
                kind, target = data
                info.type = {"symlink": tarfile.SYMTYPE, "hardlink": tarfile.LNKTYPE, "fifo": tarfile.FIFOTYPE,
                             "dir": tarfile.DIRTYPE}[kind]
                info.linkname = target
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_sample_fixture_is_filtered_and_classified() -> None:
    result = parse_archive(build_tarball(SAMPLE_FILES, "forgeos-demo-sample-service-1234567"), LIMITS)
    paths = {f.path: f for f in result.files}
    assert ".env" not in paths and "deploy/server.pem" not in paths and "node_modules/left-pad/index.js" not in paths
    assert paths[".env.example"].content_status == "stored"  # placeholder templates stay
    assert paths["assets/logo.png"].content_status == "binary" and paths["assets/logo.png"].content is None
    assert paths["README.md"].content.startswith("# Sample service")
    assert len(paths["README.md"].sha256) == 64
    assert result.skipped == {"secret": 2, "excluded_dir": 1}


# NUL cannot be represented in a tar member name (readers truncate it), so it is covered by the
# forge-control path-normalization tests instead.
@pytest.mark.parametrize("name", ["../evil.txt", "a/../../evil.txt", "dir/..", "a\\..\\b", "C:/evil"])
def test_path_traversal_and_unsafe_names_reject_the_archive(name) -> None:
    with pytest.raises(IngestionFailed, match="unsafe path|layout|malformed"):
        parse_archive(_tar([(name, b"x")]), LIMITS)


@pytest.mark.parametrize("name", ["/etc/passwd", "../outside/file", "other-top/file.txt"])
def test_members_outside_the_single_top_directory_are_rejected(name) -> None:
    archive = _tar([("owner-repo-abc1234/ok.txt", b"ok"), (name, b"x")], raw_names=True)
    with pytest.raises(IngestionFailed):
        parse_archive(archive, LIMITS)


def test_symlinks_hardlinks_and_special_files_are_never_followed() -> None:
    data = _tar([("ok.txt", b"ok"), ("link", ("symlink", "/etc/passwd")), ("up", ("symlink", "../../secret")),
                 ("hard", ("hardlink", "owner-repo-abc1234/ok.txt")), ("pipe", ("fifo", ""))])
    result = parse_archive(data, LIMITS)
    assert [f.path for f in result.files] == ["ok.txt"]
    assert result.skipped == {"symlink": 3, "special_file": 1}


def test_file_count_limit() -> None:
    with pytest.raises(IngestionFailed, match="more than 3 files"):
        parse_archive(_tar([(f"f{i}.txt", b"x") for i in range(4)]), Limits(3, 10_000, 1_000_000))


def test_oversized_file_keeps_metadata_and_hash_only() -> None:
    big = b"a" * 20_000
    [f] = parse_archive(_tar([("big.txt", big)]), LIMITS).files
    assert f.content_status == "too_large" and f.content is None and f.size == 20_000
    import hashlib
    assert f.sha256 == hashlib.sha256(big).hexdigest()


def test_total_content_limit() -> None:
    with pytest.raises(IngestionFailed, match="total size limit"):
        parse_archive(_tar([(f"f{i}.txt", b"a" * 9_000) for i in range(5)]), Limits(100, 10_000, 30_000))


def test_decompression_bomb_is_stopped_while_streaming() -> None:
    bomb = _tar([("node_modules/zeros.bin", b"\0" * 20_000_000)])  # excluded dir: still decompressed while skipping
    assert len(bomb) < 100_000
    with pytest.raises(IngestionFailed, match="expands beyond"):
        parse_archive(bomb, Limits(100, 10_000, 1_000_000))


@pytest.mark.parametrize("data", [b"", b"not a tarball", gzip.compress(b"not a tar"), _tar([("a.txt", b"x")])[:60]])
def test_malformed_archives_fail_cleanly(data) -> None:
    with pytest.raises(IngestionFailed):
        parse_archive(data, LIMITS)


def test_duplicate_paths_reject_the_archive() -> None:
    with pytest.raises(IngestionFailed, match="duplicate"):
        parse_archive(_tar([("a.txt", b"1"), ("./a.txt", b"2")]), LIMITS)


def test_invalid_utf8_and_nul_are_binary() -> None:
    files = {f.path: f.content_status for f in parse_archive(_tar([("a.bin", b"\xff\xfe"), ("b.txt", b"a\0b")]), LIMITS).files}
    assert files == {"a.bin": "binary", "b.txt": "binary"}


def test_parser_never_writes_to_disk(tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    parse_archive(build_tarball(SAMPLE_FILES, "top"), LIMITS)
    assert list(tmp_path.iterdir()) == []


# --- real GitHub App provider (mocked transport) -------------------------------------------------

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                        serialization.NoEncryption()).decode()


def _provider(handler, **kw) -> GitHubAppProvider:
    return GitHubAppProvider(app_id="12345", app_slug="forgeos-test", client_id="Iv1.client", client_secret="client-secret",
                             private_key_pem=PEM, callback_url="https://forge.example.com/api/v1/github/callback",
                             transport=httpx2.MockTransport(handler), clock=lambda: 1_800_000_000, **kw)


def _b64(seg: str) -> bytes:
    return base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4))


def test_app_jwt_is_rs256_short_lived_and_verifiable() -> None:
    token = _provider(lambda r: httpx2.Response(200)).app_jwt()
    header, payload, sig = token.split(".")
    assert json.loads(_b64(header)) == {"alg": "RS256", "typ": "JWT"}
    claims = json.loads(_b64(payload))
    assert claims == {"iat": 1_800_000_000 - 60, "exp": 1_800_000_000 + 540, "iss": "12345"}
    KEY.public_key().verify(_b64(sig), f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())


def test_installation_token_requests_read_only_permissions() -> None:
    seen = {}

    def handler(request):
        seen["path"], seen["body"] = request.url.path, json.loads(request.content)
        seen["auth"] = request.headers["authorization"]
        return httpx2.Response(201, json={"token": "ghs_x", "expires_at": "2027-01-01T00:00:00Z"})

    token = _provider(handler).create_installation_token(42)
    assert seen["path"] == "/app/installations/42/access_tokens"
    assert seen["body"] == {"permissions": READ_ONLY_PERMISSIONS} == {"permissions": {"contents": "read", "metadata": "read"}}
    assert seen["auth"].startswith("Bearer ey") and "ghs_x" not in repr(token)


@pytest.mark.parametrize(("response", "error"), [
    (httpx2.Response(401), GitHubAuthError),
    (httpx2.Response(403), GitHubAuthError),
    (httpx2.Response(404), GitHubNotFound),
    (httpx2.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(time.time()) + 30)}),
     GitHubRateLimited),
    (httpx2.Response(429, headers={"retry-after": "12"}), GitHubRateLimited),
    (httpx2.Response(502, text="upstream secret detail"), GitHubUnavailable),
])
def test_github_errors_are_typed_and_generic(response, error) -> None:
    with pytest.raises(error) as exc:
        _provider(lambda r: response).get_repository("ghs_token-value", 1)
    assert "ghs_token-value" not in str(exc.value) and "secret detail" not in str(exc.value)


def test_network_errors_map_to_unavailable() -> None:
    def boom(request):
        raise httpx2.ConnectError("dns failure")
    with pytest.raises(GitHubUnavailable):
        _provider(boom).list_repositories("t", page=1, per_page=10)


def test_repository_listing_pagination() -> None:
    repo = {"id": 7, "owner": {"login": "acme"}, "name": "api", "default_branch": "main", "private": True,
            "html_url": "https://github.com/acme/api", "pushed_at": "2026-12-01T00:00:00Z"}
    page = _provider(lambda r: httpx2.Response(200, json={"total_count": 3, "repositories": [repo]})) \
        .list_repositories("t", page=1, per_page=1)
    assert page.has_more is True and page.repositories[0].full_name == "acme/api" and page.repositories[0].private


def test_code_exchange_without_token_is_an_auth_error() -> None:
    with pytest.raises(GitHubAuthError):
        _provider(lambda r: httpx2.Response(200, json={"error": "bad_verification_code"})).exchange_code("abc")


def test_tarball_redirect_must_stay_on_github_hosts_and_drops_authorization() -> None:
    seen = []

    def handler(request):
        seen.append((request.url.host, request.headers.get("authorization")))
        if request.url.host == "api.github.com":
            return httpx2.Response(302, headers={"location": "https://codeload.github.com/acme/api/tar.gz/abc"})
        return httpx2.Response(200, content=b"archive-bytes")

    assert _provider(handler).download_tarball("ghs_tok", "acme/api", "a" * 40, max_bytes=100) == b"archive-bytes"
    assert seen[0] == ("api.github.com", "Bearer ghs_tok") and seen[1] == ("codeload.github.com", None)

    evil = _provider(lambda r: httpx2.Response(302, headers={"location": "https://evil.example.com/steal"}))
    with pytest.raises(GitHubUnavailable, match="unexpected host"):
        evil.download_tarball("ghs_tok", "acme/api", "a" * 40, max_bytes=100)


def test_tarball_size_is_capped_while_streaming() -> None:
    def handler(request):
        if request.url.host == "api.github.com":
            return httpx2.Response(302, headers={"location": "https://codeload.github.com/x"})
        return httpx2.Response(200, content=b"x" * 1000)
    with pytest.raises(GitHubArchiveTooLarge):
        _provider(handler).download_tarball("t", "acme/api", "a" * 40, max_bytes=999)


def test_invalid_private_key_is_rejected() -> None:
    from app.integrations.github import GitHubError
    with pytest.raises(GitHubError):
        GitHubAppProvider(app_id="1", app_slug="s", client_id="c", client_secret="x", private_key_pem="not a key",
                          callback_url="https://x/api/v1/github/callback")


def test_authorize_url_points_at_the_app_installation_page() -> None:
    url = _provider(lambda r: httpx2.Response(200)).authorize_url("STATE123")
    assert url == "https://github.com/apps/forgeos-test/installations/new?state=STATE123"


# --- configuration rules ----------------------------------------------------------------------------

def test_github_requires_an_encryption_key_in_every_environment() -> None:
    with pytest.raises(UnsafeConfiguration, match="FORGE_CREDENTIAL_ENCRYPTION_KEY"):
        create_app(Settings(_env_file=None, github_provider="mock"))


def test_invalid_encryption_key_fails_startup_without_leaking_it() -> None:
    bad = "k1:" + base64.urlsafe_b64encode(b"short-key-material").decode()
    with pytest.raises(UnsafeConfiguration) as exc:
        create_app(Settings(_env_file=None, credential_encryption_key=bad))
    assert "short-key-material" not in str(exc.value) and bad not in str(exc.value)


def test_callback_must_be_an_allowed_origin_with_the_fixed_path() -> None:
    key = generate_key_spec()
    for url in ("https://evil.example.com/api/v1/github/callback", "http://localhost:3000/other",
                "http://localhost:3000/api/v1/github/callback?next=x"):
        problems = Settings(_env_file=None, github_provider="mock", credential_encryption_key=key,
                            github_callback_url=url).github_problems()
        assert any("FORGE_GITHUB_CALLBACK_URL" in p for p in problems), url
    assert Settings(_env_file=None, github_provider="mock", credential_encryption_key=key).github_problems() == []


def test_app_provider_requires_its_settings() -> None:
    problems = Settings(_env_file=None, github_provider="app", credential_encryption_key=generate_key_spec()).github_problems()
    for name in ("FORGE_GITHUB_APP_ID", "FORGE_GITHUB_APP_SLUG", "FORGE_GITHUB_CLIENT_ID", "FORGE_GITHUB_CLIENT_SECRET",
                 "FORGE_GITHUB_PRIVATE_KEY"):
        assert any(name in p for p in problems), name


def test_production_refuses_the_mock_github_provider_and_plain_http() -> None:
    base = {"env": "production", "database_url": "postgresql+psycopg://u:p@127.0.0.1:1/x_test",
            "allowed_origins": ["https://forge.example.com"], "credential_encryption_key": generate_key_spec()}
    assert any("mock" in p for p in Settings(_env_file=None, github_provider="mock", **base).production_problems())
    app_problems = Settings(_env_file=None, github_provider="app", github_api_url="http://ghe.internal",
                            **base).production_problems()
    assert any("FORGE_GITHUB_API_URL must use https" in p for p in app_problems)


# --- Phase 4.1: secondary rate limits, http status, GitHub Enterprise Server -------------------------------

def test_secondary_rate_limit_is_not_an_auth_error() -> None:
    """403 + retry-after with quota left is GitHub's secondary limit: it must never revoke a connection."""
    response = httpx2.Response(403, headers={"retry-after": "17", "x-ratelimit-remaining": "4000"})
    with pytest.raises(GitHubRateLimited) as exc:
        _provider(lambda r: response).create_installation_token(1)
    assert exc.value.retry_after == 17 and exc.value.http_status == 403


def test_auth_errors_carry_the_http_status() -> None:
    for code in (401, 403):
        with pytest.raises(GitHubAuthError) as exc:
            _provider(lambda r, code=code: httpx2.Response(code)).get_repository("t", 1)
        assert exc.value.http_status == code


def _ghes(handler) -> GitHubAppProvider:
    return GitHubAppProvider(app_id="1", app_slug="forgeos", client_id="c", client_secret="s", private_key_pem=PEM,
                             callback_url="https://forge.corp.example/api/v1/github/callback",
                             api_url="https://ghe.corp.example/api/v3", web_url="https://ghe.corp.example",
                             transport=httpx2.MockTransport(handler), clock=lambda: 1_800_000_000)


def test_enterprise_server_urls_are_used_for_every_call() -> None:
    seen = []

    def handler(request):
        seen.append(str(request.url))
        if request.url.path.endswith("/access_token"):
            return httpx2.Response(200, json={"access_token": "u"})
        return httpx2.Response(200, json={"installations": []})

    provider = _ghes(handler)
    assert provider.authorize_url("S" * 43) == f"https://ghe.corp.example/apps/forgeos/installations/new?state={'S' * 43}"
    provider.exchange_code("abc")
    provider.user_installation_ids("u")
    assert seen == ["https://ghe.corp.example/login/oauth/access_token",
                    "https://ghe.corp.example/api/v3/user/installations?per_page=100&page=1"]


def test_enterprise_tarball_redirect_to_its_own_host_is_allowed_but_not_elsewhere() -> None:
    def handler(request):
        if request.url.path.startswith("/api/v3/"):
            return httpx2.Response(302, headers={"location": "https://ghe.corp.example/_codeload/acme/api/tar.gz/abc"})
        return httpx2.Response(200, content=b"tar")
    assert _ghes(handler).download_tarball("t", "acme/api", "a" * 40, max_bytes=10) == b"tar"
    with pytest.raises(GitHubUnavailable):
        _ghes(lambda r: httpx2.Response(302, headers={"location": "https://codeload.github.com/x"}))             .download_tarball("t", "acme/api", "a" * 40, max_bytes=10)
