"""Review saved checker-report unions with explicit hash-bound scope receipts."""
from __future__ import annotations

from dataclasses import asdict
import html
from pathlib import Path
import sys
from typing import Any, Optional

from coverwhy_changed_quality import MAX_PATCH_BYTES, render_quality_output
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
from coverwhy_git_diff import acquire_git_diff
from coverwhy_quality import FORMATS, MAX_BYTES, QualityError, _document
from coverwhy_quality_adapters import ADAPTER_FORMATS
from coverwhy_quality_extra_adapters import EXTRA_FORMATS
from coverwhy_quality_merge import MAX_REPORTS, MAX_TOTAL_BYTES, QualityShard, merge_changed_quality

ERROR = "Invalid, unbounded or incompatible saved quality union input."
_FORMATS = tuple(fmt for fmt in FORMATS if fmt != "auto") + ADAPTER_FORMATS + EXTRA_FORMATS
_FIELDS = frozenset({"report_sha256", "format", "producer_version", "configuration_sha256",
                     "source_revision", "analyzed_files", "scope_complete", "report_root"})


def _need(condition: bool) -> None:
    if not condition:
        raise QualityError(ERROR)


def _receipts(paths: list[Path], receipt_path: Path, attest: bool, native_head: Optional[str]) -> list[QualityShard]:
    _need(2 <= len(paths) <= MAX_REPORTS and type(attest) is bool)
    entries = _document(read_selected_bytes(receipt_path, MAX_BYTES))
    _need(isinstance(entries, list) and len(entries) == len(paths))
    remaining = MAX_TOTAL_BYTES
    shards = []
    for path, entry in zip(paths, entries):
        _need(isinstance(entry, dict) and set(entry) == _FIELDS)
        _need(all(type(entry[field]) is str for field in
                  ("report_sha256", "format", "producer_version", "configuration_sha256", "source_revision"))
              and entry["format"] in _FORMATS and type(entry["scope_complete"]) is bool)
        if native_head is not None:
            _need(entry["source_revision"] == native_head)
        paths_list = entry["analyzed_files"]
        _need(paths_list is None or (isinstance(paths_list, list) and all(type(p) is str for p in paths_list)))
        report_root = entry["report_root"]
        _need(report_root is None or type(report_root) is str)
        _need(remaining > 0)
        data = read_selected_bytes(path, min(MAX_BYTES, remaining))
        remaining -= len(data)
        shards.append(QualityShard(data, entry["report_sha256"], entry["format"], entry["producer_version"],
                                   entry["configuration_sha256"], entry["source_revision"],
                                   None if paths_list is None else tuple(paths_list),
                                   attest and entry["scope_complete"], report_root))
    return shards


def _render(result: dict[str, Any], output_format: str) -> str:
    if output_format == "json":
        return render_quality_output(result, output_format)
    # Reuse the single-report renderer's safe escaped optional path/rule
    # projection, then add bounded fixed labels derived from our own model.
    summary = render_quality_output(result, "markdown").replace(
        "## CoverWhy changed-quality review", "## CoverWhy saved quality union", 1)
    lines = [summary, "", "### Checker union (saved reports only)", "",
             f"- {result['observed_input_findings']} input findings; {result['duplicate_observations']} exact repeated observations.",
             f"- {result['distinct_observed_findings']} distinct tool-specific findings."]
    for checker in result["checkers"]:
        lines.append(f"- {checker['checker']}: {checker['counts'].get('changed', 0)} changed findings; "
                     f"{checker['changed_files_without_scope_evidence']} selected files without attested scope.")
    if result["incomplete_reasons"]:
        lines.append("- Complete scope not established; no clean-line gate can pass.")
    if "diff_scope" in result:
        scope = result["diff_scope"]
        lines.append(f"- Selected {scope['selected']['entries']} of {scope['unfiltered']['entries']} patch entries.")
    lines.append("- These receipts and candidate source checks do not independently prove checker execution or report provenance.")
    projection = "\n".join(lines)
    if output_format == "markdown":
        return projection
    _need(output_format == "html")
    return ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; base-uri \'none\'; form-action \'none\'">\n'
            '<title>CoverWhy saved quality union</title></head><body><main><h1>CoverWhy saved quality union</h1>\n<pre>'
            + html.escape(projection, quote=True) + "</pre></main></body></html>")


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("reports", nargs="+", type=Path, help="two to sixteen saved checker reports")
    parser.add_argument("--receipts", required=True, type=Path, help="ordered JSON array of report/scope receipts")
    parser.add_argument("--attest-receipts", action="store_true", help="caller explicitly attests receipt revision/configuration/scope")
    patch_group = parser.add_mutually_exclusive_group(required=True)
    patch_group.add_argument("--diff", type=Path, help="saved Git patch")
    patch_group.add_argument("--git-root", type=Path, help="trusted local Git worktree; immutable scope only")
    parser.add_argument("--git-mode", choices=("committed", "merge-base"))
    parser.add_argument("--git-base")
    parser.add_argument("--git-head")
    parser.add_argument("--source-root", type=Path, help="explicit candidate source checkout for hunk checks")
    parser.add_argument("--diff-include", action="append", default=[])
    parser.add_argument("--diff-exclude", action="append", default=[])
    parser.add_argument("--normalize-separators", action="store_true")
    parser.add_argument("--max-changed-findings", type=int)
    parser.add_argument("--min-clean-changed-percent")
    parser.add_argument("--show-identifiers", action="store_true")
    parser.add_argument("--output-format", choices=("json", "markdown", "html"), default="json")
    args = parser.parse_args(argv)
    try:
        git_patch = None
        if args.git_root is not None:
            _need(args.git_mode is not None and args.git_base is not None and args.git_head is not None)
            git_patch = acquire_git_diff(args.git_root, mode=args.git_mode, base=args.git_base, head=args.git_head)
            patch = git_patch.text.encode("utf-8")
            _need(len(patch) <= MAX_PATCH_BYTES and git_patch.head_commit is not None)
        else:
            _need(args.git_mode is None and args.git_base is None and args.git_head is None)
            patch = read_selected_bytes(args.diff, MAX_PATCH_BYTES)
        shards = _receipts(args.reports, args.receipts, args.attest_receipts,
                           git_patch.head_commit if git_patch is not None else None)
        result = merge_changed_quality(shards, patch, source_root=args.source_root,
            normalize_separators=args.normalize_separators, max_changed_findings=args.max_changed_findings,
            min_clean_changed_percent=args.min_clean_changed_percent, show_identifiers=args.show_identifiers,
            diff_include=tuple(args.diff_include), diff_exclude=tuple(args.diff_exclude))
        if git_patch is not None:
            git_info = asdict(git_patch)
            git_info.pop("text", None)
            result["git_patch"] = git_info
        result["report_provenance_verified"] = False
        result["receipt_attestation_explicit"] = args.attest_receipts
        output = _render(result, args.output_format)
    except (ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError):
        print(ERROR, file=sys.stderr)
        return 2
    rc = emit_stdout(output)
    return rc if rc else int(result.get("changed_quality_gate", {}).get("status") == "fail")


if __name__ == "__main__":
    raise SystemExit(main())
