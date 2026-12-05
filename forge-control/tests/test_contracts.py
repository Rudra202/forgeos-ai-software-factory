from forge_control.contracts import EventSink, ExecutionContext, FileEntry, RepoReader
from forge_control.execution import ExecutionMode


class FakeRepo:
    def list_tree(self) -> list[FileEntry]:
        return [FileEntry(path="README.md", kind="file", size=10)]

    def read_file(self, path: str, max_bytes: int = 200_000) -> str:
        return "# hi"


def test_ports_are_structural(sink) -> None:
    assert isinstance(FakeRepo(), RepoReader)
    assert isinstance(sink, EventSink)


def test_context_defaults_are_safe(ctx: ExecutionContext) -> None:
    # Without explicit configuration, nothing can execute code and no repo is attached.
    assert ctx.runner.mode is ExecutionMode.DISABLED
    assert ctx.repo is None
    assert len(ctx.tools) == 0


def test_context_has_no_identity_or_credentials() -> None:
    fields = set(ExecutionContext.__dataclass_fields__)
    assert not any(w in f for f in fields for w in ("user", "token", "secret", "password", "session"))
