"""Model-backed agent reasoning through the shared provider gateway (``ctx.provider``)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from forge_control.agents.base import AgentSpec
from forge_control.agents.examples.security_auditor import SecurityAuditorAgent
from forge_control.agents.prompted import PromptedAgent, handoff
from forge_control.agents.reasoning import GUARD, PROFILES, with_reasoning
from forge_control.contracts import ExecutionContext, StepInputs, StepResult, StepStatus
from forge_control.decisions import MockDecisionEngine
from forge_control.checkpoint import deserialize_result, deserialize_results, serialize_result, serialize_results
from forge_control.engineering.agents import PatchGeneratorAgent
from forge_control.engineering.generation import PATCH_SYSTEM_INSTRUCTIONS
from forge_control.engineering.workflow import build_engineering_registries, patch_workflow, plan_workflow
from forge_control.intelligence import AccessLimits, BoundedSnapshotAccess, RepoSnapshotTool
from forge_control.providers import Completion, CompletionRequest, LLMProvider, MockProvider, ProviderError
from forge_control.registry.bootstrap import build_default_registries
from forge_control.workflows import WorkflowEngine

# Reuse the engineering fixtures (snapshot, task, hooks); --import-mode=importlib keeps test modules off sys.path.
_spec = importlib.util.spec_from_file_location("_engineering_fixtures", Path(__file__).with_name("test_engineering.py"))
_eng = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_eng)
TASK, Hooks, Sink, patch_for, reader = _eng.TASK, _eng.Hooks, _eng.Sink, _eng.patch_for, _eng.reader

SPEC = AgentSpec(key="task_understanding", name="Task Understanding", description="d")
BASE = StepResult(StepStatus.SUCCEEDED, "3 requirement(s)", data={"understanding": {"functional": ["a"]}})


class FakeRealProvider(LLMProvider):
    """Stands in for a real adapter (``simulated=False``) without any network call."""

    name = "groq"

    def __init__(self, text: str | None = None, error: ProviderError | None = None) -> None:
        self.text, self.error, self.calls = text, error, []

    def complete(self, request: CompletionRequest) -> Completion:
        self.calls.append(request)
        if self.error:
            raise self.error
        if self.text:
            text = self.text
        elif request.messages[0].content == PATCH_SYSTEM_INSTRUCTIONS:  # one valid, in-plan edit
            text = json.dumps({"summary": "Add limit/offset", "edits": [json.dumps({
                "path": "app/services/orders.py", "search": "def list_orders():\n    return []",
                "replace": "def list_orders(limit=50, offset=0):\n    return []"})]})
        else:
            text = json.dumps({k: ("x" if t == "string" else ["y"]) for k, t in request.json_schema.items()})
        return Completion(text=text, provider=self.name, model="llama-3.3-70b-versatile", usage={"input_tokens": 9})


def ctx_for(provider: LLMProvider) -> ExecutionContext:
    return ExecutionContext(run_id="r", project_id="p", task=TASK, events=Sink(), provider=provider,
                            decisions=MockDecisionEngine())


def inputs(**params) -> StepInputs:
    return StepInputs(step_key="understand", params=params)


def test_reasoning_is_opt_in_and_makes_no_call_otherwise() -> None:
    provider = FakeRealProvider()
    assert with_reasoning(ctx_for(provider), inputs(), SPEC, BASE) is BASE
    assert provider.calls == []


def test_real_reasoning_is_validated_traced_and_keeps_the_deterministic_result() -> None:
    provider = FakeRealProvider()
    result = with_reasoning(ctx_for(provider), inputs(use_llm=True), SPEC, BASE)
    trace = result.data["reasoning"]
    assert result.status is StepStatus.SUCCEEDED and result.simulated is False
    assert result.data["understanding"] == BASE.data["understanding"]
    assert trace["status"] == "succeeded" and trace["simulated"] is False
    assert (trace["provider"], trace["model"], trace["agent"], trace["step_key"]) == \
           ("groq", "llama-3.3-70b-versatile", "task_understanding", "understand")
    assert set(trace["output"]) == set(PROFILES["task_understanding"].schema) and len(trace["trace_id"]) == 16
    request = provider.calls[0]
    assert GUARD in request.messages[0].content and "Developer task" in request.messages[1].content
    assert request.json_schema == PROFILES["task_understanding"].schema


def test_mock_reasoning_is_marked_simulated() -> None:
    result = with_reasoning(ctx_for(MockProvider()), inputs(use_llm=True), SPEC, BASE)
    assert result.simulated is True and result.data["reasoning"]["simulated"] is True
    assert result.data["reasoning"]["output"]["summary"].startswith("[MOCK]")


@pytest.mark.parametrize("provider, kind", [
    (FakeRealProvider(text="Sure! Here is my analysis: it looks fine."), "invalid_output"),
    (FakeRealProvider(text=json.dumps({"summary": "x"})), "invalid_output"),
    (FakeRealProvider(error=ProviderError("rate limited", kind="rate_limit", retryable=True)), "rate_limit"),
])
def test_model_failures_fail_the_step_with_a_trace(provider, kind) -> None:
    """Phase 2: with AI enabled there is no deterministic-only fallback; the job pauses for a provider switch."""
    result = with_reasoning(ctx_for(provider), inputs(use_llm=True), SPEC, BASE)
    trace = result.data["reasoning"]
    assert result.status is StepStatus.FAILED and result.error and kind in result.summary
    assert trace["status"] == "failed" and trace["error_kind"] == kind and trace["output"] is None
    assert trace["retryable"] is (kind == "rate_limit")


def test_evidence_is_redacted_before_any_provider_sees_it() -> None:
    provider = FakeRealProvider()
    leaky = StepResult(StepStatus.SUCCEEDED, "ok", data={"files": {"db.py": 'DB = "postgresql://shop:hunter2-pw@db/x"'}})
    with_reasoning(ctx_for(provider), inputs(use_llm=True), SPEC, leaky)
    assert "hunter2-pw" not in provider.calls[0].messages[1].content


def test_adapter_bugs_do_not_leak_their_message() -> None:
    class Broken(LLMProvider):
        name = "broken"

        def complete(self, request):
            raise RuntimeError("secret-token-123")

    trace = with_reasoning(ctx_for(Broken()), inputs(use_llm=True), SPEC, BASE).data["reasoning"]
    assert trace["error"] == "Internal error (RuntimeError)"


def test_every_registered_agent_is_compatible_with_the_shared_gateway() -> None:
    """All 20 agents reach a model only through ``ctx.provider``: natively, via a reasoning profile or the AI patch
    generator. The tester is the one runner-only agent and never calls a model."""
    registries = build_default_registries()
    keys = registries.agents.keys()
    assert len(keys) == 20
    for key in keys:
        cls = registries.agents.get(key)
        assert issubclass(cls, PromptedAgent) or key in PROFILES or cls is PatchGeneratorAgent or key == "tester", key
    assert set(PROFILES) <= set(keys)


def test_ai_mode_classifies_every_registered_agent() -> None:
    from forge_control.agents.reasoning import ai_mode

    registries = build_default_registries()
    modes = {key: ai_mode(registries.agents.get(key)) for key in registries.agents.keys()}
    assert modes["security_auditor"] == modes["project_manager"] == modes["patch_generator"] == "model"
    assert modes["task_understanding"] == modes["architecture_analyst"] == "model_reasoning"
    assert modes["tester"] == "runner"
    assert set(modes.values()) == {"model", "model_reasoning", "runner"}
    assert [k for k, m in modes.items() if m == "runner"] == ["tester"]


def test_prompted_agents_carry_guard_and_trace_and_see_only_reasoning_output() -> None:
    provider = FakeRealProvider()
    previous = {"code_review": StepResult(StepStatus.SUCCEEDED, "2 findings", data={
        "review": ["f1"], "diff_excerpt": "--- a/app.py\n+++ b/app.py\n+x = 1", "diff_truncated": False,
        "reasoning": {"status": "succeeded", "output": {"verdict": "approve"}, "trace_id": "t", "usage": {}}})}
    assert handoff(previous["code_review"].data) == {"review": ["f1"], "ai_reasoning": {"verdict": "approve"}}
    result = SecurityAuditorAgent().run(ctx_for(provider), StepInputs("security_audit", previous=previous))
    prompt = provider.calls[0].messages[1].content
    assert result.status is StepStatus.SUCCEEDED and result.simulated is False
    assert result.data["trace"]["usage"] == {"input_tokens": 9}
    assert GUARD in provider.calls[0].messages[0].content
    assert prompt.count("+x = 1") == 1 and "never applied" in prompt and '"trace_id"' not in prompt


def test_prompted_agent_failure_is_traceable() -> None:
    provider = FakeRealProvider(error=ProviderError("timed out", kind="timeout", retryable=True))
    result = SecurityAuditorAgent().run(ctx_for(provider), StepInputs("audit"))
    assert result.status is StepStatus.FAILED and result.data["trace"]["error_kind"] == "timeout"


def test_model_backed_workflows_keep_order_approval_gate_and_registry() -> None:
    regs = build_engineering_registries()
    plan, patch = plan_workflow(True), patch_workflow(True)
    assert [s.key for s in plan.steps] == ["understand", "decompose", "context", "architecture", "plan", "plan_review"]
    assert [s.key for s in patch.steps] == ["patch", "code_review", "security_audit", "validation"]
    assert all(s.params["use_llm"] for s in (*plan.steps, *patch.steps))
    assert [s.key for s in patch.steps if s.requires_approval] == ["validation"]
    assert not plan.missing_agents(regs.agents) and not patch.missing_agents(regs.agents)
    assert all("use_llm" not in s.params for s in plan_workflow(False).steps)


def test_demo_workflow_runs_all_ten_agents_through_the_gateway_and_stops_for_a_human() -> None:
    provider = FakeRealProvider()
    access = BoundedSnapshotAccess(reader(), AccessLimits())
    regs = build_engineering_registries(RepoSnapshotTool(access))
    ctx = ExecutionContext(run_id="r", project_id="p", task=TASK, events=Sink(), provider=provider,
                           decisions=MockDecisionEngine(), tools=regs.tools)
    hooks = Hooks()
    outcome = WorkflowEngine(regs.agents).run(plan_workflow(True), ctx, hooks)
    assert outcome.status == "completed"
    for key in ("understand", "decompose", "context", "architecture", "plan", "plan_review"):
        assert hooks.results[key].status is StepStatus.SUCCEEDED, key
        assert hooks.results[key].data["reasoning"]["status"] == "succeeded", key

    ws, results, outcome, _ctx = patch_for(hooks.results, access, provider=provider, use_llm=True)
    assert outcome.status == "waiting_for_approval" and outcome.approval_step == "validation"
    assert results["code_review"].data["reasoning"]["status"] == "succeeded"
    assert results["code_review"].data["diff_excerpt"]
    assert results["security_audit"].status is StepStatus.SUCCEEDED and results["security_audit"].data["trace"]
    assert results["validation"].data["reasoning"]["status"] == "succeeded"
    # The patch is only proposed: nothing was applied, executed or approved by a model.
    assert all(not r.data.get("executed_code") for r in results.values())
    # Every step's data is checkpointable (P2.3) and round-trips exactly.
    completed = {**hooks.results, **results}
    restored = deserialize_results(json.loads(json.dumps(serialize_results(completed))))
    assert restored.keys() == completed.keys()
    for key, original in completed.items():
        assert (restored[key].status, restored[key].summary, restored[key].data, restored[key].error,
                restored[key].simulated) == (original.status, original.summary, original.data, original.error,
                                             original.simulated), key


def test_checkpoint_round_trip_and_strict_validation() -> None:
    result = StepResult(StepStatus.FAILED, "s", data={"trace": {"error_kind": "timeout", "retryable": True}},
                        error="timed out", simulated=True)
    payload = serialize_result(result)
    assert json.loads(json.dumps(payload)) == payload
    back = deserialize_result(payload)
    assert back == result and back.data is not result.data
    for bad in ({**payload, "status": "approved"}, {**payload, "extra": 1}, {**payload, "data": []},
                {**payload, "v": 2}, {**payload, "simulated": "yes"}, {k: v for k, v in payload.items() if k != "error"}):
        with pytest.raises(ValueError):
            deserialize_result(bad)
    with pytest.raises(ValueError):
        serialize_result(StepResult(StepStatus.SUCCEEDED, "s", data={"x": object()}))
    with pytest.raises(ValueError):
        serialize_result(StepResult(StepStatus.SUCCEEDED, "s", data={"x": float("nan")}))
