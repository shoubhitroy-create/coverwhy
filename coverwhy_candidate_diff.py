"""Review changed-line coverage from candidate reports only, without a baseline.

Input coverage reports and Git scope are independently selected. Source text
verification and same-revision shard attestations are not report provenance.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from fractions import Fraction
import json
from pathlib import Path
import sys
from typing import Any, NoReturn, Optional

from coverwhy import (
    MAX_REPORT_BYTES, Profile, __version__, _check_single_thresholds, _decode_json,
    _escape_unprintable_output, _exit_code, _has_diff, _label_diff_scope,
    _percent_text, _prepare_diff, _printable, _read_diff, _scope_notices,
    parse_threshold,
)
from coverwhy_branch_diff import compare_changed_branches, evaluate_changed_branch_threshold
from coverwhy_java_line_profiles import compare_java_changed_lines
from coverwhy_line_diff import _compare_profile, compare_changed_lines
from coverwhy_multi_report import MAX_REPORTS, merge_line_reports
from pydiff import parse_coverage_py_lines

_FORMATS = ("coverage-py", "lcov", "cobertura", "jacoco", "clover")
_MERGE_FORMATS = ("coverage-py", "lcov", "cobertura")


def _parser() -> argparse.ArgumentParser:
    class SafeParser(argparse.ArgumentParser):
        def error(self, message: str) -> NoReturn:
            super().error(_printable(message))

    parser = SafeParser(description=__doc__)
    parser.add_argument("reports", type=Path, nargs="+", help="one candidate report, or 2–32 compatible line-report shards")
    parser.add_argument("--format", dest="fmt", choices=_FORMATS, required=True, help="explicit coverage report format")
    parser.add_argument("--diff", type=Path, metavar="PATCH", help="saved Git unified patch")
    parser.add_argument("--git-root", type=Path, metavar="DIR", help="explicit trusted local Git worktree root instead of --diff")
    parser.add_argument("--git-mode", choices=("committed", "merge-base", "staged", "working-tree", "unstaged"))
    parser.add_argument("--git-base", metavar="REF")
    parser.add_argument("--git-head", metavar="REF")
    parser.add_argument("--source-root", type=Path, metavar="DIR", help="candidate source for literal hunk verification; required for a measured gate")
    parser.add_argument("--report-root", action="append", metavar="PREFIX", help="one exact path prefix per input (empty string means none)")
    parser.add_argument("--project-prefix", metavar="PREFIX", help="explicit JaCoCo source prefix; empty if Git-relative")
    parser.add_argument("--normalize-separators", action="store_true")
    parser.add_argument("--diff-include", action="append", default=[], metavar="GLOB")
    parser.add_argument("--diff-exclude", action="append", default=[], metavar="GLOB")
    parser.add_argument("--same-revision-and-config", action="store_true", help="attest shard revision/configuration compatibility (not independent provenance)")
    parser.add_argument("--min-changed-coverage", metavar="PCT")
    parser.add_argument("--branch-shard-attestations", type=Path, metavar="JSON",
                        help="one exact report SHA/revision/configuration/producer receipt per branch shard")
    parser.add_argument("--changed-branches", action="store_true", help="separate recorded branch outcomes; OR only explicit exact-identity attested shards")
    parser.add_argument("--min-changed-branch-coverage", metavar="PCT")
    parser.add_argument("--allow-no-applicable", action="store_true", help="permit only a proved zero-addition immutable Git line scope; no coverage score")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true")
    output.add_argument("--quiet", "-q", action="store_true", help="only errors and failed thresholds")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _inputs(args: argparse.Namespace) -> list[bytes]:
    if not 1 <= len(args.reports) <= MAX_REPORTS:
        raise ValueError(f"provide 1 to {MAX_REPORTS} candidate reports")
    if args.report_root is not None and len(args.report_root) != len(args.reports):
        raise ValueError("provide exactly one --report-root per report (empty string means none)")
    if args.fmt == "jacoco":
        if args.project_prefix is None or args.report_root is not None:
            raise ValueError("JaCoCo requires an explicit project prefix, not report roots")
    elif args.project_prefix is not None:
        raise ValueError("--project-prefix requires JaCoCo")
    multi = len(args.reports) > 1
    if multi and args.fmt not in _MERGE_FORMATS:
        raise ValueError("shard OR supports only coverage-py, LCOV or Cobertura lines")
    branch_requested = args.changed_branches or args.min_changed_branch_coverage is not None
    if args.branch_shard_attestations is not None and (not multi or not branch_requested):
        raise ValueError("--branch-shard-attestations requires multiple reports and explicit changed-branch review")
    if multi and branch_requested:
        from coverwhy_branch_merge import MAX_SHARDS
        if (args.fmt not in ("coverage-py", "lcov") or len(args.reports) > MAX_SHARDS
                or args.branch_shard_attestations is None or not args.same_revision_and_config):
            raise ValueError("branch OR requires 2–16 exact-identity LCOV/coverage.py shards, receipts and revision/configuration attestation")
        if args.normalize_separators:
            raise ValueError("branch OR requires exact canonical report paths, not separator normalization")
        if args.report_root is not None and len(set(args.report_root)) != 1:
            raise ValueError("branch OR requires one identical explicit report-root mapping across shards")
        if args.git_root is not None and args.git_mode not in ("committed", "merge-base"):
            raise ValueError("branch OR with native Git requires an immutable committed or merge-base patch")
    if not multi and args.same_revision_and_config:
        raise ValueError("revision/configuration attestation applies to multiple report shards")
    args.exclude = []   # Shared Git/scope validation; no legacy whole-report filter.
    if not _has_diff(args):
        raise ValueError("provide --diff or an explicit local Git scope")
    _prepare_diff(args)
    _read_diff(args)
    # Require a source root supplied as a directory when explicitly requested,
    # even if the patch has no candidate additions.
    if args.source_root is not None and not args.source_root.is_dir():
        raise ValueError("source root must be an existing directory")
    remaining = MAX_REPORT_BYTES
    reports = []
    for path in args.reports:
        if not path.is_file():
            raise ValueError("expected a regular candidate report file")
        with path.open("rb") as stream:
            data = stream.read(remaining + 1)
        remaining -= len(data)
        if remaining < 0:
            raise ValueError("combined candidate reports exceed the aggregate report byte limit")
        reports.append(data)
    return reports


def _line_evidence(args: argparse.Namespace, reports: list[bytes], scope: dict[str, Any]) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    roots = [root or None for root in args.report_root] if args.report_root is not None else None
    root = roots[0] if roots else None
    common = dict(source_root=args.source_root, normalize_separators=args.normalize_separators, **scope)
    if len(reports) > 1:
        merged = merge_line_reports(reports, args.fmt, report_roots=roots,
                                    normalize_separators=args.normalize_separators,
                                    same_revision_and_config=args.same_revision_and_config)
        hits: dict[str, dict[int, bool]] = merged["line_hits"]
        profile = Profile({path: (sum(records.values()), len(records)) for path, records in hits.items()},
                          args.fmt, "lines", {}, branch_data_present=merged["branch_data_present"],
                          notes=tuple(merged["reasons"]))
        # Incomplete shard inventory cannot certify any exact changed line,
        # even where the measured subset happens to meet the requested gate.
        uncertain = frozenset() if merged["complete"] else frozenset(hits)
        evidence = _compare_profile(profile, hits, uncertain, args.fmt, args.diff_text,
                                    report_root=None, **common)
        evidence["limits"].append("OR counts rely on explicitly compatible measured identity universes and caller revision/configuration attestation; no branch OR.")
        # Keep the bounded summary, not a duplicate full line map in patch output.
        summary = {k: v for k, v in merged.items() if k not in ("line_hits", "covered_ids", "scope_disagreement_ids")}
        summary["shard_count"] = len(reports)
        return evidence, summary
    if args.fmt == "coverage-py":
        parsed = parse_coverage_py_lines(reports[0].decode("utf-8-sig"))
        lines = {path: {**dict.fromkeys(item.executed, True), **dict.fromkeys(item.missing, False)}
                 for path, item in parsed.files.items()}
        uncertain = frozenset(parsed.covered_counts or {})
        profile = parsed.to_profile()
        if uncertain:
            profile = profile._replace(notes=("legacy coverage.py counts have ambiguous line identities",))
        evidence = _compare_profile(profile, lines, uncertain, args.fmt, args.diff_text,
                                    report_root=root, **common)
        evidence["limits"].append("Candidate-only Python checks literal reported executable lines, not multiline pair mapping; exclusions/unmeasured changed text are not silently waived.")
    elif args.fmt in ("jacoco", "clover"):
        evidence = compare_java_changed_lines(reports[0], args.fmt, args.diff_text,
                                              report_root=root, project_prefix=args.project_prefix, **common)
    else:
        evidence = compare_changed_lines(reports[0], args.fmt, args.diff_text, report_root=root, **common)
    return evidence, None


def _branch_evidence(args: argparse.Namespace, reports: list[bytes], scope: dict[str, Any]) -> dict[str, Any]:
    root = (args.report_root[0] or None) if args.report_root else None
    if len(reports) == 1:
        return compare_changed_branches(reports[0], args.fmt, args.diff_text,
                                        source_root=args.source_root, report_root=root,
                                        project_prefix=args.project_prefix,
                                        normalize_separators=args.normalize_separators, **scope)
    from coverwhy_branch_merge import BranchShard, merge_changed_branches
    if not args.branch_shard_attestations.is_file():
        raise ValueError("expected a regular branch shard attestation JSON file")
    with args.branch_shard_attestations.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError("branch shard attestation exceeds byte limit")
    records = _decode_json(raw.decode("utf-8-sig"))
    if not isinstance(records, list) or len(records) != len(reports):
        raise ValueError("provide exactly one branch shard attestation per report, in input order")
    fields = {"report_sha256", "source_revision", "configuration_sha256", "producer"}
    shards = []
    for data, entry in zip(reports, records):
        if not isinstance(entry, dict) or set(entry) != fields or not all(type(v) is str for v in entry.values()):
            raise ValueError("branch shard attestation must contain exactly report SHA, source revision, configuration SHA and producer strings")
        if args.git_patch is not None and entry["source_revision"] != args.git_patch.head_commit:
            raise ValueError("branch shard attested revision does not match acquired immutable Git head")
        shards.append(BranchShard(data, entry["report_sha256"], entry["source_revision"],
                                 entry["configuration_sha256"], entry["producer"]))
    return merge_changed_branches(shards, args.fmt, args.diff_text, source_root=args.source_root,
                                  report_root=root, **scope)


def _evaluate(args: argparse.Namespace, reports: list[bytes]) -> dict[str, Any]:
    scope = (dict(diff_include=tuple(args.diff_include), diff_exclude=tuple(args.diff_exclude))
             if args.diff_selection is not None else {})
    evidence, merged = _line_evidence(args, reports, scope)
    counts = evidence["counts"]
    covered, measured = counts["covered"], counts["covered"] + counts["uncovered"]
    observed = (_percent_text(100 * covered / measured, covered in (0, measured)) if measured else None)
    evidence["coverage_percent"] = observed if evidence["status"] == "complete" else None
    if evidence["status"] != "complete":
        evidence["observed_subset_coverage_percent"] = observed
    report: dict[str, Any] = {"mode": "candidate-diff", "format": args.fmt,
                             "baseline_supplied": False, "report_provenance_verified": False,
                             "changed_line_evidence": evidence}
    if merged is not None:
        report["shard_merge"] = merged
    if args.min_changed_coverage is not None:
        minimum = parse_threshold(args.min_changed_coverage, name="--min-changed-coverage", maximum=Fraction(100))
        failures = []
        waived = False
        if args.allow_no_applicable:
            from coverwhy_diff_scope import verified_no_applicable
            policy = verified_no_applicable(args.diff_selection, acquisition=args.git_patch, evidence=evidence, allow=True)
            report["no_applicable_decision"] = asdict(policy)
            waived = policy.allowed
        complete = evidence["status"] == "complete" and bool(measured)
        if complete:
            failures.extend(_check_single_thresholds((covered, measured), minimum, "changed-line"))
        elif not waived:
            failures.append(f"changed-line evidence is {evidence['status']}; cannot verify threshold")
        report["changed_line_gate"] = {"complete": complete, "status": "not_applicable" if waived else ("fail" if failures else "pass"),
                                       "covered": covered, "measured": measured, "threshold": args.min_changed_coverage,
                                       "failures": failures}
    if args.changed_branches or args.min_changed_branch_coverage is not None:
        branches = _branch_evidence(args, reports, scope)
        report["changed_branch_evidence"] = branches
        if args.min_changed_branch_coverage is not None:
            status = evaluate_changed_branch_threshold(branches, args.min_changed_branch_coverage)
            counts = branches["counts"]
            total = counts["covered"] + counts["missed"]
            failures = []
            if status == "inconclusive":
                failures.append(f"changed-branch evidence is {branches['status']}; cannot verify threshold")
            elif status == "failed":
                minimum = parse_threshold(args.min_changed_branch_coverage, name="--min-changed-branch-coverage", maximum=Fraction(100))
                failures.extend(_check_single_thresholds((counts["covered"], total), minimum, "changed-branch outcome"))
            report["changed_branch_gate"] = {"complete": status != "inconclusive", "status": "fail" if failures else "pass",
                                             "covered": counts["covered"], "measured": total,
                                             "threshold": args.min_changed_branch_coverage, "failures": failures}
    return _label_diff_scope(args, report)


def _render_text(report: dict[str, Any]) -> str:
    line = report["changed_line_evidence"]
    counts = line["counts"]
    percent = line["coverage_percent"]
    lines = ["Candidate-only changed-line review (no baseline; report provenance unverified)",
             f"Evidence: {line['status']}; {counts['covered']} covered, {counts['uncovered']} missed, "
             f"{counts['unmeasured']} unmeasured, {counts['unknown']} unresolved, {counts['opaque_files']} opaque files",
             f"Changed-line coverage: {percent + '%' if percent is not None else 'N/A (not established)'}"]
    if "shard_merge" in report:
        merge = report["shard_merge"]
        lines.append(f"Candidate shard OR: {merge['status']}; {merge['shard_count']} inputs; "
                     "same revision and configuration is caller-attested, not independently verified")
        lines.extend(merge["reasons"])
    for row in line["files"][:100]:
        missing = row["uncovered"]
        if missing or row["unmeasured"] or row["unknown"] or row["status"] == "opaque":
            # GitHub workflow commands can begin with "::" in column zero.
            # The fixed prefix is deliberate; untrusted names never own the
            # start of a line. Escape control bytes before joining text rows.
            lines.append(f"- {_printable(row['path'])}: missed {missing[:30]}, unmeasured {row['unmeasured'][:30]}, unresolved {row['unknown'][:30]} ({row['status']})")
    if len(line["files"]) > 100:
        lines.append("Additional file rows in --json output.")
    branch = report.get("changed_branch_evidence")
    if branch is not None:
        c = branch["counts"]
        lines.append(f"Changed branch outcomes ({branch['metric']}): {c['covered']} covered, {c['missed']} missed; {branch['status']}")
        if "merge_attestation" in branch:
            lines.append("Branch identity OR: matching per-report SHA/revision/configuration/producer attestations; provenance remains caller-attested.")
    for key, label in (("changed_line_gate", "Changed-line"), ("changed_branch_gate", "Changed-branch")):
        if key in report:
            gate = report[key]
            lines.append(f"{label} gate: {gate['status']} ({gate['covered']}/{gate['measured']} observed, minimum {gate['threshold']}%)")
    lines.extend(_scope_notices(report))
    return "\n".join(lines)


def _run(argv: Optional[list[str]]) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        report = _evaluate(args, _inputs(args))
    except (ValueError, OSError, UnicodeError) as error:
        parser.error(str(error))
        return 2
    if args.json:
        print(json.dumps(report, indent=2).replace("##[", "#\\u0023["))
    elif not args.quiet:
        print("\n".join(_printable(line) for line in _render_text(report).splitlines()))
    failures = [failure for key in ("changed_line_gate", "changed_branch_gate")
                for failure in report.get(key, {}).get("failures", [])]
    for failure in failures:
        print(_printable("Threshold failed: " + failure), file=sys.stderr)
    return 1 if failures else 0


def main(argv: Optional[list[str]] = None) -> int:
    _escape_unprintable_output()
    return _exit_code(lambda: _run(argv), "coverwhy-diff: error")


if __name__ == "__main__":
    raise SystemExit(main())
