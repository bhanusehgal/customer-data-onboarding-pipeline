"""Connector contracts and value normalisation shared by all connectors.

Every connector returns a list of flat dicts (nested JSON is flattened to dotted keys)
with JSON-safe values. Raw values are preserved as delivered: no trimming, casing or
type coercion happens here; that's the job of the reviewed mapping's transforms.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

Record = dict[str, Any]
FileParser = Callable[[bytes, dict[str, Any]], list[Record]]

_PARSERS: dict[str, FileParser] = {}


class ConnectorError(Exception):
    """Raised when a source cannot be read at all (bad file, unreachable API)."""


def register_parser(*extensions: str) -> Callable[[FileParser], FileParser]:
    def deco(fn: FileParser) -> FileParser:
        for ext in extensions:
            _PARSERS[ext.lower()] = fn
        return fn

    return deco


def supported_extensions() -> list[str]:
    return sorted(_PARSERS)


def parse_file(filename: str, content: bytes, options: dict[str, Any] | None = None) -> list[Record]:
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in _PARSERS:
        raise ConnectorError(f"Unsupported file type '{ext}'. Supported: {', '.join(supported_extensions())}")
    try:
        records = _PARSERS[ext](content, options or {})
    except ConnectorError:
        raise
    except Exception as exc:  # pragma: no cover - defensive
        raise ConnectorError(f"Could not parse {filename}: {exc}") from exc
    if not records:
        raise ConnectorError(f"{filename} contains no records")
    return records


def json_safe(value: Any) -> Any:
    """Convert pandas/numpy/datetime values to JSON-safe primitives."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    type_name = type(value).__name__
    if type_name == "Timestamp":
        return None if str(value) == "NaT" else value.isoformat()
    if type_name == "NaTType":
        return None
    if hasattr(value, "item") and callable(value.item):  # numpy scalar
        return json_safe(value.item())
    return value


def flatten(obj: dict[str, Any], prefix: str = "") -> Record:
    out: Record = {}
    for k, v in obj.items():
        key = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict):
            out.update(flatten(v, key))
        elif isinstance(v, list):
            out[key] = ", ".join(str(x) for x in v)
        else:
            out[key] = json_safe(v)
    return out
