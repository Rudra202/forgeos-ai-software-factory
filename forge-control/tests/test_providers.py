import json

import pytest

from forge_control.providers import CompletionRequest, LLMProvider, Message, MockProvider, ProviderError


def _req(text: str = "hello", **kw) -> CompletionRequest:
    return CompletionRequest(messages=(Message("system", "be brief"), Message("user", text)), **kw)


def test_mock_is_an_llm_provider_and_labelled_simulated() -> None:
    p = MockProvider()
    assert isinstance(p, LLMProvider)
    out = p.complete(_req("add login"))
    assert out.simulated is True
    assert out.text.startswith("[MOCK]")
    assert "add login" in out.text
    assert out.provider == "mock"


def test_mock_is_deterministic() -> None:
    assert MockProvider().complete(_req()).text == MockProvider().complete(_req()).text


def test_mock_json_mode_returns_valid_json() -> None:
    out = MockProvider().complete(_req(json_mode=True))
    assert json.loads(out.text)["mock"] is True


def test_scripted_responses_and_call_recording() -> None:
    p = MockProvider(["first", "second"])
    assert p.complete(_req()).text == "first"
    assert p.complete(_req()).text == "second"
    assert len(p.calls) == 2


def test_scripted_invalid_json_raises_provider_error() -> None:
    with pytest.raises(ProviderError):
        MockProvider(["not json"]).complete(_req(json_mode=True))


def test_callable_responder() -> None:
    p = MockProvider(lambda r: r.messages[-1].content.upper())
    assert p.complete(_req("abc")).text == "ABC"


@pytest.mark.parametrize(
    "kwargs",
    [{"max_tokens": 0}, {"temperature": 3.0}, {"timeout_s": 0}],
)
def test_request_validation(kwargs) -> None:
    with pytest.raises(ValueError):
        _req(**kwargs)


def test_request_requires_messages_and_valid_role() -> None:
    with pytest.raises(ValueError):
        CompletionRequest(messages=())
    with pytest.raises(ValueError):
        Message("tool", "x")  # type: ignore[arg-type]
