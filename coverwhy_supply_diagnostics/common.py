"""Small bounded evidence and redacted advisory result contract."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from coverwhy_evidence_io import EvidenceIOError, read_selected_bytes

MAX_BYTES = 4 * 1024 * 1024
MAX_ITEMS = 2000
MAX_DEPTH = 32
MAX_NODES = 100_000
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class EvidenceError(ValueError):
    """Unsupported, malformed, unsafe or incomplete evidence representation."""


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, val in items:
        if key in result:
            raise EvidenceError("duplicate JSON field")
        result[key] = val
    return result


def _int(raw: str) -> int:
    if len(raw) > 16:
        raise EvidenceError("JSON integer exceeds supported precision")
    value = int(raw)
    if abs(value) > 2**53 - 1:
        raise EvidenceError("JSON integer exceeds supported precision")
    return value


def _unsupported_number(_: str) -> Any:
    raise EvidenceError("only bounded exact integer JSON numbers supported")


def load(path: Path) -> Any:
    try:
        raw = read_selected_bytes(path, MAX_BYTES)
    except EvidenceIOError:
        raise EvidenceError("expected bounded unlinked local evidence file") from None
    try:
        data = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_int=_int,
            parse_constant=_unsupported_number,
            parse_float=_unsupported_number,
        )
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise EvidenceError("invalid bounded JSON evidence") from exc
    pending = [(data, 0)]
    count = 0
    while pending:
        value, depth = pending.pop()
        count += 1
        if depth > MAX_DEPTH or count > MAX_NODES:
            raise EvidenceError("evidence nesting or work limit exceeded")
        if isinstance(value, str) and len(value) > 4096:
            raise EvidenceError("evidence string exceeds limit")
        if isinstance(value, dict):
            pending.extend((key, depth + 1) for key in value)
            pending.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            pending.extend((item, depth + 1) for item in value)
    return data


def obj(value: Any, keys: set[str], optional: set[str] | None = None) -> dict[str, Any]:
    if (
        not isinstance(value, dict)
        or not keys <= value.keys()
        or value.keys() - keys - (optional or set())
    ):
        raise EvidenceError("malformed or unsupported evidence object fields")
    return value


def array(value: Any, limit: int = MAX_ITEMS) -> list[Any]:
    if not isinstance(value, list) or len(value) > limit:
        raise EvidenceError("expected bounded evidence list")
    return value


def ident(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not ID.fullmatch(value)
        or value in (".", "..")
        or ".." in value
    ):
        raise EvidenceError("expected bounded explicit logical ID")
    return value


def label(value: Any, allowed: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise EvidenceError("unsupported evidence category")
    return value


def boolean(value: Any) -> bool:
    if type(value) is not bool:
        raise EvidenceError("expected explicit boolean")
    return value


def integer(value: Any, low: int = 0, high: int = 2**53 - 1) -> int:
    if type(value) is not int or not low <= value <= high:
        raise EvidenceError("expected bounded exact integer")
    return value


def unique(values: list[Any]) -> set[str]:
    items = [ident(item) for item in values]
    if len(set(items)) != len(items):
        raise EvidenceError("duplicate logical identity")
    return set(items)


def digest(value: Any) -> str:
    if not isinstance(value, str) or not SHA256.fullmatch(value):
        raise EvidenceError("expected explicit SHA-256 digest")
    return value


def index(
    rows: list[dict[str, Any]], key: str = "id"
) -> dict[str, tuple[int, dict[str, Any]]]:
    result = {}
    for rank, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise EvidenceError("expected evidence record object")
        identity = ident(row.get(key))
        if identity in result:
            raise EvidenceError("ambiguous duplicate record identity")
        result[identity] = rank, row
    return result


class Report:
    def __init__(self, family: str) -> None:
        self.family = family
        self.counts: dict[str, int] = {}
        self.findings: list[dict[str, Any]] = []
        self.unknown = 0
        self.omitted = 0

    def add(self, code: str, *slots: int, unknown: bool = False) -> None:
        self.counts[code] = self.counts.get(code, 0) + 1
        self.unknown += int(unknown)
        if len(self.findings) < 2000:
            self.findings.append(
                {"code": code, "slots": list(slots), "uncertain": unknown}
            )
        else:
            self.omitted += 1

    def output(self) -> dict[str, Any]:
        return {
            "schema": "coverwhy-supply-advisory-v1",
            "family": self.family,
            "advisory_only": True,
            "findings": self.findings,
            "counts": self.counts,
            "inconclusive_records": self.unknown,
            "omitted_details": self.omitted,
            "no_registry_or_execution": True,
            "scope_proven": False,
            "no_findings_is_not_a_pass": True,
        }
