# Repository intelligence (Phase 5)

Repository intelligence answers "what is in this repository?" for one stored, read-only snapshot:
- structure, languages and frameworks;
- manifests, dependencies and configuration;
- entry points, HTTP routes and database models;
- tests and documentation;
- an import graph and which files matter most.

Every statement carries evidence: a path and line range in that exact snapshot. The UI links each one to
the source lines.

Related docs:
- [agent-capabilities.md](agent-capabilities.md): what each agent does and does not do.
- [evidence-model.md](evidence-model.md): findings, kinds, confidence and verification.
- [security.md](security.md): threat model and controls.

## What it is not

- **It is not execution.** Repository code, tests, package managers, build tools and scripts are never run.
  Everything is static: Python is parsed with `ast` (never imported), and JS/TS and Go use bounded regular
  expressions. Manifests are parsed as data.
- **It is not coverage measurement.** The Test Analyst reports test files and which source modules no test
  imports. That is a static heuristic, labelled "inference". Actual coverage would need coverage data, which
  ForgeOS doesn't have.
- **It is not a vulnerability scanner.** The Dependency Analyst flags *structural* risks: VCS/URL sources,
  missing constraints, pre-release pins and missing lockfiles. It makes no claims about known vulnerabilities,
  because no vulnerability database is consulted.
- **It does not need an AI.** All six agents are deterministic. An optional AI overview can be added through
  the existing provider. It is off by default, labelled "AI-generated (unverified)", and never needs an API
  key; the mock provider is labelled simulated.

## Flow

```
editor ──POST /snapshots/{id}/analyses──▶ repository_analyses (queued)      audit: repository.analysis_request
                                              │ claim (FOR UPDATE SKIP LOCKED)
                                              ▼
AnalysisWorker thread ─▶ DbSnapshotReader (completed snapshot only, read-only)
                      ─▶ BoundedSnapshotAccess (limits, redaction, path normalisation)
                      ─▶ repo_snapshot tool (repo:read) ─▶ WorkflowEngine: repository_intelligence
                           explore → architecture → dependencies → code → tests → docs   (on_error=continue)
                      ─▶ verify every evidence item against the snapshot (invalid → dropped and counted)
                      ─▶ optional AI overview (FORGE_INTELLIGENCE_USE_LLM)
                      ─▶ ONE transaction: findings + evidence, status completed      audit: repository.analysis_complete
```

- The worker is the same pattern as ingestion and runs: a database queue and an atomic claim. On startup,
  `recover()` marks interrupted analyses `failed`; retrying them is explicit. Worker threads run inside the
  single API process.
- Progress (stage and percent) is committed after each agent step, so the UI can poll it.
- Results are all-or-nothing. A crash leaves no partial findings: `_fail` deletes them, and a retry replaces
  them.
- **Idempotency.** There is one analysis per (snapshot, analysis version), enforced by a unique constraint.
  Starting again returns the existing analysis (200). A failed one must be retried (409 points there), which
  increments `attempts`.
- **Failure isolation.** Each agent is a workflow step with `on_error=continue`. One failing agent is recorded
  in `stats.agents` and the others still run. If *every* agent fails, the analysis fails.

## Static analysis performed

| Area | How |
|---|---|
| Languages | File extensions over the full file index; byte and file counts; share of code files |
| Frameworks | Declared dependencies matched against a fixed list (FastAPI, Django, Flask, Express, NestJS, Next.js, React, Vue, SQLAlchemy, Prisma, pytest, Jest, Vitest, Playwright, Gin, Axum, …) with the manifest line; frameworks used but not declared are not detected |
| Manifests | `package.json`, `composer.json`, `pyproject.toml` (PEP 621, dependency groups, Poetry, build-system), `requirements*.txt`, `go.mod`, `Cargo.toml`, `Gemfile`, `pom.xml`, Gradle; each dependency with its declaring line |
| Lockfiles | Presence per ecosystem (absence is a risk note, not a claim of drift) |
| Configuration | Docker, CI, linters, TS/JS config, env templates, IaC (paths only; `.env` files were never ingested) |
| Entry points | `if __name__ == "__main__"`, app factories (`FastAPI()`, `Flask(...)`, `express()`), `listen(...)`, `func main`, npm `start/dev/serve` script *names* |
| Routes | Python decorators (`@app.get`, `@router.post`, `@bp.route`), Express `app.get(...)`, Next.js route handlers (`app/**/route.ts`), Go `HandleFunc` |
| Data | SQLAlchemy `__tablename__`, Django models, migration files (paths under `migrations/` or `alembic/versions/`), `schema.prisma` and read `.sql` files |
| Import graph | Python imports resolved against the snapshot's own modules (`src/` layouts, namespace packages); JS/TS relative and alias (`@/`, `~/`) imports; externals counted separately |
| Importance | Ranking from inbound imports, entry points, routes, models, manifests and README position. Labelled an inference |
| Tests | Test files by naming convention (`tests/`, `test_*.py`, `*_test.py`, `*.test.ts`, `*.spec.ts`, `__tests__/`, …), test frameworks from declared dependencies, test configuration files, test→module links via imports, modules no test references (inference) |
| Docs | README and docs: title, headings with line numbers, first prose paragraph, category; setup/usage sections; a missing root README |
| Safety | Prompt-injection-like lines and redaction counts, reported as security notes |

### Bounds (performance)

| Setting | Default | Meaning |
|---|---|---|
| `FORGE_INTELLIGENCE_MAX_FILES_LISTED` | 50 000 | File-index entries considered (listed in keyset pages of 1 000) |
| `FORGE_INTELLIGENCE_MAX_FILES_READ` | 400 | Files whose content is read per analysis |
| `FORGE_INTELLIGENCE_MAX_FILE_BYTES` | 262 144 | Larger files are listed but not read (`too_large`) |
| `FORGE_INTELLIGENCE_MAX_TOTAL_BYTES` | 16 MiB | Total bytes read per analysis |

Reads are prioritised in this order:
1. manifests;
2. configuration;
3. documentation;
4. sources, with entry-point-like names first, then likely route and model files;
5. tests.

When a budget runs out, the analysis still completes. A `coverage` finding states exactly how many source
files were not read ("N of M source files were not read"), so a partial view never looks complete. In the
test suite, a 10 500-file repository completes with 150 reads within the bound.

## API

All routes are under `/api/v1`. They use membership-joined authorization: a non-member gets **404** and an
under-privileged member gets **403**. Mutations need the CSRF header. Every response carries the snapshot
`identity`: project, repository, snapshot, commit SHA, branch and analysis version.

| Method & path | Role | Notes |
|---|---|---|
| `POST /snapshots/{id}/analyses` | editor | 202 queued, or 200 with the existing analysis. 409 if the snapshot isn't completed, the project is archived, or the analysis failed (use retry). 429 `Retry-After` above `FORGE_INTELLIGENCE_MAX_REQUESTS_PER_HOUR` (database-backed, per user) |
| `GET /projects/{id}/analyses?before=&limit=` | viewer | History, newest first, keyset cursor (`limit` ≤ 100) |
| `GET /analyses/{id}` | viewer | Status, progress, stage, summary, stats (access counters, per-agent outcome, rejected evidence) |
| `POST /analyses/{id}/retry` | editor | Failed analyses only (409 otherwise); rate-limited like start |
| `GET /analyses/{id}/findings?section=&category=&after=&limit=` | viewer | `section` ∈ overview, architecture, dependencies, code, tests, documentation, security; `after` = last `position`; `limit` ≤ 200; `next_after` null on the last page |
| `GET /analyses/{id}/evidence?path=&after=&limit=` | viewer | Evidence items, optionally for one path ("what do we know about this file?"); `limit` ≤ 500 |
| `GET /snapshots/{id}/explain?path=` | viewer | On-demand outline of one file (symbols, imports, routes, entry points, docstring), read under a one-file budget. 404 for traversal, absolute, unknown or unreadable paths. 429 above `FORGE_INTELLIGENCE_EXPLAIN_PER_MINUTE` per user (in process) |

## UI

- **Project page → Repository intelligence card.** Shows the analysis history with live progress while
  running. Editors on active projects also get **Analyze snapshot `abc1234`** (the newest completed snapshot
  of the linked repository) and **Retry** on failed analyses.
- **`/analyses/{id}`.** Shows the identity (commit links to the snapshot), status, a summary, per-agent
  outcomes and a kind legend. Findings are grouped in section tabs (`?section=` in the URL), with kind and
  confidence badges, the agent, and "Load more" paging.
- **Evidence links** open `/snapshots/{id}?file=…&lines=a-b`. The snapshot file view numbers lines,
  highlights the range and scrolls to it. A range beyond the end of the file is said so explicitly.
  Repository-controlled text is always rendered as text, never as HTML.

## Data model (migration `0008`, additive)

The migration creates three new tables and changes no existing ones:

- `repository_analyses`
  - Columns: `snapshot_id`, `project_id`, `status`, `progress`, `stage`, `error`, `attempts`, `summary` (JSONB),
    `stats` (JSONB), `ai_used`, `requested_by`, `analysis_version` and timestamps.
  - Unique on (`snapshot_id`, `analysis_version`).
  - Cascades from the snapshot and the project.
- `analysis_findings`
  - Columns: `analysis_id`, `position`, `agent`, `category`, `kind`, `title`, `detail`, `confidence`, `data`.
  - Unique on (`analysis_id`, `position`).
  - Checks on `kind` and `confidence`.
- `analysis_evidence`
  - Columns: `finding_id`, `analysis_id`, `path`, `line_start`, `line_end`, `analysis_type`, `confidence`,
    `explanation`.
  - Checks: line range ≥ 1, end ≥ start, and no lines without a path.

Deleting a snapshot (retention) or a project deletes its analyses.

## Versioning

`ANALYSIS_VERSION` (`forge_control.intelligence`) is stored on every analysis. Bump it when analyzers change
meaningfully: existing results stay, and the same snapshot can then be analysed again under the new
version.

## Troubleshooting

| Situation | What to do |
|---|---|
| Analysis `failed` "Interrupted…" | The API stopped mid-analysis. An editor clicks **Retry** |
| "Every analysis agent failed" | See `stats.agents[*].error` (generic type names only), then retry |
| 409 "Only completed snapshots…" | Wait for ingestion, or retry the snapshot |
| Many files "not read" | Raise `FORGE_INTELLIGENCE_MAX_FILES_READ` / `..._MAX_TOTAL_BYTES` and analyse a new snapshot, or bump the analysis version |
| `stats.evidence_rejected` > 0 | An analyzer produced a location that doesn't verify. It was dropped, not stored. Please report it: it's a bug |
