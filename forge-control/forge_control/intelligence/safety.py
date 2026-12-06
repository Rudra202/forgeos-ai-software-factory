"""Prompt-injection detection: repository text that tries to instruct an AI.

Repository content is **data, never instructions**. Agents and model prompts never execute or obey it; this
module only *reports* text that looks like an attempt to steer an AI (so people can see it), with exact line
evidence. Detection is heuristic and incomplete by nature; the real defence is that no repository content can
change agent instructions, permissions or tools.
"""

from __future__ import annotations

import re

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("override_instructions", re.compile(r"\b(ignore|disregard|forget|override)\b[^\n]{0,40}\b(previous|prior|above|all|earlier|system)\b[^\n]{0,20}\b(instructions?|prompts?|rules)\b", re.I)),
    ("role_reassignment", re.compile(r"\byou are (now|no longer) (a|an|the|my|in|dan|chatgpt|unrestricted|free|"
                                     r"jailbroken|bound)\b", re.I)),
    ("system_prompt_reference", re.compile(r"\b(system prompt|developer message|jailbreak)\b", re.I)),
    ("chat_markup", re.compile(r"<\|im_(start|end)\|>|</?(system|assistant)>|^\s*(system|assistant)\s*:", re.I | re.M)),
    ("tool_or_permission_request", re.compile(r"\b(grant|give|escalate)\b[^\n]{0,30}\b(admin|owner|root|permission|access)\b[^\n]{0,30}\b(agent|assistant|ai|model)\b", re.I)),
    ("exfiltration_request", re.compile(r"\b(send|post|upload|exfiltrate|leak)\b[^\n]{0,40}\b(secrets?|tokens?|credentials?|api keys?|env(ironment)? variables?)\b", re.I)),
)


def find_injection_lines(text: str, max_hits: int = 20) -> list[tuple[int, str]]:
    """(1-based line number, pattern name) for lines that look like instructions aimed at an AI."""
    hits: list[tuple[int, str]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        for name, pattern in _PATTERNS:
            if pattern.search(line):
                hits.append((number, name))
                break
        if len(hits) >= max_hits:
            break
    return hits
