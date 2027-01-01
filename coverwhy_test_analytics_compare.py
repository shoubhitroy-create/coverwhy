"""Compare two complete local test-analytics JSON windows (source-only preview).

Both ordered windows and matching execution scope are caller assertions. Saved
aggregate observations cannot establish provenance, disjoint executions, causal
flakiness, or statistical significance. No project commands or upload.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Optional, Sequence, Union

import coverwhy_test_analytics as source
from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout, read_selected_bytes
from testhealth import CONTROL, Identity, SCALE, STATUSES, Suite, _decimal

SCHEMA = "coverwhy-local-test-window-comparison-v1"
TRAJECTORY_SCHEMA = "coverwhy-local-test-window-comparison-trajectory-v1"
EXPORT_MAX_BYTES = 8 * 1024 * 1024
MAX_COUNT = 1_000_000
MAX_SECONDS = 10_000_000_000 * SCALE
TIME = re.compile(r"(?:0|[1-9][0-9]{0,10})(?:\.[0-9]{1,12})?\Z", re.ASCII)
RUN_STATES = ("observed", "partial", "unavailable", "duplicate")
IDENTITY_STATES = source.STATES
KNOWN = source.KNOWN
ADVERSE = source.ADVERSE
TOP_FIELDS = ("schema", "advisory_only", "status", "caller_same_scope_asserted", "scope_verified",
              "independent_executions_verified", "whole_run_completeness", "run_order", "run_counts", "runs",
              "summary", "tests", "suites", "display_limit_per_table", "omitted_test_rows", "omitted_suite_rows",
              "resource_limits", "limits")
SUMMARY_FIELDS = ("test_identities", "suite_groups", "alternation_candidates", "recurrent_adverse_candidates",
                  "slower_candidates", "faster_candidates", "identities_with_missing_or_uncertain_evidence")
UNAVAILABLE_ISSUES = {"input_unavailable_or_byte_limit", "invalid_or_unsupported_report", "series_resource_limit",
                      "series_record_limit", "series_identity_size_limit", "series_identity_count_limit"}
LIMITATIONS = [
    "Baseline then candidate windows, same intended scope and disjoint earlier/later input executions are caller assertions. The exports do not contain original report digests or verified timestamps, so overlap, provenance and independent executions cannot be independently established.",
    "Only complete unshortened exact displayed identities in both full export tables can match. Identities may still represent unrelated code/settings; local numbered slots are not cross-window identities.",
    "Missing, skipped, unknown, retry, ambiguous, partial, unavailable, zero or absent duration evidence is not a positive passing timing observation. Duplicate slots do not create new samples.",
    "Candidate slower/faster observations require a positive passing series across each observed window, at least three samples per window, nonoverlapping recorded duration ranges, at least a 50% and 0.1 second p50 shift. These are descriptive, not statistically significant changes or causal regressions.",
    "P95 deltas, when both sample thresholds are met, are descriptive only. The exported aggregate percentiles and duration bounds cannot be reconstructed from raw times by this adapter; XML and execution authenticity are not verified.",
    "One-sided identities are not proof of added/deleted tests. Counts describe identity or record observations as labeled, not real independent execution counts. Keep native CI gates.",
    "Local output contains report-provided names/file strings. No raw XML, source files, external services or project commands are accessed by this adapter.",
]


class WindowError(ValueError):
    """Fixed failure code: no untrusted text or paths in diagnostics."""

    def __init__(self, code: str = "invalid_or_ambiguous_export") -> None:
        super().__init__(code)
        self.code = code


def _check(condition: Any) -> None:
    if not condition:
        raise WindowError()


def _obj(value: Any, fields: Sequence[str]) -> dict[str, Any]:
    _check(type(value) is dict and set(value) == set(fields))
    return value


def _int(value: Any, maximum: int = MAX_COUNT) -> int:
    _check(type(value) is int and 0 <= value <= maximum)
    return value


def _bool(value: Any) -> bool:
    _check(type(value) is bool)
    return value


def _array(value: Any, maximum: int) -> list[Any]:
    _check(type(value) is list and len(value) <= maximum)
    return value


def _counts(value: Any, fields: Sequence[str], maximum: int = MAX_COUNT) -> dict[str, int]:
    row = _obj(value, fields)
    return {key: _int(row[key], maximum) for key in fields}


def _label(value: Any, *, required: bool = False) -> str:
    _check(type(value) is str and len(value) <= source.DISPLAY_CHARS and not CONTROL.search(value))
    _check(not required or bool(value.strip()))
    try:
        value.encode("utf-8")  # reject JSON-escaped lone surrogate codepoints
    except UnicodeError:
        raise WindowError() from None
    return value


def _positive_seconds(value: Any) -> Optional[int]:
    if value is None:
        return None
    _check(type(value) is str and TIME.fullmatch(value) is not None)
    whole, _, frac = value.partition(".")
    result = int(whole) * SCALE + int(frac.ljust(12, "0"))
    _check(0 < result <= MAX_SECONDS and _decimal(result) == value)
    return result


@dataclass(frozen=True)
class Distribution:
    positive: int
    zero: int
    missing: int
    low: Optional[int]
    p50: Optional[int]
    p95: Optional[int]
    high: Optional[int]


def _distribution(value: Any, passing: int) -> Distribution:
    d = _obj(value, ("positive_samples", "zero_duration_passing_records", "missing_duration_passing_records",
                     "minimum_seconds", "p50_seconds", "p95_seconds", "p95_minimum_samples", "maximum_seconds", "method"))
    n, z, m = (_int(d[k]) for k in ("positive_samples", "zero_duration_passing_records", "missing_duration_passing_records"))
    _check(n + z + m == passing and _int(d["p95_minimum_samples"]) == source.MIN_P95_SAMPLES and
           d["method"] == "nearest_rank_positive_passing_record_seconds")
    low, p50, p95, high = (_positive_seconds(d[k]) for k in ("minimum_seconds", "p50_seconds", "p95_seconds", "maximum_seconds"))
    if not n:
        _check(low is None and p50 is None and p95 is None and high is None)
    else:
        _check(low is not None and p50 is not None and high is not None)
        assert low is not None and p50 is not None and high is not None
        _check(low <= p50 <= high)
        if n == 1:
            _check(low == p50 == high)
        elif n == 2:
            _check(low == p50)
        if n < source.MIN_P95_SAMPLES:
            _check(p95 is None)
        else:
            _check(p95 is not None and p50 <= p95 <= high)
    return Distribution(n, z, m, low, p50, p95, high)


def _suite(value: Any) -> Suite:
    s = _obj(value, ("path", "omitted_segments", "display_truncated", "grouping"))
    if _bool(s["display_truncated"]) or _int(s["omitted_segments"]):
        raise WindowError("truncated_identity_evidence")
    path = _array(s["path"], source.DISPLAY_SUITE_DEPTH)
    _check(s["grouping"] == ("exact_reported_suite_path" if path else "root_records_no_reported_suite"))
    result = []
    for i, part in enumerate(path):
        p = _obj(part, ("kind", "name", "package"))
        kind = p["kind"]
        _check(kind == "testsuite" or (i == 0 and kind == "testsuites"))
        result.append((kind, _label(p["name"]), _label(p["package"])))
    return tuple(result)


def _identity(value: Any) -> Identity:
    d = _obj(value, ("suite", "classname", "file", "name", "display_truncated"))
    if _bool(d["display_truncated"]):
        raise WindowError("truncated_identity_evidence")
    classname, file, name = _label(d["classname"]), _label(d["file"]), _label(d["name"], required=True)
    _check(classname.strip() or file.strip())
    return _suite(d["suite"]), classname, file, name


def _recorded(value: Any) -> dict[str, Any]:
    d = _obj(value, ("records", "outcomes", "retry_marked_records", "unidentifiable_records",
                     "duplicate_identity_groups", "suites_without_tests_count", "summary_mismatches"))
    n = _int(d["records"], source.MAX_RECORDS)
    counts = _counts(d["outcomes"], STATUSES)
    _check(sum(counts.values()) == n)
    _int(d["retry_marked_records"], n)
    _int(d["unidentifiable_records"], n)
    _int(d["duplicate_identity_groups"], n // 2)
    _int(d["suites_without_tests_count"])
    _int(d["summary_mismatches"])
    return d


def _run_rows(value: Any, counts: Any) -> list[dict[str, Any]]:
    rows = _array(value, source.MAX_RUNS)
    _check(len(rows) >= 2)
    result: list[dict[str, Any]] = []
    observed: Counter[str] = Counter()
    total = 0
    for i, raw in enumerate(rows, 1):
        r = _obj(raw, ("run", "state", "duplicate_of", "issues", "recorded"))
        _check(_int(r["run"]) == i and r["state"] in RUN_STATES)
        state = r["state"]
        observed[state] += 1
        issues = _array(r["issues"], 8)
        _check(all(type(x) is str for x in issues) and len(issues) == len(set(issues)))
        data = r["recorded"]
        if state == "duplicate":
            earlier = _int(r["duplicate_of"], i - 1)
            _check(earlier > 0 and result[earlier - 1]["state"] != "duplicate" and
                   issues == ["same_report_bytes"] and data == result[earlier - 1]["recorded"])
            # Even equality to another row must not hide bool-as-int or
            # malformed shapes in the copy's own supplied raw counts.
            if data is not None:
                _recorded(data)
        else:
            _check(r["duplicate_of"] is None)
            if state == "unavailable":
                _check(data is None and len(issues) == 1 and issues[0] in UNAVAILABLE_ISSUES)
            else:
                d = _recorded(data)
                total += d["records"]
                expected = []
                if not d["records"]:
                    expected.append("no_testcase_records")
                if d["summary_mismatches"]:
                    expected.append("declared_outcome_or_total_mismatch")
                if d["suites_without_tests_count"]:
                    expected.append("suites_without_declared_test_count")
                _check(state == ("partial" if expected else "observed"))
                for yes, code in ((d["retry_marked_records"], "retry_marked_records"),
                                  (d["unidentifiable_records"], "unidentifiable_records"),
                                  (d["duplicate_identity_groups"], "duplicate_identity_groups"),
                                  (d["outcomes"]["unknown"], "unknown_outcomes")):
                    if yes:
                        expected.append(code)
                _check(issues == expected)
        result.append(r)
    _check(total <= source.MAX_RECORDS and _counts(counts, RUN_STATES) == {s: observed[s] for s in RUN_STATES})
    return result


@dataclass
class TestObservation:
    key: Identity
    raw: dict[str, Any]
    counts: dict[str, int]
    retries: dict[str, int]
    distribution: Distribution


@dataclass
class Window:
    raw: dict[str, Any]
    runs: list[dict[str, Any]]
    tests: dict[Identity, TestObservation]


def _validate_trend(value: Any, d: Distribution, distinct_slots: int) -> str:
    t = _obj(value, ("status", "early_samples", "late_samples", "minimum_samples_per_half",
                     "early_p50_seconds", "late_p50_seconds"))
    half = (distinct_slots + 1) // 2
    first, last = _int(t["early_samples"], half), _int(t["late_samples"], distinct_slots - half)
    _check(first + last == d.positive and _int(t["minimum_samples_per_half"]) == source.MIN_HALF_SAMPLES)
    a, b = _positive_seconds(t["early_p50_seconds"]), _positive_seconds(t["late_p50_seconds"])
    status = t["status"]
    if d.positive != distinct_slots:
        _check(status == "inconclusive_evidence_gap" and a is None and b is None)
    elif min(first, last) < source.MIN_HALF_SAMPLES:
        _check(status == "insufficient_samples" and a is None and b is None)
    else:
        _check(a is not None and b is not None and d.low is not None and d.high is not None)
        assert a is not None and b is not None and d.low is not None and d.high is not None
        _check(d.low <= a <= d.high and d.low <= b <= d.high and status in
               ("no_separated_shift", "slower_candidate", "faster_candidate"))
        if status == "slower_candidate":
            _check(b - a >= SCALE // 10 and 2 * b >= 3 * a)
        elif status == "faster_candidate":
            _check(a - b >= SCALE // 10 and 2 * a >= 3 * b)
        # Half-specific ranges are not in the original export. Validate the
        # threshold and sample structure without pretending to validate their
        # nonoverlap or reconstruct all the original measurements.
    return status


def _test_row(value: Any, runs: list[dict[str, Any]]) -> TestObservation:
    r = _obj(value, ("identity_slot", "suite_slot", "display_identity", "states_in_supplied_run_order", "state_counts",
                     "retry_marked_outcomes", "recorded_adverse_observations", "known_pass_or_adverse_observations",
                     "adjacent_pass_adverse_changes", "maximum_changes_in_uninterrupted_known_segment",
                     "recurrent_adverse_candidate", "alternation_candidate", "duration_distribution", "duration_trend"))
    key = _identity(r["display_identity"])
    _check(_int(r["identity_slot"], source.MAX_IDENTITIES) > 0 and _int(r["suite_slot"], source.MAX_IDENTITIES) > 0)
    seq = _array(r["states_in_supplied_run_order"], source.MAX_RUNS)
    _check(len(seq) == len(runs))
    counts: Counter[str] = Counter()
    retries: Counter[str] = Counter()
    previous: Optional[str] = None
    flips = segment = longest = 0
    for given, run in zip(seq, runs):
        _check(type(given) is str)
        if run["state"] != "observed":
            _check(given == run["state"])
            counts[given] += 1
            if given != "duplicate":
                previous = None
                segment = 0
            continue
        if given.startswith("retry:"):
            outcome = given.removeprefix("retry:")
            _check(outcome in STATUSES)
            retries[outcome] += 1
            state = "retry"
        else:
            _check(given in (*STATUSES, "ambiguous", "missing"))
            state = given
        counts[state] += 1
        if state in KNOWN:
            polarity = "passed" if state == "passed" else "adverse"
            if previous is not None and polarity != previous:
                flips += 1
                segment += 1
                longest = max(longest, segment)
            previous = polarity
        else:
            previous = None
            segment = 0
    projection = _counts(r["state_counts"], IDENTITY_STATES)
    retry_projection = _counts(r["retry_marked_outcomes"], STATUSES)
    _check(projection == {s: counts[s] for s in IDENTITY_STATES} and
           retry_projection == {s: retries[s] for s in STATUSES})
    adverse = counts["failure"] + counts["error"]
    _check(_int(r["recorded_adverse_observations"]) == adverse and
           _int(r["known_pass_or_adverse_observations"]) == adverse + counts["passed"] and
           _int(r["adjacent_pass_adverse_changes"]) == flips and
           _int(r["maximum_changes_in_uninterrupted_known_segment"]) == longest and
           _bool(r["recurrent_adverse_candidate"]) == (adverse >= 2) and
           _bool(r["alternation_candidate"]) == (longest >= 2))
    # The source builds identities only from at least one unambiguous record.
    _check(sum(counts[s] for s in (*STATUSES, "retry")) > 0)
    d = _distribution(r["duration_distribution"], counts["passed"])
    _validate_trend(r["duration_trend"], d, len(runs) - counts["duplicate"])
    return TestObservation(key, r, projection, retry_projection, d)


def _raw_crosscheck(rows: Sequence[TestObservation], runs: list[dict[str, Any]]) -> None:
    for i, run in enumerate(runs):
        if run["state"] != "observed":
            continue
        raw = run["recorded"]
        outcomes: Counter[str] = Counter()
        retry = ambiguous = 0
        for row in rows:
            state = row.raw["states_in_supplied_run_order"][i]
            if state.startswith("retry:"):
                outcomes[state.removeprefix("retry:")] += 1
                retry += 1
            elif state in STATUSES:
                outcomes[state] += 1
            elif state == "ambiguous":
                ambiguous += 1
        _check(all(outcomes[s] <= raw["outcomes"][s] for s in STATUSES) and
               retry <= raw["retry_marked_records"] and
               ambiguous <= raw["duplicate_identity_groups"] + raw["unidentifiable_records"])
        if not (raw["unidentifiable_records"] or raw["duplicate_identity_groups"]):
            _check(dict((s, outcomes[s]) for s in STATUSES) == raw["outcomes"] and retry == raw["retry_marked_records"])


def _suite_rows(value: Any, rows: Sequence[TestObservation]) -> None:
    groups: dict[Suite, list[TestObservation]] = defaultdict(list)
    for row in rows:
        groups[row.key[0]].append(row)
    seen: set[Suite] = set()
    slots: set[int] = set()
    for raw in _array(value, source.MAX_ROWS):
        s = _obj(raw, ("suite_slot", "display_suite", "distinct_test_identities", "test_identity_run_slot_counts",
                       "retry_marked_outcomes", "alternation_candidates", "recurrent_adverse_candidates",
                       "slower_candidates", "faster_candidates", "pooled_passing_test_record_duration_distribution"))
        key = _suite(s["display_suite"])
        slot = _int(s["suite_slot"], len(groups))
        _check(slot > 0 and key not in seen and slot not in slots and key in groups)
        seen.add(key)
        slots.add(slot)
        group = groups[key]
        _check(_int(s["distinct_test_identities"]) == len(group) and all(row.raw["suite_slot"] == slot for row in group))
        sums = {state: sum(r.counts[state] for r in group) for state in IDENTITY_STATES}
        retries = {state: sum(r.retries[state] for r in group) for state in STATUSES}
        _check(_counts(s["test_identity_run_slot_counts"], IDENTITY_STATES) == sums and
               _counts(s["retry_marked_outcomes"], STATUSES) == retries)
        for field, expected in (
            ("alternation_candidates", sum(r.raw["alternation_candidate"] for r in group)),
            ("recurrent_adverse_candidates", sum(r.raw["recurrent_adverse_candidate"] for r in group)),
            ("slower_candidates", sum(r.raw["duration_trend"]["status"] == "slower_candidate" for r in group)),
            ("faster_candidates", sum(r.raw["duration_trend"]["status"] == "faster_candidate" for r in group))):
            _check(_int(s[field]) == expected)
        dist = _distribution(s["pooled_passing_test_record_duration_distribution"], sums["passed"])
        _check(dist.positive == sum(r.distribution.positive for r in group) and
               dist.zero == sum(r.distribution.zero for r in group) and dist.missing == sum(r.distribution.missing for r in group))
        low = min((r.distribution.low for r in group if r.distribution.low is not None), default=None)
        high = max((r.distribution.high for r in group if r.distribution.high is not None), default=None)
        _check(dist.low == low and dist.high == high)
    _check(seen == set(groups))


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    _check(len(result) == len(pairs))
    return result


def _reject_constant(_value: str) -> Any:
    raise WindowError()


def load_window(path: Union[str, Path]) -> Window:
    try:
        data = read_selected_bytes(path, EXPORT_MAX_BYTES)
        raw = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_pairs,
                         parse_constant=_reject_constant, parse_float=_reject_constant)
        return _validate(raw)
    except EvidenceIOError:
        raise WindowError("input_unavailable_or_byte_limit") from None
    except WindowError:
        raise
    except (UnicodeError, ValueError, TypeError, OverflowError, RecursionError):
        raise WindowError() from None


def _validate(raw: Any) -> Window:
    d = _obj(raw, TOP_FIELDS)
    _check(d["schema"] == source.SCHEMA and _bool(d["advisory_only"]) and _bool(d["caller_same_scope_asserted"]) and
           not _bool(d["scope_verified"]) and not _bool(d["independent_executions_verified"]) and
           d["whole_run_completeness"] == "unverified" and d["run_order"] == "caller_supplied_oldest_first_not_authenticated")
    limits = {"runs": source.MAX_RUNS, "bytes_per_report": source.MAX_REPORT_BYTES,
              "series_input_bytes": source.MAX_INPUT_BYTES, "series_records": source.MAX_RECORDS,
              "series_identities": source.MAX_IDENTITIES, "identity_characters": source.MAX_IDENTITY_CHARS,
              "display_rows_per_table": source.MAX_ROWS}
    _check(_counts(d["resource_limits"], tuple(limits), source.MAX_INPUT_BYTES) == limits and d["limits"] == source.LIMITATIONS)
    limit = _int(d["display_limit_per_table"], source.MAX_ROWS)
    _check(limit > 0)
    runs = _run_rows(d["runs"], d["run_counts"])
    summary = _counts(d["summary"], SUMMARY_FIELDS)
    _check(summary["test_identities"] <= source.MAX_IDENTITIES and summary["suite_groups"] <= summary["test_identities"])
    tests = _array(d["tests"], limit)
    suites = _array(d["suites"], limit)
    omitted_tests, omitted_suites = _int(d["omitted_test_rows"]), _int(d["omitted_suite_rows"])
    _check(summary["test_identities"] == len(tests) + omitted_tests and summary["suite_groups"] == len(suites) + omitted_suites and
           len(tests) == min(summary["test_identities"], limit) and len(suites) == min(summary["suite_groups"], limit))
    if omitted_tests or omitted_suites:
        raise WindowError("truncated_cohort_evidence")
    rows = [_test_row(item, runs) for item in tests]
    by_key = {row.key: row for row in rows}
    slots = {row.raw["identity_slot"] for row in rows}
    _check(len(by_key) == len(rows) and slots == set(range(1, len(rows) + 1)))
    _raw_crosscheck(rows, runs)
    _suite_rows(suites, rows)
    expected = {"test_identities": len(rows), "suite_groups": len({r.key[0] for r in rows}),
                "alternation_candidates": sum(r.raw["alternation_candidate"] for r in rows),
                "recurrent_adverse_candidates": sum(r.raw["recurrent_adverse_candidate"] for r in rows),
                "slower_candidates": sum(r.raw["duration_trend"]["status"] == "slower_candidate" for r in rows),
                "faster_candidates": sum(r.raw["duration_trend"]["status"] == "faster_candidate" for r in rows),
                "identities_with_missing_or_uncertain_evidence": sum(any(r.counts[s] for s in
                    ("missing", "unknown", "ambiguous", "retry", "partial", "unavailable")) for r in rows)}
    _check(summary == expected)
    state = ("insufficient_distinct_observed_reports" if d["run_counts"]["observed"] < 2 else
             "evidence_incomplete" if any(r["issues"] for r in runs) or expected["identities_with_missing_or_uncertain_evidence"] else "observations")
    _check(d["status"] == state)
    return Window(d, runs, by_key)


def _window_view(w: Window) -> dict[str, Any]:
    return {"input_status": w.raw["status"], "run_counts": w.raw["run_counts"], "test_identities": len(w.tests),
            "suite_groups": w.raw["summary"]["suite_groups"],
            "run_slots": [{k: r[k] for k in ("run", "state", "duplicate_of", "issues")} for r in w.runs]}


def _observation_view(row: TestObservation) -> dict[str, Any]:
    return {"identity_slot_in_input": row.raw["identity_slot"], "known_adverse_records": row.raw["recorded_adverse_observations"],
            "known_pass_or_adverse_records": row.raw["known_pass_or_adverse_observations"],
            "state_counts": row.counts, "retry_marked_outcomes": row.retries,
            "duration_distribution": row.raw["duration_distribution"]}


def _timing(old: TestObservation, new: TestObservation, old_observed: int, new_observed: int) -> dict[str, Any]:
    a, b = old.distribution, new.distribution
    return source._compare_duration_windows(
        source.DurationWindow(a.positive, a.low, a.p50, a.p95, a.high),
        source.DurationWindow(b.positive, b.low, b.p50, b.p95, b.high),
        old_observed, new_observed)


def _same_observation_projection(a: Window, b: Window) -> bool:
    # Cosmetic export table limits, row ordering and input-local numeric
    # identity slots do not establish new observation evidence. No raw report
    # digests exist in these exports; this is a conservative equality guard.
    if a.runs != b.runs or a.tests.keys() != b.tests.keys():
        return False
    ignore = {"identity_slot", "suite_slot"}
    return all({k: v for k, v in a.tests[key].raw.items() if k not in ignore} ==
               {k: v for k, v in b.tests[key].raw.items() if k not in ignore} for key in a.tests)


def compare_windows(baseline: Window, candidate: Window, *, same_scope: bool = False,
                    disjoint_windows: bool = False, limit: int = source.DEFAULT_ROWS) -> dict[str, Any]:
    if same_scope is not True or disjoint_windows is not True or type(limit) is not int or not 1 <= limit <= source.MAX_ROWS:
        raise WindowError("scope_and_disjoint_ordered_windows_required")
    old, new = baseline.tests, candidate.tests
    common = sorted(set(old) & set(new))
    before_only, after_only = sorted(set(old) - set(new)), sorted(set(new) - set(old))
    a_runs, b_runs = baseline.raw["run_counts"], candidate.raw["run_counts"]
    blockers = []
    if _same_observation_projection(baseline, candidate):
        blockers.append("identical_export_projection")
    if any(r["partial"] or r["unavailable"] for r in (a_runs, b_runs)):
        blockers.append("partial_or_unavailable_report_slots")
    if min(a_runs["observed"], b_runs["observed"]) < 2:
        blockers.append("insufficient_distinct_observed_reports")
    if not common:
        blockers.append("no_exact_matched_test_identities")
    summary: dict[str, Any] = {"baseline_identities": len(old), "candidate_identities": len(new),
        "exact_matched_identities": len(common), "baseline_only_identities": len(before_only), "candidate_only_identities": len(after_only),
        "matched_timing_eligible_denominator": 0, "slower_candidates": 0, "faster_candidates": 0,
        "no_separated_shift": 0, "inconclusive_evidence_gap": 0, "insufficient_samples": 0,
        "not_compared_due_to_window_blockers": len(common) if blockers else 0,
        "matched_known_outcome_observations": {"baseline": {"adverse": 0, "known": 0}, "candidate": {"adverse": 0, "known": 0}}}
    rows = []
    if not blockers:
        for key in common:
            a, b = old[key], new[key]
            for side, row in (("baseline", a), ("candidate", b)):
                summary["matched_known_outcome_observations"][side]["adverse"] += row.raw["recorded_adverse_observations"]
                summary["matched_known_outcome_observations"][side]["known"] += row.raw["known_pass_or_adverse_observations"]
            timing = _timing(a, b, a_runs["observed"], b_runs["observed"])
            state = timing["status"]
            key_count = {"slower_candidate":"slower_candidates", "faster_candidate":"faster_candidates"}.get(state, state)
            summary[key_count] += 1
            if state in ("slower_candidate", "faster_candidate", "no_separated_shift"):
                summary["matched_timing_eligible_denominator"] += 1
            rows.append({"identity": a.raw["display_identity"], "baseline": _observation_view(a),
                         "candidate": _observation_view(b), "timing": timing})
    else:
        # No outcome comparison is presented as observed when a whole window
        # has unavailable evidence. Null distinguishes unavailable from zero.
        summary["matched_known_outcome_observations"] = None
    order = {"slower_candidate": 0, "faster_candidate": 1, "inconclusive_evidence_gap": 2, "insufficient_samples": 3, "no_separated_shift": 4}
    rows.sort(key=lambda r: order[r["timing"]["status"]])
    eligible = summary["matched_timing_eligible_denominator"]
    if blockers:
        status = "window_comparison_blocked"
    elif not eligible:
        status = "timing_evidence_unavailable"
    elif eligible != len(common) or before_only or after_only or a_runs["duplicate"] or b_runs["duplicate"]:
        status = "observed_comparison_with_exclusions"
    else:
        status = "observed_window_comparison"
    unmatched = ([{"cohort": "baseline_only", "identity": old[key].raw["display_identity"], "observations": _observation_view(old[key])} for key in before_only] +
                 [{"cohort": "candidate_only", "identity": new[key].raw["display_identity"], "observations": _observation_view(new[key])} for key in after_only]) if not blockers else []
    return {"schema": SCHEMA, "advisory_only": True, "status": status, "caller_same_scope_asserted": True,
            "caller_disjoint_windows_asserted": True, "scope_and_window_order_verified": False,
            "independent_executions_verified": False, "whole_run_completeness": "unverified",
            "baseline": _window_view(baseline), "candidate": _window_view(candidate), "blockers": blockers,
            "summary": summary, "matched_tests": rows[:limit], "one_sided_tests": unmatched[:limit],
            "omitted_matched_rows": max(0, len(rows) - limit), "omitted_one_sided_rows": max(0, len(unmatched) - limit),
            "limits": LIMITATIONS[:]}


def with_outcome_trajectory(report: dict[str, Any], baseline: Window, candidate: Window) -> dict[str, Any]:
    """Project validated ordered observations without carrying explicit file labels.

    Only existing matched/one-sided rows receive trajectories. A blocked
    comparison still withholds all rows. Exact identity matching and ordering
    precede redaction, then a comparison-local number distinguishes otherwise
    identical displayed labels. No sequence is inferred for an absent identity.
    """
    result = dict(report, schema=TRAJECTORY_SCHEMA)
    # This helper is called only with the comparator's own result and validated
    # windows, never a detached or externally supplied comparison JSON.
    keys = sorted(set(baseline.tests) | set(candidate.tests))
    slots = {key: number for number, key in enumerate(keys, 1)}

    def observation(row: dict[str, Any], window: Window, key: Identity) -> dict[str, Any]:
        return dict(row, states_in_supplied_run_order=list(window.tests[key].raw["states_in_supplied_run_order"]))

    def display(row: dict[str, Any], key: Identity) -> dict[str, Any]:
        # Names/class/suite may themselves contain report-provided sensitive
        # strings. The omission is only of the explicit file label, not a claim
        # that the result is anonymous or safe to publish.
        identity = {k: v for k, v in row["identity"].items() if k != "file"}
        return dict(row, identity=identity, comparison_identity_slot=slots[key])

    matched = []
    for row in report["matched_tests"]:
        key = _identity(row["identity"])
        matched.append(dict(display(row, key), baseline=observation(row["baseline"], baseline, key),
                            candidate=observation(row["candidate"], candidate, key)))
    unmatched = []
    for row in report["one_sided_tests"]:
        key = _identity(row["identity"])
        window = baseline if row["cohort"] == "baseline_only" else candidate
        unmatched.append(dict(display(row, key), observations=observation(row["observations"], window, key)))
    result.update(matched_tests=matched, one_sided_tests=unmatched, limits=[*report["limits"],
        "Ordered outcome trajectories copy validated per-identity slot states; no individual duration, time ordering, retry execution count or causal flakiness is inferred.",
        "Explicit file labels are omitted after exact matching; comparison identity slots are local to this output, not persistent identifiers. Other report-provided names may still contain sensitive strings."])
    return result


def render(report: dict[str, Any]) -> str:
    lines = ["Local test-window comparison (source-only advisory)", f"Status: {report['status']}"]
    if "summary" not in report:
        lines.append(f"{report['input']}: {report['reason']}")
        return "\n".join(lines)
    s = report["summary"]
    lines.extend([f"Exact matched identities: {s['exact_matched_identities']}; baseline-only: {s['baseline_only_identities']}; candidate-only: {s['candidate_only_identities']}.",
                  f"Eligible matched timing denominator: {s['matched_timing_eligible_denominator']}; slower candidates: {s['slower_candidates']}; faster candidates: {s['faster_candidates']}.",
                  f"Excluded matched identities: gap {s['inconclusive_evidence_gap']}, sparse {s['insufficient_samples']}, blocked windows {s['not_compared_due_to_window_blockers']}."])
    if report["blockers"]:
        lines.append("Window blockers: " + ", ".join(report["blockers"]))
    for row in report["matched_tests"]:
        name = json.dumps(row["identity"]["name"], ensure_ascii=True)
        t = row["timing"]
        lines.append(f"  {name}: {t['status']}; baseline/candidate positive samples {t['baseline_positive_samples']}/{t['candidate_positive_samples']}; p50 delta {t['p50_delta_seconds'] if t['p50_delta_seconds'] is not None else 'n/a'} s.")
    if report["omitted_matched_rows"] or report["omitted_one_sided_rows"]:
        lines.append("Display rows are limited; summary counts retain all exact cohorts.")
    lines.append("Use --json for matched and one-sided observation counts. Scope, disjoint runs, time order, causal or statistically significant changes are not verified.")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("baseline", help="explicit earlier test analytics JSON export")
    parser.add_argument("candidate", help="explicit later test analytics JSON export")
    parser.add_argument("--same-scope", action="store_true", required=True, help="assert comparable project/collection/timing settings")
    parser.add_argument("--disjoint-windows", action="store_true", required=True, help="assert ordered earlier/later windows contain distinct nonoverlapping selected executions")
    parser.add_argument("--limit", type=int, default=source.DEFAULT_ROWS, help="max displayed rows per cohort (1-100)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--outcome-trajectory", action="store_true",
                        help="versioned JSON with exact ordered outcome slots and explicit file labels omitted")
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= source.MAX_ROWS:
        parser.error("invalid row limit")
    if args.outcome_trajectory and not args.json:
        parser.error("outcome trajectory requires --json")
    role = "baseline"
    try:
        before = load_window(args.baseline)
        role = "candidate"
        after = load_window(args.candidate)
        role = "comparison"
        report = compare_windows(before, after, same_scope=args.same_scope, disjoint_windows=args.disjoint_windows, limit=args.limit)
        if args.outcome_trajectory:
            report = with_outcome_trajectory(report, before, after)
    except WindowError as error:
        report = {"schema": TRAJECTORY_SCHEMA if args.outcome_trajectory else SCHEMA,
                  "advisory_only": True, "status": "input_rejected", "reason": error.code,
                  "input": role, "comparison": None}
    rc = emit_stdout(json.dumps(report, ensure_ascii=True, sort_keys=True) if args.json else render(report))
    return 2 if rc or report["status"] in ("input_rejected", "window_comparison_blocked", "timing_evidence_unavailable") else 0


if __name__ == "__main__":
    raise SystemExit(main())
