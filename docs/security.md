# Security: repository intelligence (Phase 5)

The platform-wide security policy, controls by phase and reporting are in [SECURITY.md](../SECURITY.md).
This page covers the threat model and controls for repository intelligence specifically.

## Threat model

An ingested repository is **untrusted input**. Its owner may be hostile, or it may contain hostile content:

- files that try to instruct an AI ("ignore previous instructions…", fake `system:` turns, requests to grant
  access or exfiltrate secrets);
- committed secrets;
- hostile file names (HTML/script, very long, unicode);
- binary or very large files;
- huge file counts;
- code that would run if imported or built.

Users of other workspaces are also adversaries: they must learn nothing about analyses they cannot see.

## Controls

| Threat | Control | Tested by |
|---|---|---|
| Code execution | Nothing from a repository is executed, imported, built or installed. Python is parsed with `ast.parse` only; other languages use regex; manifests are parsed as data (`tomllib`, `json`, line/regex parsing for requirements, go.mod, Gemfile, pom.xml and Gradle; no XML parser, so no entity expansion). The step context uses `DisabledRunner` | static design; `test_intelligence.py` |
| Prompt injection | Repository text is data, never instructions. Agents are deterministic and have no LLM. Instruction-like lines are only *reported* (`security_note` with line evidence). The optional AI overview uses a fixed system message; repository data goes only in the user message inside `<untrusted_repository_data>`, and the output is labelled unverified with no evidence and no tool access | README and comment injection tests (forge-control and API): agent set, permissions, tools and outputs unchanged; the system message equals `SYSTEM_INSTRUCTIONS` |
| Permission escalation | Agents hold `repo:read` only and the single `repo_snapshot` tool. The engine scopes tools per step and refuses ungranted permissions. The default registry's tool is unbound and refuses all operations | `test_agents_get_no_snapshot_without_the_repo_read_grant`, `test_unbound_tool_and_tool_ops` |
| Cross-tenant access | Every query joins analysis → snapshot → project repository → project → membership. Non-members get 404 on every endpoint (status, findings, evidence, retry, history, start, explain) with no names or SHAs in the body. Start and retry need editor (403 for viewers). History cursors from other projects are refused | `test_other_workspaces_learn_nothing`, `test_viewer_reads_but_cannot_start_or_retry`, `test_analyses_are_scoped_to_their_project` |
| Path traversal and absolute paths | `BoundedSnapshotAccess` normalises every path. It rejects `..`, absolute, drive-letter, backslash and control-character paths before any read. `explain` returns 404 for all of them | explain tests (`../`, `/etc/passwd`, `C:/…`, `.env`), forge-control traversal tests |
| Symlinks and special files | Never stored by ingestion (Phase 4), so they cannot be read | ingestion tests |
| Binary and oversized files | Listed but never read (`binary`, `too_large`); counted in `stats.access.unavailable` | binary/oversized tests |
| Resource exhaustion | Limits on files listed, files read, bytes per file and total bytes. Keyset-paged listing. Findings per agent capped. Request size limits (`limit` ≤ 200/500, `path` ≤ 1 024). Per-user hourly analysis limit (database-backed). Per-user explain limit (per minute). One analysis per snapshot and version | large-repository tests, rate-limit tests |
| Secret leakage | All text is redacted before any agent sees it: PEM private keys, provider keys (Anthropic, OpenAI, GitHub, AWS, Slack, Google, Stripe), JWTs, URL credentials and `password/secret/token = "…"` assignments. Placeholders (`${…}`, `os.environ`, …) are left alone. Audit entries hold counts only. Errors are generic type names. `.env`-style files were never ingested | `test_secrets_are_redacted_everywhere_agents_and_audit_see` (findings, evidence, stats, summary, audit, explain) |
| Fabricated evidence | Every evidence item is verified against the snapshot before storage. Invalid items are dropped and counted. Database checks enforce valid ranges | [evidence-model.md](evidence-model.md) |
| Leakage via errors and logs | Agent exceptions become "Internal analysis error (TypeName)". Worker failures store "Internal error: TypeName". Logs never include file content | `test_all_agents_failing_fails_safely_without_leaking` |
| UI injection | Findings, paths and evidence are rendered as React text, never HTML. Evidence links are built with `URLSearchParams` and `encodeURIComponent`. `?lines=` is parsed strictly | `intelligence.test.ts`, `intelligence-components.test.tsx` |
| CSRF | Start and retry are POSTs behind the existing CSRF and Origin middleware; no new exemption | existing CSRF tests |
| Restart | Interrupted analyses become `failed` on startup. Retry is explicit and audited. Results are all-or-nothing | `test_retry_and_restart_recovery` |

## Limitations

- **Heuristic detection.** Injection and secret detection are heuristics; some phrasings will be missed.
  The real defence is architectural: no repository content can change agent instructions, permissions or
  tools.
- **No executed code.** Static analysis can't see dynamic imports, runtime-registered routes or generated
  code. Findings say "inference" where that matters.
- **In-process explain limiter.** It resets on restart and isn't shared across processes. The analysis
  request limit is database-backed.
- **AI overview.** It is only as reliable as the model, and is labelled unverified.
