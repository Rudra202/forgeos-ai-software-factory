"""Shared base for agents whose work is one prompt to the configured ``LLMProvider``.

Provider-independent: the agent only sees ``ctx.provider``. With the mock provider the result is
marked ``simulated=True`` and the UI must label it as such; it is never presented as real AI output.
"""

from __future__ import annotations

from typing import ClassVar

from forge_control.agents.base import Agent
from forge_control.contracts import ExecutionContext, StepInputs, StepResult, StepStatus
from forge_control.providers.base import CompletionRequest, Message, ProviderError

MAX_PREVIOUS_CHARS = 4_000


class PromptedAgent(Agent):
    #: System instructions describing the role and the expected output.
    instructions: ClassVar[str]
    max_tokens: ClassVar[int] = 1500

    def build_prompt(self, ctx: ExecutionContext, inputs: StepInputs) -> str:
        parts = [f"Developer task:\n{ctx.task}"]
        for key, result in inputs.previous.items():
            output = str(result.data.get("output", result.summary))[:MAX_PREVIOUS_CHARS]
            parts.append(f"Result of step '{key}':\n{output}")
        return "\n\n".join(parts)

    def run(self, ctx: ExecutionContext, inputs: StepInputs) -> StepResult:
        ctx.events.log("info", f"{self.spec.name} started", step_key=inputs.step_key)
        request = CompletionRequest(
            messages=(Message("system", self.instructions), Message("user", self.build_prompt(ctx, inputs))),
            max_tokens=self.max_tokens,
        )
        try:
            completion = ctx.provider.complete(request)
        except ProviderError as exc:
            ctx.events.log("error", f"{self.spec.name} provider error: {exc}", step_key=inputs.step_key)
            return StepResult(status=StepStatus.FAILED, summary=f"{self.spec.name} failed", error=str(exc))

        first_line = next((ln.strip() for ln in completion.text.splitlines() if ln.strip()), "")
        return StepResult(
            status=StepStatus.SUCCEEDED,
            summary=first_line[:200] or f"{self.spec.name} completed",
            data={"output": completion.text, "provider": completion.provider, "model": completion.model},
            simulated=completion.simulated,
        )
