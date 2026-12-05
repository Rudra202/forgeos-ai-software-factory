import pytest

from forge_control.agents import Agent, AgentRegistry, AgentSpec
from forge_control.contracts import StepResult, StepStatus
from forge_control.workflows import StepDef, WorkflowDefinition, WorkflowRegistry


class EchoAgent(Agent):
    spec = AgentSpec(key="echo", name="Echo", description="test agent")

    def run(self, ctx, inputs):  # type: ignore[override]
        return StepResult(status=StepStatus.SUCCEEDED, summary="ok")


def _wf(**overrides) -> WorkflowDefinition:
    params = dict(
        key="demo",
        name="Demo",
        description="Two steps",
        steps=(
            StepDef(key="plan", agent_key="echo", title="Plan"),
            StepDef(key="approve", agent_key="echo", title="Approve", requires_approval=True),
        ),
    )
    params.update(overrides)
    return WorkflowDefinition(**params)


def test_valid_definition_and_approval_steps() -> None:
    wf = _wf()
    assert wf.approval_steps == ("approve",)


def test_empty_workflow_rejected() -> None:
    with pytest.raises(ValueError):
        _wf(steps=())


def test_duplicate_step_keys_rejected() -> None:
    with pytest.raises(ValueError):
        _wf(steps=(StepDef(key="a1", agent_key="echo", title="A"), StepDef(key="a1", agent_key="echo", title="B")))


def test_invalid_on_error_rejected() -> None:
    with pytest.raises(ValueError):
        StepDef(key="a1", agent_key="echo", title="A", on_error="explode")  # type: ignore[arg-type]


def test_step_params_are_immutable() -> None:
    step = StepDef(key="a1", agent_key="echo", title="A", params={"x": 1})
    with pytest.raises(TypeError):
        step.params["x"] = 2  # type: ignore[index]


def test_missing_agents_detected() -> None:
    agents = AgentRegistry()
    assert _wf().missing_agents(agents) == ["echo"]
    agents.add(EchoAgent)
    assert _wf().missing_agents(agents) == []


def test_workflow_registry() -> None:
    reg = WorkflowRegistry()
    reg.add(_wf())
    assert reg.keys() == ["demo"]
