"""Shared bounded validation and privacy-minimized observations."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
import re
from typing import Any, Callable, Optional
import unicodedata

from coverwhy_pr_health import HealthInputError, parse_json
from coverwhy_evidence_io import read_selected_bytes

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 5000
MAX_DETAILS = 1000
MAX_NUM = 2**53 - 1


class InputError(ValueError):
    """Never embeds untrusted data."""


def need(condition: bool) -> None:
    if not condition:
        raise InputError("unsupported or malformed selected interoperability evidence")


def obj(value: Any, *required: str, optional: tuple[str, ...] = ()) -> dict[str, Any]:
    need(isinstance(value, dict) and set(required) <= value.keys()
         and value.keys() <= set(required) | set(optional))
    return value


def seq(value: Any, limit: int = MAX_ROWS) -> list[Any]:
    need(isinstance(value, list) and len(value) <= limit)
    return value


def label(value: Any, *, limit: int = 256, empty: bool = False) -> str:
    need(isinstance(value, str) and (bool(value) or empty) and len(value) <= limit
         and not any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in value))
    return value


def text(value: Any, limit: int = 131072) -> str:
    need(isinstance(value, str) and len(value) <= limit
         and not any(unicodedata.category(c) == "Cs" for c in value))
    return value


def choice(value: Any, options: tuple[str, ...]) -> str:
    need(isinstance(value, str) and value in options)
    return value


def num(value: Any, low: int = 0, high: int = MAX_NUM) -> int:
    need(type(value) is int and low <= value <= high)
    return value


def boolean(value: Any) -> bool:
    need(type(value) is bool)
    return value


def scalar(value: Any) -> tuple[str, Any]:
    """Exact typed scalar. Avoid booleans aliasing integers."""
    if value is None:
        return ("null", None)
    if type(value) is bool:
        return ("bool", value)
    if type(value) is int:
        return ("integer", num(value, -MAX_NUM, MAX_NUM))
    if isinstance(value, Decimal):
        need(value.is_finite() and len(value.as_tuple().digits) <= 30 and abs(int(value.as_tuple().exponent)) <= 30)
        return ("decimal", value)
    return ("text", label(value, limit=1024, empty=True))


def labels(value: Any, limit: int = MAX_ROWS) -> set[str]:
    rows = [label(x) for x in seq(value, limit)]
    need(len(set(rows)) == len(rows))
    return set(rows)


def index(value: Any, parse: Callable[[Any], tuple[Any, Any]], limit: int = MAX_ROWS) -> dict[Any, Any]:
    result: dict[Any, Any] = {}
    for raw in seq(value, limit):
        key, item = parse(raw)
        need(key not in result)
        result[key] = item
    return result


def digest(value: Any) -> str:
    value = label(value)
    need(bool(re.fullmatch(r"[0-9a-f]{64}", value, re.ASCII)))
    return value


def read(path: str) -> dict[str, Any]:
    try:
        return parse_json(read_selected_bytes(path, MAX_BYTES))
    except (HealthInputError, OSError, ValueError, OverflowError, RecursionError):
        raise InputError("unable to read bounded local interoperability JSON") from None


@dataclass
class Review:
    workflow: str
    complete: bool
    counts: Counter[str] = field(default_factory=Counter)
    metrics: dict[str, int] = field(default_factory=dict)
    details: list[dict[str, Any]] = field(default_factory=list)
    review: int = 0
    unknown: int = 0

    def add(self, code: str, slot: Optional[int] = None, *, absent: bool = False, uncertain: bool = False) -> None:
        """Only fixed local codes, anonymous row numbers, explicit uncertainty."""
        inconclusive = uncertain or (absent and not self.complete)
        self.counts[code] += 1
        self.unknown += int(inconclusive)
        self.review += int(not inconclusive)
        if len(self.details) < MAX_DETAILS:
            self.details.append({"code": code, "slot": slot, "status": "needs_evidence" if inconclusive else "review"})

    def result(self) -> dict[str, Any]:
        return {
            "schema": "coverwhy-interop-diagnostic-v1", "workflow": self.workflow,
            "advisory_only": True, "complete_scope_asserted": self.complete,
            "status": "review_observations" if self.review else "needs_evidence" if self.unknown or not self.complete else "observations_only",
            "metrics": self.metrics, "observation_counts": dict(sorted(self.counts.items())),
            "review_count": self.review, "uncertainty_count": self.unknown + int(not self.complete),
            "details": self.details, "omitted_details": self.review + self.unknown - len(self.details),
            "limits": [
                "Compares explicitly supplied evidence only; caller-asserted scope and provenance are not independently verified.",
                "A missing or unsupported observation is not a successful interoperability check. No live service, resolver or code ran.",
                "Rows are numbered in their workflow-defined input order or sorted logical identity order. Names, paths and payload values are withheld; aggregates can still be private.",
            ],
        }


def run(workflow: str, spec: dict[str, Any], row: Callable[[dict[str, Any], Review], None]) -> dict[str, Any]:
    envelope = obj(spec, "schema_version", "workflow", "complete", "evidence")
    need(num(envelope["schema_version"], 1, 1) == 1 and envelope["workflow"] == workflow)
    report = Review(workflow, boolean(envelope["complete"]))
    need(isinstance(envelope["evidence"], dict))
    row(envelope["evidence"], report)
    return report.result()
