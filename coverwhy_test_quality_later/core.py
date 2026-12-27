"""Strict shared schema and minimized advisory reports for later test workflows."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable
import unicodedata

from coverwhy_pr_health import HealthInputError, parse_json

MAX_INPUT = 2 * 1024 * 1024
MAX_ROWS = 5000
MAX_INT = (1 << 53) - 1
SCHEMA = "coverwhy-test-quality-evidence-v1"
REPORT = "coverwhy-test-quality-later-v1"


class InputError(ValueError):
    """Fixed errors; never evidence values, paths or producer text."""


def need(condition: Any) -> None:
    if not condition:
        raise InputError("Invalid or unsupported selected test evidence.")


def obj(value: Any, *fields: str) -> dict[str, Any]:
    need(isinstance(value, dict) and value.keys() == set(fields))
    return value


def seq(value: Any, cap: int = MAX_ROWS) -> list[Any]:
    need(isinstance(value, list) and len(value) <= cap)
    return value


def integer(value: Any, low: int = 0, high: int = MAX_INT) -> int:
    need(type(value) is int and low <= value <= high)
    return value


def boolean(value: Any) -> bool:
    need(type(value) is bool)
    return value


def label(value: Any) -> str:
    need(isinstance(value, str) and 0 < len(value) <= 256 and value == value.strip()
         and not any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in value))
    return value


def choice(value: Any, allowed: tuple[str, ...]) -> str:
    need(isinstance(value, str) and value in allowed)
    return value


def unique_labels(value: Any, cap: int = MAX_ROWS) -> list[str]:
    result = [label(v) for v in seq(value, cap)]
    need(len(set(result)) == len(result))
    return result


@dataclass
class Report:
    workflow: str
    complete: bool
    same_scope: bool
    metrics: dict[str, Any] = field(default_factory=dict)
    counts: Counter[str] = field(default_factory=Counter)
    findings: list[dict[str, Any]] = field(default_factory=list)
    review: int = 0
    unknown: int = 0

    @property
    def comparable(self) -> bool:
        return self.complete and self.same_scope

    def add(self, code: str, slot: int | None = None, *, uncertain: bool = False) -> None:
        self.counts[code] += 1
        self.review += not uncertain
        self.unknown += uncertain
        if len(self.findings) < 1000:
            self.findings.append({"code": code, "slot": slot,
                                  "status": "needs_evidence" if uncertain else "review"})

    def result(self, limit: str) -> dict[str, Any]:
        return {"schema": REPORT, "workflow": self.workflow, "advisory_only": True,
                "complete_scope_asserted": self.complete, "same_scope_asserted": self.same_scope,
                "status": "review_observations" if self.review else "needs_evidence"
                if self.unknown or not self.comparable else "observations_only",
                "review_count": self.review, "uncertainty_count": self.unknown + int(not self.comparable),
                "metrics": self.metrics, "observation_counts": dict(sorted(self.counts.items())),
                "details": self.findings, "omitted_details": self.review + self.unknown - len(self.findings),
                "limits": ["Explicit saved evidence only. Scope and completeness are caller declarations, not independently verified.",
                           "No successful gate, certification, source execution or causal guarantee.", limit]}


Handler = Callable[[dict[str, Any], Report], None]


def analyze_json(raw: bytes, name: str, handler: Handler, limit: str) -> dict[str, Any]:
    need(len(raw) <= MAX_INPUT)
    try:
        root = obj(parse_json(raw), "schema", "workflow", "complete", "same_scope", "data")
    except HealthInputError:
        raise InputError("Invalid or unsupported selected test evidence.") from None
    need(root["schema"] == SCHEMA and root["workflow"] == name and isinstance(root["data"], dict))
    r = Report(name, boolean(root["complete"]), boolean(root["same_scope"]))
    handler(root["data"], r)
    return r.result(limit)
