"""Experimental local, ordered saved-JUnit analytics (source checkout only).

The existing strict bounded JUnit byte adapter supplies identities and outcomes.
No reports, individual digests, project commands, tests or network are published
or executed. All trends concern distinct *contents*, not verified executions.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Any, Optional, Sequence, Union, cast
from xml.parsers import expat

from coverwhy_doctor import _junit
from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout, read_selected_bytes
from testhealth import Case, Identity, Report, ReportError, SCALE, STATUSES, Suite, _decimal

SCHEMA = "coverwhy-local-test-analytics-v1"
MAX_RUNS = 32
MAX_REPORT_BYTES = 4 * 1024 * 1024
MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_RECORDS = 30_000
MAX_IDENTITIES = 4_000
MAX_IDENTITY_CHARS = 8 * 1024 * 1024
MAX_ROWS = 100
DEFAULT_ROWS = 20
DISPLAY_CHARS = 160
DISPLAY_SUITE_DEPTH = 8
MIN_P95_SAMPLES = 20
MIN_HALF_SAMPLES = 3
ADVERSE = frozenset({"failure", "error"})
KNOWN = frozenset({"passed", *ADVERSE})
STATES = (*STATUSES, "retry", "ambiguous", "missing", "partial", "unavailable", "duplicate")
LIMITATIONS = [
    "The caller asserts ordered comparable project, collection and timing scope; no CI provenance, timestamps or independent executions are verified.",
    "Exact first-occurrence report bytes only contribute statistical evidence; byte differences do not prove independent runs.",
    "Records with absent, ambiguous, unavailable, partial, skipped, unknown or retry-marked outcomes do not become passed samples; no attempt inference or causal flakiness claim is made.",
    "An alternation candidate requires at least two adjacent pass/adverse changes in one uninterrupted known segment; not a future failure probability or proof of test flakiness. Code, settings and execution environment may change outcomes.",
    "Duration distributions describe positive single-record passing observations only. Suite durations pool test-record observations, not suite wall-clock time; no load or platform equivalence is inferred.",
    "No hidden test identity normalization or inferred suite/job mapping. Display labels may be shortened only after exact matching, and numbered identity slots are local to this export.",
    "Output contains local test and suite names and report-provided file strings; review before sharing. No source/test paths from report contents are opened.",
]


@dataclass(frozen=True)
class Observation:
    state: str
    duration: Optional[int] = None
    retry_outcome: Optional[str] = None


@dataclass
class RunEvidence:
    slot: int
    state: str
    issues: list[str] = field(default_factory=list)
    raw: Optional[dict[str, Any]] = None
    duplicate_of: Optional[int] = None
    observations: dict[Identity, Observation] = field(default_factory=dict, repr=False)
    # Private opt-in diagnostic context, never serialized or counted as
    # longitudinal evidence. Retained only for accepted bounded report slots.
    diagnostic_report: Optional[Report] = field(default=None, repr=False)

    def view(self) -> dict[str, Any]:
        return {"run": self.slot, "state": self.state, "duplicate_of": self.duplicate_of,
                "issues": self.issues, "recorded": self.raw}


def _raw_counts(report: Report, groups: dict[Identity, list[Case]]) -> dict[str, Any]:
    outcomes = Counter(c.status for c in report.cases)
    return {"records": len(report.cases), "outcomes": {s: outcomes[s] for s in STATUSES},
            "retry_marked_records": sum(c.retry_marked for c in report.cases),
            "unidentifiable_records": sum(not c.identifiable for c in report.cases),
            "duplicate_identity_groups": sum(len(g) > 1 for g in groups.values()),
            "suites_without_tests_count": report.suites_without_tests_count,
            "summary_mismatches": report.summary_mismatches}


def _read_runs(paths: Sequence[Union[str, Path]], *,
               retain_diagnostic_reports: bool = False,
               suite_hostname_is_project: bool = False) -> tuple[list[RunEvidence], set[Identity]]:
    rows: list[RunEvidence] = []
    registry: set[Identity] = set()
    seen: dict[bytes, RunEvidence] = {}
    input_bytes = total_records = identity_chars = 0
    resource_stop = False
    for slot, path in enumerate(paths, 1):
        if resource_stop or input_bytes >= MAX_INPUT_BYTES:
            rows.append(RunEvidence(slot, "unavailable", ["series_resource_limit"]))
            continue
        try:
            data = read_selected_bytes(path, min(MAX_REPORT_BYTES, MAX_INPUT_BYTES - input_bytes))
        except EvidenceIOError:
            rows.append(RunEvidence(slot, "unavailable", ["input_unavailable_or_byte_limit"]))
            continue
        input_bytes += len(data)
        digest = hashlib.sha256(data).digest()
        prior = seen.get(digest)
        if prior is not None:
            rows.append(RunEvidence(slot, "duplicate", ["same_report_bytes"], prior.raw, prior.slot))
            continue
        item = RunEvidence(slot, "unavailable")
        rows.append(item)
        seen[digest] = item
        try:
            # Parse the exact captured bytes once with the existing strict
            # identity/outcome reader. Relax counts solely to retain an
            # explicitly partial observation, never to infer a passing run.
            report = cast(Report, _junit(data, strict=False, include_count_details=retain_diagnostic_reports,
                                         suite_hostname_is_project=suite_hostname_is_project)
                          if retain_diagnostic_reports or suite_hostname_is_project else _junit(data, strict=False))
        except (ValueError, LookupError, OverflowError, RecursionError, expat.ExpatError) as error:
            item.issues.append("invalid_or_unsupported_report")
            if (suite_hostname_is_project and isinstance(error, ReportError)
                    and str(error).startswith("project-qualified comparison requires")):
                item.issues.append("suite_project_hostname_layout_unavailable")
            continue
        if total_records + len(report.cases) > MAX_RECORDS:
            item.issues.append("series_record_limit")
            resource_stop = True
            continue
        chars = sum(sum(len(n) + len(p) for _, n, p in c.identity[0]) +
                    sum(map(len, c.identity[1:])) for c in report.cases)
        if identity_chars + chars > MAX_IDENTITY_CHARS:
            item.issues.append("series_identity_size_limit")
            resource_stop = True
            continue
        groups: dict[Identity, list[Case]] = defaultdict(list)
        for case in report.cases:
            groups[case.identity].append(case)
        raw = _raw_counts(report, groups)
        incomplete = []
        if not report.cases:
            incomplete.append("no_testcase_records")
        if report.summary_mismatches:
            incomplete.append("declared_outcome_or_total_mismatch")
        if report.suites_without_tests_count:
            incomplete.append("suites_without_declared_test_count")
        # Incomplete suite/count evidence is shown but does not contribute to
        # any longitudinal sample or create a cross-report identity row.
        keys = {key for key, group in groups.items() if len(group) == 1 and group[0].identifiable} if not incomplete else set()
        if len(registry | keys) > MAX_IDENTITIES:
            item.issues.append("series_identity_count_limit")
            resource_stop = True
            continue
        total_records += len(report.cases)
        identity_chars += chars
        item.raw = raw
        if retain_diagnostic_reports:
            item.diagnostic_report = report
        item.issues.extend(incomplete)
        for present, issue in ((raw["retry_marked_records"], "retry_marked_records"),
                               (raw["unidentifiable_records"], "unidentifiable_records"),
                               (raw["duplicate_identity_groups"], "duplicate_identity_groups"),
                               (raw["outcomes"]["unknown"], "unknown_outcomes")):
            if present:
                item.issues.append(issue)
        if incomplete:
            item.state = "partial"
            continue
        item.state = "observed"
        registry.update(keys)
        for key, group in groups.items():
            if len(group) != 1 or not group[0].identifiable:
                item.observations[key] = Observation("ambiguous")
                continue
            case = group[0]
            if case.retry_marked:
                # Even an all-failed rerun group is one marked record, not
                # a definite ordinary single execution or several samples.
                item.observations[key] = Observation("retry", retry_outcome=case.status)
            else:
                item.observations[key] = Observation(case.status, case.duration)
    return rows, registry


def _nearest(values: list[int], per_cent: int) -> int:
    return values[(len(values) * per_cent + 99) // 100 - 1]


@dataclass(frozen=True)
class DurationWindow:
    """Internal exact integer timing observations, not a verified run."""
    positive: int
    low: Optional[int]
    p50: Optional[int]
    p95: Optional[int]
    high: Optional[int]


def _duration_window(positive: Sequence[int]) -> DurationWindow:
    values = sorted(positive)
    return DurationWindow(len(values), values[0] if values else None,
                          _nearest(values, 50) if values else None,
                          _nearest(values, 95) if len(values) >= MIN_P95_SAMPLES else None,
                          values[-1] if values else None)


def _distribution(positive: Sequence[int], zero: int, missing: int) -> dict[str, Any]:
    return _duration_window_view(_duration_window(positive), zero, missing)


def _duration_window_view(window: DurationWindow, zero: int, missing: int) -> dict[str, Any]:
    return {"positive_samples": window.positive, "zero_duration_passing_records": zero,
            "missing_duration_passing_records": missing,
            "minimum_seconds": _decimal(window.low) if window.low is not None else None,
            "p50_seconds": _decimal(window.p50) if window.p50 is not None else None,
            "p95_seconds": _decimal(window.p95) if window.p95 is not None else None,
            "p95_minimum_samples": MIN_P95_SAMPLES,
            "maximum_seconds": _decimal(window.high) if window.high is not None else None,
            "method": "nearest_rank_positive_passing_record_seconds"}


def _compare_duration_windows(a: DurationWindow, b: DurationWindow,
                              old_observed: int, new_observed: int) -> dict[str, Any]:
    """Shared exact timing rule; caller establishes same-project scope."""
    reason: dict[str, Any] = {"status": "inconclusive_evidence_gap", "p50_delta_seconds": None,
                             "p95_delta_seconds": None, "baseline_positive_samples": a.positive,
                             "candidate_positive_samples": b.positive}
    if a.positive != old_observed or b.positive != new_observed:
        return reason
    if min(a.positive, b.positive) < MIN_HALF_SAMPLES:
        reason["status"] = "insufficient_samples"
        return reason
    assert a.low is not None and a.high is not None and a.p50 is not None
    assert b.low is not None and b.high is not None and b.p50 is not None
    reason.update(status="no_separated_shift", p50_delta_seconds=_decimal(b.p50 - a.p50),
                  p95_delta_seconds=_decimal(b.p95 - a.p95) if a.p95 is not None and b.p95 is not None else None)
    if b.low > a.high and b.p50 - a.p50 >= SCALE // 10 and 2 * b.p50 >= 3 * a.p50:
        reason["status"] = "slower_candidate"
    elif b.high < a.low and a.p50 - b.p50 >= SCALE // 10 and 2 * a.p50 >= 3 * b.p50:
        reason["status"] = "faster_candidate"
    return reason


def _timing_trend(series: Sequence[Optional[int]]) -> dict[str, Any]:
    # Copies are removed before splitting. Other gaps (including a zero or
    # missing duration on a passing test) prevent a continuous timing claim.
    half = (len(series) + 1) // 2
    first = sorted(x for x in series[:half] if x is not None)
    last = sorted(x for x in series[half:] if x is not None)
    result: dict[str, Any] = {"status": "insufficient_samples", "early_samples": len(first), "late_samples": len(last),
                              "minimum_samples_per_half": MIN_HALF_SAMPLES,
                              "early_p50_seconds": None, "late_p50_seconds": None}
    if len(first) + len(last) != len(series):
        result["status"] = "inconclusive_evidence_gap"
        return result
    if min(len(first), len(last)) < MIN_HALF_SAMPLES:
        return result
    a, b = _nearest(first, 50), _nearest(last, 50)
    result.update(early_p50_seconds=_decimal(a), late_p50_seconds=_decimal(b), status="no_separated_shift")
    if min(last) > max(first) and b - a >= SCALE // 10 and 2 * b >= 3 * a:
        result["status"] = "slower_candidate"
    elif max(last) < min(first) and a - b >= SCALE // 10 and 2 * a >= 3 * b:
        result["status"] = "faster_candidate"
    return result


def _clip(value: str) -> str:
    return value[:DISPLAY_CHARS]


def _suite_label(suite: Suite) -> dict[str, Any]:
    return {"path": [{"kind": kind, "name": _clip(name), "package": _clip(package)}
                     for kind, name, package in suite[:DISPLAY_SUITE_DEPTH]],
            "omitted_segments": max(0, len(suite) - DISPLAY_SUITE_DEPTH),
            "display_truncated": len(suite) > DISPLAY_SUITE_DEPTH or
            any(len(n) > DISPLAY_CHARS or len(p) > DISPLAY_CHARS for _, n, p in suite),
            "grouping": "exact_reported_suite_path" if suite else "root_records_no_reported_suite"}


def _test_label(key: Identity) -> dict[str, Any]:
    suite, classname, file, name = key
    return {"suite": _suite_label(suite), "classname": _clip(classname), "file": _clip(file), "name": _clip(name),
            "display_truncated": bool(_suite_label(suite)["display_truncated"] or
                                      any(len(x) > DISPLAY_CHARS for x in (classname, file, name)))}


def _test_row(key: Identity, slot: int, suite_slot: int, runs: Sequence[RunEvidence]) -> tuple[dict[str, Any], list[int]]:
    counts: Counter[str] = Counter()
    retry_outcomes: Counter[str] = Counter()
    sequence: list[str] = []
    positive: list[int] = []
    timing_series: list[Optional[int]] = []
    zero = missing_time = flips = segment_flips = longest_segment_flips = 0
    previous: Optional[str] = None
    for run in runs:
        if run.state == "duplicate":
            counts["duplicate"] += 1
            sequence.append("duplicate")
            continue
        obs = (run.observations.get(key, Observation("missing")) if run.state == "observed"
               else Observation(run.state))
        state = obs.state
        counts[state] += 1
        sequence.append(f"retry:{obs.retry_outcome}" if state == "retry" else state)
        if state == "retry" and obs.retry_outcome is not None:
            retry_outcomes[obs.retry_outcome] += 1
        # Missing, skipped, partial, unknown and ambiguous records break
        # adjacency rather than joining observations across an evidence gap.
        if state in KNOWN:
            polarity = "passed" if state == "passed" else "adverse"
            if previous is not None and polarity != previous:
                flips += 1
                segment_flips += 1
                longest_segment_flips = max(longest_segment_flips, segment_flips)
            previous = polarity
        else:
            previous = None
            segment_flips = 0
        time_value = None
        if state == "passed":
            if obs.duration is None:
                missing_time += 1
            elif obs.duration == 0:
                zero += 1
            elif obs.duration > 0:
                time_value = obs.duration
                positive.append(time_value)
        timing_series.append(time_value)
    adverse = counts["failure"] + counts["error"]
    known = counts["passed"] + adverse
    # Include the numerator and denominator, not a rounded failure-rate ranking
    # or future failure probability.
    row = {"identity_slot": slot, "suite_slot": suite_slot, "display_identity": _test_label(key),
           "states_in_supplied_run_order": sequence, "state_counts": {s: counts[s] for s in STATES},
           "retry_marked_outcomes": {s: retry_outcomes[s] for s in STATUSES},
           "recorded_adverse_observations": adverse, "known_pass_or_adverse_observations": known,
           "adjacent_pass_adverse_changes": flips,
           "maximum_changes_in_uninterrupted_known_segment": longest_segment_flips,
           "recurrent_adverse_candidate": adverse >= 2,
           "alternation_candidate": longest_segment_flips >= 2,
           "duration_distribution": _distribution(positive, zero, missing_time),
           "duration_trend": _timing_trend(timing_series)}
    return row, positive


@dataclass
class SuiteAccumulator:
    identities: int = 0
    states: Counter[str] = field(default_factory=Counter)
    retry_outcomes: Counter[str] = field(default_factory=Counter)
    alternation_candidates: int = 0
    recurrent_adverse_candidates: int = 0
    slower_candidates: int = 0
    faster_candidates: int = 0
    positive: list[int] = field(default_factory=list)
    zero: int = 0
    missing_time: int = 0

    def add(self, row: dict[str, Any], positive: list[int]) -> None:
        self.identities += 1
        self.states.update(row["state_counts"])
        self.retry_outcomes.update(row["retry_marked_outcomes"])
        self.alternation_candidates += int(row["alternation_candidate"])
        self.recurrent_adverse_candidates += int(row["recurrent_adverse_candidate"])
        self.slower_candidates += int(row["duration_trend"]["status"] == "slower_candidate")
        self.faster_candidates += int(row["duration_trend"]["status"] == "faster_candidate")
        self.positive.extend(positive)
        self.zero += row["duration_distribution"]["zero_duration_passing_records"]
        self.missing_time += row["duration_distribution"]["missing_duration_passing_records"]

    def view(self, slot: int, key: Suite) -> dict[str, Any]:
        return {"suite_slot": slot, "display_suite": _suite_label(key), "distinct_test_identities": self.identities,
                # One state per identity and supplied slot, not counts of
                # records: missing, duplicate and unavailable slots are not
                # recorded executions.
                "test_identity_run_slot_counts": {s: self.states[s] for s in STATES},
                "retry_marked_outcomes": {s: self.retry_outcomes[s] for s in STATUSES},
                "alternation_candidates": self.alternation_candidates,
                "recurrent_adverse_candidates": self.recurrent_adverse_candidates,
                "slower_candidates": self.slower_candidates, "faster_candidates": self.faster_candidates,
                "pooled_passing_test_record_duration_distribution": _distribution(self.positive, self.zero, self.missing_time)}


def analyze(paths: Sequence[Union[str, Path]], *, same_scope: bool = False, limit: int = DEFAULT_ROWS) -> dict[str, Any]:
    if same_scope is not True or not 2 <= len(paths) <= MAX_RUNS or type(limit) is not int or not 1 <= limit <= MAX_ROWS:
        raise ValueError("explicit comparable scope, bounded report count and row limit required")
    runs, registry = _read_runs(paths)
    return _summarize(runs, registry, limit)


SHARD_SCHEMA = "coverwhy-local-test-shards-v1"


def analyze_shards(groups: Sequence[dict[str, Union[str, Path]]], *, expected_shards: Sequence[str],
                   same_scope: bool = False, limit: int = DEFAULT_ROWS) -> dict[str, Any]:
    """Analyze comparable runs oldest first, each mapping shard names to XML paths.

    Example: analyze_shards([{"a": old_a, "b": old_b}, {"b": new_b, "a": new_a}],
                            expected_shards=["a", "b"], same_scope=True).
    The declared shard list is fixed. Only disjoint partitions are supported.
    A missing or copied shard breaks the entire run's statistical sequence.
    The flattened input is subject to one shared set of bounded reader budgets.
    """
    if (same_scope is not True or not isinstance(groups, (tuple, list))
            or not 2 <= len(groups) <= MAX_RUNS or type(limit) is not int or not 1 <= limit <= MAX_ROWS
            or not isinstance(expected_shards, (tuple, list)) or not expected_shards
            or len(groups) * len(expected_shards) > MAX_RUNS
            or any(not isinstance(n, str) or not n.strip() or not n.isprintable() or len(n) > DISPLAY_CHARS
                   for n in expected_shards)
            or len(set(expected_shards)) != len(expected_shards)):
        raise ValueError("explicit comparable scope, distinct shard names and bounded series required")
    names = sorted(expected_shards)
    if any(not isinstance(g, dict) or len(g) > len(names) or not set(g).issubset(names)
           or any(not isinstance(p, (str, Path)) for p in g.values()) for g in groups):
        raise ValueError("each run must map declared shard names to paths")
    reports, _ = _read_runs([g[n] for g in groups for n in names if n in g])
    stream = iter(reports)
    runs = []
    registry: set[Identity] = set()
    details = []
    for index, group in enumerate(groups, 1):
        run = RunEvidence(index, "observed")
        runs.append(run)
        inventory = {}
        details.append(inventory)
        for name in names:
            if name not in group:
                inventory[name] = {"state": "missing"}
                run.issues.append("missing_shard")
                run.state = "partial"
                continue
            shard = next(stream)
            inventory[name] = shard.view()
            run.issues.extend(shard.issues)
            if shard.state != "observed":
                run.state = "partial"
            if run.observations.keys() & shard.observations.keys():
                run.issues.append("overlapping_shard_identities")
                run.state = "partial"
            run.observations.update(shard.observations)
        run.issues = sorted(set(run.issues))
        if run.state == "partial":
            run.observations.clear()
        else:
            registry.update(k for k, v in run.observations.items() if v.state != "ambiguous")
    result = _summarize(runs, registry, limit)
    result["schema"] = SHARD_SCHEMA
    result["expected_shards"] = names
    result["resource_limits"]["total_shard_slots"] = MAX_RUNS
    for row, inventory in zip(result["runs"], details):
        row["shards"] = inventory
    result["limits"].append("Shard run and duplicate_of numbers refer to present reports ordered by run then shard name. "
                            "Shard labels and grouping are caller assertions. Partial runs provide no trend samples.")
    return result


def _summarize(runs: Sequence[RunEvidence], registry: set[Identity], limit: int) -> dict[str, Any]:
    suites = {key: (i, SuiteAccumulator()) for i, key in enumerate(sorted({key[0] for key in registry}), 1)}
    tests: list[tuple[tuple[int, ...], dict[str, Any]]] = []
    summary = {"test_identities": len(registry), "suite_groups": len(suites), "alternation_candidates": 0,
               "recurrent_adverse_candidates": 0, "slower_candidates": 0, "faster_candidates": 0,
               "identities_with_missing_or_uncertain_evidence": 0}
    for slot, key in enumerate(sorted(registry), 1):
        suite_slot, suite = suites[key[0]]
        row, positive = _test_row(key, slot, suite_slot, runs)
        suite.add(row, positive)
        trend = row["duration_trend"]["status"]
        summary["alternation_candidates"] += int(row["alternation_candidate"])
        summary["recurrent_adverse_candidates"] += int(row["recurrent_adverse_candidate"])
        summary["slower_candidates"] += int(trend == "slower_candidate")
        summary["faster_candidates"] += int(trend == "faster_candidate")
        summary["identities_with_missing_or_uncertain_evidence"] += int(any(
            row["state_counts"][s] for s in ("missing", "unknown", "ambiguous", "retry", "partial", "unavailable")))
        # Stable prioritization, based on exact counts and integer duration,
        # never a rounded string or lossy displayed identity.
        values = sorted(positive)
        rank_time = _nearest(values, 95 if len(values) >= MIN_P95_SAMPLES else 50) if values else 0
        score = (-int(row["alternation_candidate"]), -int(trend == "slower_candidate"),
                 -row["recorded_adverse_observations"], -rank_time, slot)
        tests.append((score, row))
    tests.sort(key=lambda item: item[0])
    ordered_suites = sorted(suites.items(), key=lambda pair: (-pair[1][1].alternation_candidates,
                            -(pair[1][1].states["failure"] + pair[1][1].states["error"]), pair[1][0]))
    report_states = Counter(r.state for r in runs)
    if report_states["observed"] < 2:
        status = "insufficient_distinct_observed_reports"
    elif any(r.issues for r in runs) or summary["identities_with_missing_or_uncertain_evidence"]:
        status = "evidence_incomplete"
    else:
        status = "observations"
    return {"schema": SCHEMA, "advisory_only": True, "status": status, "caller_same_scope_asserted": True,
            "scope_verified": False, "independent_executions_verified": False, "whole_run_completeness": "unverified",
            "run_order": "caller_supplied_oldest_first_not_authenticated", "run_counts": {s: report_states[s] for s in
                ("observed", "partial", "unavailable", "duplicate")}, "runs": [r.view() for r in runs],
            "summary": summary, "tests": [row for _, row in tests[:limit]],
            "suites": [acc.view(slot, key) for key, (slot, acc) in ordered_suites[:limit]],
            "display_limit_per_table": limit, "omitted_test_rows": max(0, len(tests) - limit),
            "omitted_suite_rows": max(0, len(suites) - limit),
            "resource_limits": {"runs": MAX_RUNS, "bytes_per_report": MAX_REPORT_BYTES,
                                "series_input_bytes": MAX_INPUT_BYTES, "series_records": MAX_RECORDS,
                                "series_identities": MAX_IDENTITIES, "identity_characters": MAX_IDENTITY_CHARS,
                                "display_rows_per_table": MAX_ROWS}, "limits": LIMITATIONS[:]}


def render(report: dict[str, Any], *, show_shards: bool = False) -> str:
    counts, summary = report["run_counts"], report["summary"]
    lines = ["Local JUnit analytics (experimental, advisory only)", f"Status: {report['status']}",
             f"Report slots: {counts['observed']} observed, {counts['partial']} partial, {counts['unavailable']} unavailable, {counts['duplicate']} duplicate.",
             f"Exact test identities: {summary['test_identities']}; alternation candidates: {summary['alternation_candidates']}; recurrent adverse observations: {summary['recurrent_adverse_candidates']} identities.",
             f"Separated timing shifts: {summary['slower_candidates']} slower, {summary['faster_candidates']} faster candidate identities.",
             "Distinct report bytes do not prove independent executions; scope, completeness and causes are unverified."]
    if report["schema"] == SHARD_SCHEMA:
        lines.append("Parallel shards per run: " + str(len(report["expected_shards"])))
        for run in report["runs"]:
            if run["issues"]:
                lines.append(f"  Run {run['run']}: {run['state']} ({', '.join(run['issues'])})")
        if show_shards:
            lines.append("Declared shard slots (individual report states, not proof of execution):")
            for run in report["runs"]:
                for name, shard in run["shards"].items():
                    label = json.dumps(name, ensure_ascii=True)
                    lines.append(f"  Run {run['run']} shard {label}: {shard['state']}")
            lines.append("A partial group supplies no trend samples even if individual shard reports are observed.")
    for row in report["tests"]:
        label = json.dumps(row["display_identity"]["name"], ensure_ascii=True)
        dist = row["duration_distribution"]
        lines.append(f"  Test {row['identity_slot']} {label}: {row['recorded_adverse_observations']}/{row['known_pass_or_adverse_observations']} adverse/known; "
                     f"{row['adjacent_pass_adverse_changes']} adjacent changes; {dist['positive_samples']} positive passing times; "
                     f"p50 {dist['p50_seconds'] or 'n/a'} s, p95 {dist['p95_seconds'] or 'n/a'} s; {row['duration_trend']['status']}.")
    for row in report["suites"][:5]:
        names = [item["name"] or item["package"] for item in row["display_suite"]["path"]]
        label = json.dumps(" / ".join(names) if names else "(root records)", ensure_ascii=True)
        dist = row["pooled_passing_test_record_duration_distribution"]
        lines.append(f"  Suite {row['suite_slot']} {label}: {row['distinct_test_identities']} identities; "
                     f"{row['alternation_candidates']} alternation candidates; {dist['positive_samples']} pooled positive times.")
    if report["omitted_test_rows"] or report["omitted_suite_rows"]:
        lines.append(f"Display limited: {report['omitted_test_rows']} test and {report['omitted_suite_rows']} suite rows not shown; counts above include them.")
    lines.append("Use --json for run evidence, exact identity slots and per-suite summaries. Inspect missing or partial reports before interpreting trends.")
    return "\n".join(lines)


MAX_GROUP_MANIFEST_BYTES = 64 * 1024


def _group_manifest(path: Path) -> tuple[list[dict[str, Path]], list[str]]:
    """Read an explicit local JSON list of ordered shard maps."""
    def distinct_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate manifest field or shard name")
            result[key] = value
        return result
    value = json.loads(read_selected_bytes(path, MAX_GROUP_MANIFEST_BYTES),
                       object_pairs_hook=distinct_pairs)
    if (not isinstance(value, dict) or set(value) != {"expected_shards", "runs"}
            or not isinstance(value["expected_shards"], list)
            or not isinstance(value["runs"], list)):
        raise ValueError("expected explicit shard list and ordered runs")
    groups = []
    for group in value["runs"]:
        if not isinstance(group, dict) or any(not isinstance(p, str) or not p.strip() for p in group.values()):
            raise ValueError("each run must map shard names to explicit paths")
        groups.append({name: path.parent / p for name, p in group.items()})
    return groups, value["expected_shards"]


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("reports", nargs="*", help="explicit saved JUnit report paths, oldest first (2-32)")
    parser.add_argument("--group-manifest", type=Path, help="explicit JSON manifest of ordered runs and fixed expected shards")
    parser.add_argument("--same-scope", action="store_true", required=True,
                        help="assert the reports concern the same intended project, comparable collection and timing settings")
    parser.add_argument("--json", action="store_true", help="bounded local test/suite/run observations")
    parser.add_argument("--show-shards", action="store_true", help="show each declared shard state in grouped text output")
    parser.add_argument("--limit", type=int, default=DEFAULT_ROWS, help="max displayed test and suite rows (1-100)")
    args = parser.parse_args(argv)
    if args.show_shards and (args.group_manifest is None or args.json):
        parser.error("--show-shards requires grouped text output")
    try:
        if args.group_manifest is not None:
            if args.reports:
                parser.error("choose positional reports or --group-manifest, not both")
            groups, expected = _group_manifest(args.group_manifest)
            report = analyze_shards(groups, expected_shards=expected, same_scope=args.same_scope, limit=args.limit)
        else:
            report = analyze(args.reports, same_scope=args.same_scope, limit=args.limit)
    except (ValueError, RecursionError):
        parser.error("invalid comparable scope, report count/row limit or group manifest")
    rc = emit_stdout(json.dumps(report, ensure_ascii=True, sort_keys=True) if args.json else render(report, show_shards=args.show_shards))
    return 2 if rc or not report["run_counts"]["observed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
