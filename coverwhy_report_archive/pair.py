"""Plan and explicitly confirm a read-only comparison of two saved report ZIPs.

Only exact relative archive member names and compatible report signatures
are pair candidates. Local snapshots are retained as compressed bytes;
selected report bytes never go through filesystem paths or extraction.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import hashlib
import hmac
import json
import os
from pathlib import PurePosixPath
import re
import struct
import subprocess
import sys
import time
import unicodedata
from typing import Any, Optional
from xml.parsers import expat

from coverwhy_doctor import BOOT, ROOT
from coverwhy_evidence_io import EvidenceIOError, read_selected_bytes
from coverwhy_package_artifacts import ArtifactInputError, _ZipRecord, _zip_payload
from coverwhy_report_archive import (
    ARCHIVE_ERROR, JUNIT_KEYS, MAX_ARCHIVE_BYTES, MAX_SAFE_JSON_INTEGER, OUTCOMES,
    ReportArchiveError, _checked_records, _member_view, _number, _validated_members,
)

SCHEMA = "coverwhy-report-archive-pair-v1"
MAX_PAIR_ARCHIVE_BYTES = 24 * 1024 * 1024
MAX_PAIR_EXPANDED_BYTES = 48 * 1024 * 1024
MAX_PAIR_ENTRIES = 192
MAX_ENGINE_SECONDS = 90
MAX_PAIR_ENGINE_SECONDS = 25
_CONFIRMATION = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
# Same narrowly recognized generic ordinal names as the run-pack planner.
# A copied numbered slot is not a logical source, exporter or job identity.
_ORDINAL = re.compile(r"report[-_]\d{3,}\.(?:out|json|lcov|xml|cobertura|junit|txt|info|cov)", re.I)
CONFIRMATION_REQUIRED = "Comparison requires a reviewed current plan digest and explicit comparable scope. Run plan again."
PLAN_CHANGED = "The archive bytes, pairing plan or scope assertion changed. Review a fresh plan before comparing."
NO_PAIRS = "No eligible same-name, same-format report pairs. Review the plan and select comparable report-only ZIPs."
PAIR_LIMIT_ERROR = "The two selected ZIPs exceed the combined comparison limits. Choose smaller report-only bundles."
LIMITATIONS = [
    "Only exact relative archive member names and compatible supported report formats are paired; slots are not identities.",
    "The plan binds exact bytes and a caller scope assertion, not CI artifact authenticity, job selection or execution completeness.",
    "Each pair is a saved-report observation. No coverage or test outcomes are aggregated across ZIP members or report formats.",
    "Repeated report bytes, unmatched members, unknown dialects and partial reports are not evidence of unique or complete test runs.",
    "Missing recorded file or testcase identities do not prove deletion or skipped execution; no causal or merge-safety claim is made.",
    "Names, paths, individual content digests, testcase identities and raw parser text are withheld; the explicitly requested plan digest is private.",
]
_CHANGE_KEYS = ("regression", "recovered", "newly_skipped", "resumed", "persistent_failure",
                "failure_kind_changed", "baseline_only", "candidate_only", "ambiguous_identity",
                "unknown_outcome", "unchanged")
_PRESENCE_KEYS = ("newly_absent_identities", "new_identities", "unmatched_failure_scopes",
                  "unmatched_skip_scopes", "unmatched_failure_names", "unmatched_skip_names",
                  "record_count_changed_identities")
_COVERAGE_CODES = {
    "pct_up_no_more_covered": "Coverage percentage increased without more recorded covered code.",
    "pct_down_no_fewer_covered": "Coverage percentage decreased without fewer recorded covered measurements.",
    "coverage_up": "Recorded coverage percentage increased.",
    "coverage_down": "Recorded coverage percentage decreased.",
    "unchanged": "Recorded coverage percentage did not change; exact counts may still differ.",
}


class ArchivePlanError(ValueError):
    """Fixed plan, confirmation or combined intake error."""


@dataclass(frozen=True)
class _Member:
    record: _ZipRecord = field(repr=False)
    view: dict[str, Any] = field(repr=False)
    digest: str = field(repr=False)

    @property
    def name(self) -> str:
        return self.record.info.orig_filename

    @property
    def signature(self) -> Optional[tuple[str, str, Optional[str]]]:
        fmt = self.view["format"]
        if fmt is None:
            return None
        unit = "tests" if fmt == "junit" else "statements" if fmt == "go" else "lines"
        return fmt, unit, self.view["metrics"].get("go_mode")


@dataclass(frozen=True)
class _Capture:
    payload: bytes = field(repr=False)
    members: tuple[_Member, ...] = field(repr=False)
    directories: int
    sha256: str = field(repr=False)


@dataclass(frozen=True)
class _Pair:
    baseline: Optional[_Member] = field(repr=False)
    candidate: Optional[_Member] = field(repr=False)
    state: str
    baseline_repeated: bool
    candidate_repeated: bool


@dataclass(frozen=True)
class _Plan:
    baseline: _Capture = field(repr=False)
    candidate: _Capture = field(repr=False)
    pairs: tuple[_Pair, ...] = field(repr=False)
    scope_confirmed: bool
    digest: str = field(repr=False)


def _capture(payload: bytes, records: list[_ZipRecord]) -> _Capture:
    members: list[_Member] = []
    directories = 0
    for record, data in _validated_members(payload, records):
        if record.info.is_dir():
            directories += 1
            continue
        view = _member_view(len(members) + 1, record.info.orig_filename, data)
        # Private exact-byte fingerprints include ordinary nonreport members
        # as well: an otherwise recognized report copied under an unfamiliar
        # suffix must not evade repeated-evidence detection. No individual hash
        # or unrelated content is displayed. The whole ZIP is already bound.
        digest = hashlib.sha256(data).hexdigest()
        members.append(_Member(record, view, digest))
    return _Capture(payload, tuple(members), directories, hashlib.sha256(payload).hexdigest())


def _alias(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _pairs(left: _Capture, right: _Capture) -> tuple[_Pair, ...]:
    lnames = {m.name: m for m in left.members}
    rnames = {m.name: m for m in right.members}
    laliases = {_alias(m.name) for m in left.members}
    raliases = {_alias(m.name) for m in right.members}
    lrepeat = Counter(m.digest for m in left.members)
    rrepeat = Counter(m.digest for m in right.members)
    output: list[_Pair] = []
    for a in left.members:
        b = rnames.get(a.name)
        ar = a.view["status"] != "not_recognized" and lrepeat[a.digest] > 1
        br = b is not None and b.view["status"] != "not_recognized" and rrepeat[b.digest] > 1
        if b is None:
            state = "ambiguous_name_unmatched" if _alias(a.name) in raliases else "baseline_only"
        elif a.view["status"] == b.view["status"] == "not_recognized":
            state = "unrecognized_members"
        elif a.view["status"] != "current" or b.view["status"] != "current":
            state = "unusable_or_partial"
        elif a.signature != b.signature:
            state = "incompatible_formats"
        elif ar or br:
            state = "repeated_report_bytes"
        elif _ORDINAL.fullmatch(PurePosixPath(a.name).name):
            state = "opaque_ordinal_identity_unverified"
        else:
            state = "eligible"
        output.append(_Pair(a, b, state, ar, br))
    for b in right.members:
        if b.name in lnames:
            continue
        state = "ambiguous_name_unmatched" if _alias(b.name) in laliases else "candidate_only"
        output.append(_Pair(None, b, state, False, b.view["status"] != "not_recognized" and rrepeat[b.digest] > 1))
    return tuple(output)


def _private_member(member: Optional[_Member]) -> Optional[dict[str, Any]]:
    if member is None:
        return None
    return {"name": member.name, "slot": member.view["slot"], "signature": member.signature,
            "status": member.view["status"], "digest": member.digest}


def _build_plan(baseline: str, candidate: str, scope_confirmed: bool) -> _Plan:
    if type(scope_confirmed) is not bool:
        raise ArchivePlanError(CONFIRMATION_REQUIRED)
    try:
        if baseline == "-" or candidate == "-":
            raise ReportArchiveError(ARCHIVE_ERROR)
        left = read_selected_bytes(baseline, MAX_ARCHIVE_BYTES)
        right = read_selected_bytes(candidate, MAX_ARCHIVE_BYTES)
        if len(left) + len(right) > MAX_PAIR_ARCHIVE_BYTES:
            raise ArchivePlanError(PAIR_LIMIT_ERROR)
        lrecords, rrecords = _checked_records(left), _checked_records(right)
        if (len(lrecords) + len(rrecords) > MAX_PAIR_ENTRIES
                or sum(r.info.file_size for r in lrecords + rrecords) > MAX_PAIR_EXPANDED_BYTES):
            raise ArchivePlanError(PAIR_LIMIT_ERROR)
        before = _capture(left, lrecords)
        after = _capture(right, rrecords)
    except ArchivePlanError:
        raise
    except (ArtifactInputError, EvidenceIOError, ValueError, OSError, LookupError, OverflowError,
            RecursionError, struct.error, MemoryError, TypeError):
        raise ReportArchiveError(ARCHIVE_ERROR) from None
    rows = _pairs(before, after)
    internal = {
        "schema": SCHEMA, "scope_confirmed": scope_confirmed,
        "archives": [before.sha256, after.sha256],
        "pairs": [{"baseline": _private_member(p.baseline), "candidate": _private_member(p.candidate),
                   "state": p.state, "baseline_repeated": p.baseline_repeated,
                   "candidate_repeated": p.candidate_repeated} for p in rows],
    }
    token = hashlib.sha256(json.dumps(internal, ensure_ascii=True, sort_keys=True,
                                      separators=(",", ":")).encode("ascii")).hexdigest()
    return _Plan(before, after, rows, scope_confirmed, token)


def _safe_member(member: Optional[_Member]) -> Optional[dict[str, Any]]:
    if member is None:
        return None
    return {"slot": member.view["slot"], "format": member.view["format"],
            "signature": list(member.signature) if member.signature is not None else None,
            "report_status": member.view["status"]}


def _same_report_bytes(pair: _Pair) -> bool:
    a, b = pair.baseline, pair.candidate
    return (a is not None and b is not None and a.signature is not None
            and a.signature == b.signature and a.digest == b.digest)


def _safe_pair(pair: _Pair) -> dict[str, Any]:
    return {"baseline": _safe_member(pair.baseline), "candidate": _safe_member(pair.candidate),
            "same_relative_member_name": pair.baseline is not None and pair.candidate is not None,
            "same_report_bytes": _same_report_bytes(pair),
            "state": pair.state, "baseline_repeated_report_bytes": pair.baseline_repeated,
            "candidate_repeated_report_bytes": pair.candidate_repeated, "diagnostic": None}


def _counts(rows: list[dict[str, Any]]) -> dict[str, Any]:
    states = Counter(row["state"] for row in rows)
    return {"rows": len(rows), "by_state": dict(sorted(states.items())),
            "eligible_pairs": states["eligible"] + states["compared"] + states["compared_with_notes"] + states["diagnosis_unavailable"],
            "compared_pairs": states["compared"] + states["compared_with_notes"],
            "unresolved_rows": sum(n for state, n in states.items()
                                   if state not in {"eligible", "compared", "compared_with_notes", "unrecognized_members"})}


def _report(plan: _Plan, mode: str) -> dict[str, Any]:
    rows = [_safe_pair(p) for p in plan.pairs]
    return {"schema": SCHEMA, "mode": mode, "status": "", "advisory_only": True,
            "scope_confirmed_by_user": plan.scope_confirmed, "scope_verified": False,
            "whole_run_completeness": "unverified", "exact_archive_bytes_revalidated": False,
            "aggregated_across_members": False, "archive_bytes_identical": plan.baseline.sha256 == plan.candidate.sha256,
            "inventories": [{"side": side, "regular_members": len(capture.members), "directories": capture.directories}
                            for side, capture in (("baseline", plan.baseline), ("candidate", plan.candidate))],
            "plan_digest": None, "rows": rows, "counts": _counts(rows),
            "processing_error": False, "limitations": LIMITATIONS[:]}


def plan_archives(baseline: str, candidate: str, *, scope_confirmed: bool = False,
                  local_view: bool = False) -> dict[str, Any]:
    """Review exact saved report pairing; only explicit local view exposes token."""
    if type(local_view) is not bool:
        raise ArchivePlanError(CONFIRMATION_REQUIRED)
    plan = _build_plan(baseline, candidate, scope_confirmed)
    result = _report(plan, "plan")
    ready = result["counts"]["eligible_pairs"]
    if not ready:
        result["status"] = "nothing_to_compare"
    elif not scope_confirmed:
        result["status"] = "scope_confirmation_required"
    else:
        result["status"] = "plan_ready_with_unknown" if result["counts"]["unresolved_rows"] else "plan_ready"
        if local_view:
            result["plan_digest"] = plan.digest
    return result


def _exact_count(value: Any) -> Any:
    if type(value) is not int or value < 0 or value.bit_length() > 128:
        raise ValueError("unexpected aggregate count")
    return str(value) if value > MAX_SAFE_JSON_INTEGER else value


def _outcomes(original: dict[str, Any]) -> dict[str, int]:
    return {key: _number(original, key) for key in OUTCOMES}


def _junit_summary(original: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {key: _number(original, key, default=0 if key == "summary_mismatches" else None)
                              for key in JUNIT_KEYS}
    result["outcomes"] = _outcomes(original["outcomes"])
    if result["records"] != sum(result["outcomes"].values()):
        raise ValueError("unexpected aggregate totals")
    return result


def _project_comparison(pair: _Pair, raw: dict[str, Any]) -> dict[str, Any]:
    if pair.baseline is None or pair.candidate is None or pair.baseline.signature is None:
        raise ValueError("unexpected pair")
    sig = pair.baseline.signature
    signatures = [list(sig), list(sig)]
    if raw.get("status") != "compared" or raw.get("signatures") != signatures:
        raise ValueError("unexpected comparison result")
    a, b = pair.baseline.view["metrics"], pair.candidate.view["metrics"]
    metrics = raw["metrics"]
    reasons: list[str] = []
    if sig[0] == "junit":
        # Verify independent single-report totals against the trusted paired
        # result and expose only fixed aggregate keys (never testcase identities).
        before, after = _junit_summary(metrics["baseline"]), _junit_summary(metrics["candidate"])
        if before != a or after != b:
            raise ValueError("paired aggregate mismatch")
        changes = {key: _number(metrics["change_counts"], key) for key in _CHANGE_KEYS}
        presence: dict[str, Any] = {key: _number(metrics["presence"], key) for key in _PRESENCE_KEYS}
        presence["newly_absent_by_baseline_outcome"] = _outcomes(metrics["presence"]["newly_absent_by_baseline_outcome"])
        matched = _number(metrics, "matched_identities")
        if changes["ambiguous_identity"] or not matched:
            reasons.append("Some or all test identities could not be matched unambiguously.")
        if changes["baseline_only"] or changes["candidate_only"]:
            reasons.append("Recorded testcase identities changed; absence is not proof of deletion or skipped execution.")
        if changes["unknown_outcome"] or before["outcomes"]["unknown"] or after["outcomes"]["unknown"] or before["retry_marked_records"] or after["retry_marked_records"]:
            reasons.append("Unknown or retried outcomes need original test logs.")
        if before["suites_without_tests_count"] or after["suites_without_tests_count"]:
            reasons.append("One or both reports contain suites whose declared test totals cannot be checked.")
        if before["summary_mismatches"] or after["summary_mismatches"]:
            raise ValueError("partial test report unexpectedly paired")
        if changes["regression"] or changes["newly_skipped"] or after["outcomes"]["failure"] or after["outcomes"]["error"]:
            reasons.append("Review recorded failing, errored or newly skipped test records.")
        if raw.get("review_reasons") and not reasons:
            reasons.append("The trusted comparison reported a testcase scope or outcome concern.")
        projected = {"baseline": before, "candidate": after, "change_counts": changes,
                     "matched_identities": matched, "presence": presence}
        headline = (f"Test records: {before['records']} to {after['records']}; {changes['regression']} matched regression(s), "
                    f"{changes['recovered']} recovered, {changes['newly_skipped']} newly skipped.")
    else:
        expected_unit = "statements" if sig[0] == "go" else "lines"
        if metrics.get("unit") != expected_unit:
            raise ValueError("unexpected coverage unit")
        old, new = metrics["baseline"], metrics["candidate"]
        if not isinstance(old, list) or not isinstance(new, list) or len(old) != 2 or len(new) != 2:
            raise ValueError("unexpected coverage totals")
        baseline = [_exact_count(x) for x in old]
        candidate = [_exact_count(x) for x in new]
        if baseline != [a["covered"], a["measured"]] or candidate != [b["covered"], b["measured"]]:
            raise ValueError("paired aggregate mismatch")
        code = metrics["diagnosis_code"]
        if code not in _COVERAGE_CODES or type(metrics.get("scope_changed")) is not bool or type(metrics.get("branch_data_ignored")) is not bool:
            raise ValueError("unexpected coverage flags")
        projected = {"baseline": baseline, "candidate": candidate, "unit": a["unit"], "diagnosis_code": code,
                     "scope_changed": metrics["scope_changed"], "branch_data_ignored": metrics["branch_data_ignored"],
                     **{key: _number(metrics, key) for key in ("files_only_baseline", "files_only_candidate", "files_with_changed_counts")}}
        if metrics["scope_changed"]:
            reasons.append("Reported file-name scope differs; check source roots, measured files and CI shards.")
        if old[1] != new[1]:
            reasons.append("Measured counts differ; confirm comparable instrumentation and test selection.")
        if code == "unchanged" and projected["files_with_changed_counts"]:
            reasons.append(f"{projected['files_with_changed_counts']} file(s) in both reports have different covered, measured or "
                           "excluded counts although the percentage is equal; a gain in one file can hide a loss in another.")
        if metrics["branch_data_ignored"]:
            reasons.append("Branch coverage is not included in this summary.")
        if raw.get("review_reasons"):
            # Includes path normalization, disjoint names and producer notes;
            # never propagate free-form parser-derived strings.
            reasons.append("The trusted comparison reported consistency or scope notes; review the original reports locally.")
        if code in {"pct_up_no_more_covered", "pct_down_no_fewer_covered", "coverage_down"}:
            reasons.append("Review the exact covered and measured counts, not just the headline percentage.")
        headline = (f"Recorded {a['unit']}: {baseline[0]}/{baseline[1]} to {candidate[0]}/{candidate[1]}. "
                    + _COVERAGE_CODES[code])
    # Distinct ZIP bytes need not mean distinct report evidence: container
    # order, compression or unrelated members may change independently.
    if _same_report_bytes(pair):
        reasons.append("These selected report bytes are identical; no distinct execution is established.")
    return {"format": sig[0], "headline": headline, "metrics": projected, "review_reasons": reasons}


def _comparison(a: bytes, b: bytes, timeout: float) -> dict[str, Any]:
    """Use the existing trusted doctor's byte-framed comparison worker.

    Archive members are not physical files: no fake stat identity or path
    enters the worker. The fixed trusted module consumes two bounded buffers
    on stdin, with its Linux memory ceiling and the caller's wall timeout.
    No user-supplied argument is executed, no archive member is imported, and
    the child has no project environment or file destination.
    """
    frame = b"\x02" + struct.pack("!I", len(a)) + a + struct.pack("!I", len(b)) + b
    env = {"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" and "SystemRoot" in os.environ else {}
    try:
        child = subprocess.run([sys.executable, "-I", "-B", "-S", "-c", BOOT, str(ROOT)], cwd=ROOT,
                               input=frame, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               env=env, timeout=timeout, check=False)
        if child.returncode or len(child.stdout) > 128 * 1024:
            raise ValueError("bounded comparison unavailable")
        result = json.loads(child.stdout)
        if not isinstance(result, dict):
            raise ValueError("unexpected worker result")
        return result
    except (OSError, ValueError, subprocess.TimeoutExpired, UnicodeError):
        raise ValueError("bounded comparison unavailable") from None


def compare_archives(baseline: str, candidate: str, confirmation: str, *, scope_confirmed: bool = False) -> dict[str, Any]:
    """Rebuild the entire plan before any paired parse; never reopen archive paths."""
    if scope_confirmed is not True or not isinstance(confirmation, str) or not _CONFIRMATION.fullmatch(confirmation):
        raise ArchivePlanError(CONFIRMATION_REQUIRED)
    plan = _build_plan(baseline, candidate, scope_confirmed)
    if not hmac.compare_digest(confirmation, plan.digest):
        raise ArchivePlanError(PLAN_CHANGED)
    if not any(p.state == "eligible" for p in plan.pairs):
        raise ArchivePlanError(NO_PAIRS)
    result = _report(plan, "compare")
    result["exact_archive_bytes_revalidated"] = True
    deadline = time.monotonic() + MAX_ENGINE_SECONDS
    for pair, row in zip(plan.pairs, result["rows"]):
        if pair.state != "eligible":
            continue
        # Both complete compressed snapshots were validated before the token
        # check. Re-decompress only this selected pair from held snapshot bytes;
        # no names are passed as filesystem paths or used to pair ordinals.
        try:
            if time.monotonic() >= deadline:
                raise ValueError("bounded comparison budget exhausted")
            if pair.baseline is None or pair.candidate is None:
                raise ValueError("unexpected eligible pair")
            a = _zip_payload(plan.baseline.payload, pair.baseline.record)
            b = _zip_payload(plan.candidate.payload, pair.candidate.record)
            if hashlib.sha256(a).hexdigest() != pair.baseline.digest or hashlib.sha256(b).hexdigest() != pair.candidate.digest:
                raise ValueError("unexpected byte mismatch")
            remaining = deadline - time.monotonic()
            if remaining < 1:
                raise ValueError("bounded comparison budget exhausted")
            diagnostic = _project_comparison(pair, _comparison(a, b, min(MAX_PAIR_ENGINE_SECONDS, remaining)))
        except (ValueError, LookupError, OverflowError, RecursionError, expat.ExpatError, MemoryError, TypeError):
            row["state"] = "diagnosis_unavailable"
            result["processing_error"] = True
            continue
        row["diagnostic"] = diagnostic
        row["state"] = "compared_with_notes" if diagnostic["review_reasons"] else "compared"
    result["counts"] = _counts(result["rows"])
    if result["processing_error"] or result["counts"]["unresolved_rows"]:
        result["status"] = "evidence_incomplete"
    elif any(row["state"] == "compared_with_notes" for row in result["rows"]):
        result["status"] = "compared_selected_pairs_with_notes"
    else:
        result["status"] = "compared_selected_pairs"
    return result
