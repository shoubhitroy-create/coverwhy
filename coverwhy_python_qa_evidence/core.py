"""Fixed error and report schema for explicit selected Python QA evidence."""
from __future__ import annotations

from typing import Any
import unicodedata

from coverwhy_pr_health import HealthInputError, parse_json

LIMIT = 4 * 1024 * 1024
MAX_ROWS = 20000
MAX_INT = (1 << 53)-1


class Invalid(ValueError):
    """Fixed public diagnostic."""


def need(value: Any) -> None:
    if not value:
        raise Invalid("Invalid or unsupported selected Python evidence.")


def obj(value: Any, *keys: str) -> dict[str, Any]:
    need(isinstance(value,dict) and value.keys()==set(keys))
    return value


def seq(value: Any) -> list[Any]:
    need(isinstance(value,list) and len(value)<=MAX_ROWS)
    return value


def positive(value: Any, maximum: int=MAX_INT) -> int:
    need(type(value) is int and 0<value<=maximum)
    return value


def bounded_text(value: Any, maximum: int, multiline: bool=False, empty: bool=False) -> str:
    need(isinstance(value,str) and (bool(value) or empty) and len(value)<=maximum and all((c in "\n\r\t" and multiline) or unicodedata.category(c) not in ("Cc","Cf","Cs","Zl","Zp") for c in value))
    return value


def parse(raw: bytes) -> dict[str, Any]:
    need(0<len(raw)<=LIMIT)
    try:
        return parse_json(raw)
    except HealthInputError:
        raise Invalid("Invalid or unsupported selected Python evidence.") from None


def report(name: str,status: str,metrics: dict[str,Any],limits: str)->dict[str,Any]:
    return {"schema":"coverwhy-python-qa-evidence-v1","workflow":name,"status":status,"advisory_only":True,
            "metrics":metrics,"limits":["Selected saved evidence only. There is no interpreter/test/project execution, live scan, gate or causal diagnosis.",limits]}


def lossless(value: Any)->Any:
    if type(value) is int and abs(value)>MAX_INT:return str(value)
    if isinstance(value,list):return [lossless(x) for x in value]
    if isinstance(value,dict):return {k:lossless(v) for k,v in value.items()}
    return value
