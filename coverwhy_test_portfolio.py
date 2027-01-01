"""Local, project-scoped JUnit portfolio observations (experimental preview).

The caller declares each project and asserts comparable settings within its
ordered series. Project identities are never joined across project labels.
No network requests, original test execution, or hosted analytics.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
import json
from pathlib import Path
from typing import Any, Optional, Sequence, Union

import coverwhy_test_analytics as analytics
import testhealth
from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout, read_selected_bytes

SCHEMA = "coverwhy-local-test-portfolio-v1"
OUTCOME_REVIEW_SCHEMA = "coverwhy-local-test-portfolio-outcome-review-v1"
PARTIAL_REVIEW_SCHEMA = "coverwhy-local-test-portfolio-partial-review-v1"
OUTCOME_AND_PARTIAL_SCHEMA = "coverwhy-local-test-portfolio-outcome-and-partial-review-v1"
PARTIAL_REVIEW_ROWS = 20
PARTIAL_REVIEW_LIMITS = [
    "A partial-record comparison is an observed-only review of listed testcase identities, not a complete run or an individual subtest comparison. Every pair stays inconclusive; no quality gate is computed.",
    "Only physically adjacent supplied slots with at least one partial report are reviewed. Unavailable or copied slots and retry-marked records block the pair; no missing or repeated execution is inferred.",
    "Identity groups are matched exactly within the project by the existing test-health comparator. Ambiguous, unknown and one-sided records remain observations, not inferred test additions or deletions.",
    "Declared-count examples refer to individual containers and cannot be summed; nested containers may overlap. Timing and full-run outcomes are deliberately withheld from this section.",
    "This optional section does not contribute any samples or identities to portfolio totals, timing, recurrence or repeated outcome review. Detail rows are bounded; change counts cover all listed records compared.",
]
MAX_PROJECTS = 8
MAX_SLOTS = 32
MAX_MANIFEST_BYTES = 64 * 1024
OUTCOME_REVIEW_MIN_KNOWN = 4
OUTCOME_REVIEW_MIN_EACH_POLARITY = 2
OUTCOME_REVIEW_MIN_CHANGES = 2
OUTCOME_REVIEW_ROWS = 20
OUTCOME_REVIEW_DISPOSITIONS = (
    "insufficient_known_samples", "only_one_known_polarity",
    "mixed_without_repeated_pattern", "repeated_outcome_change_candidate",
)
OUTCOME_REVIEW_COUNTS = ("scoped_identities", "matched_known_identities_at_least_two",
                         "minimum_known_sample_identities", "mixed_known_outcome_identities",
                         "mixed_with_insufficient_samples", "identities_with_uncertain_slots")
OUTCOME_REVIEW_LIMITS = [
    "The outcome review is descriptive. A repeated-outcome-change candidate is not confirmed flaky; different code or settings can change outcomes.",
    "A candidate requires one uninterrupted sequence with at least four distinct known records, at least two passes, two adverse outcomes and two changes between pass/adverse.",
    "Missing, partial, unavailable, skipped, unknown, ambiguous and retry-marked states break the sequence. Exact copied reports add no sample; they are skipped.",
    "All counts include every project-scoped identity. Detail rows are bounded and only show mixed known outcome identities, ordered with candidates first. No cross-project identity matching.",
]
RUN_STATES = ("observed", "partial", "unavailable", "duplicate")
UNCERTAIN_STATES = ("missing", "partial", "unavailable", "unknown", "ambiguous", "retry")
TIMING_STATES = ("slower_candidate", "faster_candidate", "no_separated_shift",
                 "inconclusive_evidence_gap", "insufficient_samples")
TIMING_SAMPLE_FIELDS = ("positive_samples", "zero_duration_passing_records",
                        "missing_duration_passing_records")
LIMITS = [
    "Each project label and within-project ordered comparable scope is a caller assertion; no repository, CI run, provenance, execution independence or completeness is verified.",
    "Matching and byte-copy exclusion are within each declared project only. Counts summed across projects are project-labeled observations, not proven distinct executions.",
    "Report slots explicitly not supplied and unread/unavailable reports are unavailable, a partial report supplies no observations, and a missing identity means it was absent from an observed report rather than proven deleted.",
    "Identity slot counts are not test execution counts. Missing, partial, unavailable, skipped, unknown, ambiguous, retry and duplicate states are kept separate from known pass/adverse observations.",
    "Per-project timing distributions pool positive passing testcase-record samples within that project's asserted scope, not suite wall-clock times. Portfolio totals sum only sample counts; no percentile or timing trend is inferred across projects.",
    "Alternation, recurrent adverse, timing shift counts and adverse/known numerators and denominators are descriptive evidence, not causal flakiness, future probabilities or statistically significant comparisons.",
    "This report provides no release or CI quality gate. Native test exit status and complete comparable evidence remain necessary.",
]


@dataclass(frozen=True)
class ProjectSeries:
    project: str
    reports: Sequence[Optional[Union[str, Path]]]
    suite_hostname_is_project: bool = False


def _validate_projects(projects: Sequence[ProjectSeries], same_scope: bool) -> None:
    if same_scope is not True or not isinstance(projects, (list, tuple)) or not 1 <= len(projects) <= MAX_PROJECTS:
        raise ValueError("explicit per-project comparable scope and bounded project list required")
    names = set()
    total = 0
    for series in projects:
        if (not isinstance(series, ProjectSeries) or not isinstance(series.project, str)
                or not series.project.strip() or not series.project.isprintable()
                or len(series.project) > analytics.DISPLAY_CHARS or series.project in names
                or type(series.suite_hostname_is_project) is not bool
                or not isinstance(series.reports, (list, tuple)) or not 2 <= len(series.reports) <= analytics.MAX_RUNS
                or any(p is not None and (not isinstance(p, (str, Path)) or not str(p).strip())
                       for p in series.reports)):
            raise ValueError("each distinct named project requires two or more explicit ordered report slots")
        names.add(series.project)
        total += len(series.reports)
    if total > MAX_SLOTS:
        raise ValueError("portfolio report-slot limit exceeded")


def _project_runs(series: ProjectSeries, *, retain_diagnostic_reports: bool = False):
    # Delegate parsing and exact report/identity semantics to the existing
    # single-project engine. Restore explicit missing slots before computing
    # transitions, and translate copy references to their original positions.
    present = [(i, path) for i, path in enumerate(series.reports, 1) if path is not None]
    paths = [path for _, path in present]
    runs, registry = (analytics._read_runs(paths, retain_diagnostic_reports=retain_diagnostic_reports,
                                           suite_hostname_is_project=series.suite_hostname_is_project)
                      if retain_diagnostic_reports or series.suite_hostname_is_project else analytics._read_runs(paths))
    positions = [slot for slot, _ in present]
    lookup = {}
    for (slot, _), run in zip(present, runs):
        duplicate_of = positions[run.duplicate_of - 1] if run.duplicate_of is not None else None
        lookup[slot] = replace(run, slot=slot, duplicate_of=duplicate_of)
    full = [lookup[i] if i in lookup else analytics.RunEvidence(i, "unavailable", ["report_not_supplied"])
            for i in range(1, len(series.reports) + 1)]
    return full, registry


def _outcome_change_row(row: dict[str, Any]) -> dict[str, Any]:
    states = row["state_counts"]
    passed = states["passed"]
    adverse = states["failure"] + states["error"]
    known = passed + adverse
    mixed = bool(passed and adverse)

    # Segment boundaries come from the existing exact per-identity slot
    # trajectory, not a compacted list of outcomes spanning evidence gaps.
    segments = []
    current = []
    for slot, state in enumerate(row["states_in_supplied_run_order"], 1):
        if state == "duplicate":
            continue
        if state in analytics.KNOWN:
            current.append((slot, state))
        else:
            if current:
                segments.append(current)
            current = []
    if current:
        segments.append(current)

    qualifying = []
    for segment in segments:
        p = sum(state == "passed" for _, state in segment)
        a = len(segment) - p
        changes = sum((left == "passed") != (right == "passed")
                      for (_, left), (_, right) in zip(segment, segment[1:]))
        if (len(segment) >= OUTCOME_REVIEW_MIN_KNOWN and
                min(p, a) >= OUTCOME_REVIEW_MIN_EACH_POLARITY and
                changes >= OUTCOME_REVIEW_MIN_CHANGES):
            qualifying.append({"first_slot": segment[0][0], "last_slot": segment[-1][0],
                               "known": len(segment), "passed": p, "adverse": a,
                               "adjacent_polarity_changes": changes})
    witness = max(qualifying, key=lambda item: (item["adjacent_polarity_changes"],
                                                item["known"], -item["first_slot"])) if qualifying else None
    if known < OUTCOME_REVIEW_MIN_KNOWN:
        disposition = "insufficient_known_samples"
    elif not mixed:
        disposition = "only_one_known_polarity"
    elif witness is None:
        disposition = "mixed_without_repeated_pattern"
    else:
        disposition = "repeated_outcome_change_candidate"
    return {"identity_slot": row["identity_slot"], "display_identity": row["display_identity"],
            "disposition": disposition, "mixed_known_outcomes_observed": mixed,
            "known_outcomes": {"passed": passed, "adverse": adverse, "known": known},
            "identity_run_slot_counts": states,
            "states_in_supplied_run_order": row["states_in_supplied_run_order"],
            "longest_known_segment_samples": max((len(segment) for segment in segments), default=0),
            "qualifying_known_segment": witness}


def _partial_counts(report: testhealth.Report) -> dict[str, Any]:
    summary = testhealth._report_json(report, include_count_details=True)
    # These are observed records only; don't expose the comparator's generic
    # executed-record label as if the run or each subtest had been verified.
    return {key: value for key, value in summary.items() if key != "executed_records"}


def _partial_change_detail(change: dict[str, Any], slot: int) -> dict[str, Any]:
    identity = change["identity"]
    key = (tuple((x["kind"], x["name"], x["package"]) for x in identity["suite"]),
           identity["classname"] or "", identity["file"] or "", identity["name"])
    result = {"detail_slot": slot, "display_identity": analytics._test_label(key), "category": change["category"]}
    if change["category"] == "ambiguous_identity":
        result.update(before_record_count=len(change["base_records"]), after_record_count=len(change["head_records"]))
    else:
        result.update(before_reported_outcome=change["base"]["status"] if change["base"] else None,
                      after_reported_outcome=change["head"]["status"] if change["head"] else None)
    return result


def _partial_record_review(runs: Sequence[analytics.RunEvidence]) -> dict[str, Any]:
    slots = [{"slot": run.slot, "observed_record_counts": _partial_counts(run.diagnostic_report)}
             for run in runs if run.state == "partial" and run.diagnostic_report is not None]
    pairs = []
    for a, b in zip(runs, runs[1:]):
        if "partial" not in (a.state, b.state):
            continue
        item: dict[str, Any] = {"before_slot": a.slot, "after_slot": b.slot,
                                "before_state": a.state, "after_state": b.state,
                                "gate_status": "inconclusive", "comparison": None}
        if a.diagnostic_report is None or b.diagnostic_report is None:
            item.update(status="not_compared", reason="adjacent_report_unavailable_or_duplicate")
        elif any(r.raw and r.raw["retry_marked_records"] for r in (a, b)):
            item.update(status="not_compared", reason="retry_marked_records_present")
        else:
            observed = testhealth.compare_reports(a.diagnostic_report, b.diagnostic_report, comparable=True,
                                                  explain_count_mismatch=True)
            changes = list(enumerate(observed["changes"], 1))
            priority = {"regression": 0, "newly_skipped": 1, "failure_kind_changed": 2,
                        "recovered": 3, "persistent_failure": 4, "ambiguous_identity": 5,
                        "unknown_outcome": 6, "resumed": 7, "baseline_only": 8, "candidate_only": 9}
            changes.sort(key=lambda item: (priority.get(item[1]["category"], 10), item[0]))
            item.update(status="observed_only_inconclusive", comparison={
                "matched_unambiguous_record_identities": observed["scope"]["matched_identities"],
                "change_counts": observed["change_counts"],
                "gate_uncertainty": ["at least one selected report is partial; observed records only",
                                     *observed["scope"]["gate_uncertainty"]],
                "before_observed_record_counts": _partial_counts(a.diagnostic_report),
                "after_observed_record_counts": _partial_counts(b.diagnostic_report),
                "changed_record_details": [_partial_change_detail(change, slot)
                                           for slot, change in changes[:PARTIAL_REVIEW_ROWS]],
                "omitted_changed_record_details": max(0, len(changes) - PARTIAL_REVIEW_ROWS),
            })
        pairs.append(item)
    return {"partial_slots": slots, "adjacent_pairs": pairs,
            "detail_rows_per_pair": PARTIAL_REVIEW_ROWS, "eligible_aggregate_samples_contributed": 0}


def _project_view(series: ProjectSeries, *, outcome_review: bool = False,
                  partial_review: bool = False) -> dict[str, Any]:
    runs, registry = _project_runs(series, retain_diagnostic_reports=partial_review)
    accumulator = analytics.SuiteAccumulator()
    timing = Counter()
    uncertain_identities = 0
    review_counts: Counter[str] = Counter()
    dispositions: Counter[str] = Counter()
    mixed_rows = []
    for slot, key in enumerate(sorted(registry), 1):
        row, positive = analytics._test_row(key, slot, 1, runs)
        accumulator.add(row, positive)
        timing[row["duration_trend"]["status"]] += 1
        uncertain = any(row["state_counts"][state] for state in UNCERTAIN_STATES)
        uncertain_identities += int(uncertain)
        if outcome_review:
            review = _outcome_change_row(row)
            known = review["known_outcomes"]["known"]
            mixed = review["mixed_known_outcomes_observed"]
            review_counts["scoped_identities"] += 1
            review_counts["matched_known_identities_at_least_two"] += int(known >= 2)
            review_counts["minimum_known_sample_identities"] += int(known >= OUTCOME_REVIEW_MIN_KNOWN)
            review_counts["mixed_known_outcome_identities"] += int(mixed)
            review_counts["mixed_with_insufficient_samples"] += int(mixed and known < OUTCOME_REVIEW_MIN_KNOWN)
            review_counts["identities_with_uncertain_slots"] += int(uncertain)
            dispositions[review["disposition"]] += 1
            if mixed:
                mixed_rows.append(review)
    counts = Counter(run.state for run in runs)
    states = {s: accumulator.states[s] for s in analytics.STATES}
    if counts["observed"] < 2:
        status = "insufficient_distinct_observed_reports"
    elif uncertain_identities or any(run.issues for run in runs):
        status = "evidence_incomplete"
    else:
        status = "observations"
    adverse = states["failure"] + states["error"]
    result = {
        "project": series.project,
        "status": status,
        "run_counts": {s: counts[s] for s in RUN_STATES},
        "unprovided_report_slots": sum(p is None for p in series.reports),
        "runs": [run.view() for run in runs],
        "distinct_project_test_identities": accumulator.identities,
        "identities_with_missing_or_uncertain_evidence": uncertain_identities,
        "identity_run_slot_counts": states,
        "recorded_known_pass_or_adverse": {"adverse": adverse, "known": adverse + states["passed"]},
        "alternation_candidate_identities": accumulator.alternation_candidates,
        "recurrent_adverse_candidate_identities": accumulator.recurrent_adverse_candidates,
        "timing": {
            "identity_trend_counts": {s: timing[s] for s in TIMING_STATES},
            "pooled_positive_passing_record_distribution": analytics._distribution(
                accumulator.positive, accumulator.zero, accumulator.missing_time),
        },
    }
    if series.suite_hostname_is_project:
        result["suite_hostname_is_project"] = True
    if outcome_review:
        order = {name: index for index, name in enumerate(reversed(OUTCOME_REVIEW_DISPOSITIONS))}
        mixed_rows.sort(key=lambda row: (order[row["disposition"]],
                                         -row["known_outcomes"]["known"], row["identity_slot"]))
        result["outcome_change_review"] = {
            "identity_counts": {key: review_counts[key] for key in OUTCOME_REVIEW_COUNTS},
            "disposition_counts": {key: dispositions[key] for key in OUTCOME_REVIEW_DISPOSITIONS},
            "mixed_identity_rows": mixed_rows[:OUTCOME_REVIEW_ROWS],
            "omitted_mixed_identity_rows": max(0, len(mixed_rows) - OUTCOME_REVIEW_ROWS),
        }
    if partial_review:
        result["partial_record_review"] = _partial_record_review(runs)
    return result


def _portfolio_schema(outcome_review: bool, partial_review: bool) -> str:
    if partial_review:
        return OUTCOME_AND_PARTIAL_SCHEMA if outcome_review else PARTIAL_REVIEW_SCHEMA
    return OUTCOME_REVIEW_SCHEMA if outcome_review else SCHEMA


def analyze_portfolio(projects: Sequence[ProjectSeries], *, same_scope: bool = False,
                      outcome_review: bool = False, partial_review: bool = False) -> dict[str, Any]:
    """Side-by-side descriptive review, without joining unrelated identities."""
    _validate_projects(projects, same_scope)
    if type(outcome_review) is not bool or type(partial_review) is not bool:
        raise ValueError("optional reviews must be explicitly enabled or disabled")
    rows = [_project_view(p, outcome_review=outcome_review, partial_review=partial_review)
            for p in sorted(projects, key=lambda item: item.project)]
    run_counts: Counter[str] = Counter()
    states: Counter[str] = Counter()
    timing: Counter[str] = Counter()
    samples: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    for row in rows:
        run_counts.update(row["run_counts"])
        states.update(row["identity_run_slot_counts"])
        timing.update(row["timing"]["identity_trend_counts"])
        dist = row["timing"]["pooled_positive_passing_record_distribution"]
        samples.update({key: dist[key] for key in TIMING_SAMPLE_FIELDS})
        statuses[row["status"]] += 1
    adverse = states["failure"] + states["error"]
    result = {
        "schema": _portfolio_schema(outcome_review, partial_review), "advisory_only": True,
        "status": "observations" if statuses["observations"] == len(rows) else "evidence_incomplete",
        "caller_comparable_within_each_project_asserted": True,
        "cross_project_comparability_verified": False,
        "independent_executions_verified": False,
        "whole_run_completeness": "unverified",
        "project_count": len(rows),
        "projects": rows,
        "totals": {
            "project_status_counts": {key: statuses[key] for key in (
                "observations", "evidence_incomplete", "insufficient_distinct_observed_reports")},
            "project_report_slot_counts": {s: run_counts[s] for s in RUN_STATES},
            "unprovided_report_slots_subset_of_unavailable": sum(r["unprovided_report_slots"] for r in rows),
            "project_scoped_test_identities": sum(r["distinct_project_test_identities"] for r in rows),
            "project_scoped_identities_with_missing_or_uncertain_evidence": sum(
                r["identities_with_missing_or_uncertain_evidence"] for r in rows),
            "project_scoped_identity_run_slot_counts": {s: states[s] for s in analytics.STATES},
            "recorded_known_pass_or_adverse": {"adverse": adverse, "known": adverse + states["passed"]},
            "project_scoped_alternation_candidate_identities": sum(r["alternation_candidate_identities"] for r in rows),
            "project_scoped_recurrent_adverse_candidate_identities": sum(
                r["recurrent_adverse_candidate_identities"] for r in rows),
            "project_scoped_timing_trend_counts": {s: timing[s] for s in TIMING_STATES},
            "passing_record_timing_sample_counts": {s: samples[s] for s in TIMING_SAMPLE_FIELDS},
        },
        "resource_limits": {"projects": MAX_PROJECTS, "total_report_slots": MAX_SLOTS,
                            "per_project_report_bytes": analytics.MAX_INPUT_BYTES,
                            "per_project_record_limit": analytics.MAX_RECORDS,
                            "per_project_identity_limit": analytics.MAX_IDENTITIES},
        "limits": LIMITS[:],
    }
    if any(p.suite_hostname_is_project for p in projects):
        result["limits"].append("Only explicitly opted-in project series treat flat JUnit suite hostnames as "
                                "stable producer project labels, e.g. Playwright. Generic hostnames are not "
                                "inferred as test identities; the label meaning is a caller assertion.")
    if outcome_review:
        review_counts: Counter[str] = Counter()
        dispositions: Counter[str] = Counter()
        for row in rows:
            review_counts.update(row["outcome_change_review"]["identity_counts"])
            dispositions.update(row["outcome_change_review"]["disposition_counts"])
        result["outcome_change_review"] = {
            "project_scoped_identity_counts": {key: review_counts[key] for key in OUTCOME_REVIEW_COUNTS},
            "project_scoped_disposition_counts": {key: dispositions[key] for key in OUTCOME_REVIEW_DISPOSITIONS},
            "minimum_known_samples": OUTCOME_REVIEW_MIN_KNOWN,
            "minimum_each_polarity_in_one_known_segment": OUTCOME_REVIEW_MIN_EACH_POLARITY,
            "minimum_polarity_changes_in_one_known_segment": OUTCOME_REVIEW_MIN_CHANGES,
            "detail_rows_per_project": OUTCOME_REVIEW_ROWS,
            "confirmed_flaky_tests": None,
            "limits": OUTCOME_REVIEW_LIMITS[:],
        }
    if partial_review:
        result["partial_record_review"] = {
            "eligible_aggregate_samples_contributed": 0,
            "gate_status": "inconclusive" if any(row["partial_record_review"]["partial_slots"] for row in rows)
                           else "not_applicable_no_partial_slots",
            "limits": PARTIAL_REVIEW_LIMITS[:],
        }
    return result


def _manifest(path: Path) -> list[ProjectSeries]:
    value = json.loads(read_selected_bytes(path, MAX_MANIFEST_BYTES))
    if not isinstance(value, dict) or set(value) != {"projects"} or not isinstance(value["projects"], list):
        raise ValueError("expected explicit projects manifest")
    projects = []
    for entry in value["projects"]:
        if (not isinstance(entry, dict) or set(entry) not in (
                {"project", "reports"}, {"project", "reports", "suite_hostname_is_project"})
                or type(entry.get("suite_hostname_is_project", False)) is not bool
                or not isinstance(entry["reports"], list)
                or any(p is not None and (not isinstance(p, str) or not p.strip()) for p in entry["reports"])):
            raise ValueError("each project must list explicit ordered report paths or null")
        projects.append(ProjectSeries(entry["project"],
                                      [path.parent / p if p is not None else None for p in entry["reports"]],
                                      suite_hostname_is_project=entry.get("suite_hostname_is_project", False)))
    return projects


def _known_text(known: dict[str, int]) -> str:
    if not known["known"]:
        return "no eligible known pass/adverse observations"
    return f"{known['adverse']}/{known['known']} adverse/known observations"


def render(report: dict[str, Any]) -> str:
    lines = ["Local project-scoped JUnit portfolio (experimental, advisory)", f"Status: {report['status']}"]
    for row in report["projects"]:
        known = row["recorded_known_pass_or_adverse"]
        rc = row["run_counts"]
        dist = row["timing"]["pooled_positive_passing_record_distribution"]
        label = json.dumps(row["project"], ensure_ascii=True)
        lines.append(f"{label}: {row['status']}; {row['distinct_project_test_identities']} scoped identities; "
                     f"{_known_text(known)}; {rc['observed']} observed, "
                     f"{rc['partial']} partial, {rc['unavailable']} unavailable ({row['unprovided_report_slots']} not supplied), "
                     f"{rc['duplicate']} duplicate report slots; {dist['positive_samples']} positive passing times "
                     f"(project-local p50 {dist['p50_seconds'] or 'n/a'} s).")
        if row.get("suite_hostname_is_project"):
            lines.append("  Suite hostnames treated as producer project labels (caller assertion).")
        for run in row["runs"]:
            if run["state"] == "partial" and run["recorded"] is not None:
                raw = run["recorded"]
                lines.append(f"  Run {run['run']}: {raw['records']} recorded testcase rows withheld "
                             "from comparisons (partial report).")
    total = report["totals"]
    known = total["recorded_known_pass_or_adverse"]
    lines.append(f"Portfolio sums: {total['project_scoped_test_identities']} project-scoped identities; "
                 f"{_known_text(known)}. "
                 "These are not independent execution counts or a reliability ranking.")
    lines.append("Use --json for separate identity slot, evidence and timing sample counts. No cross-project timing percentile is inferred.")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="explicit project series JSON manifest; paths relative to manifest or absolute")
    parser.add_argument("--same-scope-per-project", action="store_true", required=True,
                        help="assert comparable settings within each project's series (not across projects)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--outcome-review", action="store_true",
                        help="project-local repeated outcome-change evidence (requires --json; not confirmed flakiness)")
    parser.add_argument("--partial-review", action="store_true",
                        help="observed-only partial testcase-record comparisons (requires --json; always inconclusive)")
    args = parser.parse_args(argv)
    if args.partial_review and not args.json:
        parser.error("--partial-review requires --json")
    if args.outcome_review and not args.json:
        parser.error("--outcome-review requires --json")
    try:
        report = analyze_portfolio(_manifest(args.manifest), same_scope=args.same_scope_per_project,
                                   outcome_review=args.outcome_review, partial_review=args.partial_review)
    except (ValueError, EvidenceIOError, OSError):
        error = {"schema": _portfolio_schema(args.outcome_review, args.partial_review),
                 "advisory_only": True, "status": "input_rejected", "projects": []}
        emit_stdout(json.dumps(error, ensure_ascii=True) if args.json else "Unable to read the explicit project series manifest.")
        return 2
    rc = emit_stdout(json.dumps(report, ensure_ascii=True, sort_keys=True) if args.json else render(report))
    return 2 if rc or report["status"] == "evidence_incomplete" else 0


if __name__ == "__main__":
    raise SystemExit(main())
