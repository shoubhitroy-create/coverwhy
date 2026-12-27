"""Bounded report contracts, fixed categories and lossless arithmetic."""
from __future__ import annotations

from fractions import Fraction
from typing import Any
import re

from coverwhy_pr_health import HealthInputError, parse_json

MAX_INT = (1 << 53)-1
MAX_JSON = 4 * 1024 * 1024
MAX_ROWS = 20000
SCHEMA = "coverwhy-generated-artifact-quality-v1"


class Invalid(ValueError):
    """Fixed public diagnostic."""


def need(condition: Any) -> None:
    if not condition:
        raise Invalid("Invalid or unsupported selected artifact evidence.")


def obj(value: Any, *required: str, optional: tuple[str, ...] = ()) -> dict[str, Any]:
    need(isinstance(value, dict) and set(required) <= value.keys() <= set(required) | set(optional))
    return value


def seq(value: Any, limit: int = MAX_ROWS) -> list[Any]:
    need(isinstance(value, list) and len(value) <= limit)
    return value


def integer(value: Any, low: int = 0, high: int = MAX_INT) -> int:
    need(type(value) is int and low <= value <= high)
    return value


def choice(value: Any, options: tuple[str, ...]) -> str:
    need(isinstance(value, str) and value in options)
    return value


def parse(raw: bytes) -> dict[str, Any]:
    need(0 < len(raw) <= MAX_JSON)
    try:
        return parse_json(raw)
    except HealthInputError:
        raise Invalid("Invalid or unsupported selected artifact evidence.") from None


def rational(s: Any) -> Fraction:
    need(isinstance(s, str) and re.fullmatch(r"[0-9]{1,10}/[0-9]{1,10}", s) is not None)
    a, b = (int(x) for x in s.split("/"))
    need(0 < a <= 10**9 and 0 < b <= 10**9)
    return Fraction(a, b)


def fraction(value: Fraction | None) -> dict[str, str] | None:
    # Decimal-string components preserve exactness in JS consumers too.
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)} if value is not None else None


def result(name: str, status: str, metrics: dict[str, Any], limits: str) -> dict[str, Any]:
    return {"schema": SCHEMA, "workflow": name, "advisory_only": True, "status": status,
            "metrics": metrics,
            "limits": ["Selected saved producer evidence only. No source, media, report producer or user code is executed.",
                       "No gate pass, causal diagnosis, certification, or assertion of capture completeness.", limits]}
