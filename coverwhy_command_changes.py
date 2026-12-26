"""Offline regression diagnostic for two explicitly saved CLI execution receipts.

Does not execute commands, interpret shell syntax, inspect processes, discover
files, or infer a test pass from output. No raw command, input ID, stdout/stderr
text or digest is rendered. Caller-declared contracts are advisory only.
"""
from __future__ import annotations

import argparse
from collections import Counter
import contextlib
from dataclasses import dataclass
import errno
import hashlib
import json
import os
import re
import stat
import sys
from typing import Any, NoReturn, Optional, Sequence

from job_health import InputError as JsonInputError, load_json

MAX_CASES = 128
MAX_LABEL_BYTES = 256
MAX_STREAM_BYTES = 256 * 1024
MAX_STREAM_LINES = 20_000
MAX_CAPTURE_BYTES = 4 * 1024 * 1024
MAX_EXIT = (1 << 32) - 1
MIN_EXIT = -(1 << 31)
TOP = 10
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_WARNING = re.compile(r"^[ \t]*(?:warning:|\[warning\]|warning[ \t])", re.I | re.ASCII)
_LINE_END = re.compile(r"(\r\n|\r|\n)")
_TERMINATIONS = {"exited", "signal", "timeout", "cancelled", "spawn_error", "not_run", "unknown"}
_OUTCOMES = ("exit_zero", "exit_nonzero", "signal", "timeout", "cancelled", "spawn_error", "not_run", "unknown")
_CONTRACT_STATES = ("satisfied", "violated", "inconclusive")
_STREAMS = ("stdout", "stderr")
_BASIS = (
    "Receipts are caller-supplied observations, not authenticated execution evidence. "
    "Exact private command/scope/case/input identities select matching cases; they do not independently establish the same work. "
    "Exit zero is a recorded process status, not proof of test success or correctness. Nonzero exit codes are not inferred signals. "
    "Missing or partial streams/cases cannot establish output equality or successful execution. "
    "stderr may contain informational text, and warning-prefix lines are only textual observations. "
    "Normalization is explicit and limited to line endings and trailing horizontal whitespace; exact differences remain visible. "
    "Contracts are caller-declared advisory expectations, not a gate. Counts, sizes and classifications may disclose activity: review before sharing."
)


class InputError(ValueError):
    """Fixed diagnostics; never contain input content."""


@dataclass(frozen=True)
class Termination:
    kind: str
    code: Optional[int] = None
    signal: Optional[int] = None

    @property
    def outcome(self) -> str:
        return ("exit_zero" if self.code == 0 else "exit_nonzero") if self.kind == "exited" else self.kind

    def report(self) -> dict[str, Any]:
        return {"kind": self.kind, "outcome": self.outcome, "exit_code": self.code, "signal_number": self.signal}


@dataclass(frozen=True)
class Stream:
    text: str
    complete: bool
    size: int


@dataclass(frozen=True)
class Case:
    id: str
    input_id: str
    termination: Termination
    streams: dict[str, Optional[Stream]]
    ordinal: int


@dataclass(frozen=True)
class Receipt:
    command_id: str
    scope_id: str
    cases_complete: bool
    cases: dict[str, Case]


@dataclass(frozen=True)
class OutputRule:
    digest: str
    normalize_newlines: bool
    trim_trailing_space: bool
    method: str
    text_size: int
    normalized_expected_text: Optional[str]


@dataclass(frozen=True)
class CaseRule:
    id: str
    input_id: str
    ordinal: int
    termination: Optional[Termination]
    streams: dict[str, OutputRule]


@dataclass(frozen=True)
class Contract:
    command_id: str
    scope_id: str
    cases: dict[str, CaseRule]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise InputError(message)


def _object(value: Any, required: set[str], optional: Optional[set[str]] = None) -> dict[str, Any]:
    if not isinstance(value, dict) or not required <= set(value) <= required | (optional or set()):
        raise InputError("Unexpected receipt or contract object fields.")
    return value


def _label(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_LABEL_BYTES or any(
        ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in value
    ):
        raise InputError("Private identities must be nonblank bounded text without controls.")
    if len(value.encode("utf-8")) > MAX_LABEL_BYTES:
        raise InputError("Private identity exceeds byte limit.")
    return value


def _boolean(value: Any) -> bool:
    if type(value) is not bool:
        raise InputError("Expected an explicit boolean declaration.")
    return value


def _version(value: Any) -> None:
    _require(type(value) is int and value == 1, "Expected receipt or contract version 1.")


def _termination(value: Any, *, expected: bool = False) -> Termination:
    row = _object(value, {"kind"}, {"code", "signal"})
    kind = row["kind"]
    if not isinstance(kind, str) or kind not in _TERMINATIONS or expected and kind == "unknown":
        raise InputError("Unsupported explicit termination kind.")
    if kind == "exited":
        _require(set(row) == {"kind", "code"} and type(row.get("code")) is int and
                 MIN_EXIT <= row["code"] <= MAX_EXIT, "Exited receipt requires a bounded integer code only.")
        return Termination(kind, code=row["code"])
    if kind == "signal":
        _require(set(row) == {"kind", "signal"} and type(row.get("signal")) is int and
                 1 <= row["signal"] <= 127, "Signal receipt requires an explicit signal number only.")
        return Termination(kind, signal=row["signal"])
    _require(set(row) == {"kind"}, "Non-exit termination may not contain inferred exit/signal codes.")
    return Termination(kind)


def _logical_lines(text: str) -> int:
    # Raw LF-delimited records; newline normalization is separately opt-in.
    return text.count("\n") + int(bool(text) and not text.endswith("\n"))


def _text_bytes(text: Any) -> bytes:
    if not isinstance(text, str) or len(text) > MAX_STREAM_BYTES:
        raise InputError("Stream text must be bounded Unicode text.")
    try:
        encoded = text.encode("utf-8")
    except UnicodeError:
        raise InputError("Stream text contains an invalid Unicode scalar.") from None
    if len(encoded) > MAX_STREAM_BYTES or _logical_lines(_normalize(text, True, False)) > MAX_STREAM_LINES:
        raise InputError("Stream exceeds its byte or line limit.")
    return encoded


def _stream(value: Any) -> Optional[Stream]:
    if value is None:
        return None
    row = _object(value, {"text", "complete"})
    size = len(_text_bytes(row["text"]))
    return Stream(row["text"], _boolean(row["complete"]), size)


def _normalize(text: str, newlines: bool, trailing: bool) -> str:
    if newlines:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    if trailing:
        # Split on only supported line endings. Linear work even for a long
        # non-trailing whitespace run; a look-ahead regex would backtrack.
        pieces = _LINE_END.split(text)
        for index in range(0, len(pieces), 2):
            pieces[index] = pieces[index].rstrip(" \t")
        text = "".join(pieces)
    return text


def _digest(text: str, normalize_newlines: bool = False, trim_trailing_space: bool = False) -> str:
    return hashlib.sha256(_normalize(text, normalize_newlines, trim_trailing_space).encode("utf-8")).hexdigest()


def parse_receipt(value: Any) -> Receipt:
    obj = _object(value, {"version", "command_id", "scope_id", "cases_complete", "cases"})
    _version(obj["version"])
    command, scope = _label(obj["command_id"]), _label(obj["scope_id"])
    complete = _boolean(obj["cases_complete"])
    rows = obj["cases"]
    if not isinstance(rows, list) or len(rows) > MAX_CASES:
        raise InputError("Receipt case count exceeds its bound or is not a list.")
    cases = {}
    captured = 0
    for ordinal, raw in enumerate(rows, 1):
        row = _object(raw, {"case_id", "input_id", "termination", "stdout", "stderr"})
        case_id, input_id = _label(row["case_id"]), _label(row["input_id"])
        _require(case_id not in cases, "Duplicate receipt case identity.")
        termination = _termination(row["termination"])
        streams = {name: _stream(row[name]) for name in _STREAMS}
        if termination.kind == "not_run" and any(s is not None for s in streams.values()):
            raise InputError("Not-run cases cannot claim captured process streams.")
        captured += sum(s.size for s in streams.values() if s is not None)
        _require(captured <= MAX_CAPTURE_BYTES, "Combined receipt stream bytes exceed 4 MiB.")
        cases[case_id] = Case(case_id, input_id, termination, streams, ordinal)
    return Receipt(command, scope, complete, cases)


def _output_rule(value: Any) -> OutputRule:
    row = _object(value, set(), {"sha256", "text", "normalize_newlines", "trim_trailing_space"})
    _require(("sha256" in row) != ("text" in row), "Output rule requires exactly one expected digest or exact text.")
    newlines = _boolean(row.get("normalize_newlines", False))
    trailing = _boolean(row.get("trim_trailing_space", False))
    size = 0
    expected_text = None
    if "text" in row:
        size = len(_text_bytes(row["text"]))
        expected_text = _normalize(row["text"], newlines, trailing)
        digest = _digest(expected_text)
        method = "exact_declared_text"
    else:
        digest = row["sha256"]
        _require(isinstance(digest, str) and bool(_HASH.fullmatch(digest)), "Expected a lowercase SHA-256 hex digest.")
        method = "declared_sha256"
    return OutputRule(digest, newlines, trailing, method, size, expected_text)


def parse_contract(value: Any) -> Contract:
    obj = _object(value, {"version", "command_id", "scope_id", "cases"})
    _version(obj["version"])
    command, scope = _label(obj["command_id"]), _label(obj["scope_id"])
    rows = obj["cases"]
    _require(isinstance(rows, list) and 1 <= len(rows) <= MAX_CASES, "Declare 1 to 128 explicit contract cases.")
    cases = {}
    captured = 0
    for ordinal, raw in enumerate(rows, 1):
        row = _object(raw, {"case_id", "input_id"}, {"termination", "stdout", "stderr"})
        case_id, input_id = _label(row["case_id"]), _label(row["input_id"])
        _require(case_id not in cases, "Duplicate contract case identity.")
        term = _termination(row["termination"], expected=True) if "termination" in row else None
        streams = {name: _output_rule(row[name]) for name in _STREAMS if name in row}
        _require(term is not None or bool(streams), "Contract case needs at least one explicit expectation.")
        _require(term is None or term.kind != "not_run" or not streams, "Not-run expectation cannot require process output.")
        captured += sum(rule.text_size for rule in streams.values())
        _require(captured <= MAX_CAPTURE_BYTES, "Combined expected text exceeds 4 MiB.")
        cases[case_id] = CaseRule(case_id, input_id, ordinal, term, streams)
    return Contract(command, scope, cases)


def _warnings(text: str) -> int:
    # Fixed lexical prefixes only; do not infer warning severity or parse
    # application-controlled output as shell code/commands.
    return sum(_WARNING.match(line) is not None for line in _normalize(text, True, False).split("\n"))


def _stream_report(stream: Optional[Stream], *, stderr: bool) -> dict[str, Any]:
    return {
        "captured": stream is not None, "complete": stream.complete if stream is not None else None,
        "observed_utf8_bytes": stream.size if stream is not None else None,
        "observed_lf_lines": _logical_lines(stream.text) if stream is not None else None,
        "observed_warning_prefix_lines": _warnings(stream.text) if stream is not None and stderr else None,
    }


def _case_report(case: Optional[Case]) -> Optional[dict[str, Any]]:
    if case is None:
        return None
    return {"position": case.ordinal, "termination": case.termination.report(),
            "stdout": _stream_report(case.streams["stdout"], stderr=False),
            "stderr": _stream_report(case.streams["stderr"], stderr=True)}


def _term_compare(old: Termination, new: Termination) -> dict[str, Any]:
    known = old.kind != "unknown" and new.kind != "unknown"
    return {
        "status": "recorded_terminations_comparable" if known else "unknown_termination_inconclusive",
        "exact_termination_equal": old == new if known else None,
        "outcome_transition": old.outcome + "_to_" + new.outcome if known and old.outcome != new.outcome else None,
        "exit_code_changed": old.code != new.code if old.kind == new.kind == "exited" else None,
        "signal_changed": old.signal != new.signal if old.kind == new.kind == "signal" else None,
    }


def _lf_records(text: str) -> list[str]:
    parts = text.split("\n")
    return [part+"\n" for part in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


def _record_window(before: str, after: str) -> dict[str, Optional[int]]:
    """Exact common prefix/suffix only; never invent diff alignment."""
    a, b = _lf_records(before), _lf_records(after)
    limit = min(len(a), len(b))
    prefix = 0
    while prefix < limit and a[prefix] == b[prefix]:
        prefix += 1
    suffix = 0
    while suffix < limit-prefix and a[len(a)-suffix-1] == b[len(b)-suffix-1]:
        suffix += 1
    return {"common_prefix_lf_records": prefix, "common_suffix_lf_records": suffix,
            "before_middle_records": len(a)-prefix-suffix,
            "after_middle_records": len(b)-prefix-suffix,
            "first_differing_before_line": prefix+1 if len(a)-prefix-suffix else None,
            "first_differing_after_line": prefix+1 if len(b)-prefix-suffix else None}


def _stream_compare(old: Optional[Stream], new: Optional[Stream], *,
                    stderr: bool, normalize_newlines: bool, trim_trailing_space: bool) -> dict[str, Any]:
    both = old is not None and new is not None
    full = both and old is not None and new is not None and old.complete and new.complete
    result: dict[str, Any] = {
        "status": "complete_streams" if full else "partial_retained_text_only" if both else "capture_unavailable",
        "retained_sha256_equal": None, "complete_sha256_equal": None, "complete_normalized_sha256_equal": None,
        "observed_utf8_byte_delta": None, "observed_lf_line_delta": None,
        "observed_warning_prefix_line_delta": None, "complete_output_appeared": None,
        "complete_output_disappeared": None, "exact_changed_but_normalized_equal": None,
        "complete_record_window": None,
    }
    if old is None or new is None:
        return result
    exact = _digest(old.text) == _digest(new.text)
    # Do not equate text solely by a digest if exact decoded bytes are
    # available. A theoretical digest collision cannot falsely match them.
    exact = exact and old.text == new.text
    result["retained_sha256_equal"] = exact
    result["observed_utf8_byte_delta"] = new.size - old.size
    result["observed_lf_line_delta"] = _logical_lines(new.text) - _logical_lines(old.text)
    if stderr:
        result["observed_warning_prefix_line_delta"] = _warnings(new.text) - _warnings(old.text)
    if full:
        result["complete_sha256_equal"] = exact
        result["complete_output_appeared"] = not old.text and bool(new.text)
        result["complete_output_disappeared"] = bool(old.text) and not new.text
        if not exact:
            result["complete_record_window"] = _record_window(old.text, new.text)
        if normalize_newlines or trim_trailing_space:
            a = _normalize(old.text, normalize_newlines, trim_trailing_space)
            b = _normalize(new.text, normalize_newlines, trim_trailing_space)
            normalized = _digest(a) == _digest(b) and a == b
            result["complete_normalized_sha256_equal"] = normalized
            result["exact_changed_but_normalized_equal"] = not exact and normalized
    return result


def _contract_scope(receipt: Receipt, contract: Contract) -> bool:
    return (receipt.command_id, receipt.scope_id) == (contract.command_id, contract.scope_id)


def _evaluate(case: Optional[Case], rule: CaseRule, scope: bool) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    available = scope and case is not None and case.input_id == rule.input_id
    reason = None
    if not scope:
        reason = "contract_command_or_scope_mismatch"
    elif case is None:
        reason = "expected_case_not_observed"
    elif case.input_id != rule.input_id:
        reason = "contract_input_identity_mismatch"
    if rule.termination is not None:
        state = "inconclusive"
        if available and case is not None and case.termination.kind != "unknown":
            state = "satisfied" if case.termination == rule.termination else "violated"
        checks.append({"field": "termination", "state": state,
                       "expected_termination": rule.termination.report()})
    for name, expected in rule.streams.items():
        state = "inconclusive"
        stream = case.streams[name] if available and case is not None else None
        if stream is not None and stream.complete:
            normalized = _normalize(stream.text, expected.normalize_newlines, expected.trim_trailing_space)
            actual = _digest(normalized)
            matches = actual == expected.digest and (expected.normalized_expected_text is None or
                                                     normalized == expected.normalized_expected_text)
            state = "satisfied" if matches else "violated"
        checks.append({"field": name, "state": state, "method": expected.method,
                       "normalize_newlines": expected.normalize_newlines,
                       "trim_trailing_space": expected.trim_trailing_space,
                       "capture_available": stream is not None,
                       "capture_complete": stream.complete if stream is not None else None})
    states = {check["state"] for check in checks}
    state = "violated" if "violated" in states else "satisfied" if states == {"satisfied"} else "inconclusive"
    return {"contract_position": rule.ordinal, "state": state, "identity_reason": reason,
            "checks": checks, "all_requested_checks_conclusive": "inconclusive" not in states}


def _summarize(receipt: Receipt, evaluations: Optional[dict[str, dict[str, Any]]]) -> dict[str, Any]:
    outcomes = Counter({name: 0 for name in _OUTCOMES})
    outcomes.update(case.termination.outcome for case in receipt.cases.values())
    report: dict[str, Any] = {"observed_cases": len(receipt.cases), "caller_declared_complete_case_list": receipt.cases_complete,
                             "termination_counts": dict(outcomes), "exit_zero_cases": outcomes["exit_zero"],
                             "contract": None}
    for name in _STREAMS:
        streams = [case.streams[name] for case in receipt.cases.values()]
        report[name] = {"complete_captures": sum(s is not None and s.complete for s in streams),
                        "partial_captures": sum(s is not None and not s.complete for s in streams),
                        "missing_captures": sum(s is None for s in streams)}
    if evaluations is not None:
        counts = Counter({name: 0 for name in _CONTRACT_STATES})
        counts.update(e["state"] for e in evaluations.values())
        report["contract"] = {"declared_cases": len(evaluations), "states": dict(counts),
                              "receipt_cases_without_expectations": len(set(receipt.cases)-set(evaluations))}
    return report


def compare(before: Receipt, after: Receipt, contract: Optional[Contract] = None, *,
            normalize_newlines: bool = False, trim_trailing_space: bool = False) -> dict[str, Any]:
    comparable_scope = (before.command_id, before.scope_id) == (after.command_id, after.scope_id)
    before_eval = after_eval = None
    if contract is not None:
        before_eval = {key: _evaluate(before.cases.get(key), rule, _contract_scope(before, contract))
                       for key, rule in contract.cases.items()}
        after_eval = {key: _evaluate(after.cases.get(key), rule, _contract_scope(after, contract))
                      for key, rule in contract.cases.items()}
    a_summary = _summarize(before, before_eval)
    b_summary = _summarize(after, after_eval)
    labels = list(dict.fromkeys((*before.cases, *after.cases, *(contract.cases if contract else ()))))
    rows = []
    counts = Counter({
        "paired_cases": 0, "only_before_receipt": 0, "only_after_receipt": 0, "contract_only_case": 0,
        "scope_conflict_cases": 0, "input_conflict_cases": 0, "termination_changed_cases": 0,
        "exit_zero_to_nonzero": 0, "exit_nonzero_to_zero": 0, "stdout_exact_changed_cases": 0,
        "stderr_exact_changed_cases": 0, "stdout_normalized_only_cases": 0, "stderr_normalized_only_cases": 0,
        "new_stderr_output_cases": 0, "stderr_output_disappeared_cases": 0, "stderr_warning_prefix_increased_cases": 0,
        "partial_or_missing_stream_cases": 0, "contract_satisfied_to_violated": 0, "contract_violated_to_satisfied": 0,
    })
    for slot, label in enumerate(labels, 1):
        x = before.cases.get(label)
        y = after.cases.get(label)
        row: dict[str, Any] = {
            "case_slot": slot, "before": _case_report(x), "after": _case_report(y),
            "contract_before": before_eval.get(label) if before_eval is not None else None,
            "contract_after": after_eval.get(label) if after_eval is not None else None,
            "termination_comparison": None, "stdout_comparison": None, "stderr_comparison": None,
        }
        if x is None and y is None:
            relation = "contract_only_case"
        elif x is None:
            relation = "only_after_receipt"
        elif y is None:
            relation = "only_before_receipt"
        elif not comparable_scope:
            relation = "scope_conflict_cases"
        elif x.input_id != y.input_id:
            relation = "input_conflict_cases"
        else:
            relation = "paired_cases"
        row["relation"] = relation
        counts[relation] += 1
        if relation == "paired_cases" and x is not None and y is not None:
            term = _term_compare(x.termination, y.termination)
            row["termination_comparison"] = term
            if term["exact_termination_equal"] is False:
                counts["termination_changed_cases"] += 1
            if term["outcome_transition"] == "exit_zero_to_exit_nonzero":
                counts["exit_zero_to_nonzero"] += 1
            if term["outcome_transition"] == "exit_nonzero_to_exit_zero":
                counts["exit_nonzero_to_zero"] += 1
            partial = False
            for name in _STREAMS:
                stream = _stream_compare(x.streams[name], y.streams[name], stderr=name == "stderr",
                                         normalize_newlines=normalize_newlines, trim_trailing_space=trim_trailing_space)
                row[name+"_comparison"] = stream
                if stream["status"] != "complete_streams":
                    partial = True
                if stream["complete_sha256_equal"] is False:
                    counts[name+"_exact_changed_cases"] += 1
                if stream["exact_changed_but_normalized_equal"] is True:
                    counts[name+"_normalized_only_cases"] += 1
                if name == "stderr" and stream["status"] == "complete_streams":
                    if stream["complete_output_appeared"]:
                        counts["new_stderr_output_cases"] += 1
                    if stream["complete_output_disappeared"]:
                        counts["stderr_output_disappeared_cases"] += 1
                    if stream["observed_warning_prefix_line_delta"] > 0:
                        counts["stderr_warning_prefix_increased_cases"] += 1
            counts["partial_or_missing_stream_cases"] += partial
            ea, eb = row["contract_before"], row["contract_after"]
            if ea is not None and eb is not None:
                if ea["state"] == "satisfied" and eb["state"] == "violated":
                    counts["contract_satisfied_to_violated"] += 1
                if ea["state"] == "violated" and eb["state"] == "satisfied":
                    counts["contract_violated_to_satisfied"] += 1
        rows.append(row)
    return {"schema_version": 1, "kind": "coverwhy-command-changes", "advisory_only": True,
            "command_identity_equal": before.command_id == after.command_id,
            "scope_identity_equal": before.scope_id == after.scope_id,
            "pairing_basis": "caller_declared_exact_identity_not_verified",
            "comparison_normalization": {"normalize_newlines": normalize_newlines, "trim_trailing_space": trim_trailing_space},
            "before": a_summary, "after": b_summary, "counts": dict(counts),
            "equal_exit_zero_totals_with_opposite_paired_transitions": bool(
                comparable_scope and a_summary["exit_zero_cases"] == b_summary["exit_zero_cases"] and
                counts["exit_zero_to_nonzero"] and counts["exit_nonzero_to_zero"]),
            "equal_contract_satisfied_totals_with_opposite_paired_transitions": bool(
                before_eval is not None and after_eval is not None and
                a_summary["contract"]["states"]["satisfied"] == b_summary["contract"]["states"]["satisfied"] and
                counts["contract_satisfied_to_violated"] and counts["contract_violated_to_satisfied"]),
            "cases": rows, "basis": _BASIS}


def _changes(row: dict[str, Any]) -> tuple[int, list[str]]:
    parts = []
    rank = 6
    if row["relation"] != "paired_cases":
        parts.append(row["relation"].replace("_", " "))
        rank = min(rank, 3)
    term = row["termination_comparison"]
    if term is not None:
        if term["exact_termination_equal"] is False:
            parts.append("recorded termination changed")
            rank = min(rank, 0)
            if term["outcome_transition"]:
                parts.append(term["outcome_transition"])
            elif term["exit_code_changed"]:
                parts.append("exit code changed")
            elif term["signal_changed"]:
                parts.append("signal number changed")
        elif term["exact_termination_equal"] is None:
            parts.append("unknown termination")
            rank = min(rank, 4)
    ba, bb = row["contract_before"], row["contract_after"]
    if ba is not None and bb is not None and (ba["state"] != bb["state"] or bb["state"] != "satisfied"):
        parts.append(f"contract {ba['state']} -> {bb['state']}")
        rank = min(rank, 1 if bb["state"] == "violated" else 3)
    for name in _STREAMS:
        stream = row[name+"_comparison"]
        if stream is None:
            continue
        if stream["complete_sha256_equal"] is False:
            msg = name+" changed"
            if stream["exact_changed_but_normalized_equal"]:
                msg += " (equal under selected whitespace/line-ending normalization)"
            elif stream["complete_output_appeared"]:
                msg += " (new output)"
            elif stream["complete_output_disappeared"]:
                msg += " (output disappeared)"
            window = stream["complete_record_window"]
            parts.append(msg + f"; observed bytes {stream['observed_utf8_byte_delta']:+d}, LF lines {stream['observed_lf_line_delta']:+d}; "
                         f"first changed record before {window['first_differing_before_line'] or '-'}, after {window['first_differing_after_line'] or '-'}")
            rank = min(rank, 2)
        elif stream["status"] != "complete_streams":
            parts.append(name+" comparison inconclusive")
            rank = min(rank, 4)
    return rank, parts


def _text(report: dict[str, Any]) -> str:
    a, b = report["before"], report["after"]
    counts = report["counts"]
    lines = ["Command behavior regression diagnostic (saved evidence, advisory only)",
             f"Observed cases: {a['observed_cases']} -> {b['observed_cases']}; "
             f"exit-zero records: {a['exit_zero_cases']} -> {b['exit_zero_cases']}.",
             f"Paired cases: {counts['paired_cases']}; recorded termination changes: {counts['termination_changed_cases']}."]
    if not a["caller_declared_complete_case_list"] or not b["caller_declared_complete_case_list"]:
        lines.append("At least one case list is declared incomplete; absent cases are unknown.")
    if not report["command_identity_equal"] or not report["scope_identity_equal"]:
        lines.append("Command/scope identity differs; no paired behavior claim.")
    if report["equal_exit_zero_totals_with_opposite_paired_transitions"]:
        lines.append(f"Same exit-zero total hides {counts['exit_zero_to_nonzero']} zero-to-nonzero and "
                     f"{counts['exit_nonzero_to_zero']} nonzero-to-zero paired transitions.")
    lines.append(f"Complete stream changes: stdout {counts['stdout_exact_changed_cases']}, stderr "
                 f"{counts['stderr_exact_changed_cases']}; new stderr output {counts['new_stderr_output_cases']}; "
                 f"stderr warning-prefix increases {counts['stderr_warning_prefix_increased_cases']}.")
    if a["contract"] is not None:
        old, new = a["contract"]["states"], b["contract"]["states"]
        lines.append(f"Declared contracts: satisfied {old['satisfied']} -> {new['satisfied']}; "
                     f"violated {old['violated']} -> {new['violated']}; inconclusive "
                     f"{old['inconclusive']} -> {new['inconclusive']}.")
        if report["equal_contract_satisfied_totals_with_opposite_paired_transitions"]:
            lines.append("Unchanged contract-satisfied count hides opposing case-level transitions.")
    ranked = []
    for row in report["cases"]:
        priority, parts = _changes(row)
        if parts:
            ranked.append((priority, row["case_slot"], parts))
    for _, slot, parts in sorted(ranked)[:TOP]:
        lines.append(f"- Case slot {slot}: " + "; ".join(parts).replace("_to_", " to ") + ".")
    if len(ranked) > TOP:
        lines.append("More positional case evidence in --json.")
    if not ranked:
        lines.append("No observed paired behavior changes under supplied evidence; not a success guarantee.")
    lines.append(report["basis"])
    return "\n".join(lines)


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _broken_stdout_error(error: OSError, pipe: bool) -> bool:
    return (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE or os.name == "nt" and pipe and (
        error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233)))


def _discard_failed_stdout() -> None:
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with contextlib.suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with contextlib.suppress(OSError, ValueError):
        old.flush()
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]  # live stream for interpreter shutdown
    with contextlib.suppress(OSError, ValueError):
        old.close()


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid arguments; see --help (input values withheld)")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = Parser(description=__doc__.split("\n\n", 1)[0], allow_abbrev=False)
    parser.add_argument("before")
    parser.add_argument("after")
    parser.add_argument("--contract")
    parser.add_argument("--normalize-newlines", action="store_true")
    parser.add_argument("--trim-trailing-space", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if [args.before, args.after, args.contract].count("-") > 1:
        parser.error("at most one piped receipt or contract")
    if "-" in (args.before, args.after, args.contract) and sys.stdin.isatty():
        parser.error("redirect a saved JSON input, not interactive terminal")
    try:
        before = parse_receipt(load_json(args.before))
        after = parse_receipt(load_json(args.after))
        contract = parse_contract(load_json(args.contract)) if args.contract is not None else None
        report = compare(before, after, contract, normalize_newlines=args.normalize_newlines, trim_trailing_space=args.trim_trailing_space)
        output = json.dumps(report, ensure_ascii=True, allow_nan=False, indent=2) if args.json else _text(report)
        pipe = _stdout_is_pipe()
        try:
            print(output, flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc, pipe):
                print("Command changes: cannot write report output", file=sys.stderr)
                return 2
        return 0
    except (InputError, JsonInputError) as exc:
        print("Command changes: " + str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, OverflowError):
        print("Command changes: selected receipt or contract could not be processed", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
