"""Separate changed-line coverage with every recorded branch outcome required.

An explicitly measured branchless line keeps its ordinary hit status. A
branchful line is fully covered only if it is hit and all recorded outcomes
are covered. Missing branch metadata is not evidence of branchlessness.
"""
from __future__ import annotations

from fractions import Fraction
import json
from pathlib import Path
import sys
from typing import Any, Optional

from coverwhy import MAX_REPORT_BYTES, _percent_text, parse_threshold
from coverwhy_branch_diff import _adapter, _compare_branch_profile
from coverwhy_line_diff import _compare_profile, _report_paths

FORMATS = ("coverage-py", "lcov", "cobertura", "jacoco", "clover")


def compare_fully_covered_changed_lines(data: bytes | str, fmt: str, diff_text: str, *,
                                        source_root: Optional[Path] = None,
                                        report_root: Optional[str] = None,
                                        project_prefix: Optional[str] = None,
                                        normalize_separators: bool = False,
                                        diff_include: Optional[tuple[str, ...]] = None,
                                        diff_exclude: tuple[str, ...] = (),
                                        minimum: Optional[str] = None) -> dict[str, Any]:
    """Use one validated producer's compatible line and branch identities."""
    if fmt not in FORMATS or type(normalize_separators) is not bool:
        raise ValueError("select one explicit supported line/branch report format")
    if not isinstance(diff_text, str) or len(diff_text) > MAX_REPORT_BYTES or len(diff_text.encode("utf-8")) > MAX_REPORT_BYTES:
        raise ValueError("invalid or oversized Git diff")
    if not isinstance(data, (bytes, str)) or len(data) > MAX_REPORT_BYTES:
        raise ValueError("invalid or oversized coverage report")
    if isinstance(data, str) and len(data.encode("utf-8")) > MAX_REPORT_BYTES:
        raise ValueError("invalid or oversized coverage report")
    if minimum is not None and type(minimum) is not str:
        raise ValueError("minimum must be an exact threshold string")
    threshold = parse_threshold(minimum, name="minimum fully covered changed line percent", maximum=100) if minimum is not None else None
    parsed = _adapter(data, fmt, project_prefix, report_root, normalize_separators)
    common: dict[str, Any] = dict(source_root=source_root, report_root=report_root, normalize_separators=normalize_separators,
                  diff_include=diff_include, diff_exclude=diff_exclude)
    # The same BranchProfile supplies both projections. No independent
    # cross-format path matching or summary-only branch guess is involved.
    line = _compare_profile(parsed.profile, parsed.measured_lines, parsed.uncertain, fmt, diff_text, **common)
    branch = _compare_branch_profile(parsed, fmt, diff_text, **common)
    # LCOV exporters can emit BRF:0/BRH:0 even when branch instrumentation
    # was not enabled (for example cargo-llvm-cov without --branch).
    # Preserve the ordinary and recorded-branch projections, but do not
    # classify measured lines from an empty branch section as fully covered.
    lcov_without_branch_records = set()
    if fmt == "lcov" and any(not records for records in parsed.branches.values()):
        incomplete = parsed.uncertain | frozenset(path for path, _ in parsed.profile.incomplete)
        mapped, _ = _report_paths(parsed.branches, incomplete, report_root, normalize_separators)
        lcov_without_branch_records = {path for path, records in mapped.items() if not records}
    line_rows, branch_rows = line["files"], branch["files"]
    if len(line_rows) != len(branch_rows):
        raise ValueError("line and branch selected file scopes disagree")
    rows = []
    counters = ("fully_covered", "not_fully_covered", "branchful_fully_covered", "branchful_not_fully_covered",
                "branchless_covered", "branchless_uncovered", "partial_branch_lines", "unknown_lines", "unmeasured_lines")
    counts = {key: 0 for key in counters}
    counts["opaque_files"] = 0
    zero_branch_scope = False
    for ordinary, outcomes in zip(line_rows, branch_rows):
        if ordinary["path"] != outcomes["path"]:
            raise ValueError("line and branch selected path identities disagree")
        row: dict[str, Any] = dict(path=ordinary["path"], status="observed")
        row.update({key: [] for key in counters})
        hit, missed = set(ordinary["covered"]), set(ordinary["uncovered"])
        branch_ids = {value["line"]: value for value in outcomes["branches"]}
        branchless = set(outcomes["branchless"])
        unknown = set(ordinary["unknown"]) | set(outcomes["unknown"])
        if ordinary["path"] in lcov_without_branch_records:
            # Even an ordinary measured miss has unknown branch classification.
            # The ordinary counters still correctly retain that hit or miss.
            zero_branch_scope |= bool(hit or missed)
            unknown.update(hit | missed)
        unmeasured = set(ordinary["unmeasured"]) | set(outcomes["unmeasured"])
        opaque = ordinary["status"] == "opaque" or outcomes["status"] == "opaque"
        if opaque:
            counts["opaque_files"] += 1
            row["status"] = "opaque"
        for nr in sorted(hit | missed):
            if nr in unknown:
                continue
            if nr in unmeasured:
                continue
            if nr in branch_ids:
                record = branch_ids[nr]
                if record["covered"] and record["missed"]:
                    row["partial_branch_lines"].append(nr)
                full = nr in hit and record["covered"] > 0 and record["missed"] == 0
                category = "branchful_fully_covered" if full else "branchful_not_fully_covered"
            elif nr in branchless:
                full = nr in hit
                category = "branchless_covered" if full else "branchless_uncovered"
            else:
                unknown.add(nr)
                continue
            row[category].append(nr)
            row["fully_covered" if full else "not_fully_covered"].append(nr)
        # A branch outcome can be reported at a coordinate without a line
        # coverpoint. It is not an ordinary measured line for this metric.
        unmeasured.update(set(branch_ids) - hit - missed - unknown)
        row["unknown_lines"] = sorted(unknown)
        row["unmeasured_lines"] = sorted(unmeasured - unknown)
        if not opaque and (unknown or unmeasured):
            row["status"] = "inconclusive"
        elif not opaque and not (hit or missed):
            row["status"] = "no_changed_lines"
        for key in counters:
            counts[key] += len(row[key])
        rows.append(row)

    n = counts["fully_covered"] + counts["not_fully_covered"]
    verified = line["source_verified"] is True and branch["source_verified"] is True
    complete = bool(n and verified and line["status"] == "complete"
                    and branch["status"] in ("complete", "no_measured_changed_branches")
                    and not (counts["unknown_lines"] or counts["unmeasured_lines"] or counts["opaque_files"]))
    status = ("complete" if complete else "no_measured_changed_lines"
              if line["status"] == "no_measured_changed_lines" and not counts["opaque_files"] else "inconclusive")
    pct = _percent_text(100 * counts["fully_covered"] / n, counts["fully_covered"] in (0, n)) if n else None
    ordinary_count = line["counts"]["covered"] + line["counts"]["uncovered"]
    ordinary_pct = (_percent_text(100 * line["counts"]["covered"] / ordinary_count,
                                  line["counts"]["covered"] in (0, ordinary_count)) if ordinary_count else None)
    limits: list[str] = ["A line must be hit, and every recorded branch outcome on that line covered if explicitly branchful.",
                          "Explicit measured branchless lines keep ordinary hit status; disabled, missing, ambiguous or incomplete branch evidence does not imply branchless.",
                          "Branch-only coordinates are not measured lines; no branch or line identity OR across reports or producers is inferred.",
                          "Matching candidate source text is not independent report provenance."]
    if zero_branch_scope:
        limits.append("An LCOV source section with no branch records, even with BRF:0/BRH:0, "
                                "cannot establish enabled branch instrumentation; its changed measured lines "
                                "are unresolved for this metric.")
    result = dict(format=fmt, metric="changed_measured_line_hit_and_all_recorded_branch_outcomes",
                  status=status, counts=counts, files=rows,
                  coverage_percent=pct if complete else None, observed_subset_coverage_percent=pct,
                  source_verified=verified,
                  record_provenance_verified=False,
                  ordinary_line_coverage=dict(counts=line["counts"], status=line["status"],
                                              coverage_percent=ordinary_pct if line["status"] == "complete" else None),
                  branch_outcome_coverage=dict(counts=branch["counts"], metric=branch["metric"],
                                               status=branch["status"], coverage_percent=branch["coverage_percent"]),
                  limits=limits)
    if diff_include is not None or diff_exclude:
        from coverwhy_diff_scope import select_patch
        result["diff_scope"] = select_patch(diff_text, include=diff_include or (), exclude=diff_exclude,
                                            normalize_separators=normalize_separators).as_dict()
    if threshold is not None:
        passed = bool(complete and Fraction(100 * counts["fully_covered"], n) >= threshold)
        result["fully_covered_line_gate"] = dict(status="pass" if passed else "fail", complete=complete,
                                                  covered=counts["fully_covered"], measured=n, threshold=minimum)
    return result


def main(argv: Optional[list[str]] = None) -> int:
    from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes

    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--format", choices=FORMATS, required=True)
    parser.add_argument("--diff", type=Path, required=True)
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--report-root")
    parser.add_argument("--project-prefix")
    parser.add_argument("--normalize-separators", action="store_true")
    parser.add_argument("--diff-include", action="append", default=[])
    parser.add_argument("--diff-exclude", action="append", default=[])
    parser.add_argument("--min-fully-covered-changed-lines")
    args = parser.parse_args(argv)
    try:
        result = compare_fully_covered_changed_lines(read_selected_bytes(args.report, MAX_REPORT_BYTES),
            args.format, read_selected_bytes(args.diff, MAX_REPORT_BYTES).decode("utf-8-sig"),
            source_root=args.source_root, report_root=args.report_root, project_prefix=args.project_prefix,
            normalize_separators=args.normalize_separators, diff_include=tuple(args.diff_include) or None,
            diff_exclude=tuple(args.diff_exclude), minimum=args.min_fully_covered_changed_lines)
        output = json.dumps(result, ensure_ascii=True, sort_keys=True).replace("##[", "#\\u0023[")
    except (ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError):
        print("Invalid or incomplete line and branch coverage input.", file=sys.stderr)
        return 2
    rc = emit_stdout(output)
    return rc if rc else int(result.get("fully_covered_line_gate", {}).get("status") == "fail")


if __name__ == "__main__":
    raise SystemExit(main())
