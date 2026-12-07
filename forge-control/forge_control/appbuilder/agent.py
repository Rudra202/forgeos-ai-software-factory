"""App Builder agent: a bounded, observable workflow over the existing generation contract.

Stages (coordination contract §3.1): ``understand → plan → generate → inspect → review → improve → ready``.

=========  ==========================================================  =============================================
Stage      AI mode (real provider)                                     Demo mode (``simulated=True``)
=========  ==========================================================  =============================================
understand model call 1: requirements, pages, data models, design      sentences of the request become requirements
plan       (same call 1): files, tasks with dependencies, decisions     the fixed template's file plan
generate   model call 2: files (strict JSON), merged onto the base      the labelled demo template (existing)
inspect    deterministic static checks, never execution                same (real)
review     model call 3 if ``ai_review``: evidence-checked findings    skipped
improve    model call per round, only for error findings               skipped
ready      final validation and credential scan; result built          same
=========  ==========================================================  =============================================

Bounds: at most ``2 + ai_review + max_improve_rounds`` provider calls (4 by default, 5 at most), each with
``max_tokens`` and a timeout of ``min(timeout_s, time left)``, and one overall deadline (``total_timeout_s``).
Retries are the provider adapter's own bounded retries (the Anthropic adapter: SDK backoff, ``max_retries`` ≤ 5).
The agent never loops on model output. ``should_cancel`` is checked before every stage and before every model
call. A call already in progress is not interrupted; its timeout bounds it.

Trust: every model output is parsed against a strict schema, and every file is validated (paths, types, sizes,
duplicates) and scanned for credentials before it can be kept. Improve rounds must name the exact draft revision
they correct, and modifications are merged onto ``base`` only. ``latest_version`` (optional) detects another
change to the app during the run (``StaleVersionError``). Nothing is executed. Inspection is static analysis and
the result never claims the app was compiled, run or tested.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from forge_control.appbuilder import demo
from forge_control.appbuilder.events import AgentEvent, EventLog
from forge_control.appbuilder.files import MAX_FILES, AppFile, AppFileError, validate_files
from forge_control.appbuilder.generation import (
    MAX_CONTEXT_CHARS,
    MAX_REQUEST_CHARS,
    GenerationError,
    GenerationResult,
    _check_required,
    merge,
    parse_output,
)
from forge_control.appbuilder.inspection import find_credentials, normalise_route
from forge_control.appbuilder.planning import demo_plan, demo_requirements, load_json_object, parse_understanding
from forge_control.appbuilder.prompts import (
    AGENT_SYSTEM_PROMPT,
    GENERATE,
    IMPROVE,
    MODIFY_RULES,
    NEW_RULES,
    REVIEW,
    UNDERSTAND_PLAN,
    json_block,
    render_files,
    untrusted,
)
from forge_control.appbuilder.review import parse_review
from forge_control.appbuilder.tools import AgentToolbox
from forge_control.providers.base import CompletionRequest, LLMProvider, Message, ProviderError

MAX_OUTPUT_CHARS = 3_000_000
ANALYSIS_MAX_TOKENS = 4_000
REVIEW_MAX_TOKENS = 4_000
MAX_FINDING_EVENTS = 20
NOT_EXECUTED = "Generated code was not compiled, run or tested; only static checks ran."


class AgentCancelled(Exception):
    """The build was cancelled between stages. Nothing was saved."""


class StaleVersionError(GenerationError):
    """The app changed while the build ran (``latest_version`` no longer equals ``base_version``)."""


class AgentApprovalRequired(Exception):
    """AI usage was not approved (``ai_approved=False``). No model call was made. ``estimate`` bounds the cost."""

    def __init__(self, message: str, estimate: dict[str, int]) -> None:
        super().__init__(message)
        self.estimate = estimate


@dataclass(frozen=True)
class AgentOptions:
    max_tokens: int = 16_000
    timeout_s: float = 300.0
    ai_review: bool = True
    max_improve_rounds: int = 1
    #: Optional (additive): overall deadline for the whole build.
    total_timeout_s: float = 900.0

    def __post_init__(self) -> None:
        if not 1 <= self.max_tokens <= 64_000:
            raise ValueError("max_tokens must be between 1 and 64000")
        if self.timeout_s <= 0 or self.total_timeout_s <= 0:
            raise ValueError("timeouts must be positive")
        if not 0 <= self.max_improve_rounds <= 2:
            raise ValueError("max_improve_rounds must be between 0 and 2")

    @property
    def max_model_calls(self) -> int:
        return 2 + int(self.ai_review) + self.max_improve_rounds


@dataclass(frozen=True)
class AgentResult:
    generation: GenerationResult
    requirements: list[dict]
    plan: dict
    inspection: list[dict]
    review: list[dict]
    improved: bool
    model_calls: int
    #: Optional (additive): improve rounds whose changes were kept, honest limitations, and the tool-call audit.
    improve_rounds: int = 0
    limitations: list[str] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)


def _noop(_: AgentEvent) -> None:
    return None


def _never() -> bool:
    return False


def run_app_agent(provider: LLMProvider, request: str, *, name: str, simulated: bool,
                  base: list[AppFile] | None = None, base_version: int | None = None,
                  options: AgentOptions = AgentOptions(),
                  on_event: Callable[[AgentEvent], None] = _noop,
                  should_cancel: Callable[[], bool] = _never,
                  latest_version: Callable[[], int | None] | None = None,
                  ai_approved: bool = True,
                  clock: Callable[[], float] = time.monotonic) -> AgentResult:
    """Run the agent. Raises ``GenerationError`` (incl. ``StaleVersionError``), ``ProviderError``,
    ``AgentCancelled`` or ``AgentApprovalRequired``; exceptions from ``on_event`` propagate."""
    return _Run(provider, request, name=name, simulated=simulated, base=base, base_version=base_version,
                options=options, on_event=on_event, should_cancel=should_cancel, latest_version=latest_version,
                ai_approved=ai_approved, clock=clock).run()


class _Run:
    def __init__(self, provider: LLMProvider, request: str, *, name: str, simulated: bool,
                 base: list[AppFile] | None, base_version: int | None, options: AgentOptions,
                 on_event: Callable[[AgentEvent], None], should_cancel: Callable[[], bool],
                 latest_version: Callable[[], int | None] | None, ai_approved: bool,
                 clock: Callable[[], float]) -> None:
        self.provider, self.request, self.name = provider, request.strip(), name
        self.simulated, self.base, self.base_version = simulated, base, base_version
        self.options, self.should_cancel, self.latest_version = options, should_cancel, latest_version
        self.ai_approved, self.clock = ai_approved, clock
        self.log = EventLog(on_event, simulated=simulated)
        self.deadline = clock() + options.total_timeout_s
        self.model_calls = 0
        self.usage: dict[str, int] = {}
        self.provider_name, self.model = ("demo", "demo-template-1") if simulated else (provider.name, "")
        self.draft: list[AppFile] = []
        self.revision = 0
        self.toolbox = AgentToolbox(lambda: self.draft)
        self.limitations: list[str] = []

    # ---- plumbing ---------------------------------------------------------------------------------------------

    def emit(self, stage: str, kind: Any, message: str, **data: Any) -> None:
        self.log.emit(stage, kind, message, **data)

    def checkpoint(self, stage: str) -> None:
        if self.should_cancel():
            self.emit(stage, "message", "Build cancelled; nothing was saved.", status="cancelled")
            raise AgentCancelled("The build was cancelled; nothing was saved.")
        if self.clock() >= self.deadline:
            exc = GenerationError(f"The build exceeded its time limit ({self.options.total_timeout_s:.0f}s); "
                                  "nothing was saved.")
            self.fail(stage, exc, reason="timeout")
            raise exc

    def fail(self, stage: str, exc: GenerationError, *, reason: str) -> None:
        if not getattr(exc, "emitted", False):
            self.emit(stage, "stage_failed", str(exc), status="failed", reason=reason)
            exc.emitted = True  # type: ignore[attr-defined]

    def check_stale(self) -> None:
        if self.latest_version is None:
            return
        latest = self.latest_version()
        if latest != self.base_version:
            raise StaleVersionError(f"The app changed while this version was being built (based on "
                                    f"{self.base_version}, now {latest}); nothing was saved. Request it again.")

    def call(self, stage: str, prompt: str, max_tokens: int) -> str:
        self.checkpoint(stage)
        if self.model_calls >= self.options.max_model_calls:
            raise GenerationError("The build reached its model-call limit; nothing was saved.")
        remaining = self.deadline - self.clock()
        self.model_calls += 1
        completion = self.provider.complete(CompletionRequest(
            messages=(Message("system", AGENT_SYSTEM_PROMPT), Message("user", prompt)),
            max_tokens=min(max_tokens, self.options.max_tokens), json_mode=True,
            timeout_s=max(1.0, min(self.options.timeout_s, remaining))))
        if completion.simulated:
            # A provider that reports simulated output must never be stored as AI generation.
            raise ProviderError("The provider returned simulated output; refusing to label it as AI",
                                kind="invalid_output")
        if len(completion.text) > MAX_OUTPUT_CHARS:
            raise GenerationError("The model's answer was too large; nothing was saved.")
        self.provider_name, self.model = completion.provider, completion.model
        for k, v in completion.usage.items():
            if isinstance(v, int):
                self.usage[k] = self.usage.get(k, 0) + v
        return completion.text

    def stage(self, key: str, body: Callable[[], None], *, started: str, status: str | None = None) -> None:
        self.checkpoint(key)
        self.emit(key, "stage_started", started, status=status)
        try:
            body()
        except (AgentCancelled, AgentApprovalRequired):
            raise
        except ProviderError as exc:
            self.emit(key, "stage_failed", f"AI provider error ({exc.kind}).", status="failed", error_kind=exc.kind,
                      retryable=exc.retryable)
            raise
        except GenerationError as exc:
            self.fail(key, exc, reason="stale_version" if isinstance(exc, StaleVersionError) else "invalid_output")
            raise

    def validated(self, files: list[AppFile]) -> list[AppFile]:
        try:
            files = validate_files(files)
        except AppFileError as exc:
            raise GenerationError(f"The resulting project is invalid: {exc}. Nothing was saved.") from None
        _check_required(files)
        return files

    def inspect(self) -> list[dict]:
        result = self.toolbox.call("inspect.static", {"expected_routes": self.routes})
        if not result.ok:
            raise GenerationError("Static inspection failed; nothing was saved.")
        return list(result.output)

    def emit_findings(self, stage: str, findings: list[dict]) -> None:
        for f in [f for f in findings if f["severity"] != "info"][:MAX_FINDING_EVENTS]:
            self.emit(stage, "finding", f["message"], id=f["id"], severity=f["severity"], path=f["path"],
                      line=f.get("line"), category=f.get("category"))

    # ---- workflow ---------------------------------------------------------------------------------------------

    def run(self) -> AgentResult:
        if not self.request:
            raise GenerationError("Describe the application or the change you want.")
        if len(self.request) > MAX_REQUEST_CHARS:
            raise GenerationError(f"The request is too long (limit {MAX_REQUEST_CHARS} characters).")
        if self.base is not None and sum(len(f.content) for f in self.base) > MAX_CONTEXT_CHARS:
            raise GenerationError("This project is too large to send to the model for a modification.")
        if not self.simulated and not self.ai_approved:
            estimate = {"max_model_calls": self.options.max_model_calls, "max_tokens_per_call": self.options.max_tokens}
            self.emit("understand", "decision", "AI usage needs approval before this build can start; no model "
                      "call was made.", status="waiting_for_approval", **estimate)
            raise AgentApprovalRequired("AI usage needs approval; no model call was made.", estimate)

        self.requirements: list[dict] = []
        self.plan: dict = {}
        self.routes: list[str] = []
        self.review: list[dict] = []
        self.improved = False
        self.rounds = 0
        self.summary = ""

        self.stage("understand", self._understand, started="Analysing the request: purpose, features, pages and "
                   "data.")
        self.stage("plan", self._plan, started="Planning files and implementation tasks.")
        self.stage("generate", self._generate, started="Writing the application files." if self.base is None
                   else f"Writing changes on top of version {self.base_version}.")
        self.stage("inspect", self._inspect, started="Inspecting the files with static checks (nothing is run).")
        self._review()
        self._improve()
        result: list[GenerationResult] = []
        self.stage("ready", lambda: result.append(self._ready()), started="Final validation.",
                   status="reviewing")
        self.limitations.insert(0, NOT_EXECUTED)
        if self.simulated:
            self.limitations.insert(0, demo.LABEL)
        return AgentResult(generation=result[0], requirements=self.requirements, plan=self.plan,
                           inspection=self.inspection, review=self.review, improved=self.improved,
                           model_calls=self.model_calls, improve_rounds=self.rounds,
                           limitations=self.limitations[:20],
                           tool_calls=[{"tool": c.tool, "ok": c.ok, "error": c.error} for c in self.toolbox.calls])

    def _understand(self) -> None:
        modification = self.base is not None
        if self.simulated:
            self.requirements = demo_requirements(self.request, modification=modification)
        else:
            mode = ("This is a CHANGE REQUEST for an existing app (version {v}); describe the change.\n"
                    .format(v=self.base_version) if modification else "")
            text = self.call("understand", UNDERSTAND_PLAN.format(
                max_files=MAX_FILES, mode=mode, name=self.name, request=untrusted("user_request", self.request)),
                ANALYSIS_MAX_TOKENS)
            self.requirements, self.plan = parse_understanding(text)
            self.routes = [p["route"] for p in self.plan["pages"]]
        counts: dict[str, int] = {}
        for r in self.requirements:
            counts[r["kind"]] = counts.get(r["kind"], 0) + 1
        for r in [r for r in self.requirements if r["kind"] == "assumption"][:5]:
            self.emit("understand", "decision", f"Assumption: {r['text']}")
        self.emit("understand", "stage_completed", f"Identified {len(self.requirements)} requirement(s).",
                  requirements=len(self.requirements), by_kind=counts, pages=len(self.routes),
                  source="demo" if self.simulated else "model")

    def _plan(self) -> None:
        if self.simulated:
            files = [f.path for f in demo.build(self.name, self.request)[0]] if self.base is None else []
            self.plan = demo_plan(files, modification=self.base is not None)
        for d in self.plan["decisions"][:5]:
            self.emit("plan", "decision", d)
        if self.plan.get("open_questions"):
            self.emit("plan", "message", f"{len(self.plan['open_questions'])} open question(s) recorded; the "
                      "build continues with stated assumptions.", questions=self.plan["open_questions"][:5])
            self.limitations += [f"Open question: {q}" for q in self.plan["open_questions"][:5]]
        self.emit("plan", "stage_completed", f"Planned {len(self.plan['files'])} file(s) in "
                  f"{len(self.plan.get('tasks', []))} task(s).", files=len(self.plan["files"]),
                  tasks=len(self.plan.get("tasks", [])))

    def _generate(self) -> None:
        self.check_stale()
        if self.simulated:
            if self.base is None:
                files, summary = demo.build(self.name, self.request)
            else:
                changes, summary = demo.modify(self.base, self.request)
                files = merge(self.base, changes, [])[0]
        else:
            modification = self.base is not None
            text = self.call("generate", GENERATE.format(
                mode_rules=MODIFY_RULES.format(version=self.base_version) if modification else NEW_RULES,
                name=self.name, request=untrusted("user_request", self.request),
                requirements=json_block("requirements", self.requirements),
                plan=json_block("plan", {k: self.plan[k] for k in ("summary", "files", "decisions", "tasks")}),
                base=render_files(self.base) if modification else ""), self.options.max_tokens)
            summary, changes, removals = parse_output(text, modification=modification)
            if not modification:
                files = changes
            else:
                if not changes and not removals:
                    raise GenerationError("The model returned no changes; nothing was saved.")
                files = merge(self.base, changes, removals)[0]
        self.draft = self.validated(files)
        self.revision = 1
        self.summary = summary
        changed, deleted = self.diff(self.draft)
        by_path = {f.path: f for f in self.draft}
        for p in changed:
            self.emit("generate", "file_written", f"Wrote {p}", path=p,
                      bytes=len(by_path[p].content.encode("utf-8")))
        for p in deleted:
            self.emit("generate", "message", f"Deleted {p}", path=p)
        self.emit("generate", "stage_completed", f"Generated {len(changed)} file(s), deleted {len(deleted)}.",
                  files=len(self.draft), changed=len(changed), deleted=len(deleted), revision=self.revision)

    def _inspect(self) -> None:
        self.inspection = self.inspect()
        self.emit_findings("inspect", self.inspection)
        self.emit("inspect", "stage_completed", self.count_text(self.inspection), **self.counts(self.inspection))

    def _review(self) -> None:
        self.checkpoint("review")
        reason = None
        if self.simulated:
            reason = "AI review needs a configured provider."
        elif not self.options.ai_review:
            reason = "AI review is turned off."
        elif sum(len(f.content) for f in self.draft) > MAX_CONTEXT_CHARS:
            reason = "The app is too large to send for AI review."
        if reason:
            self.emit("review", "stage_skipped", reason)
            if not self.simulated:
                self.limitations.append(f"AI review skipped: {reason}")
            return
        self.emit("review", "stage_started", "Reviewing the code against the requirements.")
        try:
            text = self.call("review", REVIEW.format(
                requirements=json_block("requirements", self.requirements),
                findings=json_block("findings", self.inspection[:30]), files=render_files(self.draft)),
                REVIEW_MAX_TOKENS)
            self.review, discarded = parse_review(text, self.draft, self.requirements)
        except GenerationError:
            self.emit("review", "message", "The AI review answer was malformed; the code was NOT reviewed.",
                      level="warning", reviewed=False)
            self.limitations.append("AI review output was malformed and was ignored.")
            self.emit("review", "stage_completed", "Review unavailable: the code was not reviewed.", level="warning",
                      reviewed=False, findings=0)
            return
        except ProviderError as exc:
            self.emit("review", "message", f"AI review failed (provider error: {exc.kind}); the code was NOT reviewed.",
                      level="warning", reviewed=False, error_kind=exc.kind)
            self.limitations.append("AI review failed and was skipped.")
            self.emit("review", "stage_completed", "Review unavailable: the code was not reviewed.", level="warning",
                      reviewed=False, findings=0)
            return
        self.emit_findings("review", self.review)
        if discarded:
            self.emit("review", "message", f"Discarded {discarded} review finding(s) without verifiable evidence.",
                      discarded=discarded)
        self.emit("review", "stage_completed", self.count_text(self.review), **self.counts(self.review), reviewed=True,
                  discarded=discarded)

    def errors(self) -> list[dict]:
        return [f for f in self.inspection + self.review if f["severity"] == "error"]

    def _improve(self) -> None:
        self.checkpoint("improve")
        reason = None
        if self.simulated:
            reason = "Improvement needs a configured provider."
        elif not self.errors():
            reason = "No error findings to fix."
        elif self.options.max_improve_rounds == 0:
            reason = "Improvement rounds are turned off."
        if reason:
            self.emit("improve", "stage_skipped", reason)
            return
        self.emit("improve", "stage_started", f"Fixing {len(self.errors())} error finding(s).")
        for round_no in range(1, self.options.max_improve_rounds + 1):
            errors = self.errors()
            if not errors:
                break
            self.checkpoint("improve")
            try:
                self.check_stale()
            except StaleVersionError as exc:
                self.fail("improve", exc, reason="stale_version")
                raise
            if sum(len(f.content) for f in self.draft) > MAX_CONTEXT_CHARS:
                self.emit("improve", "message", "The app is too large to send for improvement.")
                break
            try:
                text = self.call("improve", IMPROVE.format(
                    revision=self.revision, requirements=json_block("requirements", self.requirements),
                    findings=json_block("findings", [{k: f.get(k) for k in ("id", "severity", "path", "line",
                                                                            "message", "evidence")}
                                                     for f in errors[:20]]),
                    files=render_files(self.draft)), self.options.max_tokens)
                new_draft, changed, deleted, summary = self.apply_improvement(text)
            except GenerationError as exc:
                self.emit("improve", "message", f"Improvement round {round_no} was discarded: {exc} The previous "
                          "files are kept.", round=round_no, level="warning")
                self.limitations.append(f"Improvement round {round_no} was discarded (invalid output).")
                break
            except ProviderError as exc:
                self.emit("improve", "message", f"Improvement round {round_no} failed (provider error: "
                          f"{exc.kind}); the previous files are kept.", round=round_no, level="warning",
                          error_kind=exc.kind)
                self.limitations.append(f"Improvement round {round_no} failed and was skipped.")
                break
            self.draft, self.revision = new_draft, self.revision + 1
            self.improved, self.rounds = True, round_no
            if summary:
                self.summary = f"{self.summary} Improvement: {summary}".strip()[:2000]
            by_path = {f.path: f for f in self.draft}
            for p in changed:
                self.emit("improve", "file_written", f"Updated {p}", path=p,
                          bytes=len(by_path[p].content.encode("utf-8")), round=round_no)
            for p in deleted:
                self.emit("improve", "message", f"Deleted {p}", path=p, round=round_no)
            self.inspection = self.inspect()
            self.review = self.still_valid(self.review)
            self.emit("improve", "message", f"Round {round_no}: {self.count_text(self.inspection + self.review)}",
                      round=round_no, revision=self.revision, **self.counts(self.inspection + self.review))
        self.emit("improve", "stage_completed", f"{self.rounds} improvement round(s) applied.",
                  rounds=self.rounds, improved=self.improved, remaining_errors=len(self.errors()))

    def apply_improvement(self, text: str) -> tuple[list[AppFile], list[str], list[str], str]:
        obj = load_json_object(text, "improvement")
        if obj.get("based_on_revision") != self.revision:
            raise GenerationError(f"It targeted draft revision {obj.get('based_on_revision')!r}, not the current "
                                  f"revision {self.revision}.")
        summary, changes, removals = parse_output(text, modification=True)
        if not changes and not removals:
            raise GenerationError("It contained no changes.")
        files, changed, deleted = merge(self.draft, changes, removals)
        return self.validated(files), changed, deleted, summary

    def still_valid(self, findings: list[dict]) -> list[dict]:
        """Review findings about a file stay only while their evidence is still in it."""
        contents = {f.path: " ".join(f.content.split()).lower() for f in self.draft}
        return [f for f in findings if f["path"] is None
                or " ".join(f["evidence"].split()).lower() in contents.get(f["path"], "")]

    def _ready(self) -> GenerationResult:
        self.check_stale()
        files = self.validated(self.draft)
        for f in files:
            hits = find_credentials(f.content)
            if hits:
                kinds = sorted({k for k, _ in hits})
                raise GenerationError(f"{f.path[:80]} contains what looks like a credential ({', '.join(kinds)}); "
                                      "nothing was saved.")
        changed, deleted = self.diff(files)
        if self.base is not None and not changed and not deleted:
            raise GenerationError("The build produced no changes; nothing was saved.")
        remaining = self.errors()
        if remaining:
            self.limitations.append(f"{len(remaining)} error finding(s) remain unresolved; see the inspection and "
                                    "review findings.")
        self.emit("ready", "stage_completed", "Build ready." if not remaining
                  else f"Build ready with {len(remaining)} unresolved error finding(s).", status="completed",
                  files=len(files), changed=len(changed), deleted=len(deleted), model_calls=self.model_calls,
                  improved=self.improved, remaining_errors=len(remaining))
        return GenerationResult(files=files, summary=self.summary, changed=changed, deleted=deleted,
                                provider=self.provider_name, model=self.model, simulated=self.simulated,
                                usage=dict(self.usage))

    # ---- helpers ----------------------------------------------------------------------------------------------

    def diff(self, files: list[AppFile]) -> tuple[list[str], list[str]]:
        if self.base is None:
            return sorted(f.path for f in files), []
        before = {f.path.lower(): f for f in self.base}
        after = {f.path.lower(): f for f in files}
        changed = sorted(f.path for k, f in after.items()
                         if k not in before or before[k].content != f.content or before[k].path != f.path)
        deleted = sorted(f.path for k, f in before.items() if k not in after)
        return changed, deleted

    @staticmethod
    def counts(findings: list[dict]) -> dict[str, int]:
        return {s: sum(1 for f in findings if f["severity"] == s) for s in ("error", "warning", "info")}

    def count_text(self, findings: list[dict]) -> str:
        c = self.counts(findings)
        return f"{c['error']} error(s), {c['warning']} warning(s), {c['info']} note(s)."


__all__ = ["AgentApprovalRequired", "AgentCancelled", "AgentOptions", "AgentResult", "StaleVersionError",
           "normalise_route", "run_app_agent"]
