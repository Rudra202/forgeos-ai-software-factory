"""Secret redaction for agent-facing repository content.

Repository files are untrusted and may contain credentials. Everything an agent (or an LLM) receives from a
snapshot passes through ``redact``: likely secrets are replaced with ``[REDACTED:<kind>]``. Line structure is
preserved (multi-line secrets keep their newlines) so line-based evidence stays exact.

Heuristic: it can miss secrets in unusual formats and may redact harmless values. Human users browsing their
own snapshot see the stored file; this is about what agents and model prompts receive.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_PEM = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----")
_TOKENS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai_key", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9]{32,}")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{22,})")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}")),
    ("stripe_key", re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
)
_URL_CREDENTIALS = re.compile(r"\b([a-z][a-z0-9+.-]{1,20}://[^:/\s@]+:)([^@\s/]+)(@)", re.IGNORECASE)
_ASSIGNMENT = re.compile(
    r"(?i)(\b[\w.-]*(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|auth[_-]?token|access[_-]?token|"
    r"client[_-]?secret|private[_-]?key|token)\b[\"']?\s*[:=]\s*)([\"']?)([^\s\"',;]{6,})(\2)")


@dataclass(frozen=True)
class Redacted:
    text: str
    count: int


def redact(text: str) -> Redacted:
    count = 0

    def pem(m: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return "[REDACTED:private_key]" + "\n" * m.group(0).count("\n")

    out = _PEM.sub(pem, text)
    for kind, pattern in _TOKENS:
        out, n = pattern.subn(f"[REDACTED:{kind}]", out)
        count += n

    def url(m: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return f"{m.group(1)}[REDACTED:password]{m.group(3)}"

    out = _URL_CREDENTIALS.sub(url, out)

    def assignment(m: re.Match[str]) -> str:
        nonlocal count
        value = m.group(3)
        if value.startswith("[REDACTED") or value.startswith(("${", "<", "os.environ", "process.env", "settings.")):
            return m.group(0)
        count += 1
        return f"{m.group(1)}{m.group(2)}[REDACTED:secret]{m.group(4)}"

    out = _ASSIGNMENT.sub(assignment, out)
    return Redacted(out, count)
