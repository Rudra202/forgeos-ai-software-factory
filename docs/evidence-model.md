# Evidence model

Every repository-intelligence statement is a **finding**, and every finding says how it is known.

## Finding

| Field | Meaning |
|---|---|
| `agent` | Which agent produced it (`narrative` for the optional AI overview) |
| `category` | E.g. `language`, `framework`, `route`, `dependency`, `dependency_risk`, `test_gap`, `documentation`, `security_note`, `coverage` |
| `kind` | `fact`, `inference`, `unknown` or `ai` (below) |
| `title`, `detail` | Human-readable text (≤ 300 / ≤ 2 000 chars). It may quote redacted repository text and is always rendered as plain text |
| `confidence` | 0–1 (below) |
| `data` | Small structured extras (e.g. `pattern`, `files`, `score`) |
| `evidence` | 0–5 evidence items |
| `position` | Stable order within the analysis; the paging cursor |

Each finding belongs to an analysis, which carries the **identity**:
- repository ID and GitHub repository ID;
- project ID;
- snapshot ID;
- **commit SHA** and branch;
- analysis version.

The API returns this identity with every analysis, findings page and evidence page. A finding therefore
always refers to one immutable commit, never to "the repository now".

## Kinds

| Kind | Rule | Typical confidence |
|---|---|---|
| `fact` | Read directly from the snapshot, with evidence pointing at it (e.g. "`fastapi >=0.110` declared at `pyproject.toml` line 4") | 1.0 |
| `inference` | A conclusion drawn from facts that could be wrong: primary language, importance ranking, data-flow hypothesis, "possibly untested", component dependencies | 0.4–0.8 (default 0.6) |
| `unknown` | Something that could not be determined, stated explicitly instead of guessed (e.g. "Actual test coverage is unknown", "No vulnerability assessment"). It has no evidence and confidence 0 | 0 |
| `ai` | Optional model-written overview, labelled "AI-generated overview (unverified)". It has no evidence and records the provider, model and `simulated` | — |

## Evidence item

| Field | Meaning |
|---|---|
| `path` | Snapshot-relative path, or null for evidence about the repository as a whole (e.g. "derived from the file index") |
| `line_start`, `line_end` | 1-based inclusive range, or null for whole-file evidence |
| `analysis_type` | How it was found, e.g. `manifest_dependency`, `route_detection`, `python_ast`, `import_graph`, `prompt_injection_scan` |
| `confidence` | Confidence in this specific item |
| `explanation` | Short text (≤ 500 chars) |

## Verification (no fabricated paths or lines)

Analyzers can only cite what they read. Before storing, the worker runs `verify_evidence` on every item
against the analysed snapshot. An item is dropped, never stored, if:

- its `path` isn't in the snapshot's file index;
- it has a line range but the file's content was not read in this analysis (a range can't be verified);
- the range is invalid (`< 1`, end < start) or goes beyond the file's actual line count;
- it has lines but no path.

Dropped items are counted in `stats.evidence_rejected`, which should always be 0 (see the tests).

The database enforces the same shape with checks: line_start ≥ 1, line_end ≥ line_start, and no lines
without a path.

The tests check every stored evidence item against the stored snapshot:
- `test_every_evidence_item_matches_the_stored_snapshot` re-reads each cited file through the snapshot API
  and checks that the range lies within it;
- the forge-control suite does the same against the in-memory reader.

Line numbers count lines of the stored file. When a file was truncated to the read budget, only lines
actually read can be cited.

## Redaction and evidence

Analyzers only ever see redacted text (see [security.md](security.md)), so findings, evidence explanations,
stats, audit entries and `explain` output never contain secret values. Redaction keeps line structure
(multi-line private keys keep their newlines), so line numbers stay accurate.
