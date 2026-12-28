"""Review changed-line coverage from candidate reports only, without a baseline.

Input coverage reports and Git scope are independently selected. Source text
verification and same-revision shard attestations are not report provenance.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys
from typing import Any, Callable, NoReturn, Optional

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
    parser.add_argument("--git-mode", choices=("committed", "merge-base", "staged", "working-tree", "unstaged", "merge-base-staged", "merge-base-working-tree"))
    parser.add_argument("--git-base", metavar="REF")
    parser.add_argument("--git-head", metavar="REF")
    parser.add_argument("--detect-renames", action="store_true",
                        help="opt-in immutable local Git rename-only patch with exact candidate source proof")
    parser.add_argument("--include-untracked", action="store_true",
                        help="explicitly capture bounded nonignored untracked files in working-tree/unstaged or merge-base-working-tree Git mode")
    parser.add_argument("--source-root", type=Path, metavar="DIR", help="candidate source for literal hunk verification; required for a measured gate")
    parser.add_argument("--report-root", action="append", metavar="PREFIX", help="one exact path prefix per input (empty string means none)")
    parser.add_argument("--project-prefix", metavar="PREFIX", help="explicit JaCoCo source prefix; empty if Git-relative")
    parser.add_argument("--jacoco-module-receipts", type=Path, metavar="JSON",
                        help="ordered explicit JaCoCo module report SHA/prefix/revision/configuration/producer receipts")
    parser.add_argument("--line-module-receipts", type=Path, metavar="JSON",
                        help="ordered explicit disjoint LCOV/Cobertura module line receipts")
    parser.add_argument("--attest-module-receipts", action="store_true",
                        help="caller attests module receipts (not independent provenance)")
    parser.add_argument("--normalize-separators", action="store_true")
    parser.add_argument("--diff-include", action="append", default=[], metavar="GLOB")
    parser.add_argument("--diff-exclude", action="append", default=[], metavar="GLOB")
    parser.add_argument("--same-revision-and-config", action="store_true", help="attest shard revision/configuration compatibility (not independent provenance)")
    parser.add_argument("--min-changed-coverage", metavar="PCT")
    parser.add_argument("--min-observed-changed-coverage", metavar="PCT",
                        help="explicit measured-subset floor only, never certifies complete changed-line coverage; single report")
    parser.add_argument("--branch-shard-attestations", type=Path, metavar="JSON",
                        help="one exact report SHA/revision/configuration/producer receipt per branch shard")
    parser.add_argument("--changed-branches", action="store_true", help="separate recorded branch outcomes; OR only explicit exact-identity attested shards")
    parser.add_argument("--min-changed-branch-coverage", metavar="PCT")
    parser.add_argument("--fully-covered-changed-lines", action="store_true",
                        help="review changed measured lines hit and with every recorded branch outcome covered; single report")
    parser.add_argument("--min-fully-covered-changed-lines", metavar="PCT",
                        help="exact separate minimum for fully covered changed lines (implies review)")
    parser.add_argument("--allow-no-applicable", action="store_true", help="permit only an immutable Git line scope with no additions or source-proved plain Python non-code additions; no coverage score")
    parser.add_argument("--config-file", type=Path, metavar="JSON",
                        help="explicit bounded JSON threshold/filter policy; CLI options override")
    for fmt in ("json", "markdown", "html", "annotations"):
        parser.add_argument("--" + fmt + "-file", type=Path, metavar="FILE", help="new local output file (never overwritten)")
    parser.add_argument("--html-source-highlighting", action="store_true",
                        help="opt-in offline HTML local-file highlighting; immutable Git and source root required; no source embedded")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true")
    output.add_argument("--show-uncovered-source", action="store_true",
                        help="opt-in local interactive terminal source context; verified immutable Git required")
    output.add_argument("--quiet", "-q", action="store_true", help="only errors and failed thresholds")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _apply_policy_config(args: argparse.Namespace) -> Optional[dict[str, Any]]:
    """Read only an explicitly selected local, typed policy file.

    Configuration cannot choose inputs, outputs, Git refs, source roots,
    provenance attestations, executable options, or gate-waiver policies.
    """
    if args.config_file is None:
        return None
    from coverwhy_evidence_io import read_selected_bytes
    from coverwhy_diff_scope import _patterns
    raw = read_selected_bytes(args.config_file, 64 * 1024)
    config = _decode_json(raw.decode("utf-8-sig"))
    keys: tuple[str, ...] = ("min_changed_coverage", "min_changed_branch_coverage", "diff_include", "diff_exclude")
    # Add the new policy key only when selected so old config receipts retain
    # their previously recorded effective-option shape.
    if (args.fully_covered_changed_lines or args.min_fully_covered_changed_lines is not None
            or isinstance(config, dict) and "min_fully_covered_changed_lines" in config):
        keys += ("min_fully_covered_changed_lines",)
    if (not isinstance(config, dict) or type(config.get("schema")) is not int
            or config["schema"] != 1 or not set(config) <= {"schema", *keys}):
        raise ValueError("invalid candidate policy schema or unsupported configuration key")
    overrides = []
    for key in keys:
        if key not in config:
            continue
        value = config[key]
        if key.startswith("min_"):
            if type(value) is not str:
                raise ValueError("candidate policy thresholds must be exact decimal strings")
            parse_threshold(value, name=key, maximum=Fraction(100))
        else:
            if type(value) is not list:
                raise ValueError("candidate policy filters must be arrays of canonical glob strings")
            _patterns(value)  # validate even overridden policy values
        existing = getattr(args, key)
        if existing is not None and existing != []:
            overrides.append(key)
        else:
            setattr(args, key, value)
    return {"schema": 1, "config_sha256": sha256(raw).hexdigest(), "cli_overrides": overrides,
            "effective_options": {key: getattr(args, key) for key in keys}}


def _write_selected_outputs(args: argparse.Namespace, report: dict[str, Any], analyzer_status: int) -> None:
    targets = {fmt: path for fmt in ("json", "markdown", "html", "annotations")
               if (path := getattr(args, fmt + "_file")) is not None}
    if not targets:
        return
    repository = None
    if args.git_root is not None:
        # Fast lexical refusal, in addition to the writer's protected
        # worktree identity guard. Windows 8.3 aliases or other alternate
        # spellings of the same directory can defeat lexical containment.
        from coverwhy_evidence_io import _lexical_path
        from coverwhy_workspace.safeio import validate_root
        import os
        repository = args.git_root.resolve(strict=True)
        for path in targets.values():
            _lexical_path(path, windows=os.name == "nt")
            target = validate_root(path)
            _lexical_path(target, windows=os.name == "nt")
            if target == repository or repository in target.parents:
                raise ValueError("report destinations must be outside the selected Git worktree")
    from coverwhy_report_writer import write_reports
    highlight = None
    if args.html_source_highlighting:
        from coverwhy_annotations import project_source_highlight
        check = _immutable_source_check(args, requested=True)
        if check is None or args.diff_selection is None or args.git_patch is None or args.source_root is None:
            raise ValueError("source highlighting requires verified immutable Git scope and source root")
        highlight = project_source_highlight(report, args.git_patch, args.diff_selection, args.source_root, check)
    receipt = write_reports(report, targets, patch=args.diff_text.encode("utf-8") if "annotations" in targets else None,
                            source_root=args.source_root, normalize_separators=args.normalize_separators,
                            original_status=analyzer_status, html_highlight=highlight,
                            forbidden_worktree=repository)
    if receipt.analyzer_status != analyzer_status:
        raise ValueError("report writer did not preserve analyzer exit status")


def _full_line_requested(args: argparse.Namespace) -> bool:
    return bool(args.fully_covered_changed_lines or args.min_fully_covered_changed_lines is not None)


def _inputs(args: argparse.Namespace) -> list[bytes]:
    if args.show_uncovered_source and (not sys.stdout.isatty() or args.git_root is None
            or args.git_mode not in ("committed", "merge-base") or args.source_root is None):
        raise ValueError("--show-uncovered-source requires an interactive terminal, --source-root and immutable native Git scope")
    if args.html_source_highlighting and (args.html_file is None or args.git_root is None
            or args.git_mode not in ("committed", "merge-base") or args.source_root is None):
        raise ValueError("--html-source-highlighting requires --html-file, --source-root and immutable native Git scope")
    if not 1 <= len(args.reports) <= MAX_REPORTS:
        raise ValueError(f"provide 1 to {MAX_REPORTS} candidate reports")
    if args.report_root is not None and len(args.report_root) != len(args.reports):
        raise ValueError("provide exactly one --report-root per report (empty string means none)")
    line_module_route = args.line_module_receipts is not None
    java_module_route = args.jacoco_module_receipts is not None
    if line_module_route and java_module_route:
        raise ValueError("choose one explicit module receipt route")
    module_route = line_module_route or java_module_route
    if module_route and (args.html_source_highlighting or args.show_uncovered_source):
        raise ValueError("module receipt review does not support ordinary-line source highlighting")
    if args.attest_module_receipts and not module_route:
        raise ValueError("--attest-module-receipts requires an explicit module receipt file")
    if module_route:
        from coverwhy_java_module_lines import MAX_MODULE_REPORTS
        if (args.fmt not in (("lcov", "cobertura") if line_module_route else ("jacoco",))
                or not args.attest_module_receipts
                or not 2 <= len(args.reports) <= MAX_MODULE_REPORTS):
            raise ValueError("module receipts require matching explicit format, attestation and 2–16 reports")
        if line_module_route and args.source_root is None:
            raise ValueError("disjoint module receipts require explicit candidate source root")
        if (args.project_prefix is not None or args.report_root is not None
                or args.normalize_separators or args.same_revision_and_config
                or args.branch_shard_attestations is not None
                or args.changed_branches or args.min_changed_branch_coverage is not None
                or _full_line_requested(args) or args.allow_no_applicable or args.include_untracked
                or args.git_root is not None and (args.git_mode not in ("committed", "merge-base")
                                                or args.git_base is None or args.git_head is None)):
            raise ValueError("module receipts require exact module prefixes, line-only review, and a saved or immutable Git patch")
    elif args.fmt == "jacoco":
        if args.project_prefix is None or args.report_root is not None:
            raise ValueError("JaCoCo requires an explicit project prefix, not report roots")
    elif args.project_prefix is not None:
        raise ValueError("--project-prefix requires JaCoCo")
    multi = len(args.reports) > 1
    if args.min_observed_changed_coverage is not None and multi:
        raise ValueError("observed changed-line floor requires a single report; no shard or module OR is inferred")
    if _full_line_requested(args):
        if args.html_source_highlighting or args.show_uncovered_source:
            raise ValueError("fully covered changed-line review does not support ordinary-line source highlighting")
        if multi:
            raise ValueError("fully covered changed-line review requires one native report; no shard OR is inferred")
        if args.allow_no_applicable:
            raise ValueError("fully covered changed-line review does not support the no-applicable waiver")
        if args.annotations_file is not None:
            raise ValueError("fully covered changed-line annotations are not supported; use JSON, Markdown or HTML")
    if multi and args.fmt not in _MERGE_FORMATS and not module_route:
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
    args.candidate_python_noncode = not multi and args.fmt == "coverage-py"
    if not _has_diff(args):
        raise ValueError("provide --diff or an explicit local Git scope")
    _prepare_diff(args)
    if module_route and args.diff is not None:
        # Preserve the standalone module command's anchored saved-input
        # restrictions, not the legacy candidate diff's plain open().
        from coverwhy_evidence_io import read_selected_bytes
        from coverwhy_diff_scope import select_patch
        args.diff_text = read_selected_bytes(args.diff, MAX_REPORT_BYTES).decode("utf-8-sig")
        if args.diff_include or args.diff_exclude:
            args.diff_selection = select_patch(args.diff_text, include=args.diff_include, exclude=args.diff_exclude)
    else:
        _read_diff(args)
    # Require a source root supplied as a directory when explicitly requested,
    # even if the patch has no candidate additions.
    if args.source_root is not None and not args.source_root.is_dir():
        raise ValueError("source root must be an existing directory")
    if module_route:
        from coverwhy_java_module_lines import read_jacoco_module_shards
        if args.git_patch is not None and args.git_patch.head_commit is None:
            raise ValueError("module receipts require an exact immutable candidate revision")
        if line_module_route:
            from coverwhy_multi_report import read_disjoint_module_reports
            data, args.line_module_entries = read_disjoint_module_reports(
                args.reports, args.line_module_receipts, attested=args.attest_module_receipts,
                native_head=args.git_patch.head_commit if args.git_patch is not None else None)
            return data
        args.module_shards = read_jacoco_module_shards(
            args.reports, args.jacoco_module_receipts, attest_receipts=args.attest_module_receipts,
            native_head=args.git_patch.head_commit if args.git_patch is not None else None)
        # Already bounded, read and receipt-bound by the module input loader.
        return [shard.data for shard in args.module_shards]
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


def _immutable_source_check(args: argparse.Namespace, *, requested: bool = False) -> Optional[Callable[[str, bytes], bool]]:
    """Compare the already anchored local source bytes to the exact regular head blob.

    Use a bounded Git reader and literal repository-relative tree path. A
    source alias, symlink, absent object, or changed bytes cannot waive a gate.
    """
    if not (args.allow_no_applicable or requested) or args.git_patch is None:
        return None
    from coverwhy_git_diff import GitDiffError, MAX_SECONDS, _Git
    import time
    import re
    head = args.git_patch.head_commit
    if not isinstance(head, str) or args.git_patch.mode not in ("committed", "merge-base"):
        return None
    # A normalization alias is not an exact Git blob path. The report may
    # explicitly normalize separators for ordinary measurement, but any
    # immutable waiver must name a path that really occurs in the Git patch.
    from pydiff import parse_git_diff
    raw_paths = {entry.new_path for entry in parse_git_diff(args.git_patch.text)}
    git = _Git(args.git_root, time.monotonic() + MAX_SECONDS)

    def verify(path: str, raw: bytes) -> bool:
        if path not in raw_paths:
            return False
        try:
            _, tree = git.run("ls-tree", "--full-tree", "-z", head, "--", ":(literal)" + path,
                              reject_stderr=True)
            metadata, name = tree.split(b"\t", 1)
            mode, kind, oid = metadata.split(b" ")
            if (name != path.encode("utf-8") + b"\x00" or mode not in (b"100644", b"100755")
                    or kind != b"blob" or re.fullmatch(rb"[0-9a-f]{40}|[0-9a-f]{64}", oid) is None):
                return False
            _, blob = git.run("cat-file", "blob", oid.decode("ascii"), limit=len(raw) + 1, reject_stderr=True)
            return blob == raw
        except (GitDiffError, ValueError, UnicodeError, OSError):
            return False
    return verify


def _line_evidence(args: argparse.Namespace, reports: list[bytes], scope: dict[str, Any]) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    if args.line_module_receipts is not None:
        from coverwhy_multi_report import compare_disjoint_module_lines
        try:
            return compare_disjoint_module_lines(reports, args.line_module_entries, args.fmt, args.diff_text,
                                                 source_root=args.source_root, **scope), None
        except (TypeError, KeyError, RecursionError, OverflowError):
            raise ValueError("invalid or incompatible disjoint module inputs") from None
    if args.jacoco_module_receipts is not None:
        from coverwhy_java_module_lines import compare_jacoco_modules
        try:
            return compare_jacoco_modules(args.module_shards, args.diff_text, source_root=args.source_root, **scope), None
        except (TypeError, KeyError, RecursionError, OverflowError):
            raise ValueError("Invalid, incomplete or incompatible JaCoCo module inputs.") from None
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
        excluded = {path: dict.fromkeys(item.excluded, False) for path, item in parsed.files.items()}
        evidence = _compare_profile(profile, lines, uncertain, args.fmt, args.diff_text, report_root=root,
                                    python_excluded=excluded, immutable_source_check=_immutable_source_check(args), **common)
        evidence["limits"].append("Candidate-only Python checks literal reported executable lines, not multiline pair mapping; explicit exclusions/unmeasured changed text are not silently waived.")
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


def _observed_changed_gate(report: dict[str, Any], threshold: str) -> dict[str, Any]:
    """Opt-in floor over measured changed lines, not a waiver of strict evidence."""
    minimum = parse_threshold(threshold, name="--min-observed-changed-coverage", maximum=Fraction(100))
    evidence = report["changed_line_evidence"]
    counts = evidence["counts"]
    covered, measured = counts["covered"], counts["covered"] + counts["uncovered"]
    failures: list[str] = []
    if not measured:
        failures.append("observed changed-line floor requires a positive measured denominator")
    if evidence["source_verified"] is not True:
        failures.append("observed changed-line floor requires verified candidate source")
    if counts["unknown"] or counts["opaque_files"]:
        failures.append("observed changed-line floor refuses unresolved changed files or opaque changes")
    if evidence["report_note_count"] or evidence["report_incomplete_count"]:
        failures.append("observed changed-line floor refuses ambiguous or incomplete report evidence")
    if any(row["unmeasured"] and not (row["covered"] or row["uncovered"])
           for row in evidence["files"]):
        failures.append("observed changed-line floor refuses a file with unresolved measurements and no measured changed line")
    if report.get("git_patch", {}).get("untracked_paths_omitted"):
        failures.append("observed changed-line floor refuses omitted untracked paths")
    valid = not failures
    if valid:
        failures.extend(_check_single_thresholds((covered, measured), minimum, "observed changed-line"))
    return {"scope": "reported_measured_changed_lines_only",
            "status": "fail" if failures else "pass",
            "subset_evidence_valid": valid,
            "full_changed_line_evidence_complete": evidence["status"] == "complete",
            "covered": covered, "measured": measured, "unmeasured": counts["unmeasured"],
            "threshold": threshold, "failures": failures}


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
            policy = verified_no_applicable(args.diff_selection, acquisition=args.git_patch, evidence=evidence, allow=True,
                                                  rename_sources_verified=args.git_rename_verified)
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
    if _full_line_requested(args):
        from coverwhy_full_branch_lines import compare_fully_covered_changed_lines
        # Reuse exactly the acquired patch text and already read report bytes.
        # No second CLI, Git acquisition or report-file read is performed.
        full = compare_fully_covered_changed_lines(
            reports[0], args.fmt, args.diff_text, source_root=args.source_root,
            report_root=(args.report_root[0] or None) if args.report_root is not None else None,
            project_prefix=args.project_prefix, normalize_separators=args.normalize_separators,
            minimum=args.min_fully_covered_changed_lines, **scope)
        gate = full.pop("fully_covered_line_gate", None)
        if gate is not None:
            failures = []
            if not gate["complete"]:
                failures.append(f"fully covered changed-line evidence is {full['status']}; cannot verify threshold")
            elif gate["status"] == "fail":
                minimum = parse_threshold(args.min_fully_covered_changed_lines,
                                          name="--min-fully-covered-changed-lines", maximum=Fraction(100))
                failures.extend(_check_single_thresholds((gate["covered"], gate["measured"]), minimum,
                                                         "fully covered changed-line"))
            gate["failures"] = failures
            report["fully_covered_line_gate"] = gate
        report["fully_covered_line_evidence"] = full
    report = _label_diff_scope(args, report)
    if args.min_observed_changed_coverage is not None:
        report["observed_changed_line_gate"] = _observed_changed_gate(report, args.min_observed_changed_coverage)
    # The shared labeler predates this additional metric. Apply exactly the
    # same omitted-untracked restriction, regardless of measured subset.
    if _full_line_requested(args) and report.get("git_patch", {}).get("untracked_paths_omitted"):
        full = report["fully_covered_line_evidence"]
        full["status"] = "inconclusive"
        full["coverage_percent"] = None
        if "fully_covered_line_gate" in report:
            gate = report["fully_covered_line_gate"]
            gate["complete"] = False
            gate["status"] = "fail"
            gate["failures"].append("untracked paths omitted by Git; cannot verify complete fully covered changed-line evidence")
    return report


def _render_text(report: dict[str, Any]) -> str:
    line = report["changed_line_evidence"]
    counts = line["counts"]
    percent = line["coverage_percent"]
    lines = ["Candidate-only changed-line review (no baseline; report provenance unverified)",
             f"Evidence: {line['status']}; {counts['covered']} covered, {counts['uncovered']} missed, "
             f"{counts['unmeasured']} unmeasured, {counts['unknown']} unresolved, {counts['opaque_files']} opaque files",
             f"Changed-line coverage: {percent + '%' if percent is not None else 'N/A (not established)'}"]
    if "non_code" in counts:
        lines.append(f"Source-proved plain Python non-code additions: {counts['non_code']} (outside measured denominator)")
    if "modules" in line:
        modules = line["modules"]
        receipts = sum(len(module["report_sha256"]) for module in modules)
        lines.append(f"JaCoCo module line union: {len(modules)} explicit module prefixes, {receipts} report receipts; "
                     "caller-attested revision/producer; independently verified provenance: no; branch OR unsupported")
    if "disjoint_modules" in line:
        lines.append(f"Disjoint module line aggregation: {len(line['disjoint_modules'])} explicit modules; "
                     "caller-attested revision and ownership, no independent provenance or branch OR")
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
    full = report.get("fully_covered_line_evidence")
    if full is not None:
        c = full["counts"]
        pct = full["coverage_percent"]
        lines.append(f"Fully covered changed lines (hit and all recorded branch outcomes): {c['fully_covered']} fully covered, "
                     f"{c['not_fully_covered']} not fully covered; {full['status']}; "
                     f"{pct + '%' if pct is not None else 'N/A (not established)'}")
        for row in full["files"][:100]:
            if row["not_fully_covered"] or row["unknown_lines"] or row["unmeasured_lines"]:
                lines.append(f"- {_printable(row['path'])}: not fully covered {row['not_fully_covered'][:30]}, "
                             f"unmeasured {row['unmeasured_lines'][:30]}, unresolved {row['unknown_lines'][:30]}")
    observed = report.get("observed_changed_line_gate")
    if observed is not None:
        lines.append("Observed changed-line floor (measured subset only): "
                     f"{observed['status']} ({observed['covered']}/{observed['measured']} observed, minimum {observed['threshold']}%); "
                     f"{observed['unmeasured']} changed lines not measured. Not a complete changed-line gate.")
    for key, label in (("changed_line_gate", "Changed-line"), ("changed_branch_gate", "Changed-branch"),
                       ("fully_covered_line_gate", "Fully covered changed-line")):
        if key in report:
            gate = report[key]
            lines.append(f"{label} gate: {gate['status']} ({gate['covered']}/{gate['measured']} observed, minimum {gate['threshold']}%)")
    lines.extend(_scope_notices(report))
    return "\n".join(lines)


def _run(argv: Optional[list[str]]) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        config = _apply_policy_config(args)
        report = _evaluate(args, _inputs(args))
        if config is not None:
            report["config_receipt"] = config
        failures = [failure for key in ("changed_line_gate", "changed_branch_gate", "fully_covered_line_gate",
                                           "observed_changed_line_gate")
                    for failure in report.get(key, {}).get("failures", [])]
        analyzer_status = 1 if failures else 0
        terminal_source = None
        if args.show_uncovered_source:
            from coverwhy_annotations import render_uncovered_terminal_source
            check = _immutable_source_check(args, requested=True)
            if check is None or args.diff_selection is None or args.git_patch is None or args.source_root is None:
                raise ValueError("terminal source context requires verified immutable Git scope and source root")
            terminal_source = render_uncovered_terminal_source(
                report, args.git_patch, args.diff_selection, args.source_root, check)
        _write_selected_outputs(args, report, analyzer_status)
    except (ValueError, OSError, UnicodeError) as error:
        parser.error(str(error))
        return 2
    if args.json:
        print(json.dumps(report, indent=2).replace("##[", "#\\u0023["))
    elif not args.quiet:
        print("\n".join(_printable(line) for line in _render_text(report).splitlines()))
        if terminal_source is not None:
            print(terminal_source)
    observed = report.get("observed_changed_line_gate")
    if observed is not None and not observed["full_changed_line_evidence_complete"]:
        print("Observed changed-line floor covers reported measurements only; complete changed-line coverage is not established.",
              file=sys.stderr)
    for failure in failures:
        print(_printable("Threshold failed: " + failure), file=sys.stderr)
    return analyzer_status


def main(argv: Optional[list[str]] = None) -> int:
    _escape_unprintable_output()
    return _exit_code(lambda: _run(argv), "coverwhy-diff: error")


if __name__ == "__main__":
    raise SystemExit(main())
