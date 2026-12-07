"""App Builder: prompt-to-app generation of Next.js + React + TypeScript projects (files only; nothing executed)."""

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

__all__ = [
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
