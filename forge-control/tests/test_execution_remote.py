"""Remote execution contract: reusable conformance suite + fake-provider scenarios. Nothing is executed."""

from __future__ import annotations

import pytest

from forge_control.execution.remote import (
    ACTIVE,
    FINISHED,
    KNOWN_REGISTRIES,
    TRANSITIONS,
    BoundedLog,
    Bundle,
    DisabledRemoteProvider,
    FakeRemoteProvider,
    IllegalTransition,
    InvalidBundle,
    NetworkPolicy,
    PolicyViolation,
    PreviewDenied,
    PreviewSigner,
    RemoteExecutionProvider,
    RemoteLimits,
    RemoteState,
    RemoteUnavailable,
    UnknownSession,
)
from forge_control.execution.sandbox import CancelToken

S = RemoteState
FILES = {"package.json": '{"name": "demo"}', "app/page.tsx": "export default function Page() { return null }"}


def bundle(files=FILES):
    return Bundle.from_files(files)


# =====================================================================================================================
# Conformance suite: every RemoteExecutionProvider that can run sessions must pass this. Subclass it and implement
# make_provider() (and verify_preview() if the provider has its own signer).
# =====================================================================================================================


class RemoteProviderConformance:
    owner = "user-1"

    def make_provider(self) -> RemoteExecutionProvider:
        raise NotImplementedError

    def verify_preview(self, provider, token, *, owner_id, session_id) -> None:
        provider.verify_preview(token, owner_id=owner_id, session_id=session_id)

    def started(self, provider):
        sid = provider.upload(bundle(), owner_id=self.owner).session_id
        provider.build(sid)
        grant = provider.start_preview(sid, ttl_s=300)
        return sid, grant

    def test_happy_path_lifecycle(self) -> None:
        p = self.make_provider()
        up = p.upload(bundle(), owner_id=self.owner)
        assert up.state is S.UPLOADED and up.owner_id == self.owner and up.content_hash == bundle().content_hash
        assert p.build(up.session_id).state is S.BUILT
        grant = p.start_preview(up.session_id, ttl_s=300)
        assert p.status(up.session_id).state is S.RUNNING
        assert grant.session_id == up.session_id and grant.owner_id == self.owner
        assert grant.url.startswith("https://") and "t=" in grant.url and grant.expires_at > 0
        assert p.stop(up.session_id).state is S.STOPPED
        p.cleanup(up.session_id)
        assert p.status(up.session_id).state is S.CLEANED

    def test_executed_code_is_truthful(self) -> None:
        p = self.make_provider()
        sid, _ = self.started(p)
        if not p.capabilities().executes_code:
            assert p.status(sid).executed_code is False
        p.cleanup(sid)

    def test_illegal_transitions_raise_and_do_not_change_state(self) -> None:
        p = self.make_provider()
        sid = p.upload(bundle(), owner_id=self.owner).session_id
        for call in (lambda: p.start_preview(sid), lambda: p.stop(sid)):
            with pytest.raises(IllegalTransition):
                call()
            assert p.status(sid).state is S.UPLOADED
        p.build(sid)
        with pytest.raises(IllegalTransition):
            p.build(sid)
        with pytest.raises(IllegalTransition):
            p.stop(sid)
        assert p.status(sid).state is S.BUILT
        p.cleanup(sid)
        for call in (lambda: p.build(sid), lambda: p.start_preview(sid), lambda: p.stop(sid), lambda: p.cancel(sid)):
            with pytest.raises(IllegalTransition):
                call()

    def test_unknown_sessions(self) -> None:
        p = self.make_provider()
        for call in (lambda: p.build("nope"), lambda: p.status("nope"), lambda: p.logs("nope"),
                     lambda: p.stop("nope"), lambda: p.start_preview("nope"), lambda: p.cancel("nope")):
            with pytest.raises(UnknownSession):
                call()
        p.cleanup("nope")  # idempotent no-op

    def test_cleanup_is_idempotent_from_every_reachable_state(self) -> None:
        p = self.make_provider()
        uploaded = p.upload(bundle(), owner_id=self.owner).session_id
        built = p.upload(bundle(), owner_id=self.owner).session_id
        p.build(built)
        running, _ = self.started(p)
        stopped, _ = self.started(p)
        p.stop(stopped)
        cancelled = p.upload(bundle(), owner_id=self.owner).session_id
        p.cancel(cancelled)
        for sid in (uploaded, built, running, stopped, cancelled):
            p.cleanup(sid)
            p.cleanup(sid)
            st = p.status(sid)
            assert st.state is S.CLEANED and st.preview_expires_at is None

    def test_cancel_active_session_then_cleanup(self) -> None:
        p = self.make_provider()
        sid, _ = self.started(p)
        st = p.cancel(sid)
        assert st.state is S.CANCELLED and st.failure == "cancelled" and st.preview_expires_at is None
        assert p.cancel(sid).state is S.CANCELLED  # repeat cancel is harmless
        p.cleanup(sid)
        assert p.status(sid).state is S.CLEANED

    def test_cancel_token_stops_build(self) -> None:
        p = self.make_provider()
        sid = p.upload(bundle(), owner_id=self.owner).session_id
        token = CancelToken()
        token.cancel()
        assert p.build(sid, token).state is S.CANCELLED
        p.cleanup(sid)

    def test_preview_grant_is_signed_and_owner_bound(self) -> None:
        p = self.make_provider()
        sid, grant = self.started(p)
        self.verify_preview(p, grant.token, owner_id=self.owner, session_id=sid)
        with pytest.raises(PreviewDenied):
            self.verify_preview(p, grant.token, owner_id="someone-else", session_id=sid)
        with pytest.raises(PreviewDenied):
            self.verify_preview(p, grant.token, owner_id=self.owner, session_id="other-session")
        with pytest.raises(PreviewDenied):
            self.verify_preview(p, grant.token[:-2] + "xx", owner_id=self.owner, session_id=sid)
        assert grant.token not in repr(grant)
        p.cleanup(sid)

    def test_preview_ttl_bounds(self) -> None:
        p = self.make_provider()
        sid = p.upload(bundle(), owner_id=self.owner).session_id
        p.build(sid)
        for ttl in (0, 29, 3601):
            with pytest.raises(PolicyViolation):
                p.start_preview(sid, ttl_s=ttl)
        assert p.status(sid).state is S.BUILT
        p.cleanup(sid)

    def test_logs_are_incremental(self) -> None:
        p = self.make_provider()
        sid, _ = self.started(p)
        first = p.logs(sid)
        assert first.lines and first.next_offset >= len(first.lines)
        p.stop(sid)
        newer = p.logs(sid, since=first.next_offset)
        full = p.logs(sid)
        assert newer.lines and full.lines == first.lines + newer.lines and newer.next_offset == full.next_offset
        p.cleanup(sid)

    def test_sessions_are_independent(self) -> None:
        p = self.make_provider()
        a = p.upload(bundle(), owner_id="a").session_id
        b = p.upload(bundle({"x.txt": "x"}), owner_id="b").session_id
        assert a != b
        p.build(a)
        p.cleanup(b)
        assert p.status(a).state is S.BUILT and p.status(b).state is S.CLEANED
        assert p.status(a).owner_id == "a"
        p.cleanup(a)


class TestFakeProviderConformance(RemoteProviderConformance):
    def make_provider(self) -> RemoteExecutionProvider:
        return FakeRemoteProvider()


# =====================================================================================================================
# Fake-provider scenarios
# =====================================================================================================================


def test_fake_capabilities_are_honest() -> None:
    caps = FakeRemoteProvider().capabilities()
    assert caps.validated is False and caps.executes_code is False


def test_build_fail_is_reported_with_logs() -> None:
    p = FakeRemoteProvider(script={"build": "build_fail"})
    sid = p.upload(bundle(), owner_id="u").session_id
    st = p.build(sid)
    assert st.state is S.FAILED and st.failure == "build_failed" and not st.executed_code
    assert any("compilation failed" in line for line in p.logs(sid).lines)
    with pytest.raises(IllegalTransition):
        p.start_preview(sid)
    p.cleanup(sid)
    assert p.status(sid).state is S.CLEANED


def test_build_timeout() -> None:
    p = FakeRemoteProvider(script={"build": "timeout"})
    sid = p.upload(bundle(), owner_id="u").session_id
    st = p.build(sid)
    assert st.state is S.TIMED_OUT and st.failure == "timeout" and "Wall-clock" in st.message


def test_wall_clock_limit_applies_to_slow_build_and_idle_sessions() -> None:
    p = FakeRemoteProvider(build_s=30)
    sid = p.upload(bundle(), owner_id="u", limits=RemoteLimits(wall_clock_s=10)).session_id
    assert p.build(sid).state is S.TIMED_OUT
    idle = p.upload(bundle(), owner_id="u", limits=RemoteLimits(wall_clock_s=60)).session_id
    p.advance(61)
    assert p.status(idle).state is S.TIMED_OUT
    with pytest.raises(IllegalTransition):
        p.build(idle)


def test_running_preview_times_out_and_grant_never_outlives_session() -> None:
    p = FakeRemoteProvider(build_s=1, start_s=1)
    sid = p.upload(bundle(), owner_id="u", limits=RemoteLimits(wall_clock_s=120)).session_id
    p.build(sid)
    grant = p.start_preview(sid, ttl_s=3600)
    assert grant.expires_at <= 120  # capped at the session deadline, not the requested TTL
    p.advance(200)
    st = p.status(sid)
    assert st.state is S.TIMED_OUT and st.preview_expires_at is None
    with pytest.raises(PreviewDenied):
        p.verify_preview(grant.token, owner_id="u", session_id=sid)


def test_preview_token_expires_after_ttl() -> None:
    p = FakeRemoteProvider()
    sid = p.upload(bundle(), owner_id="u").session_id
    p.build(sid)
    grant = p.start_preview(sid, ttl_s=60)
    p.verify_preview(grant.token, owner_id="u", session_id=sid)
    p.advance(61)
    with pytest.raises(PreviewDenied, match="expired"):
        p.verify_preview(grant.token, owner_id="u", session_id=sid)


@pytest.mark.parametrize("op", ["upload", "build", "start_preview"])
def test_provider_down_is_retryable_and_leaves_state_unchanged(op) -> None:
    p = FakeRemoteProvider(script={op: "provider_down"})
    if op == "upload":
        with pytest.raises(RemoteUnavailable) as exc:
            p.upload(bundle(), owner_id="u")
        assert exc.value.retryable
        return
    sid = p.upload(bundle(), owner_id="u").session_id
    if op == "start_preview":
        p.build(sid)
    before = p.status(sid).state
    with pytest.raises(RemoteUnavailable) as exc:
        p.build(sid) if op == "build" else p.start_preview(sid)
    assert exc.value.retryable and p.status(sid).state is before


def test_oom_during_build_and_while_running() -> None:
    p = FakeRemoteProvider(script={"build": "oom"})
    sid = p.upload(bundle(), owner_id="u", limits=RemoteLimits(memory_mb=256)).session_id
    st = p.build(sid)
    assert st.state is S.FAILED and st.failure == "oom" and "256 MB" in st.message
    p2 = FakeRemoteProvider(script={"running": "oom"})
    sid2 = p2.upload(bundle(), owner_id="u").session_id
    p2.build(sid2)
    p2.start_preview(sid2)
    st2 = p2.status(sid2)
    assert st2.state is S.FAILED and st2.failure == "oom" and st2.preview_expires_at is None


def test_oom_on_start_preview() -> None:
    p = FakeRemoteProvider(script={"start_preview": "oom"})
    sid = p.upload(bundle(), owner_id="u").session_id
    p.build(sid)
    with pytest.raises(RemoteUnavailable):
        p.start_preview(sid)
    assert p.status(sid).failure == "oom"


def test_cleanup_releases_bundle_and_is_recorded_once() -> None:
    p = FakeRemoteProvider()
    sid = p.upload(bundle(), owner_id="u").session_id
    p.cleanup(sid)
    p.cleanup(sid)
    assert p.cleanups == [sid]
    assert p._sessions[sid].bundle.files == {}  # contents released, hash kept for audit


def test_logs_redact_secrets_and_known_patterns() -> None:
    secret = "super-secret-registry-token-123"
    p = FakeRemoteProvider(secrets=[secret])
    sid = p.upload(bundle(), owner_id="u").session_id
    log = p._sessions[sid].log
    log.append(f"npm config set //registry.npmjs.org/:_authToken={secret}")
    log.append("token ghp_" + "a" * 36)
    log.append(f"echo {secret} done")  # no known pattern: only the explicit secrets list catches it
    lines = p.logs(sid).lines
    text = "\n".join(lines)
    assert secret not in text and "ghp_" + "a" * 36 not in text
    assert "[REDACTED:github_token]" in text and lines[-1] == "echo [REDACTED] done"


def test_invalid_script_rejected() -> None:
    with pytest.raises(ValueError):
        FakeRemoteProvider(script={"build": "explode"})
    with pytest.raises(ValueError):
        FakeRemoteProvider(script={"deploy": "oom"})


def test_upload_requires_validated_bundle_and_owner() -> None:
    p = FakeRemoteProvider()
    with pytest.raises(InvalidBundle):
        p.upload(FILES, owner_id="u")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        p.upload(bundle(), owner_id="")


def test_network_policy_is_logged() -> None:
    p = FakeRemoteProvider()
    sid = p.upload(bundle(), owner_id="u").session_id
    assert any("egress denied" in line for line in p.logs(sid).lines)
    sid2 = p.upload(bundle(), owner_id="u", network=NetworkPolicy(frozenset({"registry.npmjs.org"}))).session_id
    assert any("registry.npmjs.org" in line for line in p.logs(sid2).lines)


# =====================================================================================================================
# Building blocks
# =====================================================================================================================


@pytest.mark.parametrize("path", [
    "../etc/passwd", "a/../../b", "/abs/path", "C:/win", "c:rel", "a\\b", "a//b", "./a", "a/./b", "a/", "",
    "file:stream", "a\x00b", "a\nb", "x" * 241,
])
def test_bundle_rejects_unsafe_paths(path) -> None:
    with pytest.raises(InvalidBundle):
        Bundle.from_files({path: "x"})


def test_bundle_caps() -> None:
    with pytest.raises(InvalidBundle):
        Bundle.from_files({})
    with pytest.raises(InvalidBundle, match="Too many files"):
        Bundle.from_files({f"f{i}.txt": "x" for i in range(4)}, max_files=3)
    with pytest.raises(InvalidBundle, match="File too large"):
        Bundle.from_files({"big.bin": b"x" * 11}, max_file_bytes=10)
    with pytest.raises(InvalidBundle, match="Bundle too large"):
        Bundle.from_files({"a": "x" * 6, "b": "y" * 6}, max_total_bytes=10)
    with pytest.raises(InvalidBundle, match="Duplicate"):
        Bundle.from_files({"App.tsx": "a", "app.tsx": "b"})


def test_bundle_hash_is_deterministic_and_content_sensitive() -> None:
    a = Bundle.from_files({"a.txt": "1", "b/c.txt": "2"})
    b = Bundle.from_files({"b/c.txt": "2", "a.txt": "1"})
    assert a.content_hash == b.content_hash and a.content_hash.startswith("sha256:")
    assert a.total_bytes == 2
    assert Bundle.from_files({"a.txt": "1", "b/c.txt": "3"}).content_hash != a.content_hash
    assert Bundle.from_files({"a.txt1": "", "b/c.txt": "2"}).content_hash != a.content_hash  # no boundary confusion


@pytest.mark.parametrize("kwargs", [{"cpus": 0.1}, {"cpus": 8}, {"memory_mb": 64}, {"memory_mb": 9000},
                                    {"disk_mb": 10}, {"disk_mb": 50_000}, {"wall_clock_s": 0}, {"wall_clock_s": 7200}])
def test_limits_validation(kwargs) -> None:
    with pytest.raises(PolicyViolation):
        RemoteLimits(**kwargs)


def test_network_policy_denies_by_default_and_allows_only_known_registries() -> None:
    deny = NetworkPolicy()
    assert deny.deny_all and not deny.allows("https://registry.npmjs.org/react")
    npm = NetworkPolicy(frozenset({"Registry.NPMJS.org"}))
    assert not npm.deny_all
    assert npm.allows("https://registry.npmjs.org/react")
    assert npm.allows("https://registry.npmjs.org:443/react")
    for url in ("http://registry.npmjs.org/react", "https://registry.npmjs.org:8443/x", "https://evil.com/",
                "https://user:pw@registry.npmjs.org/", "https://registry.npmjs.org.evil.com/", "https://pypi.org/",
                "ftp://registry.npmjs.org/", "https://[::1]/", "not a url", "https://registry.npmjs.org:bad/"):
        assert not npm.allows(url), url
    for host in ("evil.com", "localhost", "169.254.169.254", "registry.npmjs.org.evil.com"):
        with pytest.raises(PolicyViolation):
            NetworkPolicy(frozenset({host}))
    assert NetworkPolicy(frozenset(KNOWN_REGISTRIES)).allows("https://pypi.org/simple/")


def test_bounded_log_drops_oldest_and_truncates() -> None:
    log = BoundedLog(max_lines=3, max_bytes=10_000)
    for i in range(5):
        log.append(f"line {i}")
    chunk = log.read()
    assert chunk.lines == ("line 2", "line 3", "line 4") and chunk.dropped == 2 and chunk.next_offset == 5
    assert log.read(since=4).lines == ("line 4",) and log.read(since=5).lines == ()
    assert log.read(since=0).dropped == 2
    log.append("x" * 5000)
    assert log.read(since=5).lines[0].endswith("[truncated]")
    small = BoundedLog(max_lines=100, max_bytes=20)
    small.append("aaaaaaaa\nbbbbbbbb\ncccccccc")
    assert small.read().lines == ("bbbbbbbb", "cccccccc")


def test_preview_signer_rules() -> None:
    now = [1000.0]
    signer = PreviewSigner(b"k" * 32, clock=lambda: now[0])
    with pytest.raises(ValueError):
        PreviewSigner(b"short")
    with pytest.raises(ValueError):
        PreviewSigner(b"k" * 32, base_url="http://preview.example")
    grant = signer.issue("s1", "u1", 60)
    assert grant.expires_at == 1060 and "s1" in grant.url and "k" * 32 not in repr(signer)
    signer.verify(grant.token, owner_id="u1", session_id="s1")
    other = PreviewSigner(b"z" * 32, clock=lambda: now[0])
    for bad in (grant.token + "x", "garbage", "", "a.b", None, 123, grant.token.split(".")[0] + "." + other.issue("s1", "u1", 60)
                .token.split(".")[1]):
        with pytest.raises(PreviewDenied):
            signer.verify(bad, owner_id="u1", session_id="s1")
    with pytest.raises(PreviewDenied):
        other.verify(grant.token, owner_id="u1", session_id="s1")
    now[0] = 1060
    with pytest.raises(PreviewDenied, match="expired"):
        signer.verify(grant.token, owner_id="u1", session_id="s1")
    assert signer.issue("s1", "u1", 600, not_after=1100).expires_at == 1100


def test_transition_table_is_closed_and_cleaned_is_terminal() -> None:
    assert set(TRANSITIONS) == set(RemoteState)
    assert all(targets <= set(RemoteState) for targets in TRANSITIONS.values())
    assert TRANSITIONS[S.CLEANED] == frozenset()
    assert all(TRANSITIONS[s] == frozenset({S.CLEANED}) for s in FINISHED)
    assert all(S.CANCELLED in TRANSITIONS[s] and S.TIMED_OUT in TRANSITIONS[s] for s in ACTIVE)


def test_disabled_provider_refuses_everything() -> None:
    p = DisabledRemoteProvider()
    caps = p.capabilities()
    assert not caps.validated and not caps.executes_code
    for call in (lambda: p.upload(bundle(), owner_id="u"), lambda: p.build("x"), lambda: p.start_preview("x")):
        with pytest.raises(RemoteUnavailable):
            call()
    with pytest.raises(UnknownSession):
        p.status("x")
    p.cleanup("x")
