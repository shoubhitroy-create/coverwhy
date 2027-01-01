"""Compose fixed-cohort local coverage endpoints and separate JUnit windows.

Shared project labels are caller declarations, not joined CI identities.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Sequence

import coverwhy_portfolio_analytics as coverage
import coverwhy_test_portfolio as tests
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout

SCHEMA = "coverwhy-local-portfolio-review-v1"
ENDPOINT_RECORDS_SCHEMA = "coverwhy-local-portfolio-review-v2"
OUTCOME_REVIEW_SCHEMA = "coverwhy-local-portfolio-review-v3"
ENDPOINT_RECORDS_OUTCOME_REVIEW_SCHEMA = "coverwhy-local-portfolio-review-v4"
PARTIAL_REVIEW_SCHEMA = "coverwhy-local-portfolio-review-v5"
LIMITS = (
    "Only the exact set of distinct caller-declared project labels is aligned. Actual repository identity is not verified.",
    "Coverage uses explicit branch, scope, flag, run IDs and endpoint timestamps; JUnit windows only have ordered report slots and a within-project comparable-scope assertion.",
    "No JUnit window slot is identified with a coverage endpoint, or assumed to cover the same branch, commit, time range, scope or test population.",
    "Coverage endpoint JUnit counts and separate longitudinal JUnit observations remain different measures; neither substitutes for missing evidence in the other.",
    "No combined score, timing-to-coverage correlation, cross-project timing percentile, CI gate, hosted access or independently verified execution.",
)


class CohortMismatch(ValueError):
    """The caller selected different project-label sets."""


def _review_schema(endpoint_records: bool, outcome_review: bool, partial_review: bool = False) -> str:
    if partial_review:
        return PARTIAL_REVIEW_SCHEMA
    if outcome_review:
        return ENDPOINT_RECORDS_OUTCOME_REVIEW_SCHEMA if endpoint_records else OUTCOME_REVIEW_SCHEMA
    return ENDPOINT_RECORDS_SCHEMA if endpoint_records else SCHEMA


def _endpoint_junit_records(member: dict[str, Any]) -> dict[str, Any]:
    """Project already-validated aggregate evidence from the same history row.

    This does not associate any raw JUnit file or ordered window slot with the
    selected endpoints: local history does not retain raw report commitments.
    """
    records = {}
    for side in ("base", "head"):
        observation = member[f"{side}_observation"]
        record = {"requested_run_id": member[f"{side}_run_id"], "recorded_run_id": None,
                  "commit_sha": None, "observed_at": None, "reported_ci_state": None,
                  "completeness_attested": None, "report_state": "missing_endpoint",
                  "report_record_counts": None}
        if observation is not None:
            record.update(recorded_run_id=observation["run_id"], commit_sha=observation["commit_sha"],
                          observed_at=observation["observed_at"], reported_ci_state=observation["ci_state"],
                          completeness_attested=observation["complete"],
                          report_state=observation["tests"]["state"])
            if observation["tests"]["state"] != "not_collected":
                record["report_record_counts"] = {key: value for key, value in observation["tests"].items()
                                                  if key != "state"}
        records[side] = record
    return {"evidence_origin": "same_selected_history_observation",
            "raw_report_binding_verified": False,
            "window_alignment": "not_established",
            "base": records["base"], "head": records["head"],
            "delta": member["deltas"]["tests"]}


def compose_review(coverage_inputs: Iterable[tuple[coverage.Member, bytes]],
                   test_projects: Sequence[tests.ProjectSeries], *,
                   same_scope_per_project: bool = False,
                   endpoint_records: bool = False,
                   outcome_review: bool = False,
                   partial_review: bool = False) -> dict[str, Any]:
    """Compose actual helper outputs without joining their run identities."""
    tests._validate_projects(test_projects, same_scope_per_project)
    endpoints = coverage.compare_portfolio(coverage_inputs)
    labels = [member["project"] for member in endpoints["members"]]
    if set(labels) != {project.project for project in test_projects}:
        raise CohortMismatch("select exactly the same project labels for both independent reports")
    window = tests.analyze_portfolio(test_projects, same_scope=same_scope_per_project,
                                     outcome_review=outcome_review, partial_review=partial_review)
    by_label = {project["project"]: project for project in window["projects"]}
    projects = []
    for member in endpoints["members"]:
        test_window = by_label[member["project"]]
        project = {
            "project": member["project"],
            "coverage_endpoints": {
                **{k: member[k] for k in ("branch", "scope", "flag", "unit", "base_run_id",
                                         "head_run_id", "selection_status")},
                "coverage_delta_status": member["deltas"]["coverage"]["status"],
                "endpoint_junit_delta_status": member["deltas"]["tests"]["status"],
            },
            "junit_window": {
                "status": test_window["status"],
                "report_slots": sum(test_window["run_counts"].values()),
                "scope": "caller_asserted_within_project_only",
                "endpoint_alignment": "not_established",
            },
        }
        if endpoint_records:
            project["endpoint_junit_records"] = _endpoint_junit_records(member)
        projects.append(project)
    coverage_complete = all(cohort["status"] == "observed_delta"
                            for cohort in (*endpoints["coverage_cohorts"], endpoints["test_cohort"]))
    evidence_observed = coverage_complete and window["status"] == "observations"
    limits = list(LIMITS)
    if endpoint_records:
        limits.append("V2 endpoint JUnit record counts come only from the selected history row; "
                      "metadata remains caller asserted, not a raw-report identity or window alignment. "
                      "Incomplete or unattested counts are descriptive, not passing evidence.")
    if outcome_review:
        limits.append("The optional outcome-change review is the separate project-local JUnit "
                      "window's descriptive evidence. Repeated mixed outcomes are not confirmed "
                      "flakiness and do not identify a test at either coverage endpoint.")
    if partial_review:
        limits.append("The partial-record review compares listed adjacent JUnit window records "
                      "only. Every partial pair remains inconclusive; it contributes no eligible "
                      "aggregate, repeated outcome or timing observations and cannot identify "
                      "a test at either coverage endpoint.")
    result = {
        "schema": _review_schema(endpoint_records, outcome_review, partial_review),
        "status": "observations" if evidence_observed else "evidence_incomplete",
        "advisory_only": True,
        "cohort": {"status": "same_declared_project_labels", "project_count": len(labels),
                   "project_labels": labels, "same_repository_verified": False,
                   "same_scope_verified": False, "endpoint_alignment": "not_established"},
        "projects": projects,
        "coverage_endpoint_report": endpoints,
        "junit_window_report": window,
        "limits": limits,
    }
    if partial_review:
        result["review_options"] = {"endpoint_records": endpoint_records,
                                    "outcome_review": outcome_review, "partial_review": True}
    return result


def main(argv=None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("--markdown", action="store_true",
                        help="render the composed advisory review as Markdown instead of JSON")
    parser.add_argument("--member", required=True, action="append", nargs=8,
                        metavar=("PROJECT", "BRANCH", "SCOPE", "FLAG", "UNIT", "BASE_RUN", "HEAD_RUN", "FILE"),
                        help="coverage endpoint selection; same fields as coverwhy_portfolio_analytics")
    parser.add_argument("--test-manifest", required=True, type=Path,
                        help="existing coverwhy_test_portfolio project/report-slot manifest")
    parser.add_argument("--same-scope-per-project", required=True, action="store_true",
                        help="assert comparable JUnit settings within each project, not endpoint equivalence")
    parser.add_argument("--endpoint-records", action="store_true",
                        help="opt in to v2 companion JUnit records from selected endpoint history")
    parser.add_argument("--outcome-review", action="store_true",
                        help="include the project-local repeated outcome-change review in the JUnit window (not confirmed flakiness)")
    parser.add_argument("--partial-review", action="store_true",
                        help="include observed-only adjacent partial JUnit record review (always inconclusive)")
    args = parser.parse_args(argv)
    schema = _review_schema(args.endpoint_records, args.outcome_review, args.partial_review)
    try:
        report = compose_review(coverage._selected(args.member), tests._manifest(args.test_manifest),
                                same_scope_per_project=args.same_scope_per_project,
                                endpoint_records=args.endpoint_records,
                                outcome_review=args.outcome_review, partial_review=args.partial_review)
    except CohortMismatch:
        report = {"schema": schema, "status": "input_rejected", "advisory_only": True,
                  "reason": "project_label_cohort_mismatch"}
    except (ValueError, OSError, TypeError, KeyError, OverflowError, RecursionError):
        report = {"schema": schema, "status": "input_rejected", "advisory_only": True,
                  "reason": "invalid_selection"}
    if args.partial_review:
        report["review_options"] = {"endpoint_records": args.endpoint_records,
                                    "outcome_review": args.outcome_review, "partial_review": True}
    if args.markdown:
        from coverwhy_portfolio_review_markdown import render_markdown
        rendered = render_markdown(report)
    else:
        rendered = json.dumps(report, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False)
    rc = emit_stdout(rendered)
    return 2 if rc or report["status"] != "observations" else 0


if __name__ == "__main__":
    raise SystemExit(main())
