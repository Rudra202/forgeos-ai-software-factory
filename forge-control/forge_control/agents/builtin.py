"""Built-in ForgeOS agents. Each is independent and replaceable via the registry."""

from __future__ import annotations

from forge_control.agents.base import Agent, AgentSpec
from forge_control.agents.prompted import PromptedAgent
from forge_control.contracts import ExecutionContext, StepInputs, StepResult, StepStatus
from forge_control.execution.base import ExecutionRequest


class ProjectManagerAgent(PromptedAgent):
    spec = AgentSpec(
        key="project_manager",
        name="Project Manager",
        description="Understands the developer task and breaks it into concrete requirements.",
        capabilities=frozenset({"requirements", "planning"}),
    )
    instructions = (
        "You are a software project manager. Break the developer task into small, testable requirements "
        "with acceptance criteria, and flag ambiguities explicitly."
    )
    output_schema = {"goal": "string", "requirements": "string_list", "open_questions": "string_list"}


class ArchitectAgent(PromptedAgent):
    spec = AgentSpec(
        key="architect",
        name="Architect",
        description="Analyzes project structure and proposes an implementation plan.",
        capabilities=frozenset({"architecture", "planning"}),
    )
    instructions = (
        "You are a software architect. Given the requirements and repository structure, propose an "
        "implementation plan: approach, files to change, risks and test strategy."
    )
    output_schema = {"approach": "string", "files_to_change": "string_list", "risks": "string_list",
                     "test_strategy": "string_list"}

    def build_prompt(self, ctx: ExecutionContext, inputs: StepInputs) -> str:
        prompt = super().build_prompt(ctx, inputs)
        if ctx.repo is not None:
            paths = [e.path for e in ctx.repo.list_tree()[:300]]
            prompt += "\n\nRepository files:\n" + "\n".join(paths)
        return prompt


class DeveloperAgent(PromptedAgent):
    spec = AgentSpec(
        key="developer",
        name="Developer",
        description="Inspects relevant files and proposes code changes (never applies them).",
        capabilities=frozenset({"code"}),
    )
    instructions = (
        "You are a senior developer. Propose the minimal code changes implementing the plan. Describe each "
        "change precisely. Do not run or apply anything."
    )
    output_schema = {"summary": "string", "proposed_changes": "string_list", "notes": "string_list"}


class TesterAgent(Agent):
    """Runs permitted checks through ``ctx.runner``; reports truthfully whether code was executed."""

    spec = AgentSpec(
        key="tester",
        name="Tester",
        description="Runs permitted validation through the configured execution runner and reports results.",
        capabilities=frozenset({"testing"}),
    )

    def run(self, ctx: ExecutionContext, inputs: StepInputs) -> StepResult:
        files: dict[str, str] = {}
        for result in inputs.previous.values():
            proposed = result.data.get("files")
            if isinstance(proposed, dict):
                files.update({str(k): str(v) for k, v in proposed.items()})
        command = tuple(inputs.params.get("command", ("pytest", "-q")))
        try:
            request = ExecutionRequest(command=command, files=files)
        except ValueError as exc:
            return StepResult(status=StepStatus.FAILED, summary="Rejected unsafe test request", error=str(exc))

        ctx.events.log("info", f"Tester using runner mode={ctx.runner.mode}", step_key=inputs.step_key)
        outcome = ctx.runner.run(request)
        status = {
            "passed": StepStatus.SUCCEEDED,
            "failed": StepStatus.FAILED,
            "error": StepStatus.FAILED,
            "skipped": StepStatus.SKIPPED,
        }[outcome.status]
        return StepResult(
            status=status,
            summary=outcome.summary or f"Tests {outcome.status}",
            data={
                "mode": str(outcome.mode),
                "executed_code": outcome.executed_code,
                "exit_code": outcome.exit_code,
                "stdout": outcome.stdout[-4000:],
                "stderr": outcome.stderr[-4000:],
                "files_checked": len(files),
            },
            error=None if status is not StepStatus.FAILED else (outcome.stderr[-500:] or outcome.summary),
        )


class ReviewerAgent(PromptedAgent):
    spec = AgentSpec(
        key="reviewer",
        name="Reviewer",
        description="Reviews proposed changes and identifies potential problems.",
        capabilities=frozenset({"review"}),
    )
    instructions = (
        "You are a meticulous code reviewer. Review the proposed changes for correctness, edge cases, "
        "maintainability and test coverage. Give a verdict and concrete findings with severity."
    )
    output_schema = {"verdict": "string", "findings": "string_list", "suggestions": "string_list"}


BUILTIN_AGENTS: tuple[type[Agent], ...] = (
    ProjectManagerAgent,
    ArchitectAgent,
    DeveloperAgent,
    TesterAgent,
    ReviewerAgent,
)
