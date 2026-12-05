"""Parse and validate structured (JSON) model output against a simple field schema."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from forge_control.providers.base import FieldType

MAX_FIELD_CHARS = 20_000
MAX_LIST_ITEMS = 100

_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)


def schema_instructions(schema: Mapping[str, FieldType]) -> str:
    fields = ", ".join(f'"{k}": {"string" if t == "string" else "array of strings"}' for k, t in schema.items())
    return (
        "Respond with exactly one JSON object and nothing else (no prose, no code fences). "
        f"Required fields: {fields}."
    )


def parse_structured(text: str, schema: Mapping[str, FieldType]) -> dict[str, Any]:
    """Return the validated object, or raise ``ValueError`` describing what is wrong."""
    candidate = text.strip()
    fenced = _FENCE.match(candidate)
    if fenced:
        candidate = fenced.group(1)
    try:
        obj = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise ValueError(f"output is not valid JSON ({exc.msg})") from None
    if not isinstance(obj, dict):
        raise ValueError("output must be a JSON object")
    result: dict[str, Any] = {}
    for key, kind in schema.items():
        if key not in obj:
            raise ValueError(f"missing field '{key}'")
        value = obj[key]
        if kind == "string":
            if not isinstance(value, str):
                raise ValueError(f"field '{key}' must be a string")
            result[key] = value[:MAX_FIELD_CHARS]
        else:
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise ValueError(f"field '{key}' must be an array of strings")
            result[key] = [v[:MAX_FIELD_CHARS] for v in value[:MAX_LIST_ITEMS]]
    return result
