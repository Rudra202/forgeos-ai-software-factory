import pytest

from forge_control.contracts import ExecutionContext, StepInputs, StepResult, StepStatus
from forge_control.providers import MockProvider
from forge_control.providers.base import ProviderError
from forge_control.registry import RegistryError
from forge_control.registry.bootstrap import build_default_registries
from forge_control.workflows import StepDef, WorkflowDefinition

EXPECTED_AGENTS = {"project_manager", "architect", "developer", "tester", "reviewer", "security_auditor"}
INTELLIGENCE_AGENTS = {"repository_explorer", "architecture_analyst", "dependency_analyst", "code_understanding",
                       "test_analyst", "documentation_analyst"}
ENGINEERING_AGENTS = {"task_understanding", "requirement_decomposition", "context_retrieval", "implementation_planner",
                      "plan_reviewer", "patch_generator", "code_reviewer", "validation_planner"}


def test_default_registries_contain_all_agents_and_workflows() -> None:
    regs = build_default_registries()
    assert set(regs.agents.keys()) == EXPECTED_AGENTS | INTELLIGENCE_AGENTS | ENGINEERING_AGENTS
    regs.validate()  # every agent's required tools (incl. repo_snapshot) are registered
    assert set(regs.workflows.keys()) == {"feature_development", "security_review"}


def test_validate_detects_workflow_with_missing_agent() -> None:
    regs = build_default_registries()
    regs.workflows.add(WorkflowDefinition(
        key="broken", name="Broken", description="",
        steps=(StepDef(key="s1", agent_key="ghost_agent", title="x"),),
    ))
    with pytest.raises(RegistryError, match="ghost_agent"):
        regs.validate()


@pytest.mark.parametrize("key", sorted(EXPECTED_AGENTS - {"tester"}))
def test_prompted_agents_with_mock_are_labelled_simulated(ctx: ExecutionContext, key: str) -> None:
    agent = build_default_registries().agents.create(key)
    previous = {"requirements": StepResult(status=StepStatus.SUCCEEDED, summary="reqs", data={"output": "1. do x"})}
    result = agent.run(ctx, StepInputs(step_key=key, previous=previous))
    assert result.status is StepStatus.SUCCEEDED
    assert result.simulated is True
    assert result.data["provider"] == "mock"
    assert result.summary.startswith("[MOCK]")


def test_prompted_agent_includes_previous_results_in_prompt(ctx: ExecutionContext) -> None:
    provider = MockProvider()
    ctx.provider = provider
    agent = build_default_registries().agents.create("reviewer")
    previous = {"implementation": StepResult(status=StepStatus.SUCCEEDED, summary="s", data={"output": "DIFF-123"})}
    agent.run(ctx, StepInputs(step_key="review", previous=previous))
    assert "DIFF-123" in provider.calls[0].messages[-1].content


def test_prompted_agent_reports_provider_failure(ctx: ExecutionContext) -> None:
    def boom(_):
        raise ProviderError("timeout")

    ctx.provider = MockProvider(boom)
    result = build_default_registries().agents.create("developer").run(ctx, StepInputs(step_key="implementation"))
    assert result.status is StepStatus.FAILED and result.error == "timeout"


def test_tester_with_disabled_runner_reports_no_execution(ctx: ExecutionContext) -> None:
    previous = {"implementation": StepResult(status=StepStatus.SUCCEEDED, summary="s", data={"files": {"a.py": "x=1"}})}
    result = build_default_registries().agents.create("tester").run(ctx, StepInputs(step_key="testing", previous=previous))
    assert result.status is StepStatus.SKIPPED
    assert result.data["executed_code"] is False
    assert result.data["files_checked"] == 1


def test_tester_rejects_unsafe_paths_from_proposals(ctx: ExecutionContext) -> None:
    previous = {"implementation": StepResult(status=StepStatus.SUCCEEDED, summary="s", data={"files": {"../x.py": ""}})}
    result = build_default_registries().agents.create("tester").run(ctx, StepInputs(step_key="testing", previous=previous))
    assert result.status is StepStatus.FAILED
