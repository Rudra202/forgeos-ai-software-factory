"""App Builder: prompt-to-app generation of Next.js + React + TypeScript projects (files only; nothing executed).

``generate_app`` is the original single-call generator (kept unchanged). ``run_app_agent`` is the staged agent
(understand, plan, generate, inspect, review, improve, ready) described in ``agent``.
"""

from forge_control.appbuilder.files import (
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_TOTAL_BYTES,
    AppFile,
    AppFileError,
    files_from_json,
    validate_files,
    validate_path,
)
from forge_control.appbuilder.generation import (
    MAX_REQUEST_CHARS,
    STACK,
    GenerationError,
    GenerationResult,
    generate_app,
    merge,
    parse_output,
)
from forge_control.appbuilder.agent import (
    AgentApprovalRequired,
    AgentCancelled,
    AgentOptions,
    AgentResult,
    StaleVersionError,
    run_app_agent,
)
from forge_control.appbuilder.events import STAGE_STATUS, STAGES, AgentEvent, EventKind
from forge_control.appbuilder.inspection import find_credentials, inspect_app
from forge_control.appbuilder.preview import (
    REQUIRED_PREVIEW_ISOLATION,
    ContainerPreviewProvider,
    DisabledPreviewProvider,
    PreviewCapabilities,
    PreviewProvider,
    PreviewUnavailable,
    build_preview_provider,
)
from forge_control.appbuilder.tools import AgentToolbox

__all__ = [
    "REQUIRED_PREVIEW_ISOLATION",
    "STAGES",
    "STAGE_STATUS",
    "AgentApprovalRequired",
    "AgentCancelled",
    "AgentEvent",
    "AgentOptions",
    "AgentResult",
    "AgentToolbox",
    "ContainerPreviewProvider",
    "DisabledPreviewProvider",
    "EventKind",
    "PreviewCapabilities",
    "PreviewProvider",
    "PreviewUnavailable",
    "StaleVersionError",
    "build_preview_provider",
    "find_credentials",
    "inspect_app",
    "run_app_agent",
    "MAX_FILES",
    "MAX_FILE_BYTES",
    "MAX_REQUEST_CHARS",
    "MAX_TOTAL_BYTES",
    "STACK",
    "AppFile",
    "AppFileError",
    "GenerationError",
    "GenerationResult",
    "files_from_json",
    "generate_app",
    "merge",
    "parse_output",
    "validate_files",
    "validate_path",
]
