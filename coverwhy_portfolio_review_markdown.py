"""Human-readable projection of an already composed local portfolio review.

No report parsing, metric recomputation, identity joining or network access.
"""
from __future__ import annotations

from typing import Any


def _cell(value: Any) -> str:
    text = str(value).replace("\r", " ").replace("\n", " ")
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for marker in ("\\", "|", "`", "*", "_", "[", "]"):
        text = text.replace(marker, "\\" + marker)
    return text


def _table(headers, rows) -> list[str]:
    def line(values):
        return "| " + " | ".join(_cell(value) for value in values) + " |"
    return [line(headers), line(["---"] * len(headers)), *(line(row) for row in rows), ""]


def _status(value: str) -> str:
    return value.replace("_", " ")


def _coverage_total(total) -> str:
    if total is None:
        return "Withheld"
    return f"{total['covered']}/{total['measured']} ({total['percentage_display']}%)"


def _coverage_delta(delta) -> str:
    if delta is None:
        return "Withheld"
    if delta["status"] != "observed_delta":
        return _status(delta["status"])
    pp = delta["percentage_points_display"]
    if delta["coverage_fraction_direction"] == "up" and pp != "0.000000" and not pp.startswith("-"):
        pp = "+" + pp
    return f"{pp} pp; covered {delta['covered']:+d}, measured {delta['measured']:+d}"


def _junit_counts(counts) -> str:
    return (f"{counts['records']} records; {counts['passed']} passed, {counts['failure']} failed, "
            f"{counts['error']} errors, {counts['skipped']} skipped, {counts['unknown']} unknown")


def _junit_delta(delta) -> str:
    if delta is None:
        return "Withheld"
    if delta["status"] != "observed_delta":
        return _status(delta["status"])
    return (f"records {delta['records']:+d}; passed {delta['passed']:+d}, failed {delta['failure']:+d}, "
            f"errors {delta['error']:+d}, skipped {delta['skipped']:+d}, unknown {delta['unknown']:+d}")


def _endpoint_label(member, side) -> str:
    requested = member[f"{side}_run_id"]
    observation = member[f"{side}_observation"]
    if observation is None:
        return f"{requested} (missing endpoint)"
    attestation = "complete attested" if observation["complete"] else "unattested"
    return (f"{requested}; {observation['observed_at']}; "
            f"reported CI: {observation['ci_state']}; {attestation}")


def _member_coverage(member, side) -> str:
    observation = member[f"{side}_observation"]
    if observation is None:
        return "Missing endpoint"
    saved = observation["coverage"]
    if saved["state"] == "not_collected":
        return "Not collected"
    if saved["state"] == "incomplete":
        return f"Incomplete: {saved['covered']}/{saved['measured']} recorded; no comparable percentage"
    label = _coverage_total(saved)
    if not observation["complete"]:
        label += " (unattested)"
    return label


def _member_junit(member, side) -> str:
    observation = member[f"{side}_observation"]
    if observation is None:
        return "Missing endpoint"
    saved = observation["tests"]
    if saved["state"] == "not_collected":
        return "Not collected"
    state = "Incomplete, descriptive counts" if saved["state"] == "incomplete" else "Observed"
    if not observation["complete"]:
        state += ", unattested"
    return f"{state}: {_junit_counts(saved)}"


def _unavailable(cohort, label) -> list[str]:
    rows = cohort["unavailable_members"]
    if not rows:
        return []
    details = "; ".join(f"{row['project']}: {_status(row['status'])}" for row in rows)
    return [f"- {_cell(label)} unavailable members: {_cell(details)}."]


def _window_slots(row) -> str:
    rc = row["run_counts"]
    return (f"{rc['observed']} observed, {rc['partial']} partial, {rc['unavailable']} unavailable "
            f"({row['unprovided_report_slots']} not supplied), {rc['duplicate']} duplicate")


def _known(row) -> str:
    counts = row["recorded_known_pass_or_adverse"]
    if not counts["known"]:
        return "No eligible known observations"
    return f"{counts['adverse']}/{counts['known']} adverse/known observations"


def _timing(row) -> str:
    dist = row["timing"]["pooled_positive_passing_record_distribution"]
    if dist["p50_seconds"] is None:
        return f"{dist['positive_samples']} positive passing samples; p50 unavailable"
    return f"{dist['positive_samples']} positive passing samples; project-local p50 {dist['p50_seconds']} s"


def render_markdown(report: dict[str, Any]) -> str:
    """Render the exact validated result, preserving distinct evidence families."""
    lines = ["# Local portfolio review", "", f"**Status:** {_cell(_status(report['status']))}", "",
             "Advisory, local source preview. Not a CI gate or verified hosted report. "
             "Review project labels, timestamps and aggregate evidence before sharing.", ""]
    if report["status"] == "input_rejected":
        lines.append(f"Selection rejected: {_cell(_status(report['reason']))}. No portfolio result was produced.")
        return "\n".join(lines)
    cohort = report["cohort"]
    endpoints = report["coverage_endpoint_report"]
    window = report["junit_window_report"]
    lines.extend([f"**Declared cohort:** {cohort['project_count']} project labels; exact label "
                  "match only, not verified repository identity.", "",
                  "Coverage endpoints and the separately ordered JUnit window are not aligned "
                  "by scope, run, commit or timestamp. No combined score or correlation is inferred.", "",
                  "## Coverage cohorts (weighted endpoint counts)", ""])
    lines.extend(_table(("Unit", "State", "Comparable / expected", "Base covered/measured",
                         "Head covered/measured", "Delta"),
                        [(row["unit"], _status(row["status"]),
                          f"{row['comparable_members']}/{row['expected_members']}",
                          _coverage_total(row["base"]), _coverage_total(row["head"]), _coverage_delta(row["delta"]))
                         for row in endpoints["coverage_cohorts"]]))
    for row in endpoints["coverage_cohorts"]:
        lines.extend(_unavailable(row, row["unit"]))
    lines.extend(["", "Withheld cohorts do not publish a score for a smaller subset; "
                  "line and weighted statement counts remain separate.", "",
                  "## Selected coverage endpoints by project", ""])
    lines.extend(_table(("Project / branch / scope / flag", "Base endpoint", "Head endpoint", "Selection",
                         "Unit", "Base coverage", "Head coverage", "Coverage delta"),
                        [(f"{m['project']} / {m['branch']} / {m['scope']} / {m['flag'] or 'unflagged'}",
                          _endpoint_label(m, "base"), _endpoint_label(m, "head"), _status(m["selection_status"]),
                          m["unit"], _member_coverage(m, "base"), _member_coverage(m, "head"),
                          _coverage_delta(m["deltas"]["coverage"]))
                         for m in endpoints["members"]]))
    junit = endpoints["test_cohort"]
    lines.extend(["## JUnit records at selected endpoints", "",
                  "Same saved history observations as coverage, not a raw JUnit identity or window-slot binding.", ""])
    lines.extend(_table(("State", "Comparable / expected", "Base report records", "Head report records", "Delta"),
                        [(_status(junit["status"]), f"{junit['comparable_members']}/{junit['expected_members']}",
                          _junit_counts(junit["base"]) if junit["base"] is not None else "Withheld",
                          _junit_counts(junit["head"]) if junit["head"] is not None else "Withheld",
                          _junit_delta(junit["delta"]))]))
    lines.extend(_unavailable(junit, "Endpoint JUnit"))
    lines.append("")
    lines.extend(_table(("Project", "Base endpoint JUnit", "Head endpoint JUnit", "Endpoint JUnit delta"),
                        [(m["project"], _member_junit(m, "base"), _member_junit(m, "head"),
                          _junit_delta(m["deltas"]["tests"])) for m in endpoints["members"]]))
    lines.extend(["## Separately ordered JUnit windows", "",
                  f"**Window status:** {_cell(_status(window['status']))}. "
                  "Slot order and comparable settings are caller assertions within each project only.", ""])
    lines.extend(_table(("Project", "State", "Report slots", "Scoped identities", "Adverse / known", "Timing"),
                        [(row["project"], _status(row["status"]), _window_slots(row),
                          row["distinct_project_test_identities"], _known(row), _timing(row))
                         for row in window["projects"]]))
    if "outcome_change_review" in window:
        lines.extend(["### Optional outcome-change evidence (window only)", "",
                      "These are descriptive candidates, never confirmed flaky tests.", ""])
        lines.extend(_table(("Project", "Mixed known outcomes", "Repeated change candidates", "Uncertain slots (identities)"),
                            [(row["project"], row["outcome_change_review"]["identity_counts"]["mixed_known_outcome_identities"],
                              row["outcome_change_review"]["disposition_counts"]["repeated_outcome_change_candidate"],
                              row["outcome_change_review"]["identity_counts"]["identities_with_uncertain_slots"])
                             for row in window["projects"]]))
    if "partial_record_review" in window:
        lines.extend(["### Optional observed-only partial JUnit record review (window only)", "",
                      "Partial record pairs are inconclusive. Listed parent testcase changes are "
                      "not individual subtest outcomes and contribute no eligible observations, "
                      "timing samples or repeated outcome candidates.", ""])
        slots = []
        pairs = []
        for project in window["projects"]:
            partial = project["partial_record_review"]
            for slot in partial["partial_slots"]:
                counts = slot["observed_record_counts"]
                examples = "; ".join(f"{example['container']}: {example['declared_tests']} declared / "
                                     f"{example['recorded_tests']} recorded"
                                     for example in counts.get("test_total_mismatch_examples", []))
                slots.append((project["project"], slot["slot"], counts["records"],
                              examples or "No differing test-count example recorded"))
            for pair in partial["adjacent_pairs"]:
                comparison = pair["comparison"]
                if comparison is None:
                    recorded = "Not compared: " + _status(pair["reason"])
                    matched = "Withheld"
                else:
                    changes = comparison["change_counts"]
                    matched = comparison["matched_unambiguous_record_identities"]
                    recorded = (f"{changes['regression']} regressions, {changes['recovered']} recovered, "
                                f"{changes['newly_skipped']} newly skipped, {changes['unchanged']} unchanged")
                pairs.append((project["project"], f"{pair['before_slot']} → {pair['after_slot']}",
                              _status(pair["status"]), matched, recorded))
        if slots:
            lines.extend(_table(("Project", "Partial slot", "Recorded testcase rows", "Declared vs recorded (non-additive)"), slots))
        else:
            lines.extend(["No partial report slots in the selected JUnit windows.", ""])
        if pairs:
            lines.extend(_table(("Project", "Adjacent slots", "State", "Matched listed identities", "Selected observed changes only"), pairs))
        else:
            lines.extend(["No adjacent partial record pairs to review.", ""])
    lines.extend(["Window observations and endpoint JUnit record counts are different measures; "
                  "neither substitutes for the other. Test timings are project-local passing-record samples, "
                  "not suite wall-clock time or pooled portfolio timing.", "",
                  "## Evidence limitations", "",
                  *[f"- {_cell(limit)}" for limit in report["limits"]], "",
                  "Use the default JSON output for the complete structured helper reports, "
                  "including exact commitments, counts and optional detail rows."])
    return "\n".join(lines)
