"""The engineering agents. Each is an ordinary forge-control agent run by the existing ``WorkflowEngine``.

Least privilege: every agent needs the ``repo_snapshot`` tool (``repo:read``); only the patch generator gets the
``proposal_store`` tool (``patch:propose``); review and validation get the read-only ``proposal_reader``
(``patch:read``). None of them gets a runner capable of executing code, a filesystem path, network access or a way
to approve anything: approval is a separate, human-only API action.

Unexpected exceptions become a generic "Internal error (TypeName)" so repository text can never leak through an
error message.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Mapping
from typing import Any, ClassVar

from forge_control.agents.base import Agent, AgentSpec
from forge_control.agents.reasoning import MAX_EVIDENCE_CHARS, failed_trace, reasoning_requested, with_reasoning
from forge_control.contracts import ExecutionContext, StepInputs, StepResult, StepStatus
from forge_control.engineering import generation, planning, review, understanding, validation
from forge_control.engineering.generation import GenerationFailed
from forge_control.engineering.proposals import ProposalReader, ProposalStore
from forge_control.intelligence.access import BoundedSnapshotAccess, RepoSnapshotTool
from forge_control.intelligence.analyzers.facts import Facts, compute_facts
from forge_control.intelligence.redaction import redact
from forge_control.repository import InvalidRepoPath

REPO = "repo_snapshot"


def plan_inputs(inputs: StepInputs) -> tuple[dict[str, Any], dict[str, Any]]:
    """(understanding, plan) from earlier steps of this run, or from the seeded ``planned`` result."""
    prev = inputs.previous
    seeded = prev.get("planned")
    u = (prev["understand"].data.get("understanding") if "understand" in prev else None) or \
        (seeded.data.get("understanding") if seeded else None) or {}
    p = (prev["plan"].data.get("plan") if "plan" in prev else None) or (seeded.data.get("plan") if seeded else None) or {}
    return u, p


class EngineeringAgent(Agent):
    tool_keys: ClassVar[frozenset[str]] = frozenset({REPO})

    def run(self, ctx: ExecutionContext, inputs: StepInputs) -> StepResult:
        repo = ctx.tools.get(REPO) if REPO in ctx.tools else None
        access = repo.access if isinstance(repo, RepoSnapshotTool) else None
        if access is None:
            return StepResult(status=StepStatus.FAILED, summary=f"{self.spec.name} has no snapshot access",
                              error="No repository snapshot is available to this step")
        try:
            summary, data = self.analyze(ctx, inputs, access, compute_facts(access))
        except InvalidRepoPath:
            return StepResult(status=StepStatus.FAILED, summary=f"{self.spec.name} failed", error="Invalid repository path")
        except GenerationFailed as exc:  # AI enabled and the model gave nothing usable: fail, never a placeholder
            trace = failed_trace(ctx, self.spec, inputs.step_key, exc.kind, str(exc), retryable=exc.retryable)
            trace.update({k: v for k, v in (("provider", exc.provider), ("model", exc.model)) if v})
            ctx.events.log("error", f"{self.spec.name}: model call failed ({exc.kind}, trace {trace['trace_id']})",
                           step_key=inputs.step_key)
            return StepResult(status=StepStatus.FAILED, summary=f"{self.spec.name}: model call failed ({exc.kind})",
                              error=trace["error"], data={"trace": trace})
        except Exception as exc:  # noqa: BLE001 - never surface repository text in errors
            return StepResult(status=StepStatus.FAILED, summary=f"{self.spec.name} failed",
                              error=f"Internal error ({type(exc).__name__})")
        result = StepResult(status=StepStatus.SUCCEEDED, summary=summary[:500], data=data,
                            simulated=bool(data.get("simulated", False)))
        # Optional model reasoning over the evidence (params["use_llm"]); the deterministic result is kept.
        return with_reasoning(ctx, inputs, self.spec, result)

    def analyze(self, ctx: ExecutionContext, inputs: StepInputs, access: BoundedSnapshotAccess,
                facts: Facts) -> tuple[str, dict[str, Any]]:
        raise NotImplementedError


def _spec(key: str, name: str, description: str, capabilities: set[str], tools: set[str]) -> AgentSpec:
    return AgentSpec(key=key, name=name, description=description, capabilities=frozenset(capabilities),
                     required_tools=frozenset(tools))


class TaskUnderstandingAgent(EngineeringAgent):
    spec = _spec("task_understanding", "Task Understanding",
                 "Turns the request into objectives, explicit and inferred requirements, constraints, acceptance criteria, "
                 "risks, open questions and relevant files.", {"requirements"}, {REPO})

    def analyze(self, ctx, inputs, access, facts):
        u = understanding.understand(ctx.task, facts, access)
        return (f"{len(u['functional'])} requirement(s), {len(u['questions'])} question(s), "
                f"{len(u['relevant_files'])} relevant file(s)"), {"understanding": u}


class RequirementDecompositionAgent(EngineeringAgent):
    spec = _spec("requirement_decomposition", "Requirement Decomposition",
                 "Breaks requirements into ordered implementation units with dependencies, complexity, risks, tests and "
                 "completion criteria.", {"planning"}, {REPO})

    def analyze(self, ctx, inputs, access, facts):
        u, _p = plan_inputs(inputs)
        d = planning.decompose(u, facts)
        return f"{len(d['units'])} implementation unit(s)", {"decomposition": d}


class ContextRetrievalAgent(EngineeringAgent):
    spec = _spec("context_retrieval", "Repository Context",
                 "Reads the target files (bounded, redacted) and records symbols and related tests.", {"context"}, {REPO})

    def analyze(self, ctx, inputs, access, facts):
        d = inputs.previous["decompose"].data["decomposition"]
        c = planning.gather_context(d["units"], facts, access)
        read = sum(1 for f in c["files"].values() if f["inspected"])
        return f"{read} of {len(c['files'])} target file(s) inspected", {"context": c}


class ImplementationPlannerAgent(EngineeringAgent):
    spec = _spec("implementation_planner", "Implementation Planner",
                 "Proposes file-level changes with reasons, requirements, dependencies, risks, tests and evidence.",
                 {"planning", "architecture"}, {REPO})

    def analyze(self, ctx, inputs, access, facts):
        u, _p = plan_inputs(inputs)
        d = inputs.previous["decompose"].data["decomposition"]
        c = inputs.previous["context"].data["context"]
        plan = planning.implementation_plan(u, d, c, facts, access)
        info = access.info()
        plan.update(units=d["units"], snapshot={"snapshot_id": info.snapshot_id, "commit_sha": info.commit_sha,
                                                 "branch": info.branch})
        return f"{len(plan['file_changes'])} planned file change(s)", {"plan": plan}


class PlanReviewAgent(EngineeringAgent):
    spec = _spec("plan_reviewer", "Plan Reviewer", "Checks the plan for uncovered requirements, missing tests and risks.",
                 {"review"}, {REPO})

    def analyze(self, ctx, inputs, access, facts):
        u, p = plan_inputs(inputs)
        d = inputs.previous["decompose"].data["decomposition"]
        findings = planning.review_plan(u, d, p)
        return f"{len(findings)} plan review finding(s)", {"plan_review": findings}


class PatchGeneratorAgent(EngineeringAgent):
    #: The proposal itself is the model's output when AI generation is on (placeholder only when it is off).
    AI_MODE = "model"
    spec = _spec("patch_generator", "Patch Generator",
                 "Produces a proposed change set (unified diffs) for the planned files; never applies it.", {"code"},
                 {REPO, "proposal_store"})

    def analyze(self, ctx, inputs, access, facts):
        store = ctx.tools.get("proposal_store")
        if not isinstance(store, ProposalStore) or store.workspace is None:
            raise RuntimeError("proposal store unavailable")
        u, p = plan_inputs(inputs)
        if not p.get("file_changes"):
            raise ValueError("plan has no file changes")
        frameworks = {name for name, (area, *_r) in facts.frameworks.items() if area == "testing"}
        provider = ctx.provider if inputs.params.get("use_llm") else None
        started = time.monotonic()
        meta = generation.generate(ctx.task, u, p, access, store, provider, frameworks)
        ws = store.workspace
        data = {"patch": {"generator": ws.generator, "simulated": ws.simulated, "summary": ws.summary, "notes": ws.notes,
                          "files": [f.summary() for f in ws.files.values()], "rejected": ws.rejected,
                          "digest": ws.digest()}, "simulated": ws.simulated}
        if meta is not None:
            data["trace"] = {"status": "succeeded", "trace_id": uuid.uuid4().hex[:16], "agent": self.spec.key,
                             "step_key": inputs.step_key, **meta, "error_kind": None, "retryable": False, "error": None,
                             "duration_ms": int((time.monotonic() - started) * 1000)}
        if not ws.files:
            raise ValueError("no file change could be proposed")
        return f"{len(ws.files)} file(s) proposed ({ws.generator})", data


def _reader_ws(ctx: ExecutionContext):
    reader = ctx.tools.get("proposal_reader")
    if not isinstance(reader, ProposalReader) or reader.workspace is None:
        raise RuntimeError("proposal reader unavailable")
    return reader.workspace


class CodeReviewAgent(EngineeringAgent):
    spec = _spec("code_reviewer", "Code Reviewer",
                 "Reviews the proposed diff for requirement alignment, security, tenant isolation, authorization, data "
                 "exposure, dependencies, error handling, performance, maintainability, tests and unintended changes.",
                 {"review", "security"}, {REPO, "proposal_reader"})

    def analyze(self, ctx, inputs, access, facts):
        u, p = plan_inputs(inputs)
        ws = _reader_ws(ctx)
        findings = review.review(ws, p, u)
        counts: dict[str, int] = {}
        for f in findings:
            counts[f["severity"]] = counts.get(f["severity"], 0) + 1
        data: dict[str, Any] = {"review": findings, "counts": counts}
        if reasoning_requested(inputs):
            # Bounded diff text for the model reviewer and the later security audit step (never applied).
            diff = "\n".join(f.diff for f in ws.files.values())
            data["diff_excerpt"] = redact(diff[:MAX_EVIDENCE_CHARS]).text
            data["diff_truncated"] = len(diff) > MAX_EVIDENCE_CHARS
        return f"{len(findings)} review finding(s)", data


class ValidationAgent(EngineeringAgent):
    spec = _spec("validation_planner", "Validation",
                 "Static validation (integrity, paths, syntax), test discovery and test plan; sandbox detection. "
                 "Never executes repository code.", {"validation"}, {REPO, "proposal_reader"})

    def analyze(self, ctx, inputs, access, facts):
        results = validation.validate(_reader_ws(ctx), access, facts, ctx.runner)
        failed = sum(r["status"] == "failed" for r in results)
        return f"{len(results)} check(s), {failed} failed", {"validation": results}


ENGINEERING_AGENTS: tuple[type[EngineeringAgent], ...] = (
    TaskUnderstandingAgent, RequirementDecompositionAgent, ContextRetrievalAgent, ImplementationPlannerAgent,
    PlanReviewAgent, PatchGeneratorAgent, CodeReviewAgent, ValidationAgent,
)


def step_data(results: Mapping[str, StepResult], key: str, field: str) -> Any:
    r = results.get(key)
    return r.data.get(field) if r is not None and r.status is StepStatus.SUCCEEDED else None
