"""Bounded Markdown projection of saved CoverWhy changed-line report evidence.

This renderer does not read source, run a command, or decide a coverage gate.
"""
from __future__ import annotations

import json
import math
import re
import sys
from typing import Any, Optional, cast

from coverwhy import parse_threshold
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes

MAX_INPUT = 16 * 1024 * 1024
MAX_ROWS = 20_000
MAX_LINES_SHOWN = 16
MAX_FILES_SHOWN = 100
MAX_PATH_SHOWN = 180
_ERROR = "Expected a bounded, consistent CoverWhy changed-line JSON report."


def _need(condition: bool) -> None:
    if not condition:
        raise ValueError(_ERROR)


def _object(value: Any) -> dict:
    _need(type(value) is dict)
    return value


def _count(value: Any) -> int:
    _need(type(value) is int and 0 <= value <= 10**15)
    return value


def _line(value: Any) -> int:
    n = _count(value)
    _need(n > 0)
    return n


def _rows(value: Any) -> list:
    _need(type(value) is list and len(value) <= MAX_ROWS)
    return value


def _line_list(value: Any, paired: bool = False) -> list[int]:
    _need(type(value) is list)
    result = []
    for item in value:
        if paired:
            pair = _object(item)
            _line(pair.get("old_line"))
            item = pair.get("new_line")
        result.append(_line(item))
    _need(len(set(result)) == len(result))
    return sorted(result)


def _score(value: Any) -> tuple[int, int]:
    _need(type(value) is list and len(value) == 2)
    covered, measured = map(_count, value)
    _need(covered <= measured)
    return covered, measured


def _path(value: Any) -> str:
    _need(type(value) is str and bool(value) and len(value) <= 8192)
    # ASCII escapes preserve visibility of controls, Markdown delimiters,
    # mentions and bidirectional characters. No link or raw HTML is emitted.
    unsafe = set("`\\<>@&|")
    escaped = "".join(c if 32 <= ord(c) < 127 and c not in unsafe else
                      (f"\\u{ord(c):04x}" if ord(c) <= 0xFFFF else f"\\U{ord(c):08x}")
                      for c in value)
    # The GitHub runner's legacy command parser searches for ##[ anywhere
    # in a log line, so Markdown quoting or a fixed prefix is insufficient.
    escaped = escaped.replace("##[", "#\\u0023[")
    if len(escaped) > MAX_PATH_SHOWN:
        escaped = escaped[:MAX_PATH_SHOWN] + "... [truncated]"
    # Deliberate padding protects Markdown code spans with leading/trailing spaces.
    return "` " + escaped + " `"


def _pct(covered: int, measured: int) -> str:
    if not measured:
        return "N/A (no measured lines)"
    # Floor the exact rational projection; never round a missed line to 100%.
    thousandths = covered * 100_000 // measured
    if covered and not thousandths:
        percent = "<0.001%"
    else:
        percent = f"{thousandths // 1000}.{thousandths % 1000:03d}%"
    return f"{covered}/{measured} ({percent})"


def _check_percent(value: Any) -> None:
    if value is None:
        return
    try:
        _need(type(value) in (str, int, float))
        v = float(value)
        _need(math.isfinite(v) and 0 <= v <= 100)
    except (ValueError, OverflowError):
        raise ValueError(_ERROR) from None


def _lines(values: list[int]) -> str:
    prefix = ", ".join(map(str, values[:MAX_LINES_SHOWN]))
    if len(values) > MAX_LINES_SHOWN:
        prefix += f", ... (+{len(values) - MAX_LINES_SHOWN} more)"
    return prefix


def _head_integrity_clean(report: dict) -> bool:
    incomplete = report.get("incomplete", {})
    _need(type(incomplete) is dict)
    head = incomplete.get("head", [])
    _need(type(head) in (list, tuple) and all(type(reason) is str for reason in head))
    return not head


def _untracked_omitted(report: dict) -> bool:
    return isinstance(report.get("git_patch"), dict) and report["git_patch"].get("untracked_paths_omitted") is True


def _gate(report: dict, out: list[str], covered: int, measured: int, *, evidence_complete: bool,
          branch: bool = False, no_applicable_evidence: bool = False) -> None:
    key = "changed_branch_gate" if branch else "changed_line_gate"
    label = "Changed-branch" if branch else "Changed-line"
    if key not in report:
        out.append(f"- {label} gate: not recorded. Keep the existing CI gate enabled.")
        return
    gate = _object(report[key])
    status = gate.get("status")
    _need(status in ("pass", "fail") or (not branch and status == "not_applicable"))
    complete, threshold, failures = gate.get("complete"), gate.get("threshold"), gate.get("failures")
    _need(type(complete) is bool and _count(gate.get("covered")) == covered and _count(gate.get("measured")) == measured)
    _need(type(threshold) is str and len(threshold) <= 100 and re.fullmatch(r"[+-]?(?:[0-9]+/[0-9]+|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)", threshold) is not None)
    minimum = parse_threshold(threshold, name="saved gate threshold", maximum=100)
    _need(type(failures) is list and all(type(f) is str for f in failures))
    # A saved gate may be stricter than its advisory evidence, but cannot
    # certify incomplete evidence. Preserve a failed threshold on complete
    # evidence, and never equate an explicitly permitted N/A with coverage.
    _need(not complete or (evidence_complete and not _untracked_omitted(report)))
    _need(status != "pass" or (bool(complete) and measured > 0 and not failures and 100 * covered >= minimum * measured))
    _need(status != "not_applicable" or (no_applicable_evidence and not complete
                                          and covered == measured == 0 and not failures))
    if status == "not_applicable":
        decision = _object(report.get("no_applicable_decision"))
        receipt = _object(report.get("git_patch"))
        scope = _object(report.get("diff_scope"))
        selected = _object(scope.get("selected"))
        _need(decision.get("allowed") is True and decision.get("status") == "not_applicable"
              and type(decision.get("reason")) is str and 0 < len(decision["reason"]) <= 8192)
        _need(receipt.get("mode") in ("committed", "merge-base") and receipt.get("untracked_paths_omitted") is False
              and all(type(receipt.get(k)) is str and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", receipt[k]) is not None for k in ("base_commit", "head_commit"))
              and type(receipt.get("sha256")) is str and re.fullmatch(r"[0-9a-f]{64}", receipt["sha256"]) is not None
              and _count(selected.get("opaque_candidate_entries")) == 0
              and not (_count(_object(scope.get("unfiltered")).get("entries")) and not _count(selected.get("entries"))))
        added = _count(selected.get("candidate_added_lines"))
        if added:
            evidence = _object(report.get("changed_line_evidence"))
            _need(evidence.get("format") == "coverage-py" and evidence.get("immutable_source_non_code_verified") is True
                  and evidence.get("source_verified") is True and _count(_object(evidence.get("counts")).get("non_code")) == added)
        out.append(f"- {label} gate recorded by the saved report: **NOT APPLICABLE** (not a pass or coverage score). This renderer does not rerun or certify it.")
    else:
        out.append(f"- {label} gate recorded by the saved report: **{cast(str, status).upper()}** (threshold {threshold}%; complete evidence: {'yes' if complete else 'no'}). This renderer does not rerun or certify it.")


def _observed_gate_summary(parent: dict, evidence: dict, out: list[str],
                           covered: int, measured: int, unmeasured: int) -> None:
    """Check a saved explicit subset floor without treating it as a strict pass."""
    if "observed_changed_line_gate" not in parent:
        return
    _need(parent.get("mode") == "candidate-diff" and "shard_merge" not in parent
          and "modules" not in evidence and "disjoint_modules" not in evidence)
    gate = _object(parent["observed_changed_line_gate"])
    _need(gate.get("scope") == "reported_measured_changed_lines_only")
    _need(_count(gate.get("covered")) == covered and _count(gate.get("measured")) == measured
          and _count(gate.get("unmeasured")) == unmeasured)
    counts = _object(evidence["counts"])
    notes = _count(evidence.get("report_note_count"))
    incomplete = _count(evidence.get("report_incomplete_count"))
    _need(type(evidence.get("source_verified")) is bool)
    omitted = _object(parent.get("git_patch", {})).get("untracked_paths_omitted", False)
    _need(type(omitted) is bool)
    valid = (measured > 0 and evidence["source_verified"] and _head_integrity_clean(parent)
             and not (counts["unknown"] or counts["opaque_files"]
             or notes or incomplete or omitted) and not any(row["unmeasured"] and not (row["covered"] or row["uncovered"])
             for row in evidence["files"]))
    full = evidence["status"] == "complete"
    _need(not full or (valid and not unmeasured))
    _need(gate.get("subset_evidence_valid") is valid and gate.get("full_changed_line_evidence_complete") is full)
    threshold = gate.get("threshold")
    _need(type(threshold) is str and len(threshold) <= 100 and re.fullmatch(r"[+-]?(?:[0-9]+/[0-9]+|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)", threshold) is not None)
    minimum = parse_threshold(threshold, name="saved observed gate threshold", maximum=100)
    passed = valid and 100 * covered >= minimum * measured
    failures = gate.get("failures")
    _need(gate.get("status") == ("pass" if passed else "fail") and type(failures) is list
          and all(type(f) is str for f in failures) and bool(failures) is not passed)
    out.append(f"- Observed changed-line floor recorded by the saved report: **{'PASS' if passed else 'FAIL'}** "
               f"(measured subset only, {_pct(covered, measured)}, minimum {threshold}%; {unmeasured} not measured). "
               "Not a complete changed-line gate. This renderer does not rerun or certify it.")


def _scope_section(report: dict, out: list[str]) -> None:
    if "git_patch" in report:
        receipt = _object(report["git_patch"])
        mode = receipt.get("mode")
        _need(mode in ("committed", "merge-base", "staged", "unstaged", "working-tree", "merge-base-staged", "merge-base-working-tree"))
        omitted = receipt.get("untracked_paths_omitted")
        _need(type(omitted) is bool and type(receipt.get("report_provenance_verified")) is bool)
        out.append(f"- Local Git patch mode: {mode}; report-to-commit provenance is not certified by this renderer.")
        if mode in ("merge-base-staged", "merge-base-working-tree"):
            comparison_head = receipt.get("comparison_head_commit")
            _need(type(comparison_head) is str and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", comparison_head) is not None
                  and receipt.get("head_commit") is None)
            out.append("- Merge base selected against local HEAD; candidate is a mutable net snapshot, not an immutable commit.")
        if omitted:
            out.append("- Untracked paths were omitted; the recorded changed coverage gate cannot certify complete evidence.")
    if "git_untracked_scope" in report:
        captured = _object(report["git_untracked_scope"])
        receipt = _object(report.get("git_patch"))
        files = _count(captured.get("included_files"))
        lines = _count(captured.get("textual_added_lines"))
        opaque = _count(captured.get("opaque_files"))
        digest = captured.get("snapshot_sha256")
        _need(captured.get("inclusion_requested") is True and captured.get("nonignored_only") is True
              and captured.get("atomic_snapshot") is False
              and receipt.get("mode") in ("working-tree", "unstaged", "merge-base-working-tree")
              and receipt.get("untracked_paths_omitted") is False
              and receipt.get("report_provenance_verified") is False
              and files <= 128 and opaque <= files and lines <= 200000
              and type(digest) is str and re.fullmatch(r"[0-9a-f]{64}", digest) is not None)
        out.append(f"- Explicit nonignored untracked scope: {files} files, {lines} added textual lines, "
                   f"{opaque} opaque; this was not an atomic worktree snapshot.")
    if "diff_scope" in report:
        scope = _object(report["diff_scope"])
        all_entries = _count(_object(scope.get("unfiltered")).get("entries"))
        chosen_entries = _count(_object(scope.get("selected")).get("entries"))
        _need(chosen_entries <= all_entries and type(scope.get("scope_narrowed")) is bool)
        out.append(f"- Changed-path scope: {chosen_entries}/{all_entries} entries selected; {'narrowed' if scope['scope_narrowed'] else 'not narrowed'}.")


def _finish(out: list[str], file_details: list[str]) -> str:
    if file_details:
        out.extend(["", "### Files to inspect", "", *file_details[:MAX_FILES_SHOWN]])
        if len(file_details) > MAX_FILES_SHOWN:
            out.append(f"- {len(file_details) - MAX_FILES_SHOWN} additional files omitted from this summary.")
    out.extend(["", "The JSON report is the full evidence. Saved reports do not authenticate source revisions or prove why a test/coverage outcome changed. Keep native CI tests and configured coverage gates; this summary is advisory and does not authorize a merge."])
    return "\n".join(out)


_PAIR_CHANGED = ("changed_covered", "changed_missed", "changed_excluded", "changed_unmapped", "changed_skipped_non_code")
_PAIR_EXISTING = ("existing_newly_covered", "existing_lost_coverage", "newly_excluded", "no_longer_excluded")
_PAIR_MEASUREMENT = ("no_longer_measured", "newly_measured")
_PAIR_DELETED = ("deleted_covered", "deleted_missed", "deleted_excluded")


def _python_report(report: dict) -> str:
    _need(report.get("format") == "coverage-py")
    before, after = _score(report.get("before")), _score(report.get("after"))
    summary = _object(report.get("summary"))
    _need("changed_line_coverage_pct" in summary)
    pct = summary.get("changed_line_coverage_pct")
    _check_percent(pct)
    fields = _PAIR_CHANGED + _PAIR_EXISTING + _PAIR_MEASUREMENT + _PAIR_DELETED
    totals = dict.fromkeys(fields, 0)
    details: list[str] = []
    opaque = False
    copied = False
    for raw in _rows(report.get("files")):
        row = _object(raw)
        path = _path(row.get("file"))
        data = {k: _line_list(row.get(k), k in _PAIR_EXISTING + _PAIR_MEASUREMENT) for k in fields}
        _need(sum(len(data[k]) for k in _PAIR_CHANGED) == len(set(n for k in _PAIR_CHANGED for n in data[k])))
        for k, values in data.items():
            totals[k] += len(values)
        if row.get("status") == "binary" and row.get("in_head") is True:
            opaque = True
        if row.get("status") == "copied":
            copied = True
        notes = []
        for k, label in (("changed_missed", "changed, uncovered"), ("existing_lost_coverage", "previously covered, now uncovered (mapped head lines)"),
                         ("changed_unmapped", "changed, unresolved"), ("changed_excluded", "changed, excluded"),
                         ("newly_excluded", "mapped, newly excluded"), ("no_longer_measured", "mapped, no longer measured")):
            if data[k]:
                notes.append(f"{label}: {_lines(data[k])}")
        if row.get("status") in ("binary", "path-mismatch"):
            notes.append("line identity withheld or opaque; inspect JSON source warnings")
        if notes:
            details.append(f"- {path} - " + "; ".join(notes))
    held = report.get("identity_withheld", [])
    _need(type(held) is list and all(type(item) is str for item in held))
    for k in fields:
        observed = summary.get(k)
        _need(k in summary)
        if observed is None:
            _need(bool(held) and k in _PAIR_EXISTING)
        else:
            _need(_count(observed) == totals[k])
    c, m, u = (totals[k] for k in ("changed_covered", "changed_missed", "changed_unmapped"))
    _need(pct is None or (c + m > 0 and not u and not opaque and report.get("disjoint_paths") is not True))
    out = ["## CoverWhy changed-line review (two-report Python diff)", "",
           f"- Overall measured coverage: {_pct(*before)} -> {_pct(*after)}.",
           f"- Changed lines: {c} covered, **{m} uncovered**, {totals['changed_excluded']} excluded, {u} unresolved, {totals['changed_skipped_non_code']} identified non-code.",
           f"- Changed-line coverage: {_pct(c, c + m) if pct is not None else 'N/A (not established by this report)' }."]
    lost = summary["existing_lost_coverage"]
    if lost is None:
        out.append(f"- Existing mapped coverage loss: **not established globally**; {totals['existing_lost_coverage']} observed losses in available mapped records only.")
    else:
        out.append(f"- Existing mapped lines previously covered and now uncovered: **{lost}**. Existing mapped lines newly covered: {summary['existing_newly_covered']}.")
    out.append(f"- Mapped measurement changes: {totals['no_longer_measured']} no longer measured, {totals['newly_measured']} newly measured; {totals['deleted_covered']} deleted covered lines and {totals['deleted_missed']} deleted missed lines (separate from coverage loss).")
    if report.get("scope_changed") is True:
        out.append("- Measured file scope changed; overall percentages may move even if testing did not improve.")
    if report.get("disjoint_paths") is True or held or opaque or u or report.get("source_warnings"):
        out.append("- Evidence limitations are present; inspect unmatched paths, opaque entries, or source warnings in the JSON before interpreting coverage.")
    if report.get("branch_data_ignored") is True:
        out.append("- Branch data was ignored: this is executable-line coverage only.")
    _scope_section(report, out)
    warnings = report.get("source_warnings", [])
    _need(type(warnings) is list and all(type(warning) is str for warning in warnings))
    source_failed = report.get("source_aware") is True and any(
        warning.endswith(": source file not found under --source-root")
        or ": could not read source for multiline mapping (" in warning
        or ": could not parse source for multiline mapping (" in warning
        for warning in warnings)
    complete = (pct is not None and not held and not opaque and not copied and not u
                and report.get("disjoint_paths") is not True and not source_failed
                and _head_integrity_clean(report))
    _gate(report, out, c, c + m, evidence_complete=complete)
    return _finish(out, details)


_BRANCH_METRICS = {"coverage-py": "coverage_py_distinct_branch_arcs",
                   "lcov": "lcov_distinct_branch_outcomes",
    "cobertura": "cobertura_condition_outcome_aggregates",
    "jacoco": "jacoco_bytecode_branch_outcomes",
    "clover": "clover_condition_outcomes"}


def _branch_section(parent: dict, fmt: Any, out: list[str], details: list[str]) -> None:
    if "changed_branch_evidence" not in parent:
        _need("changed_branch_gate" not in parent)
        return
    evidence = _object(parent["changed_branch_evidence"])
    _need(fmt in _BRANCH_METRICS and evidence.get("format") == fmt and evidence.get("metric") == _BRANCH_METRICS[fmt])
    status = evidence.get("status")
    _need(status in ("complete", "inconclusive", "no_measured_changed_branches"))
    fields = ("covered", "missed", "branchless_lines", "unmeasured_lines", "unknown_lines", "opaque_files")
    expected = {key: _count(_object(evidence.get("counts")).get(key)) for key in fields}
    totals = dict.fromkeys(fields, 0)
    for raw in _rows(evidence.get("files")):
        row = _object(raw)
        path = _path(row.get("path"))
        row_status = row.get("status")
        _need(row_status in ("opaque", "observed", "unknown", "no_changed_lines"))
        totals["opaque_files"] += int(row_status == "opaque")
        branch_lines: list[int] = []
        missed_lines: list[int] = []
        for raw_branch in _rows(row.get("branches")):
            item = _object(raw_branch)
            line = _line(item.get("line"))
            covered, missed = _count(item.get("covered")), _count(item.get("missed"))
            _need(covered + missed > 0)
            branch_lines.append(line)
            if missed:
                missed_lines.append(line)
            totals["covered"] += covered
            totals["missed"] += missed
        data = {k: _line_list(row.get(k)) for k in ("branchless", "unmeasured", "unknown")}
        all_lines = branch_lines + [n for values in data.values() for n in values]
        _need(len(all_lines) == len(set(all_lines)))
        if row_status == "no_changed_lines":
            _need(not all_lines)
        elif row_status in ("unknown", "opaque"):
            _need(not branch_lines and not data["branchless"] and not data["unmeasured"])
        else:
            _need(not data["unknown"])
        for key, values in data.items():
            totals[key + "_lines"] += len(values)
        notes = [f"recorded branch outcomes missed on lines: {_lines(sorted(missed_lines))}"] if missed_lines else []
        for key, label in (("unmeasured", "no branch/line measurement"), ("unknown", "branch evidence unresolved")):
            if data[key]:
                notes.append(f"{label}: {_lines(data[key])}")
        if row_status == "opaque":
            notes.append("opaque branch evidence")
        if notes:
            details.append(f"- {path} - branch outcomes: " + "; ".join(notes))
    _need(expected == totals)
    covered, missed = totals["covered"], totals["missed"]
    total = covered + missed
    pct = evidence.get("coverage_percent")
    observed = evidence.get("observed_coverage_percent")
    _check_percent(pct)
    _check_percent(observed)
    _need((observed is not None) == bool(total) and (pct is not None) == (status == "complete"))
    _need(type(evidence.get("source_verified")) is bool)
    incomplete = totals["unknown_lines"] or totals["unmeasured_lines"] or totals["opaque_files"] or _count(evidence.get("report_note_count")) or _count(evidence.get("report_incomplete_count"))
    _need(status != "complete" or (not incomplete and total > 0 and evidence["source_verified"]))
    _need(status != "no_measured_changed_branches" or (not total and not incomplete))
    out.extend(["", "### Changed branch outcomes (separate from lines)", "",
        f"- Evidence status: **{cast(str, status).replace('_', ' ')}**; producer metric: `{_BRANCH_METRICS[fmt]}`.",
        f"- {covered} covered, **{missed} missed** outcomes; {totals['branchless_lines']} branchless lines, {totals['unmeasured_lines']} unmeasured, {totals['unknown_lines']} unresolved; {totals['opaque_files']} opaque files.",
        "- Coverage among observed branch outcomes only: " + (_pct(covered, total) if total else "N/A (no measured branch outcomes)") + ".",
        "- Overall changed-branch coverage: " + (_pct(covered, total) if status == "complete" else "N/A (not established)") + ".",
        "- Producer-specific branch outcome counts are not interchangeable with changed-line coverage or cross-producer branch identities."])
    _gate(parent, out, covered, total, branch=True, evidence_complete=status == "complete")


def _full_line_section(parent: dict, fmt: Any, out: list[str], details: list[str]) -> None:
    """Validate and project a separately requested fully covered line metric."""
    key, gate_key = "fully_covered_line_evidence", "fully_covered_line_gate"
    if key not in parent:
        _need(gate_key not in parent)
        return
    _need("shard_merge" not in parent)
    report = _object(parent[key])
    _need(report.get("format") == fmt
          and report.get("metric") == "changed_measured_line_hit_and_all_recorded_branch_outcomes")
    status = report.get("status")
    _need(status in ("complete", "inconclusive", "no_measured_changed_lines")
          and type(report.get("source_verified")) is bool
          and report.get("record_provenance_verified") is False)
    fields = ("fully_covered", "not_fully_covered", "branchful_fully_covered",
              "branchful_not_fully_covered", "branchless_covered", "branchless_uncovered",
              "partial_branch_lines", "unknown_lines", "unmeasured_lines")
    expected = {k: _count(_object(report.get("counts")).get(k)) for k in (*fields, "opaque_files")}
    totals = dict.fromkeys(expected, 0)
    paths = set()
    for raw in _rows(report.get("files")):
        row = _object(raw)
        path = _path(row.get("path"))
        _need(row["path"] not in paths)
        paths.add(row["path"])
        row_status = row.get("status")
        _need(row_status in ("observed", "inconclusive", "opaque", "no_changed_lines"))
        totals["opaque_files"] += int(row_status == "opaque")
        sets = {k: set(_line_list(row.get(k))) for k in fields}
        fully, not_fully, unknown, unmeasured = (sets[k] for k in ("fully_covered", "not_fully_covered", "unknown_lines", "unmeasured_lines"))
        _need(sum(map(len, (fully, not_fully, unknown, unmeasured))) == len(fully | not_fully | unknown | unmeasured))
        _need(fully == sets["branchful_fully_covered"] | sets["branchless_covered"]
              and not (sets["branchful_fully_covered"] & sets["branchless_covered"]))
        _need(not_fully == sets["branchful_not_fully_covered"] | sets["branchless_uncovered"]
              and not (sets["branchful_not_fully_covered"] & sets["branchless_uncovered"]))
        _need(sets["partial_branch_lines"] <= sets["branchful_not_fully_covered"])
        for k in fields:
            totals[k] += len(sets[k])
        if not_fully or unknown or unmeasured:
            details.append(f"- {path} - fully-covered-line review: not fully covered: {_lines(sorted(not_fully))}; "
                           f"unmeasured: {_lines(sorted(unmeasured))}; unresolved: {_lines(sorted(unknown))}")
    _need(totals == expected)
    covered, measured = totals["fully_covered"], totals["fully_covered"] + totals["not_fully_covered"]
    percent = report.get("coverage_percent")
    _check_percent(percent)
    _check_percent(report.get("observed_subset_coverage_percent"))
    complete = status == "complete"
    _need((percent is not None) == complete
          and (not complete or (measured > 0 and report["source_verified"] and not _untracked_omitted(parent)
                                and not (totals["unknown_lines"] or totals["unmeasured_lines"] or totals["opaque_files"]))))
    out.extend(["", "### Fully covered changed-line metric (separate from branch-outcome ratio)",
                "- A measured line must be hit and every recorded branch outcome on it covered.",
                f"- {covered} fully covered, **{measured - covered} not fully covered**; "
                f"{totals['partial_branch_lines']} partial branch lines, {totals['unknown_lines']} unresolved, "
                f"{totals['unmeasured_lines']} not measured; {totals['opaque_files']} opaque files.",
                "- Fully covered changed-line percentage: " + (_pct(covered, measured) if complete else "N/A (not established)") + "."])
    gate = parent.get(gate_key)
    if gate is None:
        _need(gate_key not in parent)
        out.append("- Fully covered changed-line gate: not recorded.")
        return
    gate = _object(gate)
    threshold = gate.get("threshold")
    _need(type(threshold) is str and len(threshold) <= 100)
    threshold = cast(str, threshold)
    minimum = parse_threshold(threshold, name="saved fully covered line threshold", maximum=100)
    passed = bool(complete and measured and 100 * covered >= minimum * measured)
    failures = gate.get("failures")
    _need(type(failures) is list and all(type(f) is str for f in failures) and bool(failures) is not passed)
    _need(gate.get("status") == ("pass" if passed else "fail")
          and gate.get("complete") is complete
          and _count(gate.get("covered")) == covered and _count(gate.get("measured")) == measured)
    # Threshold is rendered as a bounded exact canonical number, never raw
    # saved unchecked text (parse_threshold accepts exact numeric input).
    _need(re.fullmatch(r"[+-]?(?:[0-9]+/[0-9]+|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)", threshold) is not None)
    out.append(f"- Fully covered changed-line gate recorded by the saved report: **{'PASS' if passed else 'FAIL'}** "
               f"(threshold {threshold}%; complete evidence: {'yes' if complete else 'no'}). This renderer does not rerun it.")


def _disjoint_module_line_section(report: dict, out: list[str]) -> None:
    """Validate distinct caller-attested module receipts in saved line evidence."""
    from coverwhy_multi_report import _module_alias, _module_path
    from coverwhy_line_diff import _path as evidence_path
    _need(report.get("format") in ("lcov", "cobertura")
          and "modules" not in report and report.get("branch_merge_supported") is False
          and "branch_counts" in report and report["branch_counts"] is None)
    attestation = _object(report.get("module_attestation"))
    revision = attestation.get("source_revision")
    _need(attestation.get("caller_attested") is True and attestation.get("independently_verified") is False
          and type(revision) is str and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", cast(str, revision)) is not None)
    modules = _rows(report.get("disjoint_modules"))
    _need(2 <= len(modules) <= 16)
    prefixes: set[str] = set()
    receipts: set[str] = set()
    for raw in modules:
        module = _object(raw)
        prefix = module.get("module_prefix")
        _need(type(prefix) is str and _module_path(cast(str, prefix)) == prefix)
        alias = _module_alias(cast(str, prefix))
        _need(not any(alias == prior or alias.startswith(prior + "/") or prior.startswith(alias + "/")
                      for prior in prefixes))
        prefixes.add(alias)
        for key in ("report_sha256", "configuration_sha256"):
            digest = module.get(key)
            _need(type(digest) is str and re.fullmatch(r"[0-9a-f]{64}", cast(str, digest)) is not None)
        report_digest = cast(str, module["report_sha256"])
        _need(report_digest not in receipts)
        receipts.add(report_digest)
        producer, root = module.get("producer"), module.get("report_root")
        _need(type(producer) is str and 0 < len(producer) <= 256 and producer.isprintable() and bool(producer.strip()))
        _need(type(root) is str and (not root or evidence_path(cast(str, root), False, allow_root=True) == root and "\\" not in root))
        _need(_count(module.get("files")) > 0 and _count(module.get("measured_lines")) > 0)
    out.extend(["", "### Disjoint explicit module line aggregation",
                f"- {len(modules)} non-overlapping module prefixes and individually SHA-bound report receipts.",
                "- Revision, producer, configuration and ownership are caller-attested, not independently verified.",
                "- No cross-module shard OR or aggregate branch equivalence is asserted."])


def _module_route_consistency(evidence: dict, parent: dict) -> None:
    """Reject combinations that the explicit module line-only routes cannot emit."""
    if not any(key in evidence for key in ("modules", "disjoint_modules", "module_attestation", "branch_merge_supported")):
        return
    # Both module receipt routes are line-only and cannot be mixed with a
    # different shard contract or a separately claimed non-module metric.
    _need(not any(key in parent for key in (
        "shard_merge", "observed_changed_line_gate", "changed_branch_evidence",
        "changed_branch_gate", "fully_covered_line_evidence", "fully_covered_line_gate",
        "no_applicable_decision", "git_untracked_scope")))
    if parent is not evidence:
        _need(parent.get("mode") == "candidate-diff")
    if "git_patch" in parent:
        receipt = _object(parent["git_patch"])
        attestation = _object(evidence.get("module_attestation"))
        head = receipt.get("head_commit")
        _need(receipt.get("mode") in ("committed", "merge-base")
              and receipt.get("untracked_paths_omitted") is False
              and type(head) is str and head == attestation.get("source_revision"))


def _module_line_section(report: dict, out: list[str]) -> None:
    """Validate the saved explicit module receipts before describing a union."""
    if "disjoint_modules" in report:
        _disjoint_module_line_section(report, out)
        return
    if not any(k in report for k in ("modules", "module_attestation", "branch_merge_supported")):
        return
    _need(report.get("format") == "jacoco" and report.get("metric") == "jacoco_instruction_line"
          and report.get("branch_merge_supported") is False and "branch_counts" in report
          and report["branch_counts"] is None)
    attestation = _object(report.get("module_attestation"))
    _need(attestation.get("caller_attested") is True and attestation.get("independently_verified") is False)
    revision, producer = attestation.get("source_revision"), attestation.get("producer")
    _need(type(revision) is str and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", cast(str, revision)) is not None
          and type(producer) is str and 0 < len(producer) <= 256 and producer.isprintable() and bool(producer.strip()))
    modules = _rows(report.get("modules"))
    _need(1 <= len(modules) <= 16)
    prefixes, receipts = set(), set()
    from coverwhy_line_diff import _path as evidence_path, _relative
    for raw in modules:
        module = _object(raw)
        prefix = module.get("project_prefix")
        _need(type(prefix) is str and prefix not in prefixes
              and (not prefix or _relative(evidence_path(cast(str, prefix), False)) == prefix))
        prefixes.add(prefix)
        config = module.get("configuration_sha256")
        _need(type(config) is str and re.fullmatch(r"[0-9a-f]{64}", cast(str, config)) is not None)
        report_hashes = _rows(module.get("report_sha256"))
        _need(1 <= len(report_hashes) <= 16)
        for digest in report_hashes:
            _need(type(digest) is str and re.fullmatch(r"[0-9a-f]{64}", cast(str, digest)) is not None and digest not in receipts)
            receipts.add(digest)
        _count(module.get("files"))
        _need(_count(module.get("covered_lines")) <= _count(module.get("measured_lines")))
    _need(2 <= len(receipts) <= 16)
    out.extend(["", "### JaCoCo explicit module line union",
                f"- {len(modules)} explicit module prefixes, {len(receipts)} individually SHA-bound report receipts.",
                "- Same-module line hits may be combined only over compatible declared scope; separate prefixes retain distinct file identities.",
                "- Source revision/producer/configuration are caller-attested, not independently verified. Aggregate branch or instruction identity OR is unsupported."])


def _candidate_report(report: dict, parent: Optional[dict] = None) -> str:
    fmt = report.get("format")
    _need(fmt in ("coverage-py", "lcov", "cobertura", "jacoco", "clover"))
    status = report.get("status")
    _need(status in ("complete", "inconclusive", "no_measured_changed_lines"))
    counts = _object(report.get("counts"))
    fields: tuple[str, ...] = ("covered", "uncovered", "unmeasured", "unknown")
    has_python_proof = "non_code" in counts
    if has_python_proof:
        _need(fmt == "coverage-py" and type(report.get("immutable_source_non_code_verified")) is bool)
        fields += ("non_code",)
    expected = {k: _count(counts.get(k)) for k in fields + ("opaque_files",)}
    totals = dict.fromkeys(fields + ("opaque_files",), 0)
    details: list[str] = []
    for raw in _rows(report.get("files")):
        row = _object(raw)
        path = _path(row.get("path"))
        row_status = row.get("status")
        _need(row_status in ("opaque", "observed", "unknown", "no_changed_lines"))
        totals["opaque_files"] += int(row_status == "opaque")
        data = {k: _line_list(row.get(k)) for k in fields}
        _need(sum(len(v) for v in data.values()) == len(set(n for v in data.values() for n in v)))
        if row_status in ("opaque", "no_changed_lines"):
            _need(not any(data.values()))
        elif row_status == "unknown":
            _need(bool(data["unknown"]) and not any(data[k] for k in fields if k != "unknown"))
        else:
            _need(not data["unknown"])
        for k, values in data.items():
            totals[k] += len(values)
        notes = [f"{label}: {_lines(data[k])}" for k, label in (("uncovered", "changed, uncovered"), ("unmeasured", "changed, not measured"), ("unknown", "changed, unresolved")) if data[k]]
        if row_status == "opaque":
            notes.append("opaque change; changed line identities unavailable")
        if notes:
            details.append(f"- {path} - " + "; ".join(notes))
    _need(expected == totals)
    c, m, u, unknown = (totals[k] for k in ("covered", "uncovered", "unmeasured", "unknown"))
    if has_python_proof:
        _need(not totals["non_code"] or (report.get("source_verified") is True or status != "complete"))
    pct = report.get("coverage_percent")
    _need("coverage_percent" in report)
    _check_percent(pct)
    if parent is not None:
        observed_subset = report.get("observed_subset_coverage_percent")
        _check_percent(observed_subset)
        _need(status == "complete" or pct is None)
        _need((pct is not None or observed_subset is not None) == bool(c + m))
    else:
        _need((pct is None) == (c + m == 0))
    _need(status != "complete" or (not u and not unknown and not totals["opaque_files"] and c + m > 0
                                    and report.get("source_verified") is True))
    _need(status != "no_measured_changed_lines" or (not (c + m) and not unknown and not totals["opaque_files"]))
    out = [f"## CoverWhy changed-line review (candidate {fmt} report)", "",
           f"- Evidence status: **{cast(str, status).replace('_', ' ')}**.",
           f"- Changed lines: {c} covered, **{m} uncovered**, {u} not measured, {unknown} unresolved; {totals['opaque_files']} opaque files.",
           f"- Coverage among measured changed lines only: {_pct(c, c + m)}.",
           "- A candidate-only report cannot establish whether existing lines lost coverage or why total coverage moved. Supply comparable base and head reports where supported."]
    if has_python_proof:
        out.append(f"- Source-proved plain Python non-code additions: {totals['non_code']} (excluded from the measured denominator).")
    if parent is not None and "before" in parent and "after" in parent:
        out.insert(2, f"- Overall report coverage (separate from patch evidence): {_pct(*_score(parent['before']))} -> {_pct(*_score(parent['after']))}.")
    if status != "complete":
        out.append("- Overall changed-line coverage: N/A (not established); the measured subset above is descriptive only.")
        out.append("- Incomplete or absent measurements are not evidence of covered or non-executable code.")
    if report.get("source_verified") is not True:
        out.append("- Candidate source was not verified against the patch by the report producer.")
    gate_parent = parent if parent is not None else report
    _scope_section(gate_parent, out)
    _module_route_consistency(report, gate_parent)
    # Exact modern adapters emit both integrity counters. Missing counters
    # may be displayed in historical advisory receipts, but cannot justify
    # a recorded complete gate or an immutable zero-line waiver.
    integrity_clean = all(type(report.get(key)) is int and report[key] == 0
                          for key in ("report_note_count", "report_incomplete_count"))
    head_clean = _head_integrity_clean(gate_parent)
    _gate(gate_parent, out, c, c + m, evidence_complete=(status == "complete"
          and pct is not None and integrity_clean and head_clean),
          no_applicable_evidence=(status == "no_measured_changed_lines"
          and not (c + m + u + unknown + totals["opaque_files"])
          and integrity_clean and head_clean))
    if parent is not None:
        _observed_gate_summary(parent, report, out, c, c + m, u)
    _module_line_section(report, out)
    if parent is not None:
        _branch_section(parent, fmt, out, details)
        _full_line_section(parent, fmt, out, details)
    return _finish(out, details)


def render_markdown(report: Any) -> str:
    report = _object(report)
    _need("changed_quality_gate" not in report)
    if ("fully_covered_line_evidence" in report or "fully_covered_line_gate" in report
            or "observed_changed_line_gate" in report):
        # A new gate must never be silently hidden by a legacy saved schema.
        _need(report.get("mode") == "candidate-diff" and "changed_line_evidence" in report)
    if "changed_branch_evidence" in report or "changed_branch_gate" in report:
        # Never hide an incompatible branch gate behind line-only rendering.
        _need("changed_line_evidence" in report and report.get("mode") != "python-diff")
    if report.get("mode") == "python-diff":
        return _python_report(report)
    if "changed_line_evidence" in report:
        return _candidate_report(_object(report["changed_line_evidence"]), report)
    return _candidate_report(report)


def _pairs(pairs: list[tuple[str, Any]]) -> dict:
    out = {}
    for k, v in pairs:
        _need(k not in out)
        out[k] = v
    return out


def _bad_constant(value: str) -> None:
    raise ValueError(_ERROR)


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("report", help="explicit saved CoverWhy changed-line JSON report")
    args = parser.parse_args(argv)
    try:
        data = read_selected_bytes(args.report, MAX_INPUT)
        report = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_pairs, parse_constant=_bad_constant)
        result = render_markdown(report)
    except (ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError):
        print(_ERROR, file=sys.stderr)
        return 2
    return emit_stdout(result)


if __name__ == "__main__":
    raise SystemExit(main())
