"""Offline validation of saved JSON response cases against explicit contracts.

This is a bounded literal response contract, not JSON Schema, OpenAPI
validation, a request client, or a CI gate. No raw input contents are rendered.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import stat
import sys
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import AbstractSet, Any, NoReturn, Optional

MAX_FILE = 4 * 1024 * 1024
MAX_DEPTH = 40
MAX_NODES = 200_000
MAX_CASES = 200
MAX_FIELDS = 10_000
MAX_PATH = 16
MAX_KEY = 256
MAX_STRING = 64 * 1024
MAX_ROWS = 250
MAX_NUM_DIGITS = 64
MAX_NUM_EXP = 128
TYPES = {"object", "array", "string", "number", "integer", "boolean"}
PathKey = tuple[Any, ...]


class ContractError(ValueError):
    """Only fixed, content-free diagnostics."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.exit(2, "Invalid arguments; use --help.\n")


def _read(path: str) -> str:
    if "://" in path or (os.name == "nt" and path.replace(chr(92), "/").startswith("//")):
        raise ContractError("Only saved local files are supported.")
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise ContractError("Input must be a saved regular file, not a link.")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as f:
        meta = os.fstat(f.fileno())
        if not stat.S_ISREG(meta.st_mode):
            raise ContractError("Input must be a saved regular file.")
        if meta.st_size > MAX_FILE:
            raise ContractError("Input exceeds the file-size limit.")
        raw = f.read(MAX_FILE + 1)
    if len(raw) > MAX_FILE:
        raise ContractError("Input exceeds the file-size limit.")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ContractError("Input must be valid UTF-8.") from exc


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ContractError("Duplicate JSON object key.")
        result[key] = value
    return result


def _number(token: str) -> Decimal:
    if len(token) > 120:
        raise ContractError("Numeric literal exceeds supported precision.")
    try:
        value = Decimal(token)
    except InvalidOperation as exc:
        raise ContractError("Invalid numeric literal.") from exc
    t = value.as_tuple()
    if (not value.is_finite() or len(t.digits) > MAX_NUM_DIGITS
            or not isinstance(t.exponent, int) or abs(t.exponent) > MAX_NUM_EXP):
        raise ContractError("Numeric literal exceeds supported precision.")
    return value


def _no_constant(token: str) -> NoReturn:
    raise ContractError("Non-finite JSON number is unsupported.")


def _decode(text: str) -> Any:
    if len(text) > MAX_FILE:
        raise ContractError("Input exceeds the file-size limit.")
    # Bound depth and aggregate structures before allocating JSON objects.
    depth = nodes = 0
    quoted = escaped = False
    for c in text:
        if quoted:
            if escaped:
                escaped = False
            elif c == "\\":
                escaped = True
            elif c == '"':
                quoted = False
        elif c == '"':
            quoted = True
        elif c in "[{":
            depth += 1
            nodes += 1
            if depth > MAX_DEPTH or nodes > MAX_NODES:
                raise ContractError("JSON structure exceeds supported limits.")
        elif c in "]}":
            depth -= 1
        elif c == ",":
            nodes += 1
            if nodes > MAX_NODES:
                raise ContractError("JSON structure exceeds supported limits.")
    try:
        doc = json.loads(text, object_pairs_hook=_pairs, parse_int=_number,
                         parse_float=_number, parse_constant=_no_constant)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ContractError("Invalid JSON input.") from exc
    # Reject unpaired surrogates and bound every text value/key. Valid
    # escaped Unicode scalar values are kept only for exact comparisons.
    stack = [doc]
    visited = 0
    while stack:
        value = stack.pop()
        visited += 1
        if visited > MAX_NODES:
            raise ContractError("JSON node count exceeds supported limits.")
        if isinstance(value, dict):
            for name, val in value.items():
                _text(name, MAX_STRING, empty=True, control=True)
                stack.append(val)
        elif isinstance(value, list):
            stack.extend(value)
        elif isinstance(value, str):
            _text(value, MAX_STRING, empty=True, control=True)
    return doc


def _object(x: Any, required: AbstractSet[str], optional: AbstractSet[str] = frozenset()) -> dict[str, Any]:
    if not isinstance(x, dict) or not required <= x.keys() <= required | optional:
        raise ContractError("Invalid or unsupported contract or bundle fields.")
    return x


def _list(x: Any, maximum: int) -> list[Any]:
    if not isinstance(x, list) or len(x) > maximum:
        raise ContractError("Invalid or excessive list.")
    return x


def _text(x: Any, maximum: int = MAX_KEY, *, empty: bool = False,
          control: bool = False) -> str:
    if not isinstance(x, str) or len(x) > maximum or (not x and not empty):
        raise ContractError("Invalid or excessive string.")
    if any(0xD800 <= ord(c) <= 0xDFFF or (not control and (ord(c) < 32 or ord(c) == 127)) for c in x):
        raise ContractError("Unsupported string character.")
    return x


def _bool(x: Any) -> bool:
    if type(x) is not bool:
        raise ContractError("Expected explicit boolean.")
    return x


def _decimal(x: Any) -> Decimal:
    if not isinstance(x, Decimal):
        raise ContractError("Expected exact numeric literal.")
    return x


def _integer(x: Any, maximum: int, minimum: int = 0) -> int:
    n = _decimal(x)
    if n < minimum or n > maximum or n != n.to_integral_value():
        raise ContractError("Expected bounded integer.")
    return int(n)


def _kind(x: Any) -> str:
    if x is None:
        return "null"
    if type(x) is bool:
        return "boolean"
    if isinstance(x, Decimal):
        return "integer" if x == x.to_integral_value() else "number"
    if isinstance(x, str):
        return "string"
    if isinstance(x, dict):
        return "object"
    if isinstance(x, list):
        return "array"
    raise ContractError("Unsupported literal value.")


def _fits(x: Any, kind: str) -> bool:
    actual = _kind(x)
    return actual == kind or (kind == "number" and actual == "integer")


def _path(x: Any) -> PathKey:
    parts: list[Any] = []
    for seg in _list(x, MAX_PATH):
        if isinstance(seg, str):
            parts.append(_text(seg, MAX_KEY, empty=True))
        else:
            parts.append(_integer(seg, MAX_NODES))
    return tuple(parts)


def _key_order(path: PathKey) -> tuple[tuple[int, Any], ...]:
    return tuple((0, s) if isinstance(s, str) else (1, s) for s in path)


@dataclass(frozen=True)
class Field:
    ordinal: int
    required: bool
    nullable: bool
    kind: str
    enum: Optional[tuple[Any, ...]]
    minimum: Optional[Decimal]
    maximum: Optional[Decimal]
    min_length: Optional[int]
    max_length: Optional[int]
    additional_keys: str

    @property
    def constraints(self) -> int:
        return sum(x is not None for x in (self.enum, self.minimum, self.maximum,
                                          self.min_length, self.max_length))


@dataclass(frozen=True)
class CaseContract:
    fields: dict[PathKey, Field]
    direct_keys: dict[PathKey, frozenset[str]]
    expected_status: Optional[frozenset[int]]


@dataclass(frozen=True)
class Contract:
    scope: str
    cases: dict[str, CaseContract]


def parse_contract(text: str) -> Contract:
    root = _object(_decode(text), {"schema", "scope", "cases"})
    if root["schema"] != "coverwhy-response-contract-v1":
        raise ContractError("Unsupported response contract schema.")
    scope = _text(root["scope"])
    cases: dict[str, CaseContract] = {}
    total = 0
    for obj in _list(root["cases"], MAX_CASES):
        item = _object(obj, {"case", "fields"}, {"expected_status"})
        name = _text(item["case"])
        if name in cases:
            raise ContractError("Duplicate response case declaration.")
        fields: dict[PathKey, Field] = {}
        for ordinal, raw_field in enumerate(_list(item["fields"], MAX_FIELDS), 1):
            total += 1
            if total > MAX_FIELDS:
                raise ContractError("Too many declared response fields.")
            f = _object(raw_field, {"path", "type", "required"},
                        {"nullable", "enum", "minimum", "maximum", "min_length",
                         "max_length", "additional_keys"})
            path = _path(f["path"])
            if path in fields:
                raise ContractError("Duplicate response field path.")
            kind = _text(f["type"], 16)
            if kind not in TYPES:
                raise ContractError("Unsupported explicit response field type.")
            required = _bool(f["required"])
            nullable = _bool(f.get("nullable", False))
            enum: Optional[tuple[Any, ...]] = None
            if "enum" in f:
                values = _list(f["enum"], 256)
                if kind not in {"string", "number", "integer", "boolean"} or not values:
                    raise ContractError("Enum requires nonempty scalar literals.")
                if not all(_fits(v, kind) for v in values):
                    raise ContractError("Enum literal must match the declared field type.")
                if len(set(values)) != len(values):
                    raise ContractError("Duplicate enum literal.")
                enum = tuple(values)
            minimum = _decimal(f["minimum"]) if "minimum" in f else None
            maximum = _decimal(f["maximum"]) if "maximum" in f else None
            if (minimum is not None or maximum is not None) and kind not in {"integer", "number"}:
                raise ContractError("Numeric bounds require a numeric declared type.")
            if minimum is not None and maximum is not None and minimum > maximum:
                raise ContractError("Invalid numeric bound range.")
            min_length = _integer(f["min_length"], MAX_NODES) if "min_length" in f else None
            max_length = _integer(f["max_length"], MAX_NODES) if "max_length" in f else None
            if (min_length is not None or max_length is not None) and kind not in {"string", "array", "object"}:
                raise ContractError("Length bounds require a declared string or container.")
            if min_length is not None and max_length is not None and min_length > max_length:
                raise ContractError("Invalid length bound range.")
            if enum is not None and any(
                    (minimum is not None and v < minimum) or
                    (maximum is not None and v > maximum) or
                    (min_length is not None and len(v) < min_length) or
                    (max_length is not None and len(v) > max_length) for v in enum):
                raise ContractError("Declared enum literal violates the declared bounds.")
            additional = _text(f.get("additional_keys", "unspecified"), 16)
            if "additional_keys" in f and (kind != "object" or additional not in {"allow", "deny"}):
                raise ContractError("Additional-key policy requires explicit object allow or deny.")
            fields[path] = Field(ordinal, required, nullable, kind, enum, minimum, maximum,
                                 min_length, max_length, additional)
        if () not in fields or not fields[()].required:
            raise ContractError("Each case must explicitly declare a required root field.")
        # Every navigation step must be an explicitly declared container.
        direct: dict[PathKey, set[str]] = {}
        for path in fields:
            if not path:
                continue
            parent = fields.get(path[:-1])
            if parent is None or parent.kind != ("object" if isinstance(path[-1], str) else "array"):
                raise ContractError("All field ancestors must be explicitly declared compatible containers.")
            if isinstance(path[-1], str):
                direct.setdefault(path[:-1], set()).add(path[-1])
        expected_status = None
        if "expected_status" in item:
            statuses = [_integer(x, 599, 100) for x in _list(item["expected_status"], 500)]
            if not statuses or len(set(statuses)) != len(statuses):
                raise ContractError("Expected status codes must be nonempty and unique.")
            expected_status = frozenset(statuses)
        cases[name] = CaseContract(fields, {p: frozenset(v) for p,v in direct.items()}, expected_status)
    if not cases:
        raise ContractError("At least one named response case must be declared.")
    return Contract(scope, cases)


@dataclass(frozen=True)
class Response:
    body: Any
    status: Optional[int]


@dataclass(frozen=True)
class Bundle:
    scope: Optional[str]
    complete: bool
    cases: dict[str, Response]


def parse_bundle(text: str, *, raw_case: Optional[str] = None) -> Bundle:
    data = _decode(text)
    if raw_case is not None:
        return Bundle(None, False, {_text(raw_case): Response(data, None)})
    root = _object(data, {"schema", "scope", "complete", "cases"})
    if root["schema"] != "coverwhy-response-cases-v1":
        raise ContractError("Unsupported saved response case bundle schema.")
    scope = _text(root["scope"])
    complete = _bool(root["complete"])
    cases: dict[str, Response] = {}
    for raw in _list(root["cases"], MAX_CASES):
        item = _object(raw, {"case", "body"}, {"status"})
        name = _text(item["case"])
        if name in cases:
            raise ContractError("Duplicate saved response case.")
        status = _integer(item["status"], 599, 100) if "status" in item else None
        cases[name] = Response(item["body"], status)
    return Bundle(scope, complete, cases)


@dataclass(frozen=True)
class Violation:
    path: Optional[PathKey]  # None is explicit status metadata, never a body key.
    rule: str
    category: str  # structural / behavioral
    expected: Optional[str] = None
    actual: Optional[str] = None


@dataclass(frozen=True)
class CaseResult:
    presence: str
    structural: str
    behavioral: str
    counts: dict[str, int]
    violations: tuple[Violation, ...]


def _evaluate(contract: CaseContract, response: Response) -> CaseResult:
    state: dict[PathKey, tuple[str, Any]] = {}
    counts: Counter[str] = Counter()
    issues: list[Violation] = []
    counts["declared_fields"] = len(contract.fields)
    def add(path: Optional[PathKey], rule: str, category: str,
            expected: Optional[str] = None, actual: Optional[str] = None) -> None:
        if len(issues) >= MAX_NODES:
            raise ContractError("Excessive response violation identities.")
        issues.append(Violation(path, rule, category, expected, actual))
        counts[category + "_violations"] += 1

    # Parents precede children; fields can be declared in any order.
    for path in sorted(contract.fields, key=lambda p: (len(p), _key_order(p))):
        field = contract.fields[path]
        if not path:
            value = response.body
        else:
            status, parent = state[path[:-1]]
            if status != "present":
                blocked = status in {"invalid", "blocked"}
                counts["blocked_by_invalid_parent" if blocked else "conditional_field_not_evaluated"] += 1
                counts["behavior_constraints_unknown" if blocked else "behavior_constraints_not_applicable"] += field.constraints
                state[path] = ("blocked" if blocked else "conditional", None)
                continue
            part = path[-1]
            contains = part in parent if isinstance(part, str) else part < len(parent)
            if not contains:
                if field.required:
                    add(path, "required_field_absent", "structural", field.kind, "absent")
                    counts["required_absent"] += 1
                    counts["behavior_constraints_unknown"] += field.constraints
                    state[path] = ("invalid", None)
                else:
                    counts["optional_absent"] += 1
                    counts["behavior_constraints_not_applicable"] += field.constraints
                    state[path] = ("conditional", None)
                continue
            value = parent[part]
        counts["observed_declared_fields"] += 1
        if value is None:
            if field.nullable:
                counts["nullable_present"] += 1
                # A nullable declaration intentionally permits null, so its
                # non-null literal expectations do not apply to this value.
                counts["behavior_constraints_not_applicable"] += field.constraints
                state[path] = ("conditional", None)
            else:
                add(path, "null_not_allowed", "structural", field.kind, "null")
                counts["behavior_constraints_unknown"] += field.constraints
                state[path] = ("invalid", None)
            continue
        if not _fits(value, field.kind):
            add(path, "type_mismatch", "structural", field.kind, _kind(value))
            counts["behavior_constraints_unknown"] += field.constraints
            state[path] = ("invalid", None)
            continue
        state[path] = ("present", value)
        counts["typed_fields_observed"] += 1
        if field.additional_keys == "deny":
            expected = contract.direct_keys.get(path, frozenset())
            for actual in value:
                if actual not in expected:
                    add(path + (actual,), "additional_key_observed", "structural")
        elif field.kind == "object" and field.additional_keys == "unspecified":
            counts["object_additional_key_policy_unspecified"] += 1
        counts["behavior_constraints_checked"] += field.constraints
        if field.enum is not None and value not in field.enum:
            add(path, "outside_declared_enum", "behavioral")
        if field.minimum is not None and value < field.minimum:
            add(path, "below_declared_minimum", "behavioral")
        if field.maximum is not None and value > field.maximum:
            add(path, "above_declared_maximum", "behavioral")
        if field.min_length is not None and len(value) < field.min_length:
            add(path, "below_declared_min_length", "behavioral")
        if field.max_length is not None and len(value) > field.max_length:
            add(path, "above_declared_max_length", "behavioral")
    if contract.expected_status is not None:
        if response.status is None:
            counts["status_expectation_unobserved"] += 1
            counts["behavior_constraints_unknown"] += 1
        else:
            counts["status_expectation_checked"] += 1
            counts["behavior_constraints_checked"] += 1
            if response.status not in contract.expected_status:
                add(None, "status_outside_declared_expectation", "behavioral")
    structural = "violations_observed" if counts["structural_violations"] else "conforms_observed"
    if counts["behavioral_violations"]:
        behavioral = "violations_observed"
    elif counts["behavior_constraints_unknown"]:
        behavioral = "unknown"
    elif counts["behavior_constraints_checked"]:
        behavioral = "conforms_observed"
    else:
        behavioral = "no_applicable_expectations"
    return CaseResult("observed", structural, behavioral, dict(sorted(counts.items())), tuple(issues))


def _case(spec: Optional[CaseContract], response: Optional[Response]) -> CaseResult:
    if spec is None or response is None:
        presence = "undeclared_case" if spec is None else "missing_case"
        return CaseResult(presence, "unknown", "unknown", {}, ())
    return _evaluate(spec, response)


def _case_order(names: set[str], selected: Optional[str]) -> tuple[list[str], bool]:
    if selected is None:
        return sorted(names), False
    return ([selected] if selected in names else []), selected not in names


def _case_view(result: CaseResult) -> dict[str, Any]:
    return {"presence": result.presence, "structural_status": result.structural,
            "behavior_status": result.behavioral, "counts": result.counts}


def _issue_key(v: Violation) -> tuple[Any, ...]:
    return ((0, ()) if v.path is None else (1, _key_order(v.path)),
            v.category, v.rule, v.expected or "", v.actual or "")


def _issue_row(v: Violation, path_slot: int, a: Optional[CaseContract],
               b: Optional[CaseContract]) -> dict[str, Any]:
    row: dict[str, Any] = {"path_slot": path_slot, "rule": v.rule, "category": v.category,
                           "location": "response_status" if v.path is None else "body_field"}
    if v.expected is not None:
        row["expected_type"] = v.expected
        row["observed_type"] = v.actual
    if v.path is not None:
        # Explicit field ordinals locate the declaration without printing a
        # key path. Additional-key observations point to the declared parent.
        p = v.path[:-1] if v.rule == "additional_key_observed" else v.path
        for prefix, contract in (("base", a), ("candidate", b)):
            if contract is not None and p in contract.fields:
                row[prefix + "_contract_field"] = contract.fields[p].ordinal
    return row


def _path_slots(violations: set[Violation]) -> dict[Optional[PathKey], int]:
    keys = {v.path for v in violations}
    return {k: i for i, k in enumerate(sorted(keys, key=lambda p: (0, ()) if p is None
                                            else (1, _key_order(p))), 1)}


def _limits() -> list[str]:
    return [
        "Explicit declared paths and saved case bodies only. No requests, code inspection or general JSON Schema validation.",
        "A missing case or unobserved status is unknown; reported observations are not a pass gate.",
        "Structural fields and behavioral literal expectations are separate. Null and absence are distinct.",
        "Null permitted by a declaration and an absent optional ancestor make descendant expectations conditional.",
        "Undeclared object keys are violations only where additional keys were explicitly denied.",
        "Path slots are report-local; contract field ordinals refer to the one-based declaration list. Raw contents and identifiers are withheld.",
        "Numeric/type/violation outcomes can still reveal private evidence; review before sharing.",
    ]


def _bounded_add(rows: list[dict[str, Any]], row: dict[str, Any]) -> None:
    if len(rows) < MAX_ROWS:
        rows.append(row)


def _scope_ok(*values: Optional[str]) -> bool:
    explicit = {v for v in values if v is not None}
    return len(explicit) == 1


def _header(kind: str) -> dict[str, Any]:
    return {"schema": "coverwhy-response-contract-report-v1", "kind": kind,
            "advisory_only": True, "limits": _limits()}


def _mismatch(kind: str) -> dict[str, Any]:
    return {**_header(kind), "status": "scope_mismatch", "cases": [], "violations": [],
            "case_counts": {}, "violation_counts": {}, "omitted_case_rows": 0,
            "omitted_violation_rows": 0}


def validate(contract: Contract, bundle: Bundle, *, selected: Optional[str] = None) -> dict[str, Any]:
    if not _scope_ok(contract.scope, bundle.scope):
        return _mismatch("validate")
    names, missing_selection = _case_order(set(contract.cases) | set(bundle.cases), selected)
    cases: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    case_counts: Counter[str] = Counter()
    issue_counts: Counter[str] = Counter()
    total = 0
    partial = not bundle.complete
    for slot, name in enumerate(names, 1):
        spec = contract.cases.get(name)
        result = _case(spec, bundle.cases.get(name))
        partial |= result.presence != "observed" or result.behavioral == "unknown" or bool(
            result.counts.get("behavior_constraints_unknown", 0))
        case_counts[result.presence] += 1
        case_counts["structural_" + result.structural] += 1
        case_counts["behavior_" + result.behavioral] += 1
        _bounded_add(cases, {"case_slot": slot, **_case_view(result)})
        total += len(result.violations)
        slots = _path_slots(set(result.violations))
        for issue in sorted(result.violations, key=_issue_key):
            issue_counts[issue.rule] += 1
            _bounded_add(rows, {"case_slot": slot, **_issue_row(issue, slots[issue.path], None, spec)})
    return {**_header("validate"), "status": ("no_selected_case" if not names else
            "incomplete_observed_evidence" if partial else "observed_evidence"),
             "capture_complete_declared": bundle.complete, "selected_case_not_observed": missing_selection,
            "selection_applied": selected is not None,
            "scope_basis": "matching_declared_scope" if bundle.scope is not None else "caller_selected_raw_case",
            "case_counts": dict(sorted(case_counts.items())), "violation_counts": dict(sorted(issue_counts.items())),
            "cases": cases, "violations": rows,
            "omitted_case_rows": max(0, len(names) - len(cases)),
            "omitted_violation_rows": max(0, total - len(rows))}


def _conformance(result: CaseResult) -> str:
    if result.presence != "observed":
        return "unknown"
    if "violations_observed" in (result.structural, result.behavioral):
        return "violations_observed"
    if "unknown" in (result.structural, result.behavioral):
        return "unknown"
    return "conforms_to_applicable_declared_constraints"


def _compatibility(a: CaseResult, b: CaseResult) -> str:
    old, new = _conformance(a), _conformance(b)
    if "unknown" in (old, new):
        return "observed_compatibility_inconclusive"
    if old == new:
        return ("observed_payload_conforms_to_both" if old == "conforms_to_applicable_declared_constraints"
                else "observed_violations_in_both")
    return ("observed_payload_conforms_to_base_only" if old == "conforms_to_applicable_declared_constraints"
            else "observed_payload_conforms_to_candidate_only")


def _paired(kind: str, base_contract: Contract, candidate_contract: Contract,
            base: Bundle, candidate: Bundle, *, selected: Optional[str]) -> dict[str, Any]:
    if not _scope_ok(base_contract.scope, candidate_contract.scope, base.scope, candidate.scope):
        return _mismatch(kind)
    names, missing_selection = _case_order(
        set(base_contract.cases) | set(candidate_contract.cases) | set(base.cases) | set(candidate.cases),
        selected)
    cases: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []
    case_counts: Counter[str] = Counter()
    issue_counts: Counter[str] = Counter()
    total = 0
    partial = not base.complete or not candidate.complete
    for slot, name in enumerate(names, 1):
        left_spec, right_spec = base_contract.cases.get(name), candidate_contract.cases.get(name)
        a, b = _case(left_spec, base.cases.get(name)), _case(right_spec, candidate.cases.get(name))
        comparable = a.presence == b.presence == "observed"
        partial |= not comparable or any(r.behavioral == "unknown" or
            r.counts.get("behavior_constraints_unknown", 0) for r in (a, b))
        if kind == "compatibility":
            case_status = _compatibility(a, b)
        elif comparable:
            case_status = "observed_case_pair"
        else:
            case_status = "case_pair_inconclusive"
        case_counts[case_status] += 1
        case_counts["base_" + a.presence] += 1
        case_counts["candidate_" + b.presence] += 1
        _bounded_add(cases, {"case_slot": slot, "status": case_status,
                             "base": _case_view(a), "candidate": _case_view(b)})
        old, new = set(a.violations), set(b.violations)
        # Compare exact path/rule/type evidence, not counts or raw values.
        # An absent declared or captured case cannot imply a resolved issue.
        union = old | new
        total += len(union)
        slots = _path_slots(union)
        for issue in sorted(union, key=_issue_key):
            status = ("case_pair_inconclusive" if not comparable else
                      "same_violation_kind_observed" if issue in old and issue in new else
                      "only_in_base_observations" if issue in old else
                      "only_in_candidate_observations")
            issue_counts[status] += 1
            issue_counts[issue.rule] += 1
            _bounded_add(rows, {"case_slot": slot, "status": status,
                                "observed_in_base": issue in old, "observed_in_candidate": issue in new,
                                **_issue_row(issue, slots[issue.path], left_spec, right_spec)})
    result = {**_header(kind), "status": ("no_selected_case" if not names else
              "incomplete_observed_evidence" if partial else "observed_evidence"),
              "base_capture_complete_declared": base.complete,
               "candidate_capture_complete_declared": candidate.complete,
              "selected_case_not_observed": missing_selection, "selection_applied": selected is not None,
              "scope_basis": "matching_declared_scope" if base.scope is not None and candidate.scope is not None
              else "caller_selected_raw_case",
              "case_counts": dict(sorted(case_counts.items())), "violation_counts": dict(sorted(issue_counts.items())),
              "cases": cases, "violations": rows,
              "omitted_case_rows": max(0, len(names) - len(cases)),
              "omitted_violation_rows": max(0, total - len(rows))}
    result["limits"].append("Only-in-one-side means this violation kind was observed in one saved case, not a proven new or fixed defect.")
    if kind == "compatibility":
        result["limits"].append(
            "The same saved payload is checked against each explicit declaration. This is observed example conformance, not API specification compatibility or backward-compatibility assurance.")
    else:
        result["limits"].append(
            "Exact named cases and field paths are matched. Changes in workload, response sampling, deployment or actual invalid values are not inferred.")
    return result


def compare(contract: Contract, base: Bundle, candidate: Bundle,
            *, selected: Optional[str] = None) -> dict[str, Any]:
    """Compare before/after violation identities against one declared contract."""
    return _paired("compare", contract, contract, base, candidate, selected=selected)


def compatibility(base: Contract, candidate: Contract, responses: Bundle,
                  *, selected: Optional[str] = None) -> dict[str, Any]:
    """Review the same saved payload against two explicitly scoped contracts."""
    return _paired("compatibility", base, candidate, responses, responses, selected=selected)


def render_text(report: dict[str, Any]) -> str:
    lines = ["CoverWhy saved response contract (advisory only)",
             "Mode: " + report["kind"].replace("_", " "),
             "Status: " + report["status"].replace("_", " ")]
    if "scope_basis" in report:
        lines.append("Scope: " + report["scope_basis"].replace("_", " "))
    if "capture_complete_declared" in report:
        lines.append("Capture completeness declared by caller: " +
                     ("yes" if report["capture_complete_declared"] else "no"))
    if "base_capture_complete_declared" in report:
        lines.append("Capture completeness declared by caller: base " +
                     ("yes" if report["base_capture_complete_declared"] else "no") +
                     ", candidate " + ("yes" if report["candidate_capture_complete_declared"] else "no"))
    if report.get("selection_applied"):
        lines.append("Exact case selection applied; other declared cases not assessed.")
    if report.get("selected_case_not_observed"):
        lines.append("Selected case not observed.")
    for group, title in (("case_counts", "Cases"), ("violation_counts", "Violations")):
        lines.append(title + ":")
        lines.extend(f"  {k.replace('_', ' ')}: {v}" for k,v in report[group].items())
    for case in report["cases"][:20]:
        if "base" in case:
            a, b = case["base"], case["candidate"]
            lines.append(f"Case slot {case['case_slot']}: {case['status'].replace('_', ' ')}; "
                         f"structural {a['structural_status'].replace('_', ' ')} -> "
                         f"{b['structural_status'].replace('_', ' ')}; "
                         f"behavior {a['behavior_status'].replace('_', ' ')} -> "
                         f"{b['behavior_status'].replace('_', ' ')}")
        else:
            lines.append(f"Case slot {case['case_slot']}: {case['presence'].replace('_', ' ')}; "
                         f"structural {case['structural_status'].replace('_', ' ')}; "
                         f"behavior {case['behavior_status'].replace('_', ' ')}")
    for issue in report["violations"][:30]:
        line = f"Case {issue['case_slot']}, path slot {issue['path_slot']}: {issue['rule'].replace('_', ' ')}"
        if "status" in issue:
            line += "; " + issue["status"].replace("_", " ")
        if "expected_type" in issue:
            line += f" (expected {issue['expected_type']}, observed {issue['observed_type']})"
        if issue["location"] == "response_status":
            line += "; explicit status metadata"
        for side in ("base", "candidate"):
            if side + "_contract_field" in issue:
                line += f"; {side} contract field #{issue[side+'_contract_field']}"
        lines.append(line)
    extra = (report["omitted_case_rows"] + report["omitted_violation_rows"] +
             max(0, len(report["cases"])-20) + max(0, len(report["violations"])-30))
    if extra:
        lines.append(f"{extra} additional detail rows omitted from text.")
    lines.extend("Limit: " + item for item in report["limits"])
    return "\n".join(lines)


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _broken_stdout_error(error: OSError, pipe: bool) -> bool:
    # Windows CRT writes to an anonymous pipe whose reader closed can raise
    # EINVAL rather than BrokenPipeError. Restrict that mapping to pipe
    # handles so real file/device output errors are not reported as success.
    return (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE
            or os.name == "nt" and pipe and (
                error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233)))


def _discard_failed_stdout() -> None:
    """Quarantine a failed buffered stream before interpreter shutdown.

    Merely dup2'ing fd 1 may leave a Windows TextIOWrapper/BufferedWriter
    with an unwritten buffer or an unusable handle. Drain/close the original
    if possible, and replace the interpreter's stdout reference with a live
    null stream so the shutdown flush cannot turn the intended exit into 120.
    """
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with contextlib.suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with contextlib.suppress(OSError, ValueError):
        old.flush()
    # Keep sink alive through interpreter finalization, even when close or
    # flush of the old wrapper fails. Do not let its destructor retry via
    # sys.stdout/sys.__stdout__.
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]  # intentionally replace broken original stream
    with contextlib.suppress(OSError, ValueError):
        old.close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = _Parser(description="Review explicitly declared saved JSON response cases.")
    subs = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)
    single = subs.add_parser("validate", help="compare saved cases against one response contract")
    single.add_argument("contract")
    single.add_argument("cases")
    change = subs.add_parser("compare", help="compare named before/after response observations")
    change.add_argument("contract")
    change.add_argument("base")
    change.add_argument("candidate")
    compat = subs.add_parser("compatibility", help="check the same payload against two declared contracts")
    compat.add_argument("base_contract")
    compat.add_argument("candidate_contract")
    compat.add_argument("cases")
    for p in (single, change, compat):
        p.add_argument("--raw-case", metavar="NAME", help="treat input as a single raw JSON response, not a bundle")
        p.add_argument("--select-case", metavar="NAME", help="select one explicitly named case locally")
        p.add_argument("--json", action="store_true", help="bounded private structured report")
    args = parser.parse_args(argv)
    try:
        selected = _text(args.select_case) if args.select_case is not None else None
        raw_case = _text(args.raw_case) if args.raw_case is not None else None
        if args.command == "validate":
            report = validate(parse_contract(_read(args.contract)),
                              parse_bundle(_read(args.cases), raw_case=raw_case), selected=selected)
        elif args.command == "compare":
            report = compare(parse_contract(_read(args.contract)),
                             parse_bundle(_read(args.base), raw_case=raw_case),
                             parse_bundle(_read(args.candidate), raw_case=raw_case), selected=selected)
        else:
            report = compatibility(parse_contract(_read(args.base_contract)),
                                   parse_contract(_read(args.candidate_contract)),
                                   parse_bundle(_read(args.cases), raw_case=raw_case), selected=selected)
        output = json.dumps(report, ensure_ascii=True, allow_nan=False, sort_keys=True) if args.json else render_text(report)
        pipe = _stdout_is_pipe()
        try:
            print(output, flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc, pipe):
                print("Cannot write response contract report output.", file=sys.stderr)
                return 2
        return 0
    except ContractError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (OSError, UnicodeError, ValueError, OverflowError):
        print("Unable to read or interpret the saved response input.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
