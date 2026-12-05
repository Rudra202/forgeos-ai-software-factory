"""Built-in reusable workflow definitions (data only; the engine arrives in Phase 3)."""

from __future__ import annotations

from forge_control.workflows.definition import StepDef, WorkflowDefinition

FEATURE_DEVELOPMENT = WorkflowDefinition(
    key="feature_development",
    name="Feature development",
    description="Requirements → architecture → implementation proposal → testing → review → human approval.",
    steps=(
        StepDef(key="requirements", agent_key="project_manager", title="Requirements analysis"),
        StepDef(key="architecture", agent_key="architect", title="Architecture planning",
                granted_permissions=frozenset({"repo:read"})),
        StepDef(key="implementation", agent_key="developer", title="Implementation proposal",
                granted_permissions=frozenset({"repo:read"}), max_retries=1),
        StepDef(key="testing", agent_key="tester", title="Testing", on_error="continue",
                granted_permissions=frozenset({"exec:sandboxed"})),
        StepDef(key="review", agent_key="reviewer", title="Code review", requires_approval=True),
    ),
)

SECURITY_REVIEW = WorkflowDefinition(
    key="security_review",
    name="Security review",
    description="Audit a proposed change for security issues, then a general review and human approval.",
    steps=(
        StepDef(key="audit", agent_key="security_auditor", title="Security audit",
                granted_permissions=frozenset({"repo:read"})),
        StepDef(key="review", agent_key="reviewer", title="Code review", requires_approval=True),
    ),
)

BUILTIN_WORKFLOWS: tuple[WorkflowDefinition, ...] = (FEATURE_DEVELOPMENT, SECURITY_REVIEW)
