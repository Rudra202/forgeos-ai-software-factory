"""Groq/OpenRouter adapter against a fake transport (no network, no keys, no paid calls)."""

import json

import pytest

from forge_control.providers import CompletionRequest, Message, ProviderError, build_provider
from forge_control.providers.openai_compat import (
    MAX_OUTPUT_TOKENS,
    MAX_TOTAL_RETRY_WAIT_S,
    OpenAICompatProvider,
    PaidModelBlocked,
)
from forge_control.providers.structured import parse_structured

FAKE_KEY = "gsk_" + "F" * 40  # never sent anywhere real


def ok_body(text="hello", finish="stop", usage=True):
    body = {"id": "c1", "model": "openai/gpt-oss-120b",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": finish}]}
    if usage:
        body["usage"] = {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18}
    return json.dumps(body).encode()


class FakeTransport:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers, body, timeout):
        self.calls.append({"url": url, "headers": headers, "body": json.loads(body), "timeout": timeout})
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def make(transport, provider="groq", model=None, **kw):
    sleeps = []
    p = OpenAICompatProvider(provider, FAKE_KEY, model, transport=transport, sleep=sleeps.append, **kw)
    p.sleeps = sleeps
    return p


def request(text="Hi", **kw):
    return CompletionRequest(messages=(Message("system", "Be brief."), Message("user", text)), timeout_s=5, **kw)


def test_successful_completion_is_real_and_well_formed() -> None:
    t = FakeTransport((200, {}, ok_body()))
    result = make(t).complete(request(max_tokens=50_000))
    assert result.text == "hello" and result.provider == "groq" and result.simulated is False
    assert result.model == "openai/gpt-oss-120b"
    assert result.usage == {"input_tokens": 11, "output_tokens": 7, "redactions": 0}
    call = t.calls[0]
    assert call["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert call["timeout"] == 5
    assert call["headers"]["Authorization"] == f"Bearer {FAKE_KEY}"
    assert call["body"]["max_tokens"] == 3_000  # Groq free tier: max_tokens counts against 8K TPM
    assert call["body"]["messages"][0] == {"role": "system", "content": "Be brief."}
    assert "response_format" not in call["body"] and "models" not in call["body"]


def test_openrouter_endpoint_and_default_free_model() -> None:
    t = FakeTransport((200, {}, ok_body()))
    p = make(t, "openrouter")
    assert p.model.endswith(":free")
    p.complete(request(max_tokens=50_000))
    assert t.calls[0]["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert t.calls[0]["body"]["model"] == p.model and "models" not in t.calls[0]["body"]
    assert t.calls[0]["body"]["max_tokens"] == MAX_OUTPUT_TOKENS


def test_missing_usage_is_zero_not_an_error() -> None:
    result = make(FakeTransport((200, {}, ok_body(usage=False)))).complete(request())
    assert result.usage["input_tokens"] == 0 and result.usage["output_tokens"] == 0


def test_json_schema_goes_into_system_prompt_and_parses() -> None:
    t = FakeTransport((200, {}, ok_body('Here you go:\n```json\n{"summary": "x {y}", "items": ["a"]}\n```\nDone.')))
    result = make(t).complete(request(json_schema={"summary": "string", "items": "string_list"}))
    system = t.calls[0]["body"]["messages"][0]["content"]
    assert system.startswith("Be brief.") and '"summary": string' in system
    assert sum(m["role"] == "system" for m in t.calls[0]["body"]["messages"]) == 1
    assert parse_structured(result.text, {"summary": "string", "items": "string_list"}) == {
        "summary": "x {y}", "items": ["a"]}


def test_secrets_are_redacted_and_key_never_leaks() -> None:
    t = FakeTransport((401, {}, b'{"error": {"message": "Invalid API Key"}}'))
    p = make(t)
    with pytest.raises(ProviderError) as exc:
        p.complete(request("token ghp_" + "a" * 36))
    assert exc.value.kind == "auth" and not exc.value.retryable
    assert FAKE_KEY not in str(exc.value) and FAKE_KEY not in repr(p)
    assert "ghp_" + "a" * 36 not in json.dumps(t.calls[0]["body"])


@pytest.mark.parametrize("status,kind,retryable", [
    (400, "invalid_request", False), (402, "permission", False), (403, "permission", False),
    (404, "not_found", False), (413, "too_large", False),
])
def test_status_mapping(status, kind, retryable) -> None:
    t = FakeTransport((status, {}, b'{"error": {"message": "nope"}}'))
    with pytest.raises(ProviderError) as exc:
        make(t).complete(request())
    assert exc.value.kind == kind and exc.value.retryable is retryable
    assert len(t.calls) == 1  # never retried


def test_rate_limit_honours_retry_after_then_succeeds() -> None:
    t = FakeTransport((429, {"retry-after": "2"}, b"{}"), (200, {}, ok_body()))
    p = make(t)
    assert p.complete(request()).text == "hello"
    assert p.sleeps == [2.0] and len(t.calls) == 2


def test_rate_limit_exhausts_bounded_retries() -> None:
    t = FakeTransport(*[(429, {"retry-after": "1"}, b"{}")] * 3)
    p = make(t, max_retries=2)
    with pytest.raises(ProviderError) as exc:
        p.complete(request())
    assert exc.value.kind == "rate_limit" and exc.value.retryable
    assert len(t.calls) == 3 and sum(p.sleeps) <= MAX_TOTAL_RETRY_WAIT_S


def test_long_retry_after_fails_fast_within_wait_budget() -> None:
    t = FakeTransport((429, {"retry-after": "60"}, b"{}"))
    p = make(t)
    with pytest.raises(ProviderError) as exc:
        p.complete(request())
    assert exc.value.kind == "rate_limit" and p.sleeps == [] and len(t.calls) == 1


def test_server_error_and_connection_errors_retry() -> None:
    t = FakeTransport((503, {}, b""), OSError("refused"), (200, {}, ok_body()))
    p = make(t)
    assert p.complete(request()).text == "hello"
    assert len(t.calls) == 3 and sum(p.sleeps) <= MAX_TOTAL_RETRY_WAIT_S


def test_timeout_is_reported() -> None:
    t = FakeTransport(TimeoutError(), TimeoutError())
    with pytest.raises(ProviderError) as exc:
        make(t, max_retries=1).complete(request())
    assert exc.value.kind == "timeout" and exc.value.retryable


@pytest.mark.parametrize("body,kind", [
    (ok_body(finish="length"), "truncated"),
    (ok_body(finish="content_filter"), "refusal"),
    (b"not json", "invalid_output"),
    (b'{"choices": []}', "invalid_output"),
])
def test_bad_outputs_fail_visibly(body, kind) -> None:
    with pytest.raises(ProviderError) as exc:
        make(FakeTransport((200, {}, body))).complete(request())
    assert exc.value.kind == kind


def test_oversized_request_refused_before_sending() -> None:
    t = FakeTransport()
    with pytest.raises(ProviderError) as exc:
        make(t, max_input_chars=10).complete(request("x" * 100))
    assert exc.value.kind == "too_large" and t.calls == []


@pytest.mark.parametrize("provider,model", [
    ("groq", "some-paid-model"), ("groq", "llama-3.3-70b-versatile"), ("groq", "llama-3.1-8b-instant"),
    ("groq", "qwen/qwen3-32b"), ("openrouter", "anthropic/claude-opus-5-5"), ("openrouter", "openrouter/free"),
    ("openrouter", "openrouter/auto"), ("openrouter", ":free"), ("openrouter", "vendor/:free"),
])
def test_paid_models_are_blocked_at_build_time(provider, model) -> None:
    with pytest.raises(PaidModelBlocked):
        OpenAICompatProvider(provider, FAKE_KEY, model, transport=FakeTransport())
    with pytest.raises(ValueError):  # factory never falls back to mock or to another model
        build_provider(provider, api_key=FAKE_KEY, model=model)
    with pytest.raises(PaidModelBlocked):  # even without a key
        build_provider(provider, api_key=None, model=model)


def test_factory_selection_and_mode() -> None:
    sel = build_provider("groq", api_key=FAKE_KEY)
    assert sel.active == "groq" and sel.mode == "real" and not sel.simulated and sel.fallback_reason is None
    assert sel.provider.model == "openai/gpt-oss-120b"
    assert build_provider("groq", api_key=FAKE_KEY, model="openai/gpt-oss-20b").provider.model == "openai/gpt-oss-20b"
    sel = build_provider("openrouter", api_key=FAKE_KEY, model="qwen/qwen3-coder:free")
    assert sel.active == "openrouter" and sel.provider.model == "qwen/qwen3-coder:free"
    missing = build_provider("groq", api_key=None)
    assert missing.mode == "mock" and missing.simulated and "FORGE_LLM_API_KEY" in missing.fallback_reason
    assert build_provider("mock").mode == "mock"
    out_of_scope = build_provider("gemini", api_key=FAKE_KEY)
    assert out_of_scope.mode == "mock" and "unknown provider" in out_of_scope.fallback_reason


def test_constructor_validation() -> None:
    with pytest.raises(ValueError):
        OpenAICompatProvider("groq", "")
    with pytest.raises(ValueError):
        OpenAICompatProvider("ollama", FAKE_KEY)
    with pytest.raises(ValueError):
        OpenAICompatProvider("groq", FAKE_KEY, max_retries=9)


@pytest.mark.parametrize("text", [
    '{"a": "1"}', '```json\n{"a": "1"}\n```', 'Sure!\n```json\n{"a": "1"}\n```\nHope that helps',
    'Result: {"a": "1"} — done', 'noise {not json} then {"a": "1"}', 'prose {"a": "}{"} tail',
])
def test_parse_structured_is_tolerant_of_prose(text) -> None:
    assert parse_structured(text, {"a": "string"})["a"] in ("1", "}{")


@pytest.mark.parametrize("text", ["no json here", '["a"]', '{"b": "1"}', 'x {"a": 1} y'])
def test_parse_structured_still_strict(text) -> None:
    with pytest.raises(ValueError):
        parse_structured(text, {"a": "string"})


def test_groq_refuses_requests_over_the_free_tier_token_budget_before_sending() -> None:
    t = FakeTransport((200, {}, ok_body()))
    p = make(t)
    with pytest.raises(ProviderError) as exc:  # ~4600 input tokens + 3000 max_tokens > 7500
        p.complete(request("x" * 18_400, max_tokens=3_000))
    assert exc.value.kind == "too_large" and t.calls == []
    assert p.complete(request("x" * 18_400, max_tokens=2_000)).text == "hello"  # smaller max_tokens fits
    assert t.calls[0]["body"]["max_tokens"] == 2_000


def test_openrouter_has_no_token_budget_check() -> None:
    t = FakeTransport((200, {}, ok_body()))
    make(t, "openrouter").complete(request("x" * 40_000, max_tokens=8_192))
    assert len(t.calls) == 1


def reasoning_body(content, finish):
    return json.dumps({"model": "openai/gpt-oss-120b", "choices": [{"index": 0, "finish_reason": finish, "message": {
        "role": "assistant", "content": content, "reasoning": "secret chain of thought"}}]}).encode()


def test_reasoning_field_is_never_returned() -> None:
    result = make(FakeTransport((200, {}, reasoning_body("answer", "stop")))).complete(request())
    assert result.text == "answer"


@pytest.mark.parametrize("content", ["", None])
def test_reasoning_model_out_of_tokens_is_truncated(content) -> None:
    with pytest.raises(ProviderError) as exc:
        make(FakeTransport((200, {}, reasoning_body(content, "length")))).complete(request())
    assert exc.value.kind == "truncated"


def test_provider_error_detail_never_echoes_the_key() -> None:
    body = json.dumps({"error": {"message": f"Key {FAKE_KEY} is not allowed to use this model"}}).encode()
    with pytest.raises(ProviderError) as exc:
        make(FakeTransport((403, {}, body))).complete(request())
    assert exc.value.kind == "permission" and FAKE_KEY not in str(exc.value) and "[REDACTED]" in str(exc.value)


def test_redirect_status_is_an_error_not_a_success() -> None:
    t = FakeTransport((302, {"location": "https://elsewhere.invalid"}, b""))
    with pytest.raises(ProviderError) as exc:
        make(t).complete(request())
    assert exc.value.kind == "unavailable" and "redirect" in str(exc.value) and len(t.calls) == 1
