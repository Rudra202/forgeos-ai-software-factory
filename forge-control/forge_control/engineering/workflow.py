"""Engineering workflows on the existing ``WorkflowEngine``.

* ``engineering_plan``: understand -> decompose -> context -> plan -> plan review. The core chain fails fast
  (each step needs the one before); the plan review is independent (``on_error="continue"``).
* ``engineering_patch``: patch -> code review -> validation. Review and validation are independent of each other
  (``continue``). The validation step ``requires_approval``: the engine stops there and a *human* decides through
  the API. Nothing applies a patch; there is no resume path that does.
* ``engineering_review``: code review -> validation, for a revision a person edited (the patch is seeded).

``plan_workflow(True)`` / ``patch_workflow(True)`` are the model-backed variants (same keys): every step gets
``params["use_llm"]`` (each agent adds a validated ``data["reasoning"]`` trace from ``ctx.provider``, keeping its
deterministic result), and two optional steps join: ``architecture`` (architecture_analyst) after the context step and
``security_audit`` (security_auditor, sees the bounded diff) before validation. Both are ``on_error="continue"``, and
the human approval gate at validation is unchanged.

Kept out of the run catalog: these need tools bound by forge-api to one authorized snapshot and proposal.
"""

from __future__ import annotations

import dataclasses

from forge_control.agents.examples.security_auditor import SecurityAuditorAgent
from forge_control.agents.registry import AgentRegistry
from forge_control.engineering.agents import ENGINEERING_AGENTS
from forge_control.engineering.proposals import ProposalReader, ProposalStore
from forge_control.intelligence.access import RepoSnapshotTool
from forge_control.intelligence.agents import ArchitectureAnalystAgent
from forge_control.registry.bootstrap import Registries
from forge_control.tools.registry import ToolRegistry
from forge_control.workflows.definition import StepDef, WorkflowDefinition, WorkflowRegistry

READ = frozenset({"repo:read"})
PROPOSE = READ | {"patch:propose"}
REVIEW = READ | {"patch:read"}

ENGINEERING_PLAN_WORKFLOW = WorkflowDefinition(
    key="engineering_plan", name="Engineering plan", version="1",
    description="Understand a task, decompose it and plan file-level changes with evidence.",
    steps=(
        StepDef(key="understand", agent_key="task_understanding", title="Understanding the task", granted_permissions=READ),
        StepDef(key="decompose", agent_key="requirement_decomposition", title="Decomposing requirements",
                granted_permissions=READ),
        StepDef(key="context", agent_key="context_retrieval", title="Retrieving repository context", granted_permissions=READ),
        StepDef(key="plan", agent_key="implementation_planner", title="Planning the implementation", granted_permissions=READ),
        StepDef(key="plan_review", agent_key="plan_reviewer", title="Reviewing the plan", granted_permissions=READ,
                on_error="continue"),
    ),
)

_REVIEW_STEPS = (
    StepDef(key="code_review", agent_key="code_reviewer", title="Reviewing the code", granted_permissions=REVIEW,
            on_error="continue"),
    StepDef(key="validation", agent_key="validation_planner", title="Validating (static only)", granted_permissions=REVIEW,
            on_error="continue", requires_approval=True),
)

ENGINEERING_PATCH_WORKFLOW = WorkflowDefinition(
    key="engineering_patch", name="Engineering patch proposal", version="1",
    description="Propose a change set for the current plan, review it and validate it statically; then wait for a human.",
    steps=(StepDef(key="patch", agent_key="patch_generator", title="Generating the patch", granted_permissions=PROPOSE),
           *_REVIEW_STEPS),
)

ENGINEERING_REVIEW_WORKFLOW = WorkflowDefinition(
    key="engineering_review", name="Engineering patch review", version="1",
    description="Review and statically validate an existing proposal; then wait for a human.", steps=_REVIEW_STEPS,
)


ARCHITECTURE_STEP = StepDef(key="architecture", agent_key="architecture_analyst", title="Analyzing the architecture",
                            granted_permissions=READ, on_error="continue")
SECURITY_AUDIT_STEP = StepDef(key="security_audit", agent_key="security_auditor", title="Auditing security",
                              on_error="continue")


def _model_backed(definition: WorkflowDefinition, extra: dict[str, StepDef]) -> WorkflowDefinition:
    """Insert each ``extra`` step before the step whose key maps to it, and turn on model reasoning everywhere."""
    steps: list[StepDef] = []
    for step in definition.steps:
        if step.key in extra:
            steps.append(extra[step.key])
        steps.append(step)
    steps = [dataclasses.replace(s, params={**s.params, "use_llm": True}) for s in steps]
    return dataclasses.replace(definition, steps=tuple(steps))


def plan_workflow(use_llm: bool) -> WorkflowDefinition:
    """The plan workflow, model-backed when ``use_llm`` (otherwise exactly ``ENGINEERING_PLAN_WORKFLOW``)."""
    return _model_backed(ENGINEERING_PLAN_WORKFLOW, {"plan": ARCHITECTURE_STEP}) if use_llm else ENGINEERING_PLAN_WORKFLOW


def patch_workflow(use_llm: bool) -> WorkflowDefinition:
    """The patch workflow: off = deterministic placeholder generator; on = AI generator, model reasoning on every
    step and the security audit step."""
    if use_llm:
        return _model_backed(ENGINEERING_PATCH_WORKFLOW, {"validation": SECURITY_AUDIT_STEP})
    steps = list(ENGINEERING_PATCH_WORKFLOW.steps)
    steps[0] = dataclasses.replace(steps[0], params={"use_llm": False})
    return dataclasses.replace(ENGINEERING_PATCH_WORKFLOW, steps=tuple(steps))


def build_engineering_registries(repo: RepoSnapshotTool | None = None, store: ProposalStore | None = None,
                                 reader: ProposalReader | None = None) -> Registries:
    agents = AgentRegistry()
    for cls in (*ENGINEERING_AGENTS, ArchitectureAnalystAgent, SecurityAuditorAgent):
        agents.add(cls)
    tools = ToolRegistry()
    tools.add(repo or RepoSnapshotTool())
    tools.add(store or ProposalStore())
    tools.add(reader or ProposalReader())
    workflows = WorkflowRegistry()
    for wf in (ENGINEERING_PLAN_WORKFLOW, ENGINEERING_PATCH_WORKFLOW, ENGINEERING_REVIEW_WORKFLOW):
        workflows.add(wf)
    registries = Registries(agents=agents, tools=tools, workflows=workflows)
    registries.validate()
    return registries
