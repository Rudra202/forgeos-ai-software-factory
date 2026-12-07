"""Prompt-to-app generation and conversational modification.

``generate_app`` asks the configured ``LLMProvider`` for a complete Next.js + React + TypeScript project, or, when
``base`` is given, for the changes to an existing version. The model must answer with ONE JSON object::

    {"summary": "...", "files": [{"path": "app/page.tsx", "content": "..."}], "delete": ["old/file.ts"]}

The output is parsed strictly and every file is validated (``files.validate_files``) before anything is returned.
Modifications are merged onto the base version, never onto whatever is "current" later, so they cannot silently
overwrite newer work. When the provider is simulated (no AI configured) the labelled demo template in ``demo`` is
used instead and the result says ``simulated=True``: mock output is never presented as AI generation.

Nothing here executes generated code.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from forge_control.appbuilder import demo
from forge_control.appbuilder.files import (
    MAX_FILES,
    AppFile,
    AppFileError,
    validate_content,
    validate_files,
    validate_path,
)
from forge_control.providers.base import CompletionRequest, LLMProvider, Message, ProviderError

STACK = "nextjs-react-typescript"
MAX_REQUEST_CHARS = 8_000
#: The base version sent to the model for a modification (characters). Larger apps are refused, not truncated.
MAX_CONTEXT_CHARS = 400_000
MAX_CHANGED_FILES = 40
REQUIRED_ANY = (("package.json",), ("app/page.tsx", "src/app/page.tsx"))

SYSTEM_PROMPT = f"""You are the code generator of ForgeOS App Builder. You write complete, working source code for a \
small web application using Next.js (App Router), React and TypeScript, styled with plain CSS (app/globals.css) or \
CSS modules. Do not use any other framework.

Output rules (strict):
- Respond with exactly one JSON object and nothing else: no prose, no Markdown, no code fences.
- Shape: {{"summary": string, "files": [{{"path": string, "content": string}}], "delete": [string]}}.
- "summary": 1-4 sentences describing what you built or changed.
- Every path is relative, uses '/', has no '..', and has one of these extensions: .ts .tsx .js .mjs .json .css .md \
.svg .txt. Never write .env files, lock files, node_modules, .git or binary files.
- At most {MAX_FILES} files in total; keep each file under 150 KB. Prefer a small number of focused files.
- File contents are complete (never "..." or placeholders such as "rest of code here").
- Do not require API keys, secrets, databases or paid services. Use in-memory or localStorage state and \
sample data instead.
- Only use dependencies: next, react, react-dom, typescript, @types/react, @types/react-dom, @types/node.
"""

GENERATE_INSTRUCTIONS = """Create a NEW project for the application described below.
Required files: package.json (scripts: dev, build, start; the dependencies listed above), tsconfig.json, \
next.config.mjs, app/layout.tsx, app/page.tsx, app/globals.css, README.md (what the app does and how to run it: \
npm install && npm run dev). Add further components under components/ as needed.
"delete" must be an empty array.

Application name: {name}

Application description:
<description>
{request}
</description>"""

MODIFY_INSTRUCTIONS = """Modify the EXISTING project below according to the change request.
Return only the files you add or change (each with its COMPLETE new content) in "files", and the paths of files to \
remove in "delete". Do not return unchanged files. Keep the project buildable.

Change request:
<change_request>
{request}
</change_request>

Current project files (version {version}):
{files}"""

_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


class GenerationError(Exception):
    """Generation failed with a safe, user-facing message (``str(exc)``)."""


@dataclass(frozen=True)
class GenerationResult:
    files: list[AppFile]
    summary: str
    changed: list[str]
    deleted: list[str]
    provider: str
    model: str
    simulated: bool
    usage: dict[str, int] = field(default_factory=dict)


def _render_files(files: list[AppFile]) -> str:
    return "\n".join(json.dumps({"path": f.path, "content": f.content}, ensure_ascii=False) for f in files)


def build_messages(request: str, *, name: str, base: list[AppFile] | None, base_version: int | None) -> tuple[Message, ...]:
    if base is None:
        user = GENERATE_INSTRUCTIONS.format(name=name, request=request)
    else:
        user = MODIFY_INSTRUCTIONS.format(request=request, version=base_version, files=_render_files(base))
    return (Message("system", SYSTEM_PROMPT), Message("user", user))


def parse_output(text: str, *, modification: bool) -> tuple[str, list[AppFile], list[str]]:
    """Parse the model's JSON answer. Raises ``GenerationError`` for malformed output."""
    candidate = text.strip()
    fenced = _FENCE.match(candidate)
    if fenced:
        candidate = fenced.group(1)
    try:
        obj = json.loads(candidate)
    except json.JSONDecodeError:
        raise GenerationError("The model's answer was not valid JSON; nothing was saved. Try again.") from None
    if not isinstance(obj, dict):
        raise GenerationError("The model's answer was not a JSON object; nothing was saved.")
    summary, raw_files, raw_delete = obj.get("summary", ""), obj.get("files"), obj.get("delete", [])
    if not isinstance(summary, str):
        raise GenerationError("The model's answer had an invalid 'summary'; nothing was saved.")
    if not isinstance(raw_files, list) or not isinstance(raw_delete, list):
        raise GenerationError("The model's answer had no valid 'files'/'delete' lists; nothing was saved.")
    limit = MAX_CHANGED_FILES if modification else MAX_FILES
    if len(raw_files) > limit:
        raise GenerationError(f"The model returned too many files ({len(raw_files)}; limit {limit}).")
    files: list[AppFile] = []
    try:
        for item in raw_files:
            if not isinstance(item, dict):
                raise AppFileError("Each file must be an object with 'path' and 'content'")
            path = validate_path(item.get("path"))
            files.append(AppFile(path, validate_content(path, item.get("content"))))
        deleted = [validate_path(p) for p in raw_delete]
    except AppFileError as exc:
        raise GenerationError(f"The model returned an invalid file: {exc}. Nothing was saved.") from None
    if not modification and deleted:
        raise GenerationError("A new project cannot delete files; nothing was saved.")
    if len({f.path.lower() for f in files}) != len(files):
        raise GenerationError("The model returned the same file twice; nothing was saved.")
    return summary.strip()[:2000], files, deleted


def merge(base: list[AppFile], changes: list[AppFile], deleted: list[str]) -> tuple[list[AppFile], list[str], list[str]]:
    """Apply changes onto ``base``. Returns (files, changed paths, deleted paths). Unknown deletions are errors."""
    by_key = {f.path.lower(): f for f in base}
    removed = []
    for path in deleted:
        if by_key.pop(path.lower(), None) is None:
            raise GenerationError(f"The model tried to delete a file that does not exist: {path[:80]!r}")
        removed.append(path)
    changed = []
    for f in changes:
        old = by_key.get(f.path.lower())
        if old is None or old.content != f.content or old.path != f.path:
            changed.append(f.path)
        by_key[f.path.lower()] = f
    return list(by_key.values()), sorted(changed), sorted(removed)


def _check_required(files: list[AppFile]) -> None:
    paths = {f.path for f in files}
    for options in REQUIRED_ANY:
        if not any(p in paths for p in options):
            raise GenerationError(f"The generated project is missing {options[0]}; nothing was saved.")


def generate_app(provider: LLMProvider, request: str, *, name: str, simulated: bool, base: list[AppFile] | None = None,
                 base_version: int | None = None, max_tokens: int = 16_000, timeout_s: float = 300.0) -> GenerationResult:
    """Generate a new app (``base is None``) or a modification of ``base``.

    Raises ``GenerationError`` (invalid output) or ``ProviderError`` (provider failure); both carry safe messages.
    """
    request = request.strip()
    if not request:
        raise GenerationError("Describe the application or the change you want.")
    if len(request) > MAX_REQUEST_CHARS:
        raise GenerationError(f"The request is too long (limit {MAX_REQUEST_CHARS} characters).")
    if simulated:
        files, summary = (demo.build(name, request) if base is None else demo.modify(base, request))
        model = "demo-template-1"
        provider_name = "demo"
        usage: dict[str, int] = {}
        if base is None:
            changed, deleted = sorted(f.path for f in files), []
        else:
            files, changed, deleted = merge(base, files, [])
    else:
        if base is not None and sum(len(f.content) for f in base) > MAX_CONTEXT_CHARS:
            raise GenerationError("This project is too large to send to the model for a modification.")
        completion = provider.complete(CompletionRequest(
            messages=build_messages(request, name=name, base=base, base_version=base_version),
            max_tokens=max_tokens, json_mode=True, timeout_s=timeout_s))
        if completion.simulated:
            # A provider that reports simulated output must never be stored as AI generation.
            raise ProviderError("The provider returned simulated output; refusing to label it as AI", kind="invalid_output")
        summary, changes, removals = parse_output(completion.text, modification=base is not None)
        if base is None:
            files, changed, deleted = changes, sorted(f.path for f in changes), []
        else:
            if not changes and not removals:
                raise GenerationError("The model returned no changes; nothing was saved.")
            files, changed, deleted = merge(base, changes, removals)
        provider_name, model, usage = completion.provider, completion.model, dict(completion.usage)
    try:
        files = validate_files(files)
    except AppFileError as exc:
        raise GenerationError(f"The resulting project is invalid: {exc}. Nothing was saved.") from None
    _check_required(files)
    return GenerationResult(files=files, summary=summary, changed=changed, deleted=deleted, provider=provider_name,
                            model=model, simulated=simulated, usage=usage)
