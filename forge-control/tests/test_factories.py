"""Provider and decision-engine factories, fallback, timeout, and the Anthropic adapter (fake client)."""

import json
import time
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from forge_control.decisions import (
    Decision,
    DecisionEngine,
    DecisionRequest,
    FallbackDecisionEngine,
    JevDecisionEngine,
    MockDecisionEngine,
    Risk,
    RuleBasedDecisionEngine,
    TaskType,
    build_decision_engine,
)
from forge_control.providers import CompletionRequest, Message, MockProvider, ProviderError, build_provider
from forge_control.providers.anthropic import DEFAULT_MODEL, AnthropicProvider
from forge_control.providers.structured import parse_structured

AGENTS = ("project_manager", "architect", "developer", "tester", "reviewer", "security_auditor")


# --- provider factory ---------------------------------------------------------------------------

def test_mock_selected_by_default() -> None:
    sel = build_provider("mock")
    assert isinstance(sel.provider, MockProvider) and sel.simulated and sel.fallback_reason is None


def test_anthropic_without_key_falls_back_to_labelled_mock() -> None:
    sel = build_provider("anthropic", api_key=None)
    assert sel.active == "mock" and sel.simulated and "FORGE_LLM_API_KEY" in sel.fallback_reason


def test_anthropic_with_key_builds_real_adapter() -> None:
    sel = build_provider("anthropic", api_key="sk-test-not-real")
    assert isinstance(sel.provider, AnthropicProvider) and not sel.simulated
    assert sel.provider.model == DEFAULT_MODEL


def test_unknown_provider_falls_back() -> None:
    sel = build_provider("gpt-whatever")
    assert sel.active == "mock" and "unknown provider" in sel.fallback_reason


def test_mock_schema_output_is_valid_and_labelled() -> None:
    req = CompletionRequest(messages=(Message("user", "Developer task:\nAdd login"),),
                            json_schema={"goal": "string", "requirements": "string_list"})
    out = MockProvider().complete(req)
    parsed = parse_structured(out.text, req.json_schema)
    assert parsed["goal"].startswith("[MOCK]") and len(parsed["requirements"]) == 2 and out.simulated


@pytest.mark.parametrize("text, error", [
    ("not json", "not valid JSON"),
    ("[1, 2]", "JSON object"),
    ('{"goal": "x"}', "missing field 'requirements'"),
    ('{"goal": 1, "requirements": []}', "must be a string"),
    ('{"goal": "x", "requirements": [1]}', "array of strings"),
])
def test_structured_validation_errors(text, error) -> None:
    with pytest.raises(ValueError, match=error):
        parse_structured(text, {"goal": "string", "requirements": "string_list"})


def test_structured_accepts_code_fence() -> None:
    assert parse_structured('```json\n{"goal": "g"}\n```', {"goal": "string"}) == {"goal": "g"}


# --- Anthropic adapter with a fake SDK client (no network) --------------------------------------

class FakeMessages:
    def __init__(self, response=None, error=None):
        self.response, self.error, self.calls = response, error, []

    def create(self, **params):
        self.calls.append(params)
        if self.error:
            raise self.error
        return self.response


def fake_client(messages: FakeMessages):
    return SimpleNamespace(beta=SimpleNamespace(messages=messages))


def response(text="hello", stop_reason="end_turn", **extra):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason=stop_reason,
                           model=DEFAULT_MODEL, usage=SimpleNamespace(input_tokens=10, output_tokens=5), **extra)


def _req(**kw):
    return CompletionRequest(messages=(Message("system", "be precise"), Message("user", "task")), **kw)


def test_anthropic_request_shape_and_result() -> None:
    msgs = FakeMessages(response=response('{"goal": "g"}'))
    out = AnthropicProvider("k", client=fake_client(msgs)).complete(_req(json_schema={"goal": "string"}, timeout_s=30))
    params = msgs.calls[0]
    assert params["model"] == DEFAULT_MODEL and "temperature" not in params
    assert params["fallbacks"] == "default" and params["betas"] == ["server-side-fallback-2026-07-01"]
    assert params["timeout"] == 30 and params["messages"] == [{"role": "user", "content": "task"}]
    assert "be precise" in params["system"] and '"goal"' in params["system"]
    assert out.text == '{"goal": "g"}' and out.simulated is False and out.usage == {"input_tokens": 10, "output_tokens": 5,
                                                                                     "redactions": 0}


def test_anthropic_refusal_and_truncation_are_errors() -> None:
    refusal = response("", stop_reason="refusal", stop_details=SimpleNamespace(category="cyber"))
    with pytest.raises(ProviderError, match="refusal, category=cyber"):
        AnthropicProvider("k", client=fake_client(FakeMessages(response=refusal))).complete(_req())
    with pytest.raises(ProviderError, match="truncated"):
        AnthropicProvider("k", client=fake_client(FakeMessages(response=response("x", "max_tokens")))).complete(_req())


def _status_error(cls, code):
    req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls("err", response=httpx2.Response(code, request=req), body=None)


@pytest.mark.parametrize("error, match", [
    (lambda: _status_error(anthropic.AuthenticationError, 401), "authentication failed"),
    (lambda: _status_error(anthropic.RateLimitError, 429), "rate limit"),
    (lambda: _status_error(anthropic.InternalServerError, 500), "HTTP 500"),
    (lambda: anthropic.APITimeoutError(request=httpx2.Request("POST", "https://x")), "timed out"),
    (lambda: anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x")), "Could not reach"),
])
def test_anthropic_errors_map_to_provider_error(error, match) -> None:
    provider = AnthropicProvider("k", client=fake_client(FakeMessages(error=error())))
    with pytest.raises(ProviderError, match=match):
        provider.complete(_req())


def test_anthropic_requires_key() -> None:
    with pytest.raises(ValueError):
        AnthropicProvider("")


# --- decision engines ---------------------------------------------------------------------------

def test_rules_engine_is_deterministic_and_real() -> None:
    req = DecisionRequest(task="Fix the crash when saving a project", available_agents=AGENTS)
    a, b = RuleBasedDecisionEngine().decide(req), RuleBasedDecisionEngine().decide(req)
    assert a == b and a.task_type is TaskType.BUGFIX and a.source == "rules" and a.simulated is False


def test_rules_engine_flags_security_risk_and_adds_auditor() -> None:
    d = RuleBasedDecisionEngine().decide(DecisionRequest(task="Change password reset tokens", available_agents=AGENTS))
    assert d.risk is Risk.HIGH and "security_auditor" in d.suggested_agents and "password" in d.rationale


def test_rules_engine_suggestions_subset_of_available() -> None:
    d = RuleBasedDecisionEngine().decide(DecisionRequest(task="add search", available_agents=("developer",)))
    assert d.suggested_agents == ("developer",)


class SlowEngine(DecisionEngine):
    name = "slow"

    def decide(self, request):
        time.sleep(2)
        raise AssertionError("should have timed out")


class BadEngine(DecisionEngine):
    name = "bad"

    def decide(self, request):
        return Decision(task_type=TaskType.FEATURE, complexity=RuleBasedDecisionEngine().decide(request).complexity,
                        risk=Risk.LOW, suggested_agents=("rogue_agent",), rationale="", source="bad", confidence=0.9)


def test_fallback_on_timeout() -> None:
    engine = FallbackDecisionEngine(SlowEngine(), RuleBasedDecisionEngine(), timeout_s=0.2)
    started = time.monotonic()
    d = engine.decide(DecisionRequest(task="add feature", available_agents=AGENTS))
    assert time.monotonic() - started < 1.5
    assert d.source == "rules (fallback)" and "timed out" in d.rationale


def test_fallback_on_jev_error_and_invalid_decision() -> None:
    req = DecisionRequest(task="add feature", available_agents=AGENTS)
    d = FallbackDecisionEngine(JevDecisionEngine("https://jev.invalid", "key"), RuleBasedDecisionEngine()).decide(req)
    assert d.source == "rules (fallback)" and "documentation is required" in d.rationale
    d2 = FallbackDecisionEngine(BadEngine(), RuleBasedDecisionEngine()).decide(req)
    assert d2.source == "rules (fallback)" and "outside the available set" in d2.rationale


def test_primary_used_when_healthy() -> None:
    d = FallbackDecisionEngine(MockDecisionEngine(), RuleBasedDecisionEngine()).decide(
        DecisionRequest(task="add feature", available_agents=AGENTS))
    assert d.source == "mock"


def test_jev_key_never_in_repr() -> None:
    assert "secret-key" not in repr(JevDecisionEngine("https://jev.invalid", "secret-key"))


@pytest.mark.parametrize("name, active, simulated, has_reason", [
    ("rules", "rules", False, False),
    ("mock", "mock", True, False),
    ("jev", "rules", False, True),        # not configured
    ("nonsense", "rules", False, True),
])
def test_decision_factory(name, active, simulated, has_reason) -> None:
    sel = build_decision_engine(name)
    assert sel.active == active and sel.simulated is simulated and bool(sel.fallback_reason) is has_reason


def test_decision_factory_configured_jev_falls_back_to_rules() -> None:
    sel = build_decision_engine("jev", jev_base_url="https://jev.invalid", jev_api_key="k", timeout_s=1)
    d = sel.engine.decide(DecisionRequest(task="add feature", available_agents=AGENTS))
    assert sel.active == "jev+rules" and d.source == "rules (fallback)"
    assert json.dumps(d.rationale)


def test_prompted_agents_leave_room_for_adaptive_thinking(ctx) -> None:
    """Thinking tokens count toward max_tokens on current Claude models; a small cap truncates answers."""
    from forge_control.agents.builtin import ProjectManagerAgent
    from forge_control.contracts import StepInputs

    provider = MockProvider()
    ctx.provider = provider
    ProjectManagerAgent().run(ctx, StepInputs(step_key="requirements"))
    request = provider.calls[-1]
    assert request.max_tokens >= 16_000 and request.timeout_s >= 300
