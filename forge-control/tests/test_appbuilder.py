"""App Builder: file validation, output parsing, merging, demo labelling and provider handling (no network)."""

from __future__ import annotations

import json

import pytest

from forge_control.appbuilder import (
    AppFile,
    AppFileError,
    GenerationError,
    files_from_json,
    generate_app,
    merge,
    parse_output,
    validate_files,
    validate_path,
)
from forge_control.appbuilder import demo
from forge_control.appbuilder.files import MAX_FILE_BYTES, MAX_FILES
from forge_control.providers import Completion, CompletionRequest, LLMProvider, MockProvider, ProviderError


class ScriptedRealProvider(LLMProvider):
    """Stands in for a real provider (simulated=False) without any network access."""

    name = "anthropic"

    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[CompletionRequest] = []

    def complete(self, request: CompletionRequest) -> Completion:
        self.calls.append(request)
        return Completion(text=self.text, provider="anthropic", model="claude-test", usage={"output_tokens": 5})


def _answer(files: dict[str, str], summary: str = "Built it", delete: list[str] | None = None) -> str:
    return json.dumps({"summary": summary, "files": [{"path": p, "content": c} for p, c in files.items()],
                       "delete": delete or []})


MINIMAL = {"package.json": "{}", "app/page.tsx": "export default function P() { return null; }"}


@pytest.mark.parametrize("path", [
    "../etc/passwd", "a/../../b.ts", "/abs/file.ts", "C:/win/file.ts", "c:file.ts", "a\\b.ts", "~/x.ts", "a//b.ts",
    "./a.ts", "a/./b.ts", ".env", ".env.local", "app/.env.production", ".git/config", "node_modules/x/index.js",
    "a/b.exe", "noext", "app/page.tsx\x00.png", "app/\nx.ts", "", "x" * 201 + ".ts", "a b.ts", "app/page.tsx:stream",
    "/".join(["d"] * 13) + "/f.ts", ".npmrc_evil", ".bashrc",
])
def test_rejects_unsafe_paths(path):
    with pytest.raises(AppFileError):
        validate_path(path)


@pytest.mark.parametrize("path", ["app/page.tsx", "app/[id]/page.tsx", "app/(marketing)/about/page.tsx",
                                  "app/[...slug]/page.tsx", ".gitignore", "README.md", "public/logo.svg"])
def test_accepts_next_paths(path):
    assert validate_path(path) == path


def test_rejects_non_string_path():
    with pytest.raises(AppFileError):
        validate_path(None)
    with pytest.raises(AppFileError):
        validate_path(["a.ts"])


def test_file_set_limits():
    with pytest.raises(AppFileError, match="no files"):
        validate_files([])
    with pytest.raises(AppFileError, match="Too many"):
        validate_files([AppFile(f"f{i}.ts", "") for i in range(MAX_FILES + 1)])
    with pytest.raises(AppFileError, match="larger than"):
        validate_files([AppFile("big.ts", "x" * (MAX_FILE_BYTES + 1))])
    with pytest.raises(AppFileError, match="Duplicate"):
        validate_files([AppFile("App.tsx", ""), AppFile("app.tsx", "")])
    with pytest.raises(AppFileError, match="NUL"):
        validate_files([AppFile("a.ts", "a\x00b")])
    with pytest.raises(AppFileError, match="directory"):
        validate_files([AppFile("lib.ts", ""), AppFile("lib.ts/x.ts", "")])
    with pytest.raises(AppFileError, match="in total"):
        validate_files([AppFile(f"f{i}.ts", "x" * 190_000) for i in range(9)])


def test_files_from_json_revalidates():
    assert [f.path for f in files_from_json([{"path": "b.ts", "content": ""}, {"path": "a.ts", "content": ""}])] == \
        ["a.ts", "b.ts"]
    with pytest.raises(AppFileError):
        files_from_json([{"path": "../x.ts", "content": ""}])
    with pytest.raises(AppFileError):
        files_from_json({"path": "x.ts"})


@pytest.mark.parametrize("text", ["not json", "[]", '"x"', '{"files": "x"}', '{"files": [1]}',
                                  '{"files": [{"path": "a.ts", "content": 3}]}', '{"summary": 3, "files": []}',
                                  '{"files": [{"path": "../a.ts", "content": ""}]}'])
def test_parse_output_rejects_malformed(text):
    with pytest.raises(GenerationError):
        parse_output(text, modification=True)


def test_parse_output_accepts_fenced_json_and_rejects_deletes_for_new_projects():
    summary, files, deleted = parse_output("```json\n" + _answer(MINIMAL) + "\n```", modification=False)
    assert summary == "Built it" and {f.path for f in files} == set(MINIMAL) and deleted == []
    with pytest.raises(GenerationError, match="cannot delete"):
        parse_output(_answer(MINIMAL, delete=["x.ts"]), modification=False)
    with pytest.raises(GenerationError, match="twice"):
        parse_output(json.dumps({"files": [{"path": "a.ts", "content": ""}, {"path": "A.ts", "content": ""}]}),
                     modification=True)


def test_merge_changes_and_deletes():
    base = [AppFile("a.ts", "1"), AppFile("b.ts", "2"), AppFile("c.ts", "3")]
    files, changed, deleted = merge(base, [AppFile("a.ts", "1"), AppFile("b.ts", "22"), AppFile("d.ts", "4")], ["c.ts"])
    assert {f.path: f.content for f in files} == {"a.ts": "1", "b.ts": "22", "d.ts": "4"}
    assert changed == ["b.ts", "d.ts"] and deleted == ["c.ts"]
    with pytest.raises(GenerationError, match="does not exist"):
        merge(base, [], ["zzz.ts"])
    assert [f.content for f in base] == ["1", "2", "3"]  # base untouched


def test_real_generation_validates_and_reports_provider():
    provider = ScriptedRealProvider(_answer(MINIMAL))
    result = generate_app(provider, "A todo app", name="Todo", simulated=False)
    assert not result.simulated and result.provider == "anthropic" and result.model == "claude-test"
    assert result.changed == sorted(MINIMAL) and result.deleted == []
    request = provider.calls[0]
    assert request.json_mode and "A todo app" in request.messages[-1].content


def test_real_generation_requires_core_files():
    with pytest.raises(GenerationError, match="package.json"):
        generate_app(ScriptedRealProvider(_answer({"app/page.tsx": "x"})), "x", name="X", simulated=False)


def test_real_modification_merges_on_base_and_sends_base_files():
    base = [AppFile(p, c) for p, c in MINIMAL.items()] + [AppFile("old.ts", "gone")]
    provider = ScriptedRealProvider(_answer({"app/page.tsx": "new"}, delete=["old.ts"], summary="Changed"))
    result = generate_app(provider, "Make it blue", name="X", simulated=False, base=base, base_version=3)
    assert {f.path: f.content for f in result.files} == {"package.json": "{}", "app/page.tsx": "new"}
    assert result.changed == ["app/page.tsx"] and result.deleted == ["old.ts"]
    prompt = provider.calls[0].messages[-1].content
    assert "version 3" in prompt and "old.ts" in prompt and "Make it blue" in prompt


def test_empty_modification_is_an_error():
    base = [AppFile(p, c) for p, c in MINIMAL.items()]
    with pytest.raises(GenerationError, match="no changes"):
        generate_app(ScriptedRealProvider(_answer({})), "x", name="X", simulated=False, base=base)


def test_simulated_provider_output_is_never_stored_as_ai():
    # Even if called in "real" mode, a provider that marks output simulated is refused.
    with pytest.raises(ProviderError):
        generate_app(MockProvider([_answer(MINIMAL)]), "x", name="X", simulated=False)


def test_provider_errors_propagate():
    class Failing(LLMProvider):
        name = "anthropic"

        def complete(self, request):
            raise ProviderError("Anthropic authentication failed", kind="auth")

    with pytest.raises(ProviderError, match="authentication"):
        generate_app(Failing(), "x", name="X", simulated=False)


def test_demo_mode_is_labelled_and_never_calls_provider():
    provider = MockProvider()
    result = generate_app(provider, "A recipe planner", name='Recipe "Box" <x>', simulated=True)
    assert result.simulated and result.provider == "demo" and result.summary.startswith("[DEMO]")
    assert provider.calls == []
    files = {f.path: f.content for f in result.files}
    assert demo.LABEL in files["app/page.tsx"] and demo.LABEL in files["README.md"]
    assert '"Recipe \\"Box\\" <x>"' in files["app/page.tsx"]  # name is a JSON string literal, not raw JSX
    modified = generate_app(provider, "Add dark mode", name="X", simulated=True, base=result.files, base_version=1)
    assert modified.changed == [demo.CHANGES_PATH] and modified.summary.startswith("[DEMO]")
    assert json.loads({f.path: f.content for f in modified.files}[demo.CHANGES_PATH]) == ["Add dark mode"]


def test_request_limits():
    with pytest.raises(GenerationError):
        generate_app(MockProvider(), "   ", name="X", simulated=True)
    with pytest.raises(GenerationError, match="too long"):
        generate_app(MockProvider(), "x" * 8001, name="X", simulated=True)
