"""Evidence model: every repository finding is traceable to snapshot content, or says it is not.

* ``kind`` distinguishes **fact** (directly observed: a file exists, a line contains X), **inference**
  (static-analysis heuristic that may be wrong), **unknown** (could not be determined; says so) and **ai**
  (LLM-generated narrative, never mixed with deterministic findings).
* ``Evidence`` points at a snapshot-relative ``path`` and, when the analyzer actually read the file, a
  1-based inclusive ``line_start``/``line_end`` computed from that content. Analyzers never guess line
  numbers; ``verify_evidence`` rejects any path not in the snapshot and any range beyond the file's lines.
* Repository id, snapshot id and commit SHA are attached by the storage layer from the analysed snapshot.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

Kind = Literal["fact", "inference", "unknown", "ai"]
KINDS: frozenset[str] = frozenset({"fact", "inference", "unknown", "ai"})
MAX_EVIDENCE_PER_FINDING = 5
MAX_TITLE = 300
MAX_DETAIL = 2000
MAX_EXPLANATION = 500


@dataclass(frozen=True)
class Evidence:
    path: str | None
    analysis_type: str
    explanation: str
    confidence: float = 1.0
    line_start: int | None = None
    line_end: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "line_start": self.line_start, "line_end": self.line_end,
                "analysis_type": self.analysis_type, "confidence": round(self.confidence, 3),
                "explanation": self.explanation[:MAX_EXPLANATION]}


@dataclass(frozen=True)
class Finding:
    category: str
    title: str
    detail: str
    kind: Kind
    confidence: float
    evidence: tuple[Evidence, ...] = ()
    data: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"invalid finding kind {self.kind!r}")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")

    def to_dict(self) -> dict[str, Any]:
        return {"category": self.category, "title": self.title[:MAX_TITLE], "detail": self.detail[:MAX_DETAIL],
                "kind": self.kind, "confidence": round(self.confidence, 3),
                "evidence": [e.to_dict() for e in self.evidence[:MAX_EVIDENCE_PER_FINDING]], "data": dict(self.data)}


def fact(category: str, title: str, detail: str, evidence: Iterable[Evidence] = (), confidence: float = 1.0,
         **data: Any) -> Finding:
    return Finding(category, title, detail, "fact", confidence, tuple(evidence), data)


def inference(category: str, title: str, detail: str, evidence: Iterable[Evidence] = (), confidence: float = 0.6,
              **data: Any) -> Finding:
    return Finding(category, title, detail, "inference", confidence, tuple(evidence), data)


def unknown(category: str, title: str, detail: str, **data: Any) -> Finding:
    """Something we looked for and could not establish. No evidence, by definition."""
    return Finding(category, title, detail, "unknown", 0.0, (), data)


def verify_evidence(evidence: Mapping[str, Any], *, path_exists: Callable[[str], bool],
                    line_count: Callable[[str], int | None]) -> str | None:
    """Why a serialized evidence item is invalid, or None. Used before anything is stored."""
    path = evidence.get("path")
    start, end = evidence.get("line_start"), evidence.get("line_end")
    if path is None:
        return None if start is None and end is None else "line range without a path"
    if not isinstance(path, str) or not path_exists(path):
        return f"path not in snapshot: {path!r}"
    if start is None and end is None:
        return None
    if not isinstance(start, int) or not isinstance(end, int) or start < 1 or end < start:
        return "invalid line range"
    lines = line_count(path)
    if lines is None:
        return "line range for a file the analysis did not read"
    if end > lines:
        return f"line range beyond end of file ({end} > {lines})"
    return None
