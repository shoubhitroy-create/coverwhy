"""Small bounded interchange boundary shared by the test-operations preview."""
from __future__ import annotations
import hashlib
import json
import unicodedata
from pathlib import Path
from typing import Any
from coverwhy_evidence_io import EvidenceIOError, read_selected_bytes

MAX_BYTES = 4 * 1024 * 1024
MAX_NODES = 160_000
MAX_ROWS = 20_000
MAX_DETAIL = 80
SCHEMA = "coverwhy-test-ops-input-v1"


class InputError(ValueError):
    """Fixed safe message only; do not print input identifiers."""


def require(ok: Any, reason: str) -> None:
    if not ok:
        raise InputError(reason)


def _pairs(rows: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in rows:
        require(key not in out, "duplicate JSON key")
        out[key] = value
    return out


def _number(text: str) -> int:
    require(len(text) <= 16, "integer outside evidence bounds")
    return int(text)


def _reject_number(_: str) -> Any:
    raise InputError("only exact integer numeric evidence is supported")


def parse(raw: bytes) -> dict[str, Any]:
    require(0 < len(raw) <= MAX_BYTES, "input exceeds supported byte bounds")
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_int=_number,
                          parse_float=_reject_number, parse_constant=_reject_number)
    except (UnicodeError, RecursionError, json.JSONDecodeError):
        raise InputError("invalid bounded UTF-8 JSON evidence") from None
    stack = [(body, 0)]
    nodes = 0
    while stack:
        value, depth = stack.pop()
        nodes += 1
        require(nodes <= MAX_NODES and depth <= 32, "input structure exceeds bounds")
        if isinstance(value, dict):
            require(len(value) <= MAX_ROWS and all(len(k) <= 512 for k in value), "object exceeds bounds")
            stack.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            require(len(value) <= MAX_ROWS, "list exceeds bounds")
            stack.extend((item, depth + 1) for item in value)
        elif isinstance(value, str):
            require(len(value) <= 4096, "string exceeds bounds")
    return obj(body)


def read(path: Path) -> tuple[dict[str, Any], str]:
    try:
        raw = read_selected_bytes(path, MAX_BYTES)
    except EvidenceIOError:
        raise InputError("expected bounded unlinked local evidence file") from None
    return parse(raw), hashlib.sha256(raw).hexdigest()


def obj(value: Any) -> dict[str, Any]:
    require(isinstance(value, dict), "expected evidence object")
    return value


def array(value: Any) -> list[Any]:
    require(isinstance(value, list), "expected evidence array")
    return value


def fields(value: Any, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    row = obj(value)
    require(set(required) <= set(row) <= set(required) | set(optional), "unsupported or missing evidence fields")
    return row


def identifier(value: Any) -> str:
    require(isinstance(value, str) and 0 < len(value) <= 512
            and all(unicodedata.category(c) not in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in value),
            "invalid bounded evidence identifier")
    return value


def fingerprint(value: Any) -> str:
    s = identifier(value)
    require(len(s) == 64 and all(c in "0123456789abcdef" for c in s),
            "expected full lowercase SHA-256 observation")
    return s


def boolean(value: Any) -> bool:
    require(type(value) is bool, "expected boolean evidence")
    return value


def integer(value: Any, lo: int = 0, hi: int = 10**12) -> int:
    require(type(value) is int and lo <= value <= hi, "invalid bounded integer")
    return value


def choice(value: Any, values: tuple[str, ...]) -> str:
    require(isinstance(value, str) and value in values, "unsupported evidence state")
    return value


def ids(value: Any, *, unique: bool = True) -> list[str]:
    result = [identifier(item) for item in array(value)]
    require(not unique or len(result) == len(set(result)), "duplicate evidence identity")
    return result


def envelope(body: dict[str, Any], workflow: str, keys: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    row = fields(body, ("schema", "workflow", *keys), optional)
    require(row["schema"] == SCHEMA and row["workflow"] == workflow, "unsupported interchange or wrong workflow")
    return row


def snapshot(value: Any) -> tuple[bool, list[str]]:
    row = fields(value, ("complete", "tests"))
    return boolean(row["complete"]), ids(row["tests"])


def detail(input_items: list[str], selected: set[str]) -> list[int]:
    """One-based positions, never raw identifiers."""
    return [i for i, x in enumerate(input_items, 1) if x in selected][:MAX_DETAIL]


def result(workflow: str, facts: dict[str, Any], review: list[str], unknown: list[str],
           details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"schema": "coverwhy-test-ops-result-v1", "workflow": workflow, "advisory_only": True,
            "status": "review_observed" if review else "incomplete" if unknown else "observations_only",
            "facts": facts, "review_reasons": review, "uncertainty_reasons": unknown,
            "detail_slots": details or {},
            "limits": ["Selected caller-supplied saved evidence only; scope and provenance are not independently verified.",
                       "Identifiers are private; detail positions refer to explicit input order. No test execution or gate authorization."]}


def note(reasons: list[str], condition: Any, code: str) -> None:
    if condition:
        reasons.append(code)
