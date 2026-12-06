"""Anthropic adapter against a fake HTTP transport (the real SDK client, no network, no paid calls)."""

import json

import pytest

httpx = pytest.importorskip("httpx2")  # the HTTP library this SDK version uses

anthropic = pytest.importorskip("anthropic")

from forge_control.providers.anthropic import AnthropicProvider  # noqa: E402
from forge_control.providers.base import CompletionRequest, Message, ProviderError  # noqa: E402
from forge_control.providers.factory import build_provider  # noqa: E402

FAKE_KEY = "sk-ant-api03-" + "F" * 40  # never sent anywhere real


def ok_body(text="hello", stop="end_turn"):
    return {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": text}], "stop_reason": stop, "stop_sequence": None,
            "usage": {"input_tokens": 11, "output_tokens": 7}}


def provider(handler, *, max_retries=2, **kw):
    client = anthropic.Anthropic(api_key=FAKE_KEY, base_url="http://fake-anthropic.invalid", max_retries=max_retries,
                                 http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    return AnthropicProvider(FAKE_KEY, "claude-opus-5-5", client=client, **kw)


def request(text="Hi", **kw):
    return CompletionRequest(messages=(Message("system", "Be brief."), Message("user", text)), timeout_s=5, **kw)


def test_successful_completion_sends_a_bounded_well_formed_request() -> None:
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json=ok_body())

    result = provider(handler, max_output_tokens=1000).complete(request(max_tokens=50_000))
    assert result.text == "hello" and result.simulated is False and result.provider == "anthropic"
    assert result.usage == {"input_tokens": 11, "output_tokens": 7, "redactions": 0}
    body = json.loads(seen[0].content)
    assert body["max_tokens"] == 1000 and body["model"] == "claude-opus-5-5" and body["system"] == "Be brief."
    assert "temperature" not in body
    auth = seen[0].headers.get("x-api-key") or seen[0].headers.get("authorization", "")
    assert FAKE_KEY in auth  # server-side only: in the outbound auth header (name varies by SDK version), nowhere else
    assert FAKE_KEY not in seen[0].content.decode()


def test_retries_are_bounded_and_errors_are_structured() -> None:
    calls = []

    def overloaded(req):
        calls.append(1)
        return httpx.Response(529, json={"type": "error", "error": {"type": "overloaded_error", "message": "busy"}},
                              headers={"retry-after-ms": "1"})

    with pytest.raises(ProviderError) as info:
        provider(overloaded, max_retries=2).complete(request())
    assert len(calls) == 3  # 1 attempt + 2 retries, then a structured failure
    assert info.value.kind == "server" and info.value.retryable is True and FAKE_KEY not in str(info.value)

    calls.clear()

    def flaky(req):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, json={"type": "error", "error": {"type": "rate_limit_error", "message": "slow"}},
                                  headers={"retry-after-ms": "1"})
        return httpx.Response(200, json=ok_body("second"))

    assert provider(flaky).complete(request()).text == "second" and len(calls) == 2


@pytest.mark.parametrize("status,error_type,kind,retryable", [
    (401, "authentication_error", "auth", False), (403, "permission_error", "permission", False),
    (404, "not_found_error", "not_found", False), (400, "invalid_request_error", "invalid_request", False),
    (429, "rate_limit_error", "rate_limit", True),
])
def test_http_errors_map_to_kinds_without_leaking_the_key(status, error_type, kind, retryable) -> None:
    def handler(req):
        return httpx.Response(status, json={"type": "error", "error": {"type": error_type, "message": f"bad {FAKE_KEY}"}},
                              headers={"retry-after-ms": "1"})

    with pytest.raises(ProviderError) as info:
        provider(handler, max_retries=0).complete(request())
    assert info.value.kind == kind and info.value.retryable is retryable
    assert FAKE_KEY not in str(info.value) and "bad" not in str(info.value)


def test_timeouts_and_connection_failures_are_retryable_kinds() -> None:
    def timeout(req):
        raise httpx.ReadTimeout("slow", request=req)

    with pytest.raises(ProviderError) as info:
        provider(timeout, max_retries=0).complete(request())
    assert info.value.kind == "timeout" and info.value.retryable

    def refused(req):
        raise httpx.ConnectError("refused", request=req)

    with pytest.raises(ProviderError) as info:
        provider(refused, max_retries=0).complete(request())
    assert info.value.kind == "unavailable"


def test_refusal_and_truncation_never_pass_partial_output() -> None:
    for stop, kind in (("refusal", "refusal"), ("max_tokens", "truncated")):
        with pytest.raises(ProviderError) as info:
            provider(lambda req, s=stop: httpx.Response(200, json=ok_body("partial", s))).complete(request())
        assert info.value.kind == kind


def test_outbound_secrets_are_redacted_and_oversized_requests_refused() -> None:
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json=ok_body())

    secret = "ghp_" + "a" * 36
    result = provider(handler).complete(request(f"deploy with token {secret} please"))
    sent = json.dumps(seen[0])
    assert secret not in sent and "[REDACTED" in sent and result.usage["redactions"] == 1
    seen.clear()
    with pytest.raises(ProviderError) as info:
        provider(handler, max_input_chars=100).complete(request("x" * 500))
    assert info.value.kind == "too_large" and seen == []  # refused before sending


def test_missing_key_is_an_honest_mock_selection_never_a_silent_real_claim() -> None:
    sel = build_provider("anthropic", api_key=None)
    assert sel.active == "mock" and sel.simulated is True and "FORGE_LLM_API_KEY" in sel.fallback_reason
    real = build_provider("anthropic", api_key=FAKE_KEY, max_retries=1)
    assert real.active == "anthropic" and real.simulated is False and real.fallback_reason is None
    with pytest.raises(ValueError):
        AnthropicProvider(FAKE_KEY, max_retries=9)
