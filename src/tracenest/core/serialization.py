"""Safe, bounded conversion of arbitrary Python objects to JSON-compatible data.

Standard library only (shared by the SDK and the server). Never raises, never
pickles, never executes user code beyond ``model_dump``/dataclass field access.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import json
import math
import uuid
from pathlib import PurePath
from typing import Any

MAX_DEPTH = 8
MAX_ITEMS = 500
MAX_STR = 20_000


def _trunc(s: str, limit: int = MAX_STR) -> str:
    return s if len(s) <= limit else s[:limit] + f"...[truncated {len(s) - limit} chars]"


def to_jsonable(obj: Any) -> Any:
    try:
        return _convert(obj, 0, frozenset())
    except Exception:  # pragma: no cover - last-resort guard
        return "<unserializable>"


def _convert(obj: Any, depth: int, seen: frozenset[int]) -> Any:
    if obj is None or isinstance(obj, bool | int):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else str(obj)
    if isinstance(obj, str):
        return _trunc(obj)
    if isinstance(obj, bytes | bytearray | memoryview):
        return f"<bytes len={len(obj)}>"
    if isinstance(obj, dt.datetime | dt.date | dt.time):
        return obj.isoformat()
    if isinstance(obj, uuid.UUID | PurePath):
        return str(obj)
    if isinstance(obj, enum.Enum):
        return _convert(obj.value, depth + 1, seen)
    if depth >= MAX_DEPTH:
        return f"<max depth: {type(obj).__name__}>"
    oid = id(obj)
    if oid in seen:
        return "<circular reference>"
    seen = seen | {oid}
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for i, (k, v) in enumerate(obj.items()):
            if i >= MAX_ITEMS:
                out["..."] = f"{len(obj) - MAX_ITEMS} more items"
                break
            out[_trunc(str(k), 200)] = _convert(v, depth + 1, seen)
        return out
    if isinstance(obj, list | tuple | set | frozenset):
        items = list(obj)
        res = [_convert(v, depth + 1, seen) for v in items[:MAX_ITEMS]]
        if len(items) > MAX_ITEMS:
            res.append(f"...{len(items) - MAX_ITEMS} more items")
        return res
    if isinstance(obj, BaseException):
        return {"type": type(obj).__name__, "message": _trunc(str(obj), 2000)}
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        fields = {f.name: getattr(obj, f.name, None) for f in dataclasses.fields(obj)}
        return _convert(fields, depth + 1, seen)
    dump = getattr(obj, "model_dump", None)  # pydantic v2
    if callable(dump):
        try:
            return _convert(dump(), depth + 1, seen)
        except Exception:  # noqa: S110
            pass
    return _trunc(repr(obj), 2000)


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def bounded_json(obj: Any, max_bytes: int) -> str:
    """JSON-encode; if larger than ``max_bytes`` return a truncation marker."""
    text = dumps(obj)
    size = len(text.encode("utf-8", "replace"))
    if size <= max_bytes:
        return text
    return dumps({"_truncated": True, "original_bytes": size, "preview": text[:2000]})
