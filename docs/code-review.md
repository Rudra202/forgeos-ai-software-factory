# Code review

The Code Reviewer runs deterministically on every proposed patch:
- after generation;
- after each revision by a person;
- on request (`POST …/patches/{version}/review`).

It reads the proposal through `proposal_reader` (`patch:read`) and the plan and requirements from the plan version.

## Findings

Every finding has these fields:

| Field | Meaning |
|---|---|
| `category` | One of: `requirement_alignment`, `security`, `tenant_isolation`, `authorization`, `data_exposure`, `dependency_risk`, `error_handling`, `performance`, `maintainability`, `missing_tests`, `unintended_modification` |
| `severity` | `critical`, `high`, `medium`, `low` or `info` |
| `status` | `confirmed` (a fact about the proposal) or `potential` (a pattern that needs a human look) |
| `path`, `line_start`, `line_end`, `side` | Evidence location from the diff: `new` = line in the proposed file, `old` = removed line of the base |
| `evidence` | Short, secret-redacted excerpt or explanation |

At most 150 findings per patch, ordered by severity, then confirmed before potential.

## Checks

| Category | Check | Status |
|---|---|---|
| requirement_alignment | A functional requirement has no change (high) · a changed file is linked to no requirement · a planned file is not changed | confirmed / potential |
| unintended_modification | A file outside the plan is changed (high) · the change type differs from the plan · a file is deleted · a lockfile is edited by hand | confirmed / potential |
| security | **Credential added** (critical; the value is redacted in the finding) · `eval`/`exec` · shell execution (`shell=True`, `os.system`, `child_process`) · unsafe deserialization (`pickle`, `yaml.load` without `SafeLoader`) · SQL assembled from strings · TLS verification disabled · raw HTML rendering · wildcard CORS · weak hashes · debug mode · CSRF disabled | confirmed / potential |
| authorization / tenant_isolation | A removed line looks like an access check (`require_role`, `Depends(`, `permission`, `Forbidden`, `membership`, …), or references workspace/tenant scoping · a security-sensitive file is changed | potential |
| data_exposure | Logging or printing passwords, tokens, secrets or API keys · password hashes in added code | potential |
| dependency_risk | New or changed dependency, from parsing the manifest before and after · VCS/URL/no-constraint version specs. **No vulnerability database is consulted, so no CVE claims are made** | confirmed / potential |
| error_handling | Bare `except:` · swallowed errors (`except …: pass`, empty `catch {}`) | potential |
| performance | HTTP call without a timeout · a query or request inside a loop · blocking sleep outside tests | potential |
| maintainability | A very large change · TODO/FIXME added · simulated proposal (info) | confirmed / potential |
| missing_tests | Source changes without any test change | confirmed |

## What it doesn't do

- **No execution.** It doesn't compile, type-check, run linters or execute anything.
- **Pattern matching only.** These are line-level heuristics: they miss problems that span lines or files, and can flag safe code. `potential` means exactly that.
- **Not a security review.** It doesn't replace a person's review of security-sensitive changes; it marks where one is needed.

The plan has its own lighter review (see [task-planning.md](task-planning.md#5-plan-review-planningreview_plan)).
