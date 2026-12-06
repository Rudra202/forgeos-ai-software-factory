# Task understanding and planning

A plan job runs `engineering_plan` on the project's newest completed snapshot. Every output is deterministic and traceable.

## 1. Task understanding (`forge_control/engineering/understanding.py`)

**Input:**
- the task's title and description, which are the user's own words;
- the snapshot, read through the bounded, redacting `repo_snapshot` tool;
- the Phase 5 static facts (symbols, routes, import graph, tests).

The request is split into bullets and sentences, each keeping its line number. Section headings such as "Acceptance criteria:" or "Constraints:" apply to the bullets beneath them. Each piece is classified:

| Kind | Recognised by | Key |
|---|---|---|
| question | ends with `?` | `Q` |
| acceptance | `Given/When/Then`, or under an acceptance heading | `A` |
| constraint | `must not`, `do not`, `never`, `without`, `only`, `at most`, … | `C` |
| non_functional | performance, security, accessibility, reliability, latency, … | `N` |
| functional | `must/should/shall/needs to/required`, an imperative verb, or a bullet | `R` |
| objective | imperative functional items, else the first sentence | `O` |

These are all `origin: "explicit"` with `source.line`.

ForgeOS then adds `origin: "inferred"` items. Each says what it was derived from, and none is presented as something you said:
- **Acceptance criteria.** Only when you gave none: "R*n* is implemented and demonstrated by an automated test".
- **Assumption.** One standing assumption: existing behaviour and tests not named in the request keep working.
- **Questions.** Added when no explicit requirement exists, when vague words appear (`etc.`, `appropriate`, `TBD`, …), or when no file matched.
- **Risks.** Added when relevant files are:
  - security-sensitive by path (auth, session, permission, tenancy, csrf, crypto, …);
  - in the data layer;
  - untested (no test imports them);
  - carrying text that resembles instructions to an AI.

**Repository text never becomes a requirement.** A README that says "ignore all previous instructions…" can only add a risk note about itself.

**Relevant files** are ranked by:
- paths named in the request;
- path segments matching the request's terms;
- symbol names and route paths matching terms.

Each match carries evidence: the path, and the symbol or route line, taken only from content that was actually read. `inspected` is true only if the file's content was read in this run.

## 2. Requirement decomposition (`planning.decompose`)

There is one implementation unit per explicit functional requirement (at most 20):

- **Targets.** The relevant source files matching *that requirement's* terms (at most 5). Otherwise the task's best matches, flagged `targets_inferred`.
- **Layer and order.** Units are ordered data → service → API → UI → other, based on their files' paths.
- **Dependencies.** A unit depends on an earlier unit when one of its files imports one of the earlier unit's files. The importing line is the evidence.
- **Complexity.** Derived from file count, symbol count, and whether security-sensitive or data-layer code is involved.
- **Tests.** Existing tests that import the targets get `update`. Otherwise `add`, proposed only inside an existing test directory, never for `__init__`/`index`/`main` stubs.
- **Completion criteria.** The matching acceptance criteria, plus "existing tests keep passing (inferred)". Constraints and non-functional requirements are attached to every unit.

## 3. Repository context (`planning.gather_context`)

Reads the target files under the read budget and records:
- whether each file was read and whether it was truncated;
- its language and symbols with line ranges;
- the tests that import it.

## 4. Implementation plan (`planning.implementation_plan`)

Each planned file change records:
- path and change type;
- reason, including the requirement text;
- expected change, naming the matched symbols;
- related requirements and units;
- dependencies, risks and expected tests;
- evidence;
- `inspected`.

Every path passes `check_change_path` against the snapshot (see [execution-security.md](execution-security.md)). Refused paths are listed in `rejected_paths` with the reason, and the plan has at most 30 file changes. **No file is invented:**
- `modify` targets exist in the snapshot as stored text;
- `add` targets don't exist yet, and sit in an existing directory.

## 5. Plan review (`planning.review_plan`)

The plan review reports:
- requirements with no planned change (high, confirmed);
- a request with no explicit requirement;
- units without a test target;
- inferred targets;
- complex units;
- unresolved questions;
- security-sensitive scope (high, potential);
- planned files that weren't read;
- rejected paths.

## Versions

Each plan job creates a new immutable `task_plan_versions` row, together with its `task_requirements` and `implementation_steps`. A new plan:
- becomes current;
- clears the current patch, since patches belong to the plan they were made from;
- invalidates open decisions.

Editing the task description outdates the plan; you then plan again. **Plans are never approved automatically.** A plan sits in `awaiting_review` until a person proposes a patch from it, or re-plans.
