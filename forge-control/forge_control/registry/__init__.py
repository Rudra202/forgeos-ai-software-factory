"""Generic keyed registry shared by agents, tools and workflows."""

from forge_control.registry.base import DuplicateKeyError, Registry, RegistryError, UnknownKeyError

__all__ = ["DuplicateKeyError", "Registry", "RegistryError", "UnknownKeyError"]
