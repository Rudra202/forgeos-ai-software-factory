"""A small, strict keyed registry.

Every extension point (agents, tools, workflows, later providers) is a registry so that
adding a capability means *registering* it rather than editing a central switch statement.
Registration is strict by default: silently replacing an existing key would let one plugin
shadow another, so replacement must be explicit.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Generic, TypeVar

T = TypeVar("T")

_KEY_RE = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")


class RegistryError(Exception):
    """Base class for registry errors."""


class DuplicateKeyError(RegistryError):
    """Raised when registering a key that already exists without ``replace=True``."""


class UnknownKeyError(RegistryError, KeyError):
    """Raised when looking up a key that was never registered."""


def validate_key(key: str) -> str:
    """Return ``key`` if it is a valid registry key, else raise ``ValueError``.

    Keys are lowercase slugs so they are safe to store in the database and use in URLs.
    """
    if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
        raise ValueError(
            f"Invalid key {key!r}: use 2-64 chars, lowercase letters, digits, '_', '-', '.', "
            "starting with a letter."
        )
    return key


class Registry(Generic[T]):
    """Keyed collection with strict registration semantics."""

    def __init__(self, kind: str) -> None:
        self._kind = kind
        self._items: dict[str, T] = {}

    @property
    def kind(self) -> str:
        return self._kind

    def register(self, key: str, item: T, *, replace: bool = False) -> T:
        validate_key(key)
        if key in self._items and not replace:
            raise DuplicateKeyError(f"{self._kind} {key!r} is already registered")
        self._items[key] = item
        return item

    def unregister(self, key: str) -> None:
        if key not in self._items:
            raise UnknownKeyError(f"Unknown {self._kind}: {key!r}")
        del self._items[key]

    def get(self, key: str) -> T:
        try:
            return self._items[key]
        except KeyError:
            raise UnknownKeyError(f"Unknown {self._kind}: {key!r}") from None

    def keys(self) -> list[str]:
        return sorted(self._items)

    def __contains__(self, key: object) -> bool:
        return key in self._items

    def __iter__(self) -> Iterator[str]:
        return iter(self.keys())

    def __len__(self) -> int:
        return len(self._items)
