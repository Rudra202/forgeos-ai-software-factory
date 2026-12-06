"""Repository intelligence: deterministic, evidence-backed static analysis of ingested snapshots.

Agents read snapshots only through the bounded ``repo_snapshot`` tool (``access.py``); findings carry evidence
(``evidence.py``); repository text is redacted (``redaction.py``) and treated as data, never instructions
(``safety.py``, ``narrative.py``). Nothing from a repository is executed, imported, built or installed.
"""

from forge_control.intelligence.access import AccessLimits, BoundedSnapshotAccess, RepoSnapshotTool
from forge_control.intelligence.agents import INTELLIGENCE_AGENTS, explain_file
from forge_control.intelligence.evidence import Evidence, Finding, verify_evidence
from forge_control.intelligence.workflow import INTELLIGENCE_WORKFLOW, build_intelligence_registries

#: Bump when analyzer behaviour changes; results are stored per (snapshot, analysis version).
ANALYSIS_VERSION = "1"

__all__ = [
    "ANALYSIS_VERSION", "INTELLIGENCE_AGENTS", "INTELLIGENCE_WORKFLOW", "AccessLimits", "BoundedSnapshotAccess",
    "Evidence", "Finding", "RepoSnapshotTool", "build_intelligence_registries", "explain_file", "verify_evidence",
]
