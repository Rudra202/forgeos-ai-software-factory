import pytest

from forge_control.registry import DuplicateKeyError, Registry, UnknownKeyError


def test_register_get_and_list_sorted() -> None:
    reg: Registry[int] = Registry("thing")
    reg.register("beta", 2)
    reg.register("alpha", 1)
    assert reg.get("alpha") == 1
    assert reg.keys() == ["alpha", "beta"]
    assert "beta" in reg and len(reg) == 2


def test_duplicate_requires_explicit_replace() -> None:
    reg: Registry[int] = Registry("thing")
    reg.register("alpha", 1)
    with pytest.raises(DuplicateKeyError):
        reg.register("alpha", 2)
    reg.register("alpha", 3, replace=True)
    assert reg.get("alpha") == 3


def test_unknown_key() -> None:
    reg: Registry[int] = Registry("thing")
    with pytest.raises(UnknownKeyError):
        reg.get("missing")
    with pytest.raises(UnknownKeyError):
        reg.unregister("missing")


@pytest.mark.parametrize("bad", ["", "A", "x", "Has Space", "1abc", "../etc", "a" * 65])
def test_invalid_keys_rejected(bad: str) -> None:
    with pytest.raises(ValueError):
        Registry[int]("thing").register(bad, 1)
