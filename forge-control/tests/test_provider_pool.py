"""ProviderPool against fake transports (no network, no real keys, no paid calls)."""

import json

import pytest

from forge_control.providers import CompletionRequest, Message, ProviderError
from forge_control.providers.openai_compat import PaidModelBlocked
from forge_control.providers.pool import OPENROUTER_SUGGESTED, ConnectionResult, ProviderPool, ProviderUnavailable

KEYS = {"groq": "gsk_" + "G" * 40, "gemini": "AIza" + "M" * 35, "openrouter": "sk-or-v1-" + "R" * 40}
OR_MODEL = OPENROUTER_SUGGESTED[0]  # the pinned default; tests fake its live listing


def models_body(*entries):
    return json.dumps({"data": list(entries)}).encode()


def key_body(is_free_tier=True):
    return json.dumps({"data": {"label": "sk-or-v1-RRR...RRR", "usage": 0, "limit": None,
                                "is_free_tier": is_free_tier}}).encode()


def or_entry(model=OR_MODEL, prompt="0", completion="0"):
    return {"id": model, "pricing": {"prompt": prompt, "completion": completion, "request": "0"}}


class ListFake:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers, timeout):
        self.calls.append({"url": url, "headers": headers, "timeout": timeout})
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class ChatFake:
    def __init__(self):
        self.calls = []

    def __call__(self, url, headers, body, timeout):
        self.calls.append({"url": url, "body": json.loads(body)})
        payload = {"model": json.loads(body)["model"],
                   "choices": [{"message": {"content": "hi"}, "finish_reason": "stop"}],
                   "usage": {"prompt_tokens": 3, "completion_tokens": 1}}
        return 200, {}, json.dumps(payload).encode()


def pool(lister=None, chat=None, keys=KEYS, **kw):
    return ProviderPool(keys, transport=chat or ChatFake(), list_transport=lister or ListFake(), **kw)


def req():
    return CompletionRequest(messages=(Message("user", "Hi"),), max_tokens=10, timeout_s=5)


def assert_no_keys(*objs):
    text = " ".join(repr(o) + str(o) for o in objs)
    assert not any(k in text for k in KEYS.values())


def test_available_lists_three_providers_never_mock() -> None:
    infos = {i.key: i for i in pool(keys={"groq": KEYS["groq"]}).available()}
    assert list(infos) == ["groq", "gemini", "openrouter"]
    assert infos["groq"].configured and infos["groq"].free_tier == "verified"
    assert infos["groq"].default_model == "openai/gpt-oss-120b"
    assert set(infos["groq"].models) == {"openai/gpt-oss-120b", "openai/gpt-oss-20b"}
    assert not infos["gemini"].configured and infos["gemini"].free_tier == "unverified"
    assert "ATTESTED" in infos["gemini"].note and "Not configured" in infos["gemini"].note
    assert not infos["openrouter"].configured and infos["openrouter"].free_tier == "unverified"
    assert all(m.endswith(":free") for m in infos["openrouter"].models)
    assert pool(gemini_attested=True).available()[1].free_tier == "attested"


def test_get_errors() -> None:
    p = pool(keys={"groq": KEYS["groq"]})
    with pytest.raises(ProviderUnavailable):
        p.get("openrouter", None)  # no key
    with pytest.raises(ProviderUnavailable):
        p.get("mock", None)
    with pytest.raises(PaidModelBlocked):
        p.get("groq", "llama-3.3-70b-versatile")
    with pytest.raises(PaidModelBlocked):
        pool().get("openrouter", "anthropic/claude-opus-5-5")
    with pytest.raises(ProviderUnavailable):
        pool().get("gemini", None)  # not attested
    with pytest.raises(PaidModelBlocked):
        pool(gemini_attested=True).get("gemini", "gemini-2.5-pro")
    assert issubclass(ProviderUnavailable, ValueError)


def test_get_is_cached_and_groq_needs_no_listing() -> None:
    lister, chat = ListFake(), ChatFake()
    p = pool(lister, chat)
    a = p.get("groq", None)
    assert a is p.get("groq", "openai/gpt-oss-120b") and a is not p.get("groq", "openai/gpt-oss-20b")
    result = a.complete(req())
    assert result.text == "hi" and result.provider == "groq" and not result.simulated
    assert lister.calls == [] and chat.calls[0]["body"]["max_tokens"] == 10
    assert_no_keys(a, p)


def test_openrouter_proves_zero_pricing_once_before_first_call() -> None:
    lister = ListFake((200, {}, models_body(or_entry(), or_entry("x/paid:free", "0.000001", "0"))))
    chat = ChatFake()
    provider = pool(lister, chat).get("openrouter", None)
    assert chat.calls == []  # get() does no network I/O
    assert provider.complete(req()).text == "hi"
    assert provider.complete(req()).text == "hi"
    assert len(lister.calls) == 1 and len(chat.calls) == 2
    assert lister.calls[0]["url"] == "https://openrouter.ai/api/v1/models"
    assert "models" not in chat.calls[0]["body"]


def or_extra(**fields):
    entry = or_entry()
    entry["pricing"].update(fields)
    return entry


PAID_ENTRIES = [
    or_entry(prompt="0.0000002"), or_entry(completion="0.1"), {"id": OR_MODEL}, or_entry(prompt=None),
    or_extra(request="0.001"), or_extra(image="0.0001"), or_extra(web_search="0.004"),
    or_extra(internal_reasoning="0.00001"), or_extra(input_cache_read="0.0000001"),
    or_extra(request="free"), or_extra(image="NaN"), or_extra(web_search=None), or_extra(request=True),
    {"id": OR_MODEL, "pricing": {}}, {"id": OR_MODEL, "pricing": None}, {"id": OR_MODEL, "pricing": "0"},
    {"id": OR_MODEL, "pricing": {"request": "0"}},
]


@pytest.mark.parametrize("entry", PAID_ENTRIES)
def test_openrouter_nonzero_or_missing_pricing_blocks_the_call(entry) -> None:
    chat = ChatFake()
    provider = pool(ListFake((200, {}, models_body(entry))), chat).get("openrouter", None)
    with pytest.raises(ProviderError) as exc:
        provider.complete(req())
    assert exc.value.kind == "paid_blocked" and not exc.value.retryable and chat.calls == []


def test_unlisted_model_blocks_and_transient_failure_is_retried_later() -> None:
    chat = ChatFake()
    lister = ListFake((200, {}, models_body(or_entry("other/model:free"))), OSError("down"),
                      (200, {}, models_body(or_entry())))
    provider = pool(lister, chat).get("openrouter", None)
    with pytest.raises(ProviderError) as exc:
        provider.complete(req())
    assert exc.value.kind == "not_found"
    with pytest.raises(ProviderError) as exc:
        provider.complete(req())
    assert exc.value.kind == "unavailable" and exc.value.retryable
    assert provider.complete(req()).text == "hi"  # failures are not cached
    assert len(chat.calls) == 1


def test_gemini_attested_confirms_model_live_with_models_prefix() -> None:
    lister = ListFake((200, {}, models_body({"id": "models/gemini-2.5-flash", "object": "model"})))
    chat = ChatFake()
    provider = pool(lister, chat, gemini_attested=True).get("gemini", None)
    assert provider.complete(req()).text == "hi"
    assert lister.calls[0]["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/models"
    assert chat.calls[0]["url"] == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert lister.calls[0]["headers"]["Authorization"] == f"Bearer {KEYS['gemini']}"


def test_test_connection_ok_paths_use_models_endpoint_only() -> None:
    chat = ChatFake()
    lister = ListFake((200, {}, models_body({"id": "openai/gpt-oss-120b"})),
                      (200, {}, key_body()), (200, {}, models_body(or_entry())),
                      (200, {}, models_body({"id": "models/gemini-2.5-flash"})))
    p = pool(lister, chat)
    groq = p.test_connection("groq", None)
    assert isinstance(groq, ConnectionResult) and groq.ok and groq.kind == "ok" and groq.free_tier == "verified"
    assert groq.model == "openai/gpt-oss-120b" and groq.latency_ms >= 0
    router = p.test_connection("openrouter", None)
    assert router.ok and router.free_tier == "verified" and "$0" in router.message and "free tier" in router.message
    assert lister.calls[1]["url"] == "https://openrouter.ai/api/v1/key"
    assert lister.calls[2]["url"] == "https://openrouter.ai/api/v1/models"
    assert "sk-or-v1-RRR" not in router.message
    assert p.available()[2].free_tier == "verified"
    gem = p.test_connection("gemini", None)
    assert gem.ok and gem.free_tier == "unverified" and "blocked" in gem.message
    assert chat.calls == []  # 0 tokens
    assert_no_keys(groq, router, gem)


@pytest.mark.parametrize("response,kind", [
    ((401, {}, b'{"error": {"message": "bad key"}}'), "auth"),
    ((400, {}, b"{}"), "auth"),
    ((403, {}, b"{}"), "permission"),
    ((429, {}, b"{}"), "rate_limit"),
    ((503, {}, b""), "unavailable"),
    (TimeoutError(), "timeout"),
    (OSError("dns"), "unavailable"),
    ((200, {}, b"<html>"), "error"),
    ((200, {}, models_body({"id": "openai/gpt-oss-20b"})), "not_found"),
])
def test_test_connection_failures(response, kind) -> None:
    result = pool(ListFake(response)).test_connection("groq", None)
    assert not result.ok and result.kind == kind
    assert_no_keys(result)


def test_test_connection_config_checks_make_no_request() -> None:
    lister = ListFake()
    p = pool(lister, keys={"groq": KEYS["groq"]})
    assert p.test_connection("openrouter", None).kind == "not_configured"
    assert p.test_connection("groq", "llama-3.3-70b-versatile").kind == "paid_blocked"
    assert p.test_connection("nope", None).kind == "error"
    assert lister.calls == []


def test_test_connection_openrouter_paid_pricing() -> None:
    lister = ListFake((200, {}, key_body(False)), (200, {}, models_body(or_entry(prompt="0.5"))))
    result = pool(lister).test_connection("openrouter", None)
    assert not result.ok and result.kind == "paid_blocked" and result.free_tier == "unverified"


def test_output_cap_follows_presets() -> None:
    chat = ChatFake()
    p = pool(chat=chat, max_output_tokens=16_000)
    p.get("groq", None).complete(CompletionRequest(messages=(Message("user", "Hi"),), max_tokens=9_000))
    assert chat.calls[0]["body"]["max_tokens"] == 3_000


@pytest.mark.parametrize("response,kind", [
    ((401, {}, b'{"error": {"message": "No auth credentials found"}}'), "auth"),
    ((200, {}, b"not json"), "error"),
    (TimeoutError(), "timeout"),
])
def test_openrouter_key_check_fails_before_model_list(response, kind) -> None:
    lister = ListFake(response)
    result = pool(lister).test_connection("openrouter", None)
    assert not result.ok and result.kind == kind and len(lister.calls) == 1
    assert lister.calls[0]["url"] == "https://openrouter.ai/api/v1/key"
    assert_no_keys(result)


def test_openrouter_paid_account_still_uses_only_zero_priced_models() -> None:
    lister = ListFake((200, {}, key_body(False)), (200, {}, models_body(or_entry())))
    result = pool(lister).test_connection("openrouter", None)
    assert result.ok and "only $0 models" in result.message and "sk-or" not in result.message


def test_key_check_is_only_in_test_connection() -> None:
    lister = ListFake((200, {}, models_body(or_entry())))
    assert pool(lister).get("openrouter", None).complete(req()).text == "hi"
    assert [c["url"] for c in lister.calls] == ["https://openrouter.ai/api/v1/models"]


@pytest.mark.parametrize("entry", PAID_ENTRIES)
def test_test_connection_blocks_any_nonzero_or_unparseable_price(entry) -> None:
    lister = ListFake((200, {}, key_body()), (200, {}, models_body(entry)))
    result = pool(lister).test_connection("openrouter", None)
    assert not result.ok and result.kind == "paid_blocked"


def test_all_zero_extra_price_fields_are_allowed() -> None:
    entry = or_extra(request="0", image="0", web_search="0", internal_reasoning="0", input_cache_read="0.0")
    lister = ListFake((200, {}, key_body()), (200, {}, models_body(entry)))
    assert pool(lister).test_connection("openrouter", None).ok


# ---- review hardening ----------------------------------------------------------------------------------------------

def test_free_tier_proof_expires_and_is_rechecked(monkeypatch) -> None:
    import forge_control.providers.pool as pool_mod

    clock = [1000.0]
    monkeypatch.setattr(pool_mod, "_now", lambda: clock[0])
    lister = ListFake((200, {}, models_body(or_entry())), (200, {}, models_body(or_entry(prompt="0.01"))))
    chat = ChatFake()
    p = pool(lister, chat)
    provider = p.get("openrouter", None)
    assert provider.complete(req()).text == "hi"
    clock[0] += pool_mod.VERIFY_TTL_S - 1
    assert provider.complete(req()).text == "hi" and len(lister.calls) == 1
    assert p.available()[2].free_tier == "verified"
    clock[0] += 2  # proof expired; the model became paid meanwhile
    assert p.available()[2].free_tier == "unverified"
    with pytest.raises(ProviderError) as exc:
        provider.complete(req())
    assert exc.value.kind == "paid_blocked" and len(lister.calls) == 2 and len(chat.calls) == 2


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_redirects_are_reported_not_followed(status) -> None:
    result = pool(ListFake((status, {"location": "http://evil.invalid/"}, b""))).test_connection("groq", None)
    assert not result.ok and result.kind == "unavailable" and "redirect" in result.message


def test_default_openrouter_provider_also_proves_zero_pricing() -> None:
    from forge_control.providers.factory import build_provider

    sel = build_provider("openrouter", api_key=KEYS["openrouter"])
    assert repr(sel.provider).startswith("VerifiedProvider") and sel.mode == "real"
    assert sel.provider.model == OR_MODEL
    assert build_provider("groq", api_key=KEYS["groq"]).provider.name == "groq"


def test_urllib_transports_do_not_follow_redirects_or_forward_the_key() -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from forge_control.providers.openai_compat import urllib_transport
    from forge_control.providers.pool import urllib_get

    seen = []

    class Target(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()

        do_POST = do_GET  # noqa: N815

        def log_message(self, *args):
            pass

    target = HTTPServer(("127.0.0.1", 0), Target)

    class Redirect(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/stolen")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):  # noqa: N802
            # Consume the request body first: on Windows, closing a socket with unread input sends RST, and the client
            # could see WinError 10053 instead of the 302 (a flaky test, not a transport bug).
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.do_GET()

        def log_message(self, *args):
            pass

    origin = HTTPServer(("127.0.0.1", 0), Redirect)
    for server in (target, origin):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{origin.server_port}/v1"
        headers = {"Authorization": "Bearer " + KEYS["groq"]}
        assert urllib_get(url, headers, 5)[0] == 302
        assert urllib_transport(url, headers, b"{}", 5)[0] == 302
        assert seen == []  # the target never saw a request, let alone the key
    finally:
        origin.shutdown()
        target.shutdown()
