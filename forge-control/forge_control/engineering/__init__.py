"""Controlled software engineering (Phase 6): task understanding, planning, proposed patches, review, validation.

Proposals are data. Nothing in this package applies a patch, writes to a working tree or repository, runs a shell
command or executes repository code. Approval is a human action recorded by forge-api.
"""

from forge_control.engineering.agents import ENGINEERING_AGENTS
from forge_control.engineering.diffs import PatchApplyError, apply_unified_diff, make_diff
from forge_control.engineering.paths import PatchPathError, check_change_path
from forge_control.engineering.proposals import ProposalReader, ProposalStore, ProposalWorkspace, patch_digest
from forge_control.engineering.workflow import (
    ENGINEERING_PATCH_WORKFLOW,
    ENGINEERING_PLAN_WORKFLOW,
    ENGINEERING_REVIEW_WORKFLOW,
    build_engineering_registries,
    patch_workflow,
)

#: Bump when planning/review/validation logic changes meaningfully (stored with every plan and patch).
ENGINEERING_VERSION = "1"

__all__ = [
    "ENGINEERING_AGENTS",
    "ENGINEERING_PATCH_WORKFLOW",
    "ENGINEERING_PLAN_WORKFLOW",
    "ENGINEERING_REVIEW_WORKFLOW",
    "ENGINEERING_VERSION",
    "PatchApplyError",
    "PatchPathError",
    "ProposalReader",
    "ProposalStore",
    "ProposalWorkspace",
    "apply_unified_diff",
    "build_engineering_registries",
    "check_change_path",
    "make_diff",
    "patch_digest",
    "patch_workflow",
]
