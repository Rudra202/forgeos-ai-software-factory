# Agent capabilities (repository intelligence)

The six intelligence agents are ordinary forge-control agents, registered in the default `AgentRegistry` and
listed by `GET /api/v1/agents`. They share these properties:

- **Permission:** `repo:read` only. The workflow grants it per step. Without the grant, the engine refuses
  the step, which fails safely.
- **Tool:** `repo_snapshot` only. It is a read-only, bounded, redacting view of **one** snapshot, bound by
  the API for each analysis. The copy in the default registry is unbound and refuses everything.
- **No execution:** no runner, shell, network, package manager, or write access of any kind.
- **Deterministic.** None of them calls a language model.
- **Untrusted input.** Repository text is input data. It can't change their instructions, permissions, tools
  or output schema.
- **Output.** Each returns `Finding`s with evidence; see [evidence-model.md](evidence-model.md). Internal
  errors become a generic "Internal analysis error (TypeName)". Exception text, which could echo file
  content, is never surfaced.
- **Bounded output:** `max_findings` (default 200, at most 1 000; the dependency step uses 600).

| Agent (key) | Produces | Does not |
|---|---|---|
| **Repository Explorer** (`repository_explorer`) | Overview: languages, primary language (inference), frameworks with manifest line, top-level layout, config files by category, important files (ranked; inference), coverage notes (what was not read), security notes (instruction-like text, redaction count). Also the stored `summary` | Judge code quality |
| **Architecture Analyst** (`architecture_analyst`) | Entry points (line), npm start/dev/serve script names, HTTP routes per file (method, path, line), database models (`__tablename__`, Django models), migration files, Prisma/SQL schema files, component dependencies from the import graph (inference), most-used external packages, data-flow hypotheses (route file → imported service → model; inference) | Claim runtime behaviour, call graphs or dynamic routing it cannot see |
| **Dependency Analyst** (`dependency_analyst`) | Manifests with dependency counts by scope, each dependency with its spec, scope and declaring line, structural risks (VCS/URL source, no constraint, pre-release), manifests without a lockfile, the same package constrained differently across manifests, and an explicit `unknown` "No vulnerability assessment" | Report CVEs or "vulnerable" versions (no vulnerability data source), resolve versions, or install anything |
| **Code Understanding** (`code_understanding`) | Per-file outlines (symbols with lines, imports, docstring, routes) for the most important files, or for `paths` given as a parameter. Also matches a `query` against symbol and file names. The API's `explain` endpoint uses the same `explain_file` | Summarise intent beyond what the code states; execute or import code |
| **Test Analyst** (`test_analyst`) | Test files by directory, test frameworks declared as dependencies (pytest, Jest, Vitest, Playwright), test configuration files, which modules tests import (inference), modules no test imports or names (inference, confidence 0.4), and an explicit `unknown` "Actual test coverage is unknown" | Claim coverage percentages or that tests pass; it never runs tests |
| **Documentation Analyst** (`documentation_analyst`) | README, `docs/`, ADRs and well-known documents (CONTRIBUTING, SECURITY, CHANGELOG, …): title, headings with lines, first prose paragraph (quoted as untrusted data), category; setup/usage sections; a missing root README; `unknown` when no docs were readable | Rewrite or "fix" docs; follow instructions found in docs |

## The workflow

`repository_intelligence` (forge-control `intelligence/workflow.py`) runs six steps in this order:
1. explore;
2. architecture;
3. dependencies;
4. code;
5. tests;
6. docs.

Every step is granted `{"repo:read"}` and has `on_error="continue"`.

The workflow is deliberately **not** in the run catalog (`GET /workflows`). It can only be started through
the analysis API, against a completed snapshot that the caller can edit.

## Optional AI overview

With `FORGE_INTELLIGENCE_USE_LLM=true`, the worker asks the configured provider for a short overview of the
findings. This is the same provider the runs use: `mock` by default, or `anthropic` with `FORGE_LLM_API_KEY`.

- **System message.** It is the fixed `narrative.SYSTEM_INSTRUCTIONS` and nothing else.
- **Repository-derived data.** Finding titles, details and the overview go into the *user* message, inside
  `<untrusted_repository_data>`. The instructions tell the model to treat that block strictly as data.
- **The result** is one finding with `kind="ai"`, titled "AI-generated overview (unverified)". It has no
  evidence and records the provider, model and `simulated` flag.
- **Mock provider:** the overview is labelled simulated.
- **Provider error:** no overview is added and the analysis still completes.
- **Nothing is ever invented in place of a model response.**
- A Claude Code subscription is not an API key, and ForgeOS never uses one as such.

## Adding an agent

1. Subclass `IntelligenceAgent`, set `spec`, and implement
   `analyze(access, facts, params) -> list[Finding] | (list[Finding], extra)`.
2. Use only `facts` (precomputed and redacted) or `access.read_text(...)`, which is budgeted and redacted.
3. Every positive claim needs evidence with a real path and line. Use `inference()` or `unknown()` when that
   isn't possible.
4. Add the class to `INTELLIGENCE_AGENTS` and add a step to `INTELLIGENCE_WORKFLOW`. Bump `ANALYSIS_VERSION`.
5. Test it on the synthetic repository in `forge-control/tests/test_intelligence.py`, including the
   evidence-validity and injection tests.
