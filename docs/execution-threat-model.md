# Execution threat model (Phase 7)

## Assets

- Users' repositories and snapshots.
- ForgeOS secrets: database credentials, encryption keys, GitHub App keys, LLM keys.
- The API host.
- Other tenants' data.
- The integrity of approved changes.

## Adversaries

- **Hostile repository content:** code, tests, package scripts, and README or comment instructions.
- **Model output.**
- **Members of other workspaces.**
- **Viewers trying to act.**
- **Concurrent or stale requests.**
- **Someone with write access to stored patch rows.** Integrity checks must catch them.

## Threats and controls

| Threat | Control | Status |
|---|---|---|
| Repository code runs on the host | No code path executes repository code. Test jobs require `can_execute`, which no provider reports; the API returns 409 BLOCKED; the database forbids `executed_code` for apply and rollback | Enforced, tested |
| Patch applied without consent | Approval records only. Application needs a separate editor request naming the version and fingerprint, re-verified by the API and again by the worker | Enforced, tested |
| Approved patch altered afterwards | Digest over path, change type and base/new hashes, recomputed from stored rows at application; mismatch refused | Enforced, tested (tampered path) |
| Approval reused for a newer patch | Approval bound to plan version, patch version and digest; invalidated by any change; the worker re-checks | Enforced, tested |
| Stale base or unexpected commit | Freshness against the newest snapshot; working copy must share the patch's snapshot and commit; per-file base hash check | Enforced, tested |
| Traversal, absolute, drive or backslash paths | Path policy at proposal, validation and application | Enforced, tested |
| Symlink escape | Snapshots contain no symlinks; modify only stored files; add only inside existing directories; no filesystem writes at all | Enforced, tested |
| Binary or outside-list changes | Only stored text files are patchable; the digest covers the file list | Enforced, tested |
| Overwriting another task's copy | One active working copy per task; jobs locked per working copy | Enforced (constraints) |
| Duplicate or concurrent application | One active job per working copy; one applied application per working copy; idempotency keys; row locks | Enforced, tested |
| Rollback destroying later changes | After-hash check per file; refuses on any difference | Enforced, tested |
| Unauthorized rollback or application | Membership joins (404), editor role (403) | Enforced, tested |
| Host environment or secret leakage into executions | Policy environment = allowlisted names with fixed ForgeOS values; no host variables | Enforced in design; runtime **BLOCKED** (untestable) |
| Network egress from tests | Policy network `none` (API and database); providers must run `--network none` | Policy enforced; runtime **BLOCKED** |
| Resource exhaustion | Policy limits (timeout, memory, CPU, pids, disk); per-project and per-workspace caps; fairness; bounded logs; reaper | Orchestration tested; runtime limits **BLOCKED** |
| Malicious package scripts | Dependency installation and install scripts are disabled (code, API and database) | Enforced |
| Prompt injection in repository files | Repository text can't select commands, change policies or approve; application ignores file contents beyond hashing and diffing | Enforced, tested |
| Secrets in logs | Every log line redacted; length and total caps | Enforced, tested (double that executes nothing) |
| Information leakage | Capabilities and status return no paths or host configuration; queue counts only for the caller's workspaces; generic 500 with reference | Enforced, tested |

## Residual risks

- **Runtime isolation is unverified.** There is no runtime on this host, so execution stays disabled.
- **Heuristic detection.** Secret redaction and injection detection are heuristic.
- **Self-approval.** The same editor can approve and apply. Two-person rules aren't enforced.
- **Single-process trust.** Claims and timeouts assume one API process.
- **Database trust.** Anyone who can write the database can do anything. The integrity checks detect inconsistent tampering of patch rows, not a fully consistent forgery made with database write access.
