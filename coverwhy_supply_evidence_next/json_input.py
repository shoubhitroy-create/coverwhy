"""Bounded exact JSON input for saved producer metadata."""

from __future__ import annotations

import json
from typing import Any

from .common import EvidenceError, text

MAX_DEPTH = 32
MAX_NODES = 100_000


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise EvidenceError("duplicate JSON key")
        result[key] = value
    return result


def _integer(value: str) -> int:
    if len(value) > 17 or abs(int(value)) > 2**53 - 1:
        raise EvidenceError("integer precision limit")
    return int(value)


def _unsupported(_: str) -> Any:
    # Producer schemas here have no supported float numeric evidence.
    raise EvidenceError("unsupported numeric evidence")


def load(raw: bytes) -> dict[str, Any]:
    value = text(raw)
    # Bound structural depth/token fanout before materializing JSON objects.
    depth = 0
    nodes = 1
    quoted = False
    escape = False
    for c in value:
        if quoted:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                quoted = False
        elif c == '"':
            quoted = True
        elif c in "[{":
            depth += 1
            nodes += 1
            if depth > MAX_DEPTH:
                raise EvidenceError("JSON depth limit")
        elif c in "]}":
            depth -= 1
            if depth < 0:
                raise EvidenceError("unbalanced JSON")
        elif c in ",:":
            nodes += 1
        if nodes > MAX_NODES:
            raise EvidenceError("JSON work limit")
    try:
        item = json.loads(
            value,
            object_pairs_hook=_pairs,
            parse_int=_integer,
            parse_float=_unsupported,
            parse_constant=_unsupported,
        )
    except (json.JSONDecodeError, RecursionError) as exc:
        raise EvidenceError("invalid JSON") from exc
    if not isinstance(item, dict):
        raise EvidenceError("expected JSON object")
    return item
