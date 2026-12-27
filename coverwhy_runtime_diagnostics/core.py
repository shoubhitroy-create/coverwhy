"""Common strict evidence boundary. No active collection, commands or network."""
from __future__ import annotations
from decimal import Decimal, localcontext
from fractions import Fraction
import json
import re
import sys
from typing import Any, Callable, Optional
from coverwhy_evidence_io import EvidenceArgumentParser as Parser, EvidenceIOError, emit_stdout, read_selected_bytes

SCHEMA = "coverwhy-runtime-evidence-v1"
REPORT = "coverwhy-runtime-diagnostics-v1"
MAX_BYTES = 4 * 1024 * 1024
MAX_ITEMS = 20_000
MAX_INT = (1 << 53) - 1
MAX_ELAPSED_MS = 31 * 24 * 3600 * 1000
MAX_IDENTIFIER = 512
MAX_TEXT = 2 * 1024 * 1024
Analysis = Callable[[dict[str, Any], bool], dict[str, Any]]
WORKFLOWS: dict[str, tuple[str, str, Analysis]] = {}

class InputError(ValueError):
    """Safe, fixed diagnostic; never contains evidence strings."""

def need(ok: Any, detail: str = "Invalid evidence structure or value.") -> None:
    if not ok:
        raise InputError(detail)

def obj(value: Any, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    need(isinstance(value, dict) and set(required) <= set(value) <= set(required + optional),
         "Evidence fields are missing, unexpected or invalid.")
    return value

def arr(value: Any, cap: int = MAX_ITEMS, *, nonempty: bool = False) -> list[Any]:
    need(isinstance(value, list) and (1 if nonempty else 0) <= len(value) <= cap,
         "Invalid or oversized evidence list.")
    return value

def integer(value: Any, lo: int = 0, hi: int = MAX_INT) -> int:
    need(type(value) is int and lo <= value <= hi, "Invalid or out-of-range integer evidence.")
    return value

def flag(value: Any) -> bool:
    need(type(value) is bool, "Expected a boolean declaration.")
    return value

def choice(value: Any, allowed: tuple[str, ...]) -> str:
    need(isinstance(value, str) and value in allowed, "Unsupported evidence category.")
    return value

def ident(value: Any) -> str:
    need(isinstance(value, str) and 1 <= len(value) <= MAX_IDENTIFIER and value == value.strip()
         and all(ch.isprintable() for ch in value), "Invalid evidence identity.")
    return value

def rawtext(value: Any) -> str:
    need(isinstance(value, str) and len(value) <= MAX_TEXT and all(c in "\r\n\t" or c.isprintable() for c in value),
         "Invalid or oversized saved text.")
    return value

def nat(s: str) -> int:
    need(re.fullmatch(r"[0-9]{1,16}", s) is not None, "Invalid saved integer field.")
    return integer(int(s))

def total(values: Any) -> int:
    return sum(values)

def ratio(n: Optional[int], d: Optional[int], scale: int = 1) -> Optional[str]:
    if n is None or d is None or d == 0:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        q = Decimal(n) * scale / Decimal(d)
        return str(q.quantize(Decimal("0.000001")))

def divfrac(n: int, d: int) -> Optional[Fraction]:
    return Fraction(n, d) if d else None

def counter(past: int, now: int, comparable: bool) -> Optional[int]:
    return now - past if comparable and now >= past else None

def interval(data: Any, *, extra: tuple[str, ...] = ()) -> tuple[dict[str, Any], dict[str, Any], int]:
    d = obj(data, ("before", "after", "elapsed_ms") + extra)
    need(isinstance(d["before"], dict) and isinstance(d["after"], dict))
    return d["before"], d["after"], integer(d["elapsed_ms"], 1, MAX_ELAPSED_MS)

def keyed(rows: Any, parse: Callable[[Any], tuple[str, Any]], cap: int = MAX_ITEMS) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for row in arr(rows, cap):
        name, value = parse(row)
        need(name not in result, "Duplicate exact evidence identity.")
        result[name] = value
    return result

def slots(old: dict[str, Any], new: dict[str, Any]) -> list[tuple[int, str, str]]:
    return [(i, name, "both" if name in old and name in new else "older_only" if name in old else "newer_only")
            for i, name in enumerate(sorted(old.keys() | new.keys()), 1)]

def register(name: str, question: str, limit: str) -> Callable[[Analysis], Analysis]:
    def decorate(fn: Analysis) -> Analysis:
        need(name not in WORKFLOWS, "Duplicate workflow registration.")
        WORKFLOWS[name] = question, limit, fn
        return fn
    return decorate

def catalog() -> list[dict[str, str]]:
    _load()
    return [{"workflow": n, "question": q, "limit": l} for n, (q, l, _) in sorted(WORKFLOWS.items())]

def _load() -> None:
    # Explicit reviewed imports; evidence cannot select an import or executable.
    from . import advanced_system, execution_runtime, kernel_detail, language_runtime, linux_resources, network_runtime, replacement_runtime, service_reliability, stream_reliability, telemetry_integrity, workload_evidence  # noqa: F401

def _lossless(data: Any) -> Any:
    if type(data) is int:
        return str(data) if abs(data) > MAX_INT else data
    if isinstance(data, dict):
        return {k: _lossless(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return [_lossless(v) for v in data]
    return data

def analyze(value: Any, expected: Optional[str] = None) -> dict[str, Any]:
    _load()
    d = obj(value, ("schema", "workflow", "complete", "same_scope", "data"))
    need(d["schema"] == SCHEMA, "Unsupported runtime evidence schema.")
    name = choice(d["workflow"], tuple(WORKFLOWS))
    need(expected is None or name == expected, "Evidence workflow does not match command.")
    complete, comparable = flag(d["complete"]), flag(d["same_scope"])
    need(isinstance(d["data"], dict))
    question, limit, fn = WORKFLOWS[name]
    observations = fn(d["data"], complete and comparable)
    # Numeric changes require explicit comparable scope; the claimed completeness
    # never independently certifies capture, clocks, identity or attribution.
    inconclusive = flag(observations.pop("inconclusive", False))
    return _lossless({
        "schema": REPORT, "workflow": name, "question": question,
        "evidence_status": "inconclusive" if not (complete and comparable) or inconclusive else "listed_observations",
        "declared_complete": complete, "declared_same_scope": comparable,
        "identity_matching_basis": "caller_attested_scope_exact_supplied_keys_only" if complete and comparable else "scope_unverified_literal_key_spelling_only",
        "observations": observations,
        "limits": ["Saved selected evidence only. Completeness and equal scope are caller assertions, not verified.",
                   "Missing/reset/unmatched data cannot establish absence or a passing result. No causal diagnosis, safety approval or gate.",
                   "When scope is unverified, any remaining identity-key grouping is only literal supplied-key spelling evidence, not verified entity continuity or a cross-scope conclusion.",
                   limit],
    })

def _int(s: str) -> int:
    need(len(s) <= 17, "JSON integer too long.")
    n = int(s)
    need(abs(n) <= MAX_INT, "JSON integer outside lossless range.")
    return n

def _bad_number(_s: str) -> Any:
    raise InputError("Use bounded integers; floats and non-finite numbers are unsupported.")

def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for k, v in pairs:
        need(k not in result, "Duplicate JSON object key.")
        result[k] = v
    return result

def parse_json(raw: bytes) -> Any:
    need(len(raw) <= MAX_BYTES, "Evidence exceeds 4 MiB.")
    quoted = escaped = False
    depth = tokens = 0
    for b in raw:
        if quoted:
            if escaped: escaped = False
            elif b == 92: escaped = True
            elif b == 34: quoted = False
        elif b == 34: quoted = True
        elif b in (91, 123):
            depth += 1
            tokens += 1
            need(depth <= 24, "Evidence exceeds structural bounds.")
        elif b in (93, 125):
            depth -= 1
            need(depth >= 0)
            tokens += 1
        elif b in (44, 58): tokens += 1
        need(tokens <= 500_000, "Evidence exceeds structural bounds.")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_int=_int,
                          parse_float=_bad_number, parse_constant=_bad_number)
    except (UnicodeError, json.JSONDecodeError, RecursionError, OverflowError):
        raise InputError("Invalid bounded UTF-8 JSON evidence.") from None

def read_saved(path: str) -> bytes:
    try:
        return read_selected_bytes(path, MAX_BYTES)
    except EvidenceIOError:
        raise InputError("Cannot read the selected bounded regular evidence file.") from None

def main(argv: Optional[list[str]] = None) -> int:
    _load()
    parser = Parser(prog="python -m coverwhy_runtime_diagnostics",
                    description="Review explicit offline saved runtime evidence. No active probing or gate.")
    parser.add_argument("workflow", choices=["catalog"] + sorted(WORKFLOWS))
    parser.add_argument("evidence", nargs="?")
    args = parser.parse_args(argv)
    try:
        if args.workflow == "catalog":
            need(args.evidence is None, "Catalog requires no input file.")
            report: Any = {"schema": REPORT, "workflows": catalog()}
        else:
            need(args.evidence is not None, "Select one explicit evidence file.")
            report = analyze(parse_json(read_saved(args.evidence)), args.workflow)
        output = json.dumps(report, ensure_ascii=True, allow_nan=False, sort_keys=True, indent=2)
    except (InputError, OSError, ValueError, OverflowError):
        print("coverwhy-runtime: invalid, inaccessible or unsupported evidence; see workflow documentation.", file=sys.stderr)
        return 2
    return emit_stdout(output)
