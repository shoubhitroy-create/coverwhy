"""Shared bounded, private advisory projection for explicit native receipts."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
import json
from pathlib import Path
from typing import Any

from coverwhy_evidence_io import read_selected_bytes
from coverwhy_workspace.safeio import printable  # type: ignore[import-untyped]

MAX_TEXT = 4 * 1024 * 1024
MAX_NODES = 150_000
MAX_DEPTH = 48
MAX_NAME = 4096


class EvidenceError(ValueError):
    """Unsupported, malformed, or ambiguous native evidence."""


def read(path: Path, limit: int = MAX_TEXT) -> bytes:
    return read_selected_bytes(path, limit)


def text(raw: bytes) -> str:
    if len(raw) > MAX_TEXT:
        raise EvidenceError("text limit")
    return raw.decode("utf-8-sig", errors="strict")


def identity(value: Any, limit: int = MAX_NAME) -> str:
    if not isinstance(value, str) or not value or len(value) > limit or not printable(value):
        raise EvidenceError("unsupported identity")
    return value


def obj(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise EvidenceError("expected object")
    return value


def _pairs(values: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in values:
        if key in result:
            raise EvidenceError("duplicate JSON key")
        result[key] = value
    return result


def _integer(raw: str) -> int:
    if len(raw) > 24:
        raise EvidenceError("integer limit")
    return int(raw)


def _decimal(raw: str) -> Decimal:
    if len(raw) > 128:
        raise EvidenceError("number limit")
    value = Decimal(raw)
    if not value.is_finite() or abs(value.as_tuple().exponent) > 1000:  # type: ignore[arg-type]
        raise EvidenceError("number limit")
    return value


def _constant(_: str) -> None:
    raise EvidenceError("unknown number")


def json_object(raw: bytes) -> dict[str, Any]:
    data = obj(json.loads(text(raw), object_pairs_hook=_pairs, parse_int=_integer,
                          parse_float=_decimal, parse_constant=_constant))
    stack = [(data, 0)]
    work = 0
    while stack:
        node, depth = stack.pop()
        work += 1
        if work > MAX_NODES or depth > MAX_DEPTH:
            raise EvidenceError("JSON structure limit")
        if isinstance(node, dict):
            if any(len(k) > MAX_NAME for k in node):
                raise EvidenceError("JSON key limit")
            stack.extend((v, depth + 1) for v in node.values())
        elif isinstance(node, list):
            stack.extend((v, depth + 1) for v in node)
    return data


class Report:
    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.counts: Counter[str] = Counter()
        self.findings: list[dict[str, Any]] = []
        self.unknown = 0
        self.omitted = 0

    def add(self, code: str, *slots: int, uncertain: bool = False) -> None:
        self.counts[code] += 1
        self.unknown += int(uncertain)
        if len(self.findings) < 2000:
            self.findings.append({"code": code, "slots": list(slots), "uncertain": uncertain})
        else:
            self.omitted += 1

    def result(self, **extra: Any) -> dict[str, Any]:
        return {"schema": "coverwhy-native-interop-v1", "mode": self.mode,
                "counts": dict(sorted(self.counts.items())), "findings": self.findings,
                "inconclusive_records": self.unknown, "omitted_details": self.omitted,
                "advisory_only": True, "scope_proven": False,
                "no_findings_is_not_a_pass": True, "no_execution_or_external_references": True,
                **extra}
