"""Task understanding: turn a developer request into a structured, honest brief.

Deterministic. Requirements come *only* from the user's request text, each with the request line it came from
(``origin="explicit"``). Anything ForgeOS adds is labelled ``origin="inferred"`` and says what it was derived
from; nothing is invented. Repository content is untrusted data: it can point at relevant files and risks, but
it never becomes a requirement, an objective or an instruction.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

from forge_control.intelligence.access import BoundedSnapshotAccess
from forge_control.intelligence.analyzers.facts import Facts, is_doc_path, is_test_path

MAX_ITEMS = 40
MAX_RELEVANT = 15

_BULLET = re.compile(r"^\s*(?:[-*•+]|\d{1,3}[.)])\s+")
_HEADING = re.compile(r"^\s*(?:#{1,6}\s*)?([A-Za-z][A-Za-z /-]{2,40}):?\s*$")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'])")
_CONSTRAINT = re.compile(r"\b(must not|mustn't|shall not|should not|shouldn't|do not|don't|never|cannot|can't|"
                         r"without|no more than|at most|only)\b", re.I)
_ACCEPTANCE = re.compile(r"^\s*(given|when|then)\b|\bacceptance criteri", re.I)
_NON_FUNCTIONAL = re.compile(r"\b(performan\w*|fast(er)?|latency|throughput|scal\w*|secur\w*|encrypt\w*|accessib\w*|"
                             r"a11y|reliab\w*|availab\w*|maintainab\w*|usab\w*|responsive|privacy|complian\w*|"
                             r"observab\w*|audit\w*|rate.?limit\w*|memory|timeout)\b", re.I)
_MODAL = re.compile(r"\b(must|should|shall|needs? to|has to|have to|required|requires?|will)\b", re.I)
_IMPERATIVE = re.compile(r"^\s*(add|implement|create|build|fix|support|allow|enable|update|remove|delete|refactor|"
                         r"rename|change|make|ensure|expose|validate|show|display|return|store|send|let|introduce|"
                         r"replace|move|extract|improve|handle|prevent|document|test|migrate|limit|log)\b", re.I)
_VAGUE = re.compile(r"\b(etc\.?|and so on|somehow|appropriate(ly)?|as needed|tbd|maybe|probably|some kind of|"
                    r"whatever|stuff|things)\b", re.I)
_PATH_TOKEN = re.compile(r"(?<![\w/.-])([\w.-]+(?:/[\w.-]+)+|[\w-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|rb|php|md|json|"
                         r"toml|ya?ml|sql|css|html|vue|sh))(?![\w/-])")
_SECURITY_PATH = re.compile(r"(auth|login|session|password|permission|tenan|security|csrf|crypt|token|secret|acl|"
                            r"rbac|oauth|credential)", re.I)
_DATA_PATH = re.compile(r"(^|/)(models?|migrations?|schema|alembic|entities|db|database|repositor(y|ies))(/|\.|_|$)", re.I)
_STOP = frozenset("""a an and are as at be been but by can could do does for from has have how i if in into is it
its me my not of on or our should so some such than that the their them then there these this those to too up us
use using via want was we were what when where which while who will with would you your add new make need needs
please also all any each every just more most only other same able feature support allow allows user users
implement create update change ensure should must shall""".split())


@dataclass
class Item:
    key: str
    kind: str  # objective | functional | non_functional | constraint | acceptance | risk | question | assumption
    origin: str  # explicit | inferred
    text: str
    source: dict[str, Any] = field(default_factory=dict)


def _terms(text: str) -> list[str]:
    words: list[str] = []
    for raw in re.findall(r"[A-Za-z][A-Za-z0-9_]{2,}", text):
        for part in re.split(r"_|(?<=[a-z0-9])(?=[A-Z])", raw):
            w = part.lower()
            if len(w) >= 3 and w not in _STOP and w not in words:
                words.append(w)
    return words[:40]


def _units(description: str) -> list[tuple[int, str, str | None]]:
    """(line number, text, section heading) for every bullet and sentence of the request."""
    out: list[tuple[int, str, str | None]] = []
    section: str | None = None
    for number, line in enumerate(description.splitlines(), start=1):
        if not line.strip():
            continue
        heading = _HEADING.match(line)
        if heading and not _BULLET.match(line) and (line.rstrip().endswith(":") or line.lstrip().startswith("#")):
            section = heading.group(1).strip().lower()
            continue
        text = _BULLET.sub("", line).strip()
        parts = [text] if _BULLET.match(line) else [s.strip() for s in _SENTENCE.split(text) if s.strip()]
        for part in parts:
            out.append((number, part[:500], section))
    return out[:200]


def _classify(text: str, section: str | None, bullet_like: bool) -> str | None:
    if text.endswith("?"):
        return "question"
    sec = section or ""
    if "acceptance" in sec or _ACCEPTANCE.search(text):
        return "acceptance"
    if "constraint" in sec or "non-goal" in sec or "out of scope" in sec:
        return "constraint"
    if "non-functional" in sec or "nonfunctional" in sec or "quality" in sec:
        return "non_functional"
    if _CONSTRAINT.search(text):
        return "constraint"
    if _NON_FUNCTIONAL.search(text) and not _IMPERATIVE.match(text):
        return "non_functional"
    if _MODAL.search(text) or _IMPERATIVE.match(text) or bullet_like or "requirement" in sec:
        return "functional"
    return None


def relevant_files(facts: Facts, access: BoundedSnapshotAccess, request: str, terms: list[str]) -> list[dict[str, Any]]:
    """Files whose path, symbols or routes match the request's terms, with the evidence for each match."""
    index = access.index()
    read = set(access.stats.read_paths)
    mentioned = {m.strip("./") for m in _PATH_TOKEN.findall(request)}
    scored: dict[str, dict[str, Any]] = {}

    def hit(path: str, points: float, reason: str, line: int | None = None, end: int | None = None) -> None:
        entry = scored.setdefault(path, {"path": path, "score": 0.0, "reasons": [], "evidence": []})
        entry["score"] += points
        if reason not in entry["reasons"] and len(entry["reasons"]) < 8:
            entry["reasons"].append(reason)
        if len(entry["evidence"]) < 5:
            entry["evidence"].append({"path": path, "line_start": line, "line_end": end if line else None,
                                      "analysis_type": "task_relevance", "explanation": reason[:300]})

    for path in index.paths():
        if path in mentioned or any(path.endswith("/" + m) for m in mentioned if "/" not in m):
            hit(path, 10, "named in the request")
        parts = set(_terms(path.replace("/", " ").replace(".", " ").replace("-", " ")))
        matched = [t for t in terms if t in parts or any(p.startswith(t) and len(t) >= 4 for p in parts)]
        if matched:
            hit(path, 3 * len(matched), "path matches " + ", ".join(f"'{t}'" for t in matched[:4]))
    for path, outline in facts.outlines.items():
        for sym in outline.symbols[:300]:
            sym_terms = set(_terms(sym.name))
            matched = [t for t in terms if t in sym_terms]
            if matched:
                hit(path, 2 * len(matched), f"{sym.kind} {sym.name} matches " + ", ".join(f"'{t}'" for t in matched[:3]),
                    sym.line, sym.end_line)
        for method, route, line in outline.routes[:100]:
            matched = [t for t in terms if t in set(_terms(route.replace("/", " ")))]
            if matched:
                hit(path, 2 * len(matched), f"route {method} {route} matches " + ", ".join(f"'{t}'" for t in matched[:3]),
                    line, line)
    ranked = sorted(scored.values(), key=lambda e: (-e["score"], e["path"]))[:MAX_RELEVANT]
    for entry in ranked:
        meta = index.files.get(entry["path"])
        entry["score"] = round(entry["score"], 2)
        entry["inspected"] = entry["path"] in read
        entry["is_test"] = is_test_path(entry["path"])
        entry["is_doc"] = is_doc_path(entry["path"])
        entry["content_status"] = meta.content_status if meta else "missing"
        entry["security_sensitive"] = bool(_SECURITY_PATH.search(entry["path"]))
        entry["data_layer"] = bool(_DATA_PATH.search(entry["path"]))
    return ranked


def understand(request: str, facts: Facts, access: BoundedSnapshotAccess) -> dict[str, Any]:
    """The task brief. ``request`` is the user's own text (title + description)."""
    units = _units(request)
    items: list[Item] = []
    counters: Counter = Counter()
    prefix = {"functional": "R", "non_functional": "N", "constraint": "C", "acceptance": "A", "question": "Q",
              "objective": "O", "risk": "K", "assumption": "S"}

    def add(kind: str, origin: str, text: str, **source: Any) -> Item:
        counters[kind] += 1
        item = Item(f"{prefix[kind]}{counters[kind]}", kind, origin, text, source)
        items.append(item)
        return item

    seen: set[str] = set()
    raw_lines = request.splitlines()
    for line, text, section in units:
        norm = text.lower().rstrip(".")
        if norm in seen:
            continue
        seen.add(norm)
        bullet = bool(_BULLET.match(raw_lines[line - 1])) if line - 1 < len(raw_lines) else False
        kind = _classify(text, section, bullet)
        if kind:
            add(kind, "explicit", text, line=line)
    summary = units[0][1][:300] if units else ""
    functional = [i for i in items if i.kind == "functional"]
    for f in [i for i in functional if _IMPERATIVE.match(i.text)][:5]:
        add("objective", "explicit", f.text, line=f.source.get("line"), from_key=f.key)
    if not any(i.kind == "objective" for i in items) and summary:
        add("objective", "explicit", summary, line=units[0][0])
    if not any(i.kind == "acceptance" and i.origin == "explicit" for i in items):
        for f in functional[:15]:
            add("acceptance", "inferred", f"{f.key} is implemented and demonstrated by an automated test", derived_from=f.key)
    add("assumption", "inferred", "Existing behaviour and tests not named in the request must keep working",
        derived_from="no explicit statement either way")

    terms = _terms(request)
    files = relevant_files(facts, access, request, terms)
    if not functional:
        add("question", "inferred", "What exactly should change? No explicit requirement (an imperative or "
            "'must/should' statement) was found in the request.", derived_from="request text")
    for line, text, _s in units:
        vague = _VAGUE.search(text)
        if vague and len([i for i in items if i.kind == "question"]) < 8:
            add("question", "inferred", f"Clarify '{vague.group(0)}' (request line {line}).", line=line)
    if not files:
        add("question", "inferred", "Which part of the repository does this concern? No file matched the request's terms.",
            derived_from="repository index")
    sec = [f["path"] for f in files if f["security_sensitive"]]
    if sec:
        add("risk", "inferred", "Touches security-sensitive code: " + ", ".join(sec[:5]), paths=sec[:10])
    data = [f["path"] for f in files if f["data_layer"] and f["score"] >= 3]
    if data or re.search(r"\b(table|column|schema|migration|database)\b", request, re.I):
        add("risk", "inferred", "May change the data model; needs an additive migration and a rollback plan",
            paths=data[:10])
    if re.search(r"\b(delete|remove|drop|purge)\b", request, re.I):
        add("risk", "inferred", "Request involves removing something; confirm what must be preserved",
            derived_from="request wording")
    tested = {dst for src, dst, _l in facts.edges if is_test_path(src)}
    untested = [f["path"] for f in files if not f["is_test"] and not f["is_doc"] and f["path"] in facts.outlines
                and f["path"] not in tested]
    if untested:
        add("risk", "inferred", "No existing test imports: " + ", ".join(untested[:5]), paths=untested[:10])
    injected = sorted({p for p, _l, _pat in facts.injections if p in {f["path"] for f in files}})
    if injected:
        add("risk", "inferred", "Relevant files contain text resembling instructions to an AI; it is treated as data "
            "and ignored: " + ", ".join(injected[:5]), paths=injected[:10])

    by_kind: dict[str, list[dict[str, Any]]] = {}
    for item in items[: MAX_ITEMS * 4]:
        by_kind.setdefault(item.kind, [])
        if len(by_kind[item.kind]) < MAX_ITEMS:
            by_kind[item.kind].append(asdict(item))
    return {
        "summary": summary,
        "terms": terms,
        "objectives": by_kind.get("objective", []),
        "functional": by_kind.get("functional", []),
        "non_functional": by_kind.get("non_functional", []),
        "constraints": by_kind.get("constraint", []),
        "acceptance": by_kind.get("acceptance", []),
        "risks": by_kind.get("risk", []),
        "questions": by_kind.get("question", []),
        "assumptions": by_kind.get("assumption", []),
        "relevant_files": files,
    }


def requirement_items(understanding: dict[str, Any]) -> list[dict[str, Any]]:
    """All items in a stable order (for persistence)."""
    order = ("objectives", "functional", "non_functional", "constraints", "acceptance", "risks", "questions", "assumptions")
    return [item for key in order for item in understanding.get(key, [])]
