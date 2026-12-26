"""Compare explicitly saved evaluation result observations without running models.

No model/API calls, grading, prompt execution, statistical or fairness
certification, price estimates, repository discovery or evaluation gate.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import suppress
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, localcontext
import errno
import heapq
from fractions import Fraction
import json
import os
import re
import stat
import sys
from typing import Any, NoReturn, Optional, Sequence, Union

INPUT = "coverwhy-eval-results-v1"
CONTRACT = "coverwhy-eval-review-contract-v1"
OUTPUT = "coverwhy-eval-review-v1"
MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 20_000
MAX_TOKENS = 1_000_000
MAX_DEPTH = 32
MAX_JSONL_ROW_BYTES = 64 * 1024
MAX_VALUE = Decimal(10**15)
MAX_SAFE = 2**53 - 1
MAX_DIMENSIONS = 8
MAX_COHORTS = 1000
MAX_DETAILS = 1000
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,255}\Z", re.ASCII)
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]{0,15})(?:\.[0-9]{1,12})?\Z", re.ASCII)
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_STATES = ("graded", "ungraded", "error", "skipped")
_RESOURCE_FIELDS = ("input_tokens", "output_tokens", "cost", "latency")
_LIMITS = [
    "These are explicit saved result observations, not model executions, accuracy measurements independently verified by CoverWhy, statistical significance, fairness, or deployment approval.",
    "Dataset, revision, split, rubric, settings, measurement and completion are caller-recorded metadata; equality and attestation do not authenticate them.",
    "Only exact unique sample identities are paired. Duplicate, missing, unscored, ungraded, skipped and failed evaluation records are not zero or successful grades.",
    "Observed numeric means are exact rational descriptions of the paired available samples. Opposing sample changes can cancel; cohort membership and missing data limit interpretation.",
    "A decline within a matched cohort is not evidence of unfairness, model causation or population-level quality. Cohorts across grouping dimensions overlap and must not be summed.",
    "Token counts, cost (recorded amounts) and latency use separately declared accounting contracts. No costs are estimated, units converted, or resource increases attributed to a model.",
    "Review contracts are explicit advisory checks only. Incomplete required evidence prevents a within-limit verdict. A result is not a release gate.",
    "No raw sample IDs, prompts, responses, evaluator messages, dataset/model names, grouping labels or input paths are rendered. Numeric aggregates may still be private.",
]


class EvalError(ValueError):
    """Curated input/unsupported errors (no caller strings)."""


def _require(ok: bool, code: str = "invalid_evaluation_shape") -> None:
    if not ok:
        raise EvalError(code)


def _object(value: Any, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        raise EvalError("invalid_evaluation_shape")
    return value


def _array(value: Any, cap: int = MAX_ROWS) -> list[Any]:
    if not isinstance(value, list) or len(value) > cap:
        raise EvalError("evaluation_array_limit_or_shape")
    return value


def _label(value: Any) -> str:
    if not isinstance(value, str) or not _LABEL.fullmatch(value):
        raise EvalError("invalid_opaque_metadata_label")
    return value


def _choice(value: Any, options: tuple[str, ...]) -> str:
    if not isinstance(value, str) or value not in options:
        raise EvalError("unsupported_declared_value")
    return value


def _boolean(value: Any) -> bool:
    if type(value) is not bool:
        raise EvalError("explicit_boolean_required")
    return value


def _integer(value: Any, upper: int = MAX_SAFE) -> int:
    if type(value) is not int or not 0 <= value <= upper:
        raise EvalError("invalid_bounded_integer")
    return value


def _number(value: Any, *, nonnegative: bool = False) -> Decimal:
    if not isinstance(value, str) or not _NUMBER.fullmatch(value):
        raise EvalError("exact_decimal_string_required")
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise EvalError("exact_decimal_string_required") from None
    _require(abs(number) <= MAX_VALUE, "decimal_magnitude_limit")
    _require(not nonnegative or number >= 0, "nonnegative_resource_value_required")
    return number


def _text_decimal(n: Decimal) -> str:
    if not n:
        return "0"
    s = format(n, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _fraction(value: Optional[Fraction]) -> Optional[dict[str, str]]:
    return None if value is None else {"numerator": str(value.numerator), "denominator": str(value.denominator)}


def _mean(items: list[Union[Decimal, int]]) -> Optional[Fraction]:
    return sum((Fraction(value) for value in items), Fraction(0)) / len(items) if items else None


def _difference(left: Decimal, right: Decimal) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 100
        return right - left


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise EvalError("duplicate_json_key")
        out[key] = value
    return out


def _int_token(value: str) -> int:
    if len(value) > 20:
        raise EvalError("json_number_limit")
    return int(value)


def _not_integer(_: str) -> NoReturn:
    # Scores/amounts are exact strings; JSON fractional/nonfinite tokens are not accepted.
    raise EvalError("decimal_values_must_be_strings")


def _parse_object(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_BYTES:
        raise EvalError("input_size_limit")
    depth = tokens = 0
    inside = escaped = False
    for c in raw:
        if inside:
            if escaped:
                escaped = False
            elif c == 92:
                escaped = True
            elif c == 34:
                inside = False
        elif c == 34:
            inside = True
        elif c in (91, 123):
            depth += 1
            tokens += 1
            if depth > MAX_DEPTH:
                raise EvalError("input_structure_limit")
        elif c in (93, 125):
            depth -= 1
        elif c in (44, 58):
            tokens += 1
        if tokens > MAX_TOKENS:
            raise EvalError("input_structure_limit")
    try:
        value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique, parse_int=_int_token,
                           parse_float=_not_integer, parse_constant=_not_integer)
    except (UnicodeError, json.JSONDecodeError, RecursionError, OverflowError):
        raise EvalError("invalid_utf8_json") from None
    if not isinstance(value, dict):
        raise EvalError("invalid_evaluation_shape")
    return value


def _read(path: str) -> bytes:
    if not path or _URL.match(path) or path.replace("\\", "/").startswith(("//", "/??/")):
        raise EvalError("explicit_local_regular_file_required")
    try:
        before = os.lstat(path)
        if (not stat.S_ISREG(before.st_mode)
                or getattr(before, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise EvalError("explicit_local_regular_file_required")
        if before.st_size > MAX_BYTES:
            raise EvalError("input_size_limit")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise EvalError("file_changed_while_opening")
            raw = stream.read(MAX_BYTES + 1)
            end = os.fstat(stream.fileno())
            if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (end.st_size, end.st_mtime_ns, end.st_ctime_ns):
                raise EvalError("file_changed_while_reading")
        if len(raw) > MAX_BYTES:
            raise EvalError("input_size_limit")
        return raw
    except EvalError:
        raise
    except (OSError, ValueError):
        raise EvalError("saved_input_unreadable") from None


@dataclass(frozen=True)
class Metadata:
    dataset: tuple[str, str, str] = field(repr=False)
    model: tuple[str, str] = field(repr=False)
    prompt: str = field(repr=False)
    grader: str = field(repr=False)
    settings: str = field(repr=False)
    minimum: Decimal
    maximum: Decimal
    direction: str
    # Fixed separately declared accounting contract (unit/label or currency).
    measurement: dict[str, Optional[tuple[str, ...]]] = field(repr=False)
    complete: bool
    expected: Optional[int]


@dataclass(frozen=True)
class Sample:
    position: int
    key: str = field(repr=False)
    state: str
    score: Optional[Decimal]
    grade: Optional[str]
    cohorts: dict[str, str] = field(repr=False)
    resources: dict[str, Union[int, Decimal, None]]


@dataclass(frozen=True)
class Snapshot:
    metadata: Metadata
    samples: tuple[Sample, ...] = field(repr=False)


def _metadata(doc: dict[str, Any]) -> Metadata:
    _require(doc["schema"] == INPUT, "unsupported_eval_result_schema")
    ds = _object(doc["dataset"], {"id", "revision", "split"})
    ev = _object(doc["evaluation"], {"model_id", "model_version", "prompt_version", "grader_version", "settings_id"})
    scoring = _object(doc["scoring"], {"minimum", "maximum", "direction"})
    low, high = _number(scoring["minimum"]), _number(scoring["maximum"])
    _require(low < high, "invalid_declared_score_scale")
    direction = _choice(scoring["direction"], ("higher", "lower"))
    measured = _object(doc["measurement"], {"tokens", "cost", "latency"})
    contracts: dict[str, Optional[tuple[str, ...]]] = dict.fromkeys(_RESOURCE_FIELDS)
    if measured["tokens"] is not None:
        tokens = _object(measured["tokens"], {"tokenizer_id", "basis"})
        sig = (_label(tokens["tokenizer_id"]), _label(tokens["basis"]))
        contracts["input_tokens"] = contracts["output_tokens"] = sig
    if measured["cost"] is not None:
        cost = _object(measured["cost"], {"currency", "basis"})
        currency = cost["currency"]
        _require(isinstance(currency, str) and bool(re.fullmatch(r"[A-Z]{3}", currency, re.ASCII)), "invalid_currency_label")
        contracts["cost"] = (currency, _label(cost["basis"]))
    if measured["latency"] is not None:
        timing = _object(measured["latency"], {"unit", "basis"})
        contracts["latency"] = (_choice(timing["unit"], ("ms", "s", "ns")), _label(timing["basis"]))
    return Metadata((_label(ds["id"]), _label(ds["revision"]), _label(ds["split"])),
                    (_label(ev["model_id"]), _label(ev["model_version"])), _label(ev["prompt_version"]),
                    _label(ev["grader_version"]), _label(ev["settings_id"]),
                    low, high, direction, contracts, _boolean(doc["complete"]),
                    None if doc["expected_samples"] is None else _integer(doc["expected_samples"], MAX_ROWS))


def _sample(value: Any, position: int, meta: Metadata) -> Sample:
    row = _object(value, {"id", "status", "score", "grade", "cohorts", "resources"})
    state = _choice(row["status"], _STATES)
    score = None if row["score"] is None else _number(row["score"])
    grade = None if row["grade"] is None else _choice(row["grade"], ("pass", "fail"))
    if score is not None:
        _require(meta.minimum <= score <= meta.maximum, "score_outside_declared_scale")
    _require((state == "graded") == (score is not None or grade is not None), "grade_status_conflicts_with_value")
    cohorts = row["cohorts"]
    _require(isinstance(cohorts, dict) and len(cohorts) <= MAX_DIMENSIONS, "invalid_cohort_declarations")
    groups = {_label(k): _label(v) for k, v in cohorts.items()}
    resource = row["resources"]
    _require(isinstance(resource, dict) and set(resource) <= set(_RESOURCE_FIELDS), "unsupported_resource_field")
    measurements: dict[str, Union[int, Decimal, None]] = dict.fromkeys(_RESOURCE_FIELDS)
    for name, item in resource.items():
        if item is not None:
            _require(meta.measurement[name] is not None, "resource_value_requires_declared_accounting")
            measurements[name] = (_integer(item) if name in ("input_tokens", "output_tokens")
                                  else _number(item, nonnegative=True))
    return Sample(position, _label(row["id"]), state, score, grade, groups, measurements)


_HEADER = {"schema", "dataset", "evaluation", "scoring", "measurement", "complete", "expected_samples"}


def parse_snapshot(raw: bytes, format: str = "json") -> Snapshot:
    _choice(format, ("json", "jsonl"))
    _require(len(raw) <= MAX_BYTES, "input_size_limit")
    if format == "json":
        doc = _object(_parse_object(raw), _HEADER | {"samples"})
        records = _array(doc["samples"])
    else:
        # JSON Lines uses the same explicit header followed by one sample per
        # physical line. Multiline/naked native producer records unsupported.
        lines = raw.splitlines()
        _require(1 <= len(lines) <= MAX_ROWS + 1, "jsonl_line_limit")
        _require(all(line and len(line) <= MAX_JSONL_ROW_BYTES for line in lines), "invalid_jsonl_record_size")
        doc = _object(_parse_object(lines[0]), _HEADER)
        records = [_parse_object(row) for row in lines[1:]]
    meta = _metadata(doc)
    samples = tuple(_sample(row, i, meta) for i, row in enumerate(records, 1))
    names = {(name, value) for sample in samples for name, value in sample.cohorts.items()}
    _require(len(names) <= MAX_COHORTS and len({n for n, _ in names}) <= MAX_DIMENSIONS, "cohort_inventory_limit")
    return Snapshot(meta, samples)


def _group(snap: Snapshot) -> dict[str, list[Sample]]:
    result: dict[str, list[Sample]] = defaultdict(list)
    for sample in snap.samples:
        result[sample.key].append(sample)
    return result


def _inventory(snap: Snapshot, groups: dict[str, list[Sample]]) -> dict[str, Any]:
    unique = [rows[0] for rows in groups.values() if len(rows) == 1]
    duplicate = [rows for rows in groups.values() if len(rows) > 1]
    scores = [r.score for r in unique if r.score is not None]
    grades = Counter(r.grade for r in unique)
    states = Counter(r.state for r in unique)
    expected = snap.metadata.expected
    ok = snap.metadata.complete and not duplicate and (expected is None or expected == len(groups))
    return {
        "rows": len(snap.samples), "distinct_ids": len(groups), "unique_sample_rows": len(unique),
        "duplicate_identity_groups": len(duplicate), "rows_in_duplicate_groups": sum(map(len, duplicate)),
        "expected_distinct_samples": expected, "declared_count_mismatch": expected is not None and expected != len(groups),
        "complete_by_caller": snap.metadata.complete, "inventory_eligible_for_complete_claim": ok,
        "unique_sample_status_counts": {k: states[k] for k in _STATES},
        "unique_scored_samples": len(scores), "unique_grade_counts": {"pass": grades["pass"], "fail": grades["fail"],
                                                                      "unavailable": grades[None]},
        "unique_mean_score": _fraction(_mean(scores)),  # type: ignore[arg-type]
        "unique_unscored_samples": len(unique) - len(scores),
    }


def _score_summary(pairs: list[tuple[Sample, Sample]], direction: str) -> dict[str, Any]:
    values = [(a.score, b.score) for a, b in pairs if a.score is not None and b.score is not None]
    # Explicit narrowing and exact rational means on the very same sample IDs.
    lhs = [a for a, _ in values if a is not None]
    rhs = [b for _, b in values if b is not None]
    before, after = _mean(lhs), _mean(rhs)  # type: ignore[arg-type]
    raw = after - before if before is not None and after is not None else None
    directional = raw if direction == "higher" or raw is None else -raw
    reg = sum((b < a if direction == "higher" else b > a) for a, b in zip(lhs, rhs))
    impr = sum((b > a if direction == "higher" else b < a) for a, b in zip(lhs, rhs))
    return {"paired_samples": len(values), "unscored_pairs": len(pairs) - len(values),
            "mean_base": _fraction(before), "mean_candidate": _fraction(after), "mean_delta": _fraction(raw),
            "directional_mean_improvement": _fraction(directional),
            "regressions": reg, "improvements": impr, "equal": len(values) - reg - impr}


def _grade_summary(pairs: list[tuple[Sample, Sample]]) -> dict[str, Any]:
    known = [(a.grade, b.grade) for a, b in pairs if a.grade is not None and b.grade is not None]
    counts = Counter(known)
    return {"paired_samples": len(known), "ungraded_pairs": len(pairs) - len(known),
            "pass_to_fail": counts[("pass", "fail")], "fail_to_pass": counts[("fail", "pass")],
            "pass_to_pass": counts[("pass", "pass")], "fail_to_fail": counts[("fail", "fail")]}


def _directional(summary: dict[str, Any]) -> Optional[Fraction]:
    record = summary["directional_mean_improvement"]
    if record is None:
        return None
    return Fraction(int(record["numerator"]), int(record["denominator"]))


def _resource_status(base: Metadata, candidate: Metadata, field_name: str) -> str:
    if base.measurement[field_name] is None or candidate.measurement[field_name] is None:
        return "accounting_metadata_unavailable"
    if base.settings != candidate.settings:
        return "model_execution_settings_changed"
    if base.measurement[field_name] != candidate.measurement[field_name]:
        return "declared_accounting_contract_changed"
    return "recorded_comparison_available"


def _resource_summaries(
    pairs: list[tuple[Sample, Sample]], base: Metadata, candidate: Metadata,
) -> dict[str, Any]:
    result = {}
    for name in _RESOURCE_FIELDS:
        status = _resource_status(base, candidate, name)
        values: list[tuple[Union[int, Decimal], Union[int, Decimal], int, int]] = []
        if status == "recorded_comparison_available":
            for a, b in pairs:
                av, bv = a.resources[name], b.resources[name]
                if av is not None and bv is not None:
                    values.append((av, bv, a.position, b.position))
        old, new = _mean([a for a, _, _, _ in values]), _mean([b for _, b, _, _ in values])
        larger = sum(b > a for a, b, _, _ in values)
        smaller = sum(b < a for a, b, _, _ in values)
        signature = base.measurement[name] if status == "recorded_comparison_available" else None
        # Only fixed currency and unit, not tokenizer, accounting labels or settings.
        unit = ("tokens" if name in ("input_tokens", "output_tokens") else signature[0]) if signature else None
        changes = [(a, b, before_pos, after_pos, _difference(Decimal(a), Decimal(b)))
                   for a, b, before_pos, after_pos in values if a != b]

        def evidence(row: tuple[Union[int, Decimal], Union[int, Decimal], int, int, Decimal]) -> dict[str, Any]:
            return {"base_position": row[2], "candidate_position": row[3],
                    "before": _text_decimal(Decimal(row[0])), "after": _text_decimal(Decimal(row[1])),
                    "delta": _text_decimal(row[4])}

        increases = heapq.nsmallest(10, (r for r in changes if r[4] > 0),
                                   key=lambda r: (r[4].copy_negate(), r[2]))
        decreases = heapq.nsmallest(10, (r for r in changes if r[4] < 0),
                                   key=lambda r: (r[4], r[2]))
        if status == "recorded_comparison_available":
            status = "no_paired_measurements" if not values else (
                "partial_recorded_comparison" if len(values) != len(pairs) else "recorded_comparison_available")
        result[name] = {"status": status, "unit_or_currency": unit, "paired_measurements": len(values),
                        "unavailable_pairs": len(pairs) - len(values), "mean_base": _fraction(old),
                        "mean_candidate": _fraction(new),
                        "mean_delta": _fraction(new - old if old is not None and new is not None else None),
                        "larger_recorded_values": larger, "smaller_recorded_values": smaller,
                        "equal_recorded_values": len(values) - larger - smaller,
                        "largest_recorded_increases": [evidence(r) for r in increases],
                        "largest_recorded_decreases": [evidence(r) for r in decreases]}
    return result


def _cohorts(
    base: dict[str, Sample], candidate: dict[str, Sample], paired_ids: set[str], pairs: list[tuple[Sample, Sample]],
    score: dict[str, Any], direction: str, complete_identity: bool, floor: int,
) -> dict[str, Any]:
    collections: list[dict[tuple[str, str], set[str]]] = [defaultdict(set), defaultdict(set)]
    for mapping, index in zip((base, candidate), collections):
        for sid, sample in mapping.items():
            for dimension, value in sample.cohorts.items():
                index[(dimension, value)].add(sid)
    left, right = collections
    keys = sorted(left.keys() | right.keys())
    dims = sorted({k for k, _ in keys})
    _require(len(keys) <= MAX_COHORTS and len(dims) <= MAX_DIMENSIONS, "cohort_inventory_limit")
    aliases = {dim: i for i, dim in enumerate(dims, 1)}
    dimension_counts = []
    for dim in dims:
        missing = sum(dim not in a.cohorts or dim not in b.cohorts for a, b in pairs)
        changed = sum(dim in a.cohorts and dim in b.cohorts and a.cohorts[dim] != b.cohorts[dim] for a, b in pairs)
        dimension_counts.append({"dimension": aliases[dim], "paired_samples_missing_membership": missing,
                                 "paired_samples_membership_changed": changed})
    global_direction = _directional(score)
    rows: list[dict[str, Any]] = []
    for slot, key in enumerate(keys, 1):
        a, b = left.get(key, set()), right.get(key, set())
        matched = (a & b) & paired_ids
        matched_pairs = [(base[sid], candidate[sid]) for sid in sorted(matched)]
        current = _score_summary(matched_pairs, direction)
        grade = _grade_summary(matched_pairs)
        delta = _directional(current)
        reasons = []
        if not complete_identity:
            reasons.append("evaluation_inventory_incomplete")
        if a != b:
            reasons.append("cohort_membership_or_paired_scope_changed")
        if current["unscored_pairs"]:
            reasons.append("cohort_unscored_pairs")
        if grade["ungraded_pairs"]:
            reasons.append("cohort_ungraded_pairs")
        if current["paired_samples"] < floor:
            reasons.append("cohort_paired_score_count_below_requested_floor")
        rows.append({"cohort": slot, "dimension": aliases[key[0]], "base_unique_members": len(a),
                     "candidate_unique_members": len(b), "matched_same_cohort_samples": len(matched),
                     "base_members_not_paired_in_cohort": len(a - matched),
                     "candidate_members_not_paired_in_cohort": len(b - matched),
                     "base_member_position_examples": heapq.nsmallest(3, (base[sid].position for sid in a)),
                     "candidate_member_position_examples": heapq.nsmallest(3, (candidate[sid].position for sid in b)),
                     "score": current, "grades": grade,
                     "directional_decline_observed": delta is not None and delta < 0,
                     "decline_despite_non_decreasing_global_paired_mean": (
                         delta is not None and delta < 0 and global_direction is not None and global_direction >= 0),
                     "evidence_limits": reasons})
    rows.sort(key=lambda row: (not row["decline_despite_non_decreasing_global_paired_mean"],
                              not row["directional_decline_observed"], row["cohort"]))
    scored_scope_complete = bool(keys) and complete_identity and not any(
        row["paired_samples_missing_membership"] or row["paired_samples_membership_changed"] for row in dimension_counts
    ) and not any(row["base_members_not_paired_in_cohort"] or row["candidate_members_not_paired_in_cohort"]
                  or row["score"]["unscored_pairs"] or row["score"]["paired_samples"] < floor for row in rows)
    return {"dimension_counts": dimension_counts, "observed_cohorts": len(rows),
            "declining_paired_cohorts": sum(row["directional_decline_observed"] for row in rows),
            "declines_despite_non_decreasing_global_paired_mean": sum(
                row["decline_despite_non_decreasing_global_paired_mean"] for row in rows),
            "paired_score_count_review_floor": floor, "scored_cohort_scope_eligible_for_complete_claim": scored_scope_complete,
            "rows": rows}


def _details(
    old: dict[str, list[Sample]], new: dict[str, list[Sample]], paired: set[str], ambiguous: set[str],
    before_only: set[str], after_only: set[str], base: Metadata, candidate: Metadata,
) -> tuple[list[dict[str, Any]], int]:
    rows: list[tuple[int, int, dict[str, Any]]] = []
    total = 0

    def retain(rank: int, serial: int, report: dict[str, Any]) -> None:
        nonlocal total
        total += 1
        item = (-rank, -serial, report)
        if len(rows) < MAX_DETAILS:
            heapq.heappush(rows, item)
        elif item[:2] > rows[0][:2]:
            heapq.heapreplace(rows, item)

    for serial, sid in enumerate(sorted(old.keys() | new.keys()), 1):
        a, b = old.get(sid, []), new.get(sid, [])
        reference = {"sample": serial, "base_positions": [r.position for r in a[:8]],
                     "candidate_positions": [r.position for r in b[:8]], "base_records": len(a),
                     "candidate_records": len(b)}
        if sid in ambiguous:
            retain(2, serial, {**reference, "status": "ambiguous_duplicate_identity"})
        elif sid in before_only or sid in after_only:
            retain(2, serial, {**reference, "status": "base_only" if sid in before_only else "candidate_only"})
        elif sid in paired:
            assert len(a) == len(b) == 1
            x, y = a[0], b[0]
            change = _difference(x.score, y.score) if x.score is not None and y.score is not None else None
            if change is None:
                score_state = "unscored_pair"
            elif change == 0:
                score_state = "same"
            elif (change < 0) == (base.direction == "higher"):
                score_state = "regression"
            else:
                score_state = "improvement"
            grade = "ungraded_pair" if x.grade is None or y.grade is None else x.grade + "_to_" + y.grade
            resource_deltas: dict[str, Optional[str]] = {}
            for name in _RESOURCE_FIELDS:
                p, q = x.resources[name], y.resources[name]
                resource_deltas[name] = (_text_decimal(_difference(Decimal(p), Decimal(q)))
                                         if _resource_status(base, candidate, name) == "recorded_comparison_available"
                                         and p is not None and q is not None else None)
            rank = (0 if score_state == "regression" or grade == "pass_to_fail" else
                    1 if score_state == "improvement" or grade == "fail_to_pass" else 2 if
                    score_state == "unscored_pair" or grade == "ungraded_pair" or x.cohorts != y.cohorts else 3)
            changed_resources = any(value is not None and value != "0" for value in resource_deltas.values())
            if rank < 3 or changed_resources:
                retain(rank, serial, {**reference, "status": "paired_unique",
                    "base_evaluation_status": x.state, "candidate_evaluation_status": y.state,
                    "score_status": score_state, "score_delta": _text_decimal(change) if change is not None else None,
                    "base_score": _text_decimal(x.score) if x.score is not None else None,
                    "candidate_score": _text_decimal(y.score) if y.score is not None else None,
                    "base_grade": x.grade, "candidate_grade": y.grade,
                    "grade_status": grade, "cohort_membership_changed": x.cohorts != y.cohorts,
                    "recorded_resource_deltas": resource_deltas})
    rows.sort(key=lambda row: row[:2], reverse=True)
    return [r[2] for r in rows], max(0, total - len(rows))


_CHECKS = ("max_paired_score_regressions", "max_paired_grade_regressions", "max_mean_score_regression",
           "max_candidate_ungraded", "min_paired_scored_samples", "max_masked_cohort_declines", "min_cohort_samples")


def parse_contract(raw: bytes) -> dict[str, Union[int, Decimal]]:
    doc = _object(_parse_object(raw), {"schema", "checks"})
    _require(doc["schema"] == CONTRACT, "unsupported_eval_contract_schema")
    checks = doc["checks"]
    _require(isinstance(checks, dict) and bool(checks) and set(checks) <= set(_CHECKS), "unsupported_eval_review_check")
    result: dict[str, Union[int, Decimal]] = {}
    for name, value in checks.items():
        result[name] = _number(value, nonnegative=True) if name == "max_mean_score_regression" else _integer(
            value, MAX_COHORTS if name == "max_masked_cohort_declines" else MAX_ROWS)
    if "min_cohort_samples" in result:
        _require(result["min_cohort_samples"] >= 1, "cohort_review_floor_must_be_positive")
    return result


def _review_contract(
    contract: Optional[dict[str, Union[int, Decimal]]], result: dict[str, Any], meta: Metadata,
) -> dict[str, Any]:
    if contract is None:
        return {"status": "not_requested", "checks": [], "advisory_only": True}
    paired = result["comparison"]
    score = paired["score"] if paired else None
    grade = paired["grades"] if paired else None
    cohorts = paired["cohorts"] if paired else None
    all_identity = bool(paired and paired["identities"]["eligible_for_complete_claim"])
    scored = bool(all_identity and score and not score["unscored_pairs"] and score["paired_samples"])
    graded = bool(all_identity and grade and not grade["ungraded_pairs"] and grade["paired_samples"])
    candidate = result["candidate"]
    rows = []
    for name, limit in sorted(contract.items()):
        eligible = False
        observed: Optional[Fraction] = None
        if name == "min_cohort_samples":
            continue  # explicit evidence floor used below, not a standalone passed check
        if name == "max_paired_score_regressions":
            eligible = scored
            observed = Fraction(score["regressions"]) if score else None
        elif name == "max_paired_grade_regressions":
            eligible = graded
            observed = Fraction(grade["pass_to_fail"]) if grade else None
        elif name == "max_mean_score_regression":
            _require(Fraction(limit) <= Fraction(meta.maximum) - Fraction(meta.minimum), "review_threshold_out_of_score_scale")
            eligible = scored
            delta = _directional(score) if score else None
            observed = max(-delta, Fraction(0)) if delta is not None else None
        elif name == "max_candidate_ungraded":
            eligible = candidate["inventory_eligible_for_complete_claim"]
            observed = Fraction(sum(candidate["unique_sample_status_counts"][s] for s in ("ungraded", "error", "skipped")))
        elif name == "min_paired_scored_samples":
            eligible = all_identity
            observed = Fraction(score["paired_samples"]) if score else None
        elif name == "max_masked_cohort_declines":
            eligible = bool(cohorts and scored and cohorts["scored_cohort_scope_eligible_for_complete_claim"])
            observed = Fraction(cohorts["declines_despite_non_decreasing_global_paired_mean"]) if cohorts else None
        else:
            raise EvalError("unsupported_eval_review_check")
        status = "inconclusive"
        if eligible and observed is not None:
            exceeds = observed < Fraction(limit) if name.startswith("min_") else observed > Fraction(limit)
            status = "outside_requested_bound" if exceeds else "within_reported_bound"
        rows.append({"check": name, "status": status, "limit": _fraction(Fraction(limit)),
                     "comparable_observation": _fraction(observed) if eligible else None})
    states = {row["status"] for row in rows}
    return {"status": "review_observation_outside_bound" if "outside_requested_bound" in states else (
        "inconclusive" if "inconclusive" in states or not rows else "within_selected_reported_bounds"),
        "checks": rows, "advisory_only": True}


def compare(base: Snapshot, candidate: Snapshot, *, same_scope: bool = False,
            contract: Optional[dict[str, Union[int, Decimal]]] = None) -> dict[str, Any]:
    _require(type(same_scope) is bool)
    old, new = _group(base), _group(candidate)
    a, b = base.metadata, candidate.metadata
    base_summary, candidate_summary = _inventory(base, old), _inventory(candidate, new)
    mismatches = []
    for i, key in enumerate(("dataset_identity_changed", "dataset_revision_changed", "dataset_split_changed")):
        if a.dataset[i] != b.dataset[i]:
            mismatches.append(key)
    if a.grader != b.grader:
        mismatches.append("grader_or_rubric_version_changed")
    if (a.minimum, a.maximum, a.direction) != (b.minimum, b.maximum, b.direction):
        mismatches.append("score_scale_or_direction_changed")
    comparable = same_scope and not mismatches
    report: dict[str, Any] = {
        "schema": OUTPUT, "advisory_only": True, "base": base_summary, "candidate": candidate_summary,
        "scope": {"status": "caller_attested_metadata_match" if comparable else "comparison_inconclusive",
                  "caller_attested": same_scope, "metadata_mismatches": mismatches,
                  "independently_verified": False},
        "recorded_variant_changes": {"model_identity_or_version_changed": a.model != b.model,
                                     "prompt_version_changed": a.prompt != b.prompt, "settings_id_changed": a.settings != b.settings},
        "base_score_scale": {"minimum": _text_decimal(a.minimum), "maximum": _text_decimal(a.maximum), "direction": a.direction},
        "candidate_score_scale": {"minimum": _text_decimal(b.minimum), "maximum": _text_decimal(b.maximum), "direction": b.direction},
        "comparison": None, "limits": _LIMITS,
    }
    if comparable:
        ambiguous = {key for key, rows in old.items() if len(rows) > 1} | {key for key, rows in new.items() if len(rows) > 1}
        unique_base = {key: rows[0] for key, rows in old.items() if key not in ambiguous}
        unique_candidate = {key: rows[0] for key, rows in new.items() if key not in ambiguous}
        paired = unique_base.keys() & unique_candidate.keys()
        before_only = unique_base.keys() - paired
        after_only = unique_candidate.keys() - paired
        pairs = [(unique_base[key], unique_candidate[key]) for key in sorted(paired)]
        ambig_old = sum(len(old.get(key, [])) for key in ambiguous)
        ambig_new = sum(len(new.get(key, [])) for key in ambiguous)
        _require(len(paired) + len(before_only) + ambig_old == len(base.samples)
                 and len(paired) + len(after_only) + ambig_new == len(candidate.samples), "identity_partition_inconsistent")
        identity_complete = bool(pairs) and base_summary["inventory_eligible_for_complete_claim"] and (
            candidate_summary["inventory_eligible_for_complete_claim"] and not before_only and not after_only)
        score_stats, grade_stats = _score_summary(pairs, a.direction), _grade_summary(pairs)
        floor = int(contract.get("min_cohort_samples", 3)) if contract is not None else 3
        _require(1 <= floor <= MAX_ROWS, "cohort_review_floor_must_be_positive")
        cohorts = _cohorts(unique_base, unique_candidate, paired, pairs, score_stats, a.direction, identity_complete, floor)
        details, omitted = _details(old, new, paired, ambiguous, before_only, after_only, a, b)
        report["comparison"] = {
            "identities": {"paired_unique_samples": len(paired), "base_only_unique_samples": len(before_only),
                           "candidate_only_unique_samples": len(after_only), "ambiguous_duplicate_groups": len(ambiguous),
                           "base_records_in_ambiguous_groups": ambig_old, "candidate_records_in_ambiguous_groups": ambig_new,
                           "eligible_for_complete_claim": identity_complete},
            "score": score_stats, "grades": grade_stats, "cohorts": cohorts,
            "usage": _resource_summaries(pairs, a, b), "changed_or_unavailable_sample_rows": details,
            "omitted_sample_rows": omitted,
        }
    report["review_contract"] = _review_contract(contract, report, b)
    return report


def _show(value: Optional[dict[str, str]]) -> str:
    if value is None:
        return "unavailable"
    return value["numerator"] if value["denominator"] == "1" else value["numerator"] + "/" + value["denominator"]


def render(report: dict[str, Any]) -> str:
    a, b = report["base"], report["candidate"]
    lines = [
        "CoverWhy saved evaluation observations (advisory only).",
        f"Rows: {a['rows']} -> {b['rows']}; unique mean score (all unique scored records, separate): "
        f"{_show(a['unique_mean_score'])} -> {_show(b['unique_mean_score'])}.",
        f"Scope: {report['scope']['status'].replace('_', ' ')}.",
    ]
    if report["scope"]["metadata_mismatches"]:
        lines.append("Metadata differences: " + ", ".join(report["scope"]["metadata_mismatches"]))
    comp = report["comparison"]
    if comp:
        ident, score, grade, cohorts = comp["identities"], comp["score"], comp["grades"], comp["cohorts"]
        lines.extend([
            f"Paired unique samples: {ident['paired_unique_samples']}; baseline-only {ident['base_only_unique_samples']}; "
            f"candidate-only {ident['candidate_only_unique_samples']}; ambiguous duplicate groups {ident['ambiguous_duplicate_groups']}.",
            f"Paired scored samples: {score['paired_samples']}, unscored pairs {score['unscored_pairs']}; "
            f"mean {_show(score['mean_base'])} -> {_show(score['mean_candidate'])}; "
            f"regression {score['regressions']}, improvement {score['improvements']}, equal {score['equal']}.",
            f"Matched grades pass->fail: {grade['pass_to_fail']}; fail->pass: {grade['fail_to_pass']}; "
            f"ungraded pairs {grade['ungraded_pairs']}.",
            f"Observed cohorts: {cohorts['observed_cohorts']}; paired directional declines {cohorts['declining_paired_cohorts']}; "
            f"declines despite non-decreasing global paired mean {cohorts['declines_despite_non_decreasing_global_paired_mean']}.",
        ])
        for row in cohorts["rows"][:8]:
            lines.append(f"  Cohort {row['cohort']} (dimension {row['dimension']}): matched "
                         f"{row['matched_same_cohort_samples']}; paired mean {_show(row['score']['mean_base'])} -> "
                         f"{_show(row['score']['mean_candidate'])}; limits {len(row['evidence_limits'])}.")
        for name, measure in comp["usage"].items():
            lines.append(f"{name}: {measure['status'].replace('_', ' ')}; paired measurements {measure['paired_measurements']}; "
                         f"mean {_show(measure['mean_base'])} -> {_show(measure['mean_candidate'])} "
                         f"{measure['unit_or_currency'] or '(unit unavailable)'}.")
    else:
        lines.append("Pair comparison withheld; the supplied inventories are separate observations.")
    if report["review_contract"]["status"] != "not_requested":
        lines.append("Explicit review contract: " + report["review_contract"]["status"].replace("_", " ") + ".")
        for check in report["review_contract"]["checks"]:
            lines.append(f"  {check['check']}: {check['status']}; comparable observation {_show(check['comparable_observation'])}.")
    lines.append("No raw identifiers or prompt/output strings rendered. Use --json for bounded details.")
    return "\n".join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid arguments; see --help (input identifiers withheld)")


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _broken_stdout(exc: OSError, pipe: bool) -> bool:
    return (isinstance(exc, BrokenPipeError) or exc.errno == errno.EPIPE
            or os.name == "nt" and pipe and (
                exc.errno == errno.EINVAL or getattr(exc, "winerror", None) in (109, 232, 233)))


def _discard_stdout() -> None:
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with suppress(OSError, ValueError):
        old.flush()
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]
    with suppress(OSError, ValueError):
        old.close()


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(prog="coverwhy-eval-changes", description=__doc__)
    parser.add_argument("base")
    parser.add_argument("candidate")
    parser.add_argument("--base-format", choices=("json", "jsonl"), default="json")
    parser.add_argument("--candidate-format", choices=("json", "jsonl"), default="json")
    parser.add_argument("--same-scope", action="store_true", help="attest comparable intended dataset, scoring and evaluation scope")
    parser.add_argument("--contract", help="explicit saved review thresholds JSON")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = compare(parse_snapshot(_read(args.base), args.base_format),
                         parse_snapshot(_read(args.candidate), args.candidate_format),
                         same_scope=args.same_scope,
                         contract=parse_contract(_read(args.contract)) if args.contract else None)
    except EvalError as exc:
        print(f"coverwhy-eval-changes: {exc}", file=sys.stderr)
        return 2
    pipe = _stdout_is_pipe()
    try:
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2) if args.json else render(result), flush=True)
    except OSError as exc:
        _discard_stdout()
        if not _broken_stdout(exc, pipe):
            print("coverwhy-eval-changes: Cannot write report output.", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
