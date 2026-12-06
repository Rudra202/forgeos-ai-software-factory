"""Repository snapshot contracts: path policy, filtering, read-only readers, protocol conformance."""

from datetime import UTC, datetime

import pytest

from forge_control.contracts import ExecutionContext, RepoReader
from forge_control.repository import (
    InMemorySnapshotReader,
    InvalidRepoPath,
    RepositoryRef,
    RepositorySnapshotReader,
    SnapshotFile,
    SnapshotFileNotFound,
    SnapshotFileUnavailable,
    SnapshotInfo,
    directory_listing,
    exclusion_reason,
    normalize_repo_path,
    parent_paths,
)


@pytest.mark.parametrize(("raw", "expected"), [
    ("src/app.py", "src/app.py"), ("./src//app.py", "src/app.py"), ("a/./b/", "a/b"), ("README.md", "README.md"),
])
def test_normalize_accepts_relative_paths(raw, expected) -> None:
    assert normalize_repo_path(raw) == expected


@pytest.mark.parametrize("raw", ["", "/etc/passwd", "../x", "a/../../x", "a/..", "a\\b", "C:/x", "c:x", "file:stream",
                                 "a\x00b", "a\nb", "x" * 1025, ".."])
def test_normalize_rejects_unsafe_paths(raw) -> None:
    with pytest.raises(InvalidRepoPath):
        normalize_repo_path(raw)


def test_root_is_only_allowed_when_asked() -> None:
    assert normalize_repo_path("", allow_root=True) == "" and normalize_repo_path(".", allow_root=True) == ""


@pytest.mark.parametrize(("path", "reason"), [
    (".git/config", "excluded_dir"), ("web/node_modules/x/index.js", "excluded_dir"), ("pkg/__pycache__/a.pyc", "excluded_dir"),
    (".env", "secret"), (".env.production", "secret"), ("deploy/server.pem", "secret"), ("keys/id_rsa", "secret"),
    ("config/credentials.json", "secret"), ("infra/terraform.tfstate", "secret"), (".npmrc", "secret"),
    ("src/app.py", None), (".env.example", None), ("docs/node_modules.md", None), ("build.gradle", None),
])
def test_exclusion_policy(path, reason) -> None:
    assert exclusion_reason(path) == reason


def _reader() -> InMemorySnapshotReader:
    info = SnapshotInfo(snapshot_id="s1", repository=RepositoryRef("github", "acme", "api", "main", True), branch="main",
                        commit_sha="a" * 40, ingested_at=datetime(2026, 12, 6, tzinfo=UTC), file_count=3, total_bytes=30,
                        skipped={"secret": 1})
    files = {p: SnapshotFile(p, 10, "0" * 64, status) for p, status in
             [("README.md", "stored"), ("src/app.py", "stored"), ("src/util/io.py", "stored"), ("logo.png", "binary")]}
    contents = {"README.md": "# API\n", "src/app.py": "print('héllo')\n", "src/util/io.py": "", "logo.png": None}
    return InMemorySnapshotReader(info, files, contents)


def test_reader_satisfies_both_ports() -> None:
    reader = _reader()
    assert isinstance(reader, RepositorySnapshotReader) and isinstance(reader, RepoReader)
    assert reader.info().repository.full_name == "acme/api" and reader.info().commit_sha == "a" * 40
    ctx = ExecutionContext(run_id="r", project_id="p", task="t", events=None, provider=None, decisions=None, repo=reader)  # type: ignore[arg-type]
    assert [e.path for e in ctx.repo.list_tree()] == ["README.md", "logo.png", "src/app.py", "src/util/io.py"]


def test_directory_listing_and_files() -> None:
    reader = _reader()
    root = reader.list_dir()
    assert root.directories == ("src",) and [f.path for f in root.files] == ["README.md", "logo.png"]
    assert reader.list_dir("src").directories == ("util",)
    assert [f.path for f in reader.list_files("src")] == ["src/app.py", "src/util/io.py"]
    assert [f.path for f in reader.list_files(limit=1)] == ["README.md"]
    with pytest.raises(InvalidRepoPath):
        reader.list_dir("../")


def test_read_file_bounds_and_errors() -> None:
    reader = _reader()
    assert reader.read_file("./README.md") == "# API\n"
    assert reader.read_file("src/app.py", max_bytes=9) == "print('h"  # cut inside "é": dropped, never mangled
    assert reader.read_file("src/app.py", max_bytes=10) == "print('hé"
    with pytest.raises(SnapshotFileNotFound):
        reader.read_file("missing.txt")
    with pytest.raises(SnapshotFileUnavailable):
        reader.read_file("logo.png")
    with pytest.raises(InvalidRepoPath):
        reader.read_file("../../etc/passwd")


def test_reader_is_read_only() -> None:
    reader = _reader()
    for attr in ("write_file", "delete_file", "apply_patch", "commit"):
        assert not hasattr(reader, attr)
    with pytest.raises(TypeError):
        reader._files["new.txt"] = SnapshotFile("new.txt", 1, "0" * 64, "stored")  # type: ignore[index]
    with pytest.raises(TypeError):
        reader._contents["README.md"] = "tampered"  # type: ignore[index]
    with pytest.raises(AttributeError):
        reader.info().commit_sha = "b" * 40  # type: ignore[misc]


def test_listing_helpers() -> None:
    files = [SnapshotFile("a/b/c.txt", 1, "0" * 64, "stored"), SnapshotFile("a/d.txt", 1, "0" * 64, "stored")]
    listing = directory_listing("a", files)
    assert listing.directories == ("b",) and [f.path for f in listing.files] == ["a/d.txt"]
    assert parent_paths("a/b/c") == ["a", "a/b", "a/b/c"] and parent_paths("") == []
