"""Compare explicit earlier/later JUnit timing windows within each project.

Experimental local advisory preview. Project scope and window order are caller
assertions; report bytes and test identities do not prove independent runs.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Optional, Sequence, Union

import coverwhy_test_analytics as analytics
import coverwhy_test_portfolio as portfolio
from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout, read_selected_bytes
from testhealth import Identity

SCHEMA = "coverwhy-local-test-portfolio-timing-v1"
TIMING_STATES = ("slower_candidate", "faster_candidate", "no_separated_shift",
                 "inconclusive_evidence_gap", "insufficient_samples")
PROJECT_STATUSES = ("window_comparison_blocked", "timing_evidence_unavailable",
                    "observed_comparison_with_exclusions", "observed_window_comparison")
LIMITS = [
    "Project labels, within-project comparable settings, earlier/later order and disjoint executions are caller assertions; no CI identity or independent execution is proved.",
    "Only exact unambiguous reported identities within one project can match. One-sided unambiguous evidence may reflect missing records or ambiguity, not deletion or addition.",
    "Exact repeated report bytes within a window do not add samples. A copy crossing an earlier/later boundary blocks that project's comparison; byte differences are not proof of distinct runs.",
    "A partial or unavailable report slot blocks the project's timing comparison. Other projects remain separate. A matched test without a positive passing record for every distinct observed slot is excluded from timing shifts.",
    "An eligible test requires at least three positive passing records per window. Slower/faster candidates require non-overlapping recorded ranges, at least 0.1 seconds and a 50% p50 difference, consistent with the single-project comparator.",
    "Timing distributions describe reported testcase durations, not wall-clock time, causal performance regressions or statistical significance. Portfolio totals aggregate counts only, never durations or identities across projects.",
    "No hosted service, CI quality gate, raw test execution, network access or confirmed flakiness.",
]
ReportPath = Optional[Union[str, Path]]


@dataclass(frozen=True)
class ProjectWindows:
    project: str
    before_reports: Sequence[ReportPath]
    after_reports: Sequence[ReportPath]
    suite_hostname_is_project: bool = False


def _validate(projects: Sequence[ProjectWindows], same_scope: bool, disjoint_windows: bool) -> None:
    if disjoint_windows is not True or not isinstance(projects, (list, tuple)):
        raise ValueError("explicit ordered disjoint windows required")
    if any(not isinstance(p, ProjectWindows) or not isinstance(p.before_reports, (list, tuple))
           or not isinstance(p.after_reports, (list, tuple)) or min(len(p.before_reports), len(p.after_reports)) < 2
           for p in projects):
        raise ValueError("each project requires at least two earlier and two later report slots")
    portfolio._validate_projects(
        [portfolio.ProjectSeries(p.project, [*p.before_reports, *p.after_reports],
                                 suite_hostname_is_project=p.suite_hostname_is_project)
         for p in projects], same_scope)


def _runs(project: ProjectWindows):
    combined = portfolio.ProjectSeries(project.project, [*project.before_reports, *project.after_reports],
                                       suite_hostname_is_project=project.suite_hostname_is_project)
    runs, _ = portfolio._project_runs(combined)
    split = len(project.before_reports)
    return runs[:split], runs[split:]


def _window_keys(runs: Sequence[analytics.RunEvidence]) -> set[Identity]:
    return {key for run in runs if run.state == "observed" for key, observation in run.observations.items()
            if observation.state != "ambiguous"}


def _window_view(runs: Sequence[analytics.RunEvidence], keys: set[Identity]) -> dict[str, Any]:
    counts = Counter(run.state for run in runs)
    return {"unambiguous_observed_identities": len(keys),
            "run_counts": {s: counts[s] for s in portfolio.RUN_STATES},
            "runs": [run.view() for run in runs]}


def _observation(key: Identity, slot: int, runs: Sequence[analytics.RunEvidence]
                 ) -> tuple[dict[str, Any], analytics.DurationWindow]:
    row, positive = analytics._test_row(key, slot, 1, runs)
    return row, analytics._duration_window(positive)


def _compare_project(project: ProjectWindows, limit: int) -> dict[str, Any]:
    before, after = _runs(project)
    old, new = _window_keys(before), _window_keys(after)
    common = old & new
    before_only, after_only = old - new, new - old
    counts_before = Counter(r.state for r in before)
    counts_after = Counter(r.state for r in after)
    cross_copies = [r.slot for r in after if r.state == "duplicate" and
                    r.duplicate_of is not None and r.duplicate_of <= len(before)]
    blockers = []
    if cross_copies:
        blockers.append("same_report_bytes_across_windows")
    if any(counts["partial"] or counts["unavailable"] for counts in (counts_before, counts_after)):
        blockers.append("partial_or_unavailable_report_slots")
    if min(counts_before["observed"], counts_after["observed"]) < 2:
        blockers.append("insufficient_distinct_observed_reports")
    if not common:
        blockers.append("no_unambiguous_matched_identities")
    timing_counts: Counter[str] = Counter()
    rows = []
    if not blockers:
        for slot, key in enumerate(sorted(common), 1):
            a, a_window = _observation(key, slot, before)
            b, b_window = _observation(key, slot, after)
            timing = analytics._compare_duration_windows(a_window, b_window, counts_before["observed"],
                                                          counts_after["observed"])
            timing_counts[timing["status"]] += 1
            rows.append({"matched_identity_slot": slot, "display_identity": a["display_identity"],
                         "before_state_counts": a["state_counts"], "after_state_counts": b["state_counts"],
                         "before_duration_distribution": a["duration_distribution"],
                         "after_duration_distribution": b["duration_distribution"], "timing": timing})
    order = {s: i for i, s in enumerate(("slower_candidate", "faster_candidate", "inconclusive_evidence_gap",
                                        "insufficient_samples", "no_separated_shift"))}
    rows.sort(key=lambda row: (order[row["timing"]["status"]], row["matched_identity_slot"]))
    eligible = sum(timing_counts[s] for s in ("slower_candidate", "faster_candidate", "no_separated_shift"))
    if blockers:
        status = "window_comparison_blocked"
    elif not eligible:
        status = "timing_evidence_unavailable"
    elif eligible != len(common) or before_only or after_only or counts_before["duplicate"] or counts_after["duplicate"]:
        status = "observed_comparison_with_exclusions"
    else:
        status = "observed_window_comparison"
    result = {"project": project.project, "status": status, "blockers": blockers,
            "cross_window_duplicate_slots": cross_copies,
            "before": _window_view(before, old), "after": _window_view(after, new),
            "summary": {"matched_unambiguous_observed_identities": len(common),
                        "before_only_unambiguous_observed_identities": len(before_only),
                        "after_only_unambiguous_observed_identities": len(after_only),
                        "eligible_matched_timing_identities": eligible,
                        "not_compared_due_to_project_blockers": len(common) if blockers else 0,
                        "timing_disposition_counts": {s: timing_counts[s] for s in TIMING_STATES}},
            "matched_tests": rows[:limit], "omitted_matched_rows": max(0, len(rows) - limit)}
    if project.suite_hostname_is_project:
        result["suite_hostname_is_project"] = True
    return result


def analyze_windows(projects: Sequence[ProjectWindows], *, same_scope: bool = False,
                    disjoint_windows: bool = False, limit: int = analytics.DEFAULT_ROWS) -> dict[str, Any]:
    _validate(projects, same_scope, disjoint_windows)
    if type(limit) is not int or not 1 <= limit <= analytics.MAX_ROWS:
        raise ValueError("invalid per-project detail row limit")
    rows = [_compare_project(p, limit) for p in sorted(projects, key=lambda item: item.project)]
    statuses: Counter[str] = Counter()
    identities: Counter[str] = Counter()
    timing: Counter[str] = Counter()
    for row in rows:
        statuses[row["status"]] += 1
        summary = row["summary"]
        identities.update({k: v for k, v in summary.items() if k != "timing_disposition_counts"})
        timing.update(summary["timing_disposition_counts"])
    if statuses["window_comparison_blocked"] or statuses["timing_evidence_unavailable"]:
        status = "evidence_incomplete"
    elif statuses["observed_comparison_with_exclusions"]:
        status = "observations_with_exclusions"
    else:
        status = "observations"
    limits = LIMITS[:]
    if any(project.suite_hostname_is_project for project in projects):
        limits.append("Only explicitly opted-in project windows use flat suite hostnames as producer project "
                      "labels, e.g. Playwright. This is the same asserted identity mode in both windows, "
                      "not a verified machine or repository identity.")
    return {"schema": SCHEMA, "advisory_only": True, "status": status,
            "caller_comparable_within_each_project_asserted": True,
            "caller_disjoint_ordered_windows_asserted": True,
            "cross_project_comparability_verified": False, "independent_executions_verified": False,
            "whole_run_completeness": "unverified", "project_count": len(rows), "projects": rows,
            "totals": {"project_status_counts": {s: statuses[s] for s in PROJECT_STATUSES},
                       "project_scoped_identity_counts": dict(identities),
                       "project_scoped_timing_disposition_counts": {s: timing[s] for s in TIMING_STATES}},
            "minimum_positive_samples_per_window": analytics.MIN_HALF_SAMPLES,
            "details_per_project": limit, "limits": limits}


def _manifest(path: Path) -> list[ProjectWindows]:
    obj = json.loads(read_selected_bytes(path, portfolio.MAX_MANIFEST_BYTES))
    if not isinstance(obj, dict) or set(obj) != {"projects"} or not isinstance(obj["projects"], list):
        raise ValueError("expected explicit project windows manifest")
    result = []
    for project in obj["projects"]:
        if (not isinstance(project, dict) or set(project) not in (
                {"project", "before_reports", "after_reports"},
                {"project", "before_reports", "after_reports", "suite_hostname_is_project"})
                or type(project.get("suite_hostname_is_project", False)) is not bool):
            raise ValueError("each project must declare two explicit report lists and an optional boolean project-hostname identity mode")
        lists = []
        for key in ("before_reports", "after_reports"):
            reports = project[key]
            if not isinstance(reports, list) or any(p is not None and (not isinstance(p, str) or not p.strip())
                                                   for p in reports):
                raise ValueError("report paths or null required")
            lists.append([path.parent / p if p is not None else None for p in reports])
        result.append(ProjectWindows(project["project"], lists[0], lists[1],
                                     suite_hostname_is_project=project.get("suite_hostname_is_project", False)))
    return result


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="explicit project earlier/later report lists")
    parser.add_argument("--same-scope-per-project", action="store_true", required=True)
    parser.add_argument("--disjoint-windows", action="store_true", required=True)
    parser.add_argument("--limit", type=int, default=analytics.DEFAULT_ROWS)
    args = parser.parse_args(argv)
    try:
        report = analyze_windows(_manifest(args.manifest), same_scope=args.same_scope_per_project,
                                  disjoint_windows=args.disjoint_windows, limit=args.limit)
    except (ValueError, EvidenceIOError, OSError):
        report = {"schema": SCHEMA, "advisory_only": True, "status": "input_rejected", "projects": []}
    rc = emit_stdout(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return 2 if rc or report["status"] in ("input_rejected", "evidence_incomplete") else 0


if __name__ == "__main__":
    raise SystemExit(main())
