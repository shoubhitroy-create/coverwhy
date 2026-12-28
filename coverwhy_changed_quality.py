"""Map saved static-analysis findings to an explicit Git patch, offline."""
from __future__ import annotations

import bisect
import html
from collections import Counter, defaultdict
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import unicodedata
from typing import Any, Optional
from urllib.parse import unquote, urlsplit

from coverwhy import parse_threshold
from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout, read_selected_bytes
from coverwhy_diff_review_summary import _path as _display_identifier
from coverwhy_quality import FORMATS, MAX_BYTES, Report, QualityError
from coverwhy_quality_adapters import ADAPTER_FORMATS, parse_saved_quality
from coverwhy_quality_extra_adapters import EXTRA_FORMATS, parse_more_saved_quality
from pydiff import DiffFile, parse_git_diff

MAX_PATCH_BYTES = 16 * 1024 * 1024
MAX_PATCH_FILES = 10_000
MAX_CHANGED = 500_000
MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_SOURCE_BYTES = 64 * 1024 * 1024
MAX_DISPLAY_ROWS = 1_000
ERROR = "Invalid, unsupported or unbounded changed-quality evidence."


def _require(condition: bool) -> None:
    if not condition:
        raise QualityError(ERROR)


def _absolute(path: str) -> bool:
    return path.startswith("/") or bool(re.match(r"^[A-Za-z]:/", path))


def _canonical(raw: str, separators: bool, *, absolute_ok: bool = False, root: bool = False) -> str:
    _require(type(raw) is str and 0 < len(raw) <= 8192 and not any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in raw))
    path = raw.replace("\\", "/") if separators else raw
    _require("\\" not in path and not path.startswith("//"))
    drive = bool(re.match(r"^[A-Za-z]:/", path))
    _require(":" not in (path[2:] if drive else path))
    _require(absolute_ok or not _absolute(path))
    prefix = path[:3] if drive else "/" if path.startswith("/") else ""
    suffix = path[len(prefix):]
    if root:
        suffix = suffix.rstrip("/")
    _require(bool(prefix) if root else bool(suffix))
    if suffix:
        _require(all(part not in ("", ".", "..") for part in suffix.split("/")))
    return prefix + suffix


def _uri(raw: str, separators: bool) -> str:
    # Decode URI spelling only for SARIF; native filenames preserve literal '%'.
    _require(not re.search(r"%(?![0-9A-Fa-f]{2})|%(?:2f|5c)", raw, re.I))
    parts = urlsplit(raw)
    _require(not (parts.query or parts.fragment or parts.netloc) and parts.scheme in ("", "file"))
    path = unquote(parts.path, encoding="utf-8", errors="strict")
    if parts.scheme == "file":
        _require(path.startswith("/"))
        if separators and re.match(r"^/[A-Za-z]:/", path):
            path = path[1:]
    return path


def _source_path(source: tuple[str, str], report: Report, root: Optional[str], separators: bool,
                 bases: dict[str, tuple[str, str]]) -> Optional[str]:
    base_id, raw = source
    try:
        value = _uri(raw, separators) if report.format == "sarif" else raw
        if base_id:
            # Resolve only one explicitly declared local URI base exactly matching the
            # user's root. Never follow parent references, external files or URLs.
            parent, base_uri = bases.get(base_id, ("?", ""))
            _require(not parent and root is not None and not _absolute(value))
            _require(_canonical(_uri(base_uri, separators), separators, absolute_ok=True, root=True) == root)
        value = _canonical(value, separators, absolute_ok=True)
        if _absolute(value):
            _require(root is not None)
            assert root is not None
            prefix = root if root.endswith("/") else root + "/"
            _require(value.startswith(prefix))
            value = value[len(prefix):]
        return _canonical(value, separators)
    except (QualityError, ValueError, UnicodeError):
        return None


def _patch(data: bytes, separators: bool) -> tuple[dict[str, tuple[DiffFile, list[int]]], set[str], set[str]]:
    _require(len(data) <= MAX_PATCH_BYTES)
    entries = parse_git_diff(data.decode("utf-8-sig"))
    _require(len(entries) <= MAX_PATCH_FILES)
    changed: dict[str, tuple[DiffFile, list[int]]] = {}
    opaque: set[str] = set()
    removed: set[str] = set()
    seen: set[str] = set()
    total = 0
    for entry in entries:
        old = _canonical(entry.old_path, separators) if entry.old_path is not None else None
        if entry.new_path is None:
            if old is not None:
                removed.add(old)
            continue
        path = _canonical(entry.new_path, separators)
        _require(path not in seen)
        seen.add(path)
        if entry.status == "renamed" and old is not None and old != path:
            removed.add(old)
        if entry.is_binary or (entry.status == "copied" and not entry.hunks):
            opaque.add(path)
            continue
        numbers = [line for hunk in entry.hunks for line, _ in hunk.added_lines]
        if numbers:
            _require(len(set(numbers)) == len(numbers) and min(numbers) > 0)
            total += len(numbers)
            _require(total <= MAX_CHANGED)
            changed[path] = (entry, sorted(numbers))
    return changed, opaque, removed - seen


def _source_lengths(changed: dict[str, tuple[DiffFile, list[int]]], root: Optional[Path]) -> dict[str, int]:
    if root is None:
        return {}
    result = {}
    used = 0
    for path, (entry, _) in changed.items():
        if used >= MAX_TOTAL_SOURCE_BYTES:
            break
        try:
            data = read_selected_bytes(root / path, min(MAX_SOURCE_BYTES, MAX_TOTAL_SOURCE_BYTES - used))
        except EvidenceIOError:
            continue  # unverified, never treated as a clean file
        used += len(data)
        try:
            text = data.decode("utf-8-sig").replace("\r\n", "\n")
        except UnicodeError:
            continue
        if "\r" in text or "\x00" in text:
            continue
        lines = text.split("\n")
        if lines[-1] == "":
            lines.pop()
        for hunk in entry.hunks:
            for n, content in (*hunk.added_lines, *((new, content) for _, new, content in hunk.context_lines)):
                _require(1 <= n <= len(lines) and lines[n - 1] == content)
        result[path] = len(lines)
    return result


def _manifest(data: Optional[bytes], separators: bool) -> Optional[set[str]]:
    if data is None:
        return None
    _require(len(data) <= MAX_BYTES)
    values = json.loads(data.decode("utf-8-sig"))
    _require(type(values) is list and len(values) <= 50_000)
    paths = [_canonical(v, separators) for v in values]
    _require(len(paths) == len(set(paths)))
    return set(paths)


def _union_size(intervals: list[tuple[int, int]]) -> int:
    end = result = 0
    for low, high in sorted(intervals):
        result += max(0, high - max(end, low))
        end = max(end, high)
    return result


def compare_changed_quality(report: Report, patch: bytes, *, source_root: Optional[Path] = None,
                            report_root: Optional[str] = None, normalize_separators: bool = False,
                            analyzed_files: Optional[bytes] = None, attest_complete_scope: bool = False,
                            max_changed_findings: Optional[int] = None, min_clean_changed_percent: Optional[str] = None,
                            show_identifiers: bool = False) -> dict[str, Any]:
    """Return observed changes; optional finding-budget gate fails closed on unknown scope."""
    _require(all(type(v) is bool for v in (normalize_separators, attest_complete_scope, show_identifiers)))
    _require(max_changed_findings is None or (type(max_changed_findings) is int and 0 <= max_changed_findings <= 50_000))
    _require(min_clean_changed_percent is None or type(min_clean_changed_percent) is str)
    minimum = parse_threshold(min_clean_changed_percent, name="--min-clean-changed-percent", maximum=Fraction(100)) if min_clean_changed_percent is not None else None
    root = _canonical(report_root, normalize_separators, absolute_ok=True, root=True) if report_root is not None else None
    changed, opaque, removed = _patch(patch, normalize_separators)
    source_lengths = _source_lengths(changed, source_root)
    manifest = _manifest(analyzed_files, normalize_separators)
    bases = {ident: (parent, uri) for ident, parent, uri in report.uri_bases}
    sources = {f.source for f in report.findings} | set(report.inventory or ())
    mapped = {s: _source_path(s, report, root, normalize_separators, bases) for s in sources}
    multiplicity = Counter(v for v in mapped.values() if v is not None)
    aliases = {path for path, n in multiplicity.items() if n > 1}
    inventory = None if report.inventory is None else {mapped[s] for s in report.inventory if mapped[s] is not None and mapped[s] not in aliases}
    # An explicit manifest is caller evidence, not independently authenticated.
    # It cannot override a producer inventory that contradicts the assertion.
    scope = manifest if inventory is None else inventory if manifest is None else inventory & manifest
    absent_scope = set(changed) - (scope or set())
    duplicates = Counter((mapped[f.source], f.rule, f.line, f.column, f.end_line, f.end_column) for f in report.findings)
    ids = {path: f"file-{i}" for i, path in enumerate(sorted(set(changed) | {v for v in mapped.values() if v is not None} | opaque), 1)}
    totals: Counter[str] = Counter({"changed": 0, "outside_changed_lines": 0, "outside_patch": 0, "unresolved": 0})
    intervals: dict[str, list[tuple[int, int]]] = defaultdict(list)
    rows: list[dict[str, Any]] = []
    for finding in report.findings:
        path = mapped[finding.source]
        identity = (path, finding.rule, finding.line, finding.column, finding.end_line, finding.end_column)
        state, reason = "unresolved", "location_or_identity_unknown"
        if path is not None and path not in aliases and path not in opaque and path not in removed and duplicates[identity] == 1 and finding.line is not None:
            start = finding.line
            end = finding.end_line or start
            # Producer ranges end at exclusive columns. An explicit end at
            # column 1 on a later line contributes no characters on that line.
            if finding.end_column == 1 and end > start:
                end -= 1
            if path not in changed:
                state, reason = "outside_patch", "exact_mapped_path_not_in_changed_textual_files"
            elif path not in source_lengths:
                reason = "candidate_source_unverified"
            elif finding.end_line is not None and finding.end_line > source_lengths[path] or start > source_lengths[path]:
                reason = "finding_coordinate_outside_candidate_source"
            else:
                numbers = changed[path][1]
                low, high = bisect.bisect_left(numbers, start), bisect.bisect_right(numbers, end)
                if low < high:
                    state, reason = "changed", "reported_range_intersects_changed_textual_lines"
                    intervals[path].append((low, high))
                else:
                    state, reason = "outside_changed_lines", "reported_range_outside_changed_textual_lines"
        totals[state] += 1
        if len(rows) < MAX_DISPLAY_ROWS:
            row = dict(finding=finding.ref, path=ids.get(path) if path is not None else None, start_line=finding.line, end_line=finding.end_line,
                       severity=finding.level, classification=state, reason=reason)
            if show_identifiers:
                row.update(path_text=path, rule=finding.rule)
            rows.append(row)
    changed_lines = sum(len(numbers) for _, numbers in changed.values())
    affected = sum(_union_size(v) for v in intervals.values())
    missing_source = set(changed) - set(source_lengths)
    complete = bool(changed_lines and attest_complete_scope and report.complete and not absent_scope and not missing_source
                    and not opaque and not totals["unresolved"] and not aliases
                    and all(v is not None for v in mapped.values()))
    status = "complete_attested" if complete else "no_changed_lines" if not changed_lines and not opaque else "inconclusive"
    result: dict[str, Any] = {"schema": "coverwhy-changed-quality-v1", "format": report.format, "status": status,
        "counts": dict(totals), "changed_textual_lines": changed_lines, "observed_affected_changed_lines": affected,
        "attested_clean_changed_lines": changed_lines - affected if complete else None,
        "attested_clean_changed_line_fraction": [changed_lines - affected, changed_lines] if complete else None,
        "scope_attested_by_caller": attest_complete_scope, "report_complete": report.complete,
        "source_verified_changed_files": len(source_lengths), "changed_files_without_source_proof": len(missing_source),
        "changed_files_without_scope_evidence": len(absent_scope), "opaque_files": len(opaque), "ambiguous_paths": len(aliases),
        "rows": rows, "omitted_rows": len(report.findings) - len(rows),
        "limits": ["Classifies only saved findings and an explicit textual patch; outside changed lines does not establish historical pre-existence.",
                   "A clean-line result requires caller-attested report scope and candidate hunk checks; it is not independent proof the checker analyzed every line.",
                   "No linter execution, message text, source excerpts or network resources are used."]}
    if max_changed_findings is not None or minimum is not None:
        failures = []
        if max_changed_findings is not None and totals["changed"] > max_changed_findings:
            failures.append("observed_changed_finding_budget_exceeded")
        if not complete:
            failures.append("insufficient_attested_changed_line_evidence")
        elif minimum is not None and 100 * Fraction(changed_lines - affected, changed_lines) < minimum:
            failures.append("attested_clean_changed_line_percent_below_minimum")
        result["changed_quality_gate"] = {"status": "fail" if failures else "pass", "complete": complete,
                                          "max_changed_findings": max_changed_findings,
                                          "min_clean_changed_percent": min_clean_changed_percent, "failures": failures}
    return result


def review_custom_quality(data: bytes, patch: bytes, *, source_root: Optional[Path],
                          mapping: Optional[bytes] = None,
                          analyzed_files: Optional[bytes] = None,
                          attest_complete_scope: bool = False,
                          max_changed_findings: Optional[int] = None,
                          min_clean_changed_percent: Optional[str] = None,
                          show_identifiers: bool = False,
                          executed_paths: Optional[set[str]] = None) -> dict[str, Any]:
    """Canonical neutral diagnostics; mapping is always advisory.

    Caller-supplied inventory never replaces an absent or contradictory
    embedded inventory. Execution over a selected copy does not certify
    whole-project analysis, revision claims, or the checker's honesty.
    """
    from coverwhy_custom_quality import decode_custom_quality
    raw = data
    mapping_sha = None
    if mapping is not None:
        from coverwhy_checker_mapping import map_checker_report
        data = map_checker_report(raw, mapping)
        mapping_sha = sha256(mapping).hexdigest()
    decoded = decode_custom_quality(data)
    report = decoded.report
    inventory = None if report.inventory is None else {path for _, path in report.inventory}
    if analyzed_files is not None:
        _require(inventory is not None and _manifest(analyzed_files, False) == inventory)
    if mapping is not None:
        # The mapper cannot assert an analyzed scope or source provenance.
        _require(not report.complete and decoded.source_revision is None and decoded.configuration_sha256 is None)
    if executed_paths is not None:
        _require(all(path in executed_paths for _, path in (f.source for f in report.findings)))
        _require(inventory is None or inventory == executed_paths)
    result = compare_changed_quality(report, patch, source_root=source_root,
        analyzed_files=analyzed_files, attest_complete_scope=attest_complete_scope,
        max_changed_findings=max_changed_findings, min_clean_changed_percent=min_clean_changed_percent,
        show_identifiers=show_identifiers)
    result["report_provenance_verified"] = False
    result["custom_report_receipt"] = {
        "schema": "coverwhy-custom-quality-receipt-v1",
        "report_sha256": sha256(raw).hexdigest(),
        "neutral_report_sha256": sha256(data).hexdigest(),
        "mapping_sha256": mapping_sha,
        "source_revision": decoded.source_revision,
        "configuration_sha256": decoded.configuration_sha256,
        "declared_inventory_files": None if inventory is None else len(inventory),
        "decoded_report_complete": report.complete,
        "report_provenance_verified": False,
    }
    return result


def render_quality_output(result: dict[str, Any], output_format: str) -> str:
    """Project our bounded generated report; JSON remains complete machine evidence."""
    if output_format == "json":
        # Serialization escape only: decoding retains exact identifier values.
        # The GitHub runner recognizes legacy ##[ commands anywhere in stdout.
        return json.dumps(result, ensure_ascii=True, sort_keys=True).replace("##[", "#\\u0023[")
    counts = result["counts"]
    status = result["status"]
    fraction = result["attested_clean_changed_line_fraction"]
    lines = ["## CoverWhy changed-quality review", "",
        f"- Evidence status: **{status.replace('_', ' ')}**.",
        f"- {counts['changed']} changed findings, {counts['outside_changed_lines']} outside changed lines, {counts['outside_patch']} outside the patch, {counts['unresolved']} unresolved.",
        f"- {result['observed_affected_changed_lines']} affected textual changed lines of {result['changed_textual_lines']} total.",
        "- Attested clean changed-line fraction: " + ("N/A (not established)" if fraction is None else f"{fraction[0]}/{fraction[1]}") + ".",
        f"- {result['changed_files_without_scope_evidence']} files without analyzed-scope evidence; {result['changed_files_without_source_proof']} files without source proof; {result['opaque_files']} opaque files."]
    gate = result.get("changed_quality_gate")
    if gate is not None:
        threshold = gate["min_clean_changed_percent"]
        exact = str(parse_threshold(threshold, name="saved quality threshold", maximum=100)) if threshold is not None else "not set"
        budget = gate["max_changed_findings"]
        lines.append(f"- Changed-quality gate: **{gate['status'].upper()}** (finding budget: {budget if budget is not None else 'not set'}, minimum clean percent: {exact}; complete attested evidence: {'yes' if gate['complete'] else 'no'}).")
    else:
        lines.append("- Changed-quality gate: not requested.")
    lines.extend(["", "### Findings (up to 100)", ""])
    visible = result["rows"][:100]
    for row in visible:
        alias = row["path"] or "unresolved path"
        location = str(row["start_line"]) if row["start_line"] is not None else "unknown"
        if row["end_line"] is not None and row["end_line"] != row["start_line"]:
            location += "-" + str(row["end_line"])
        identifier = _display_identifier(row["path_text"]) if row.get("path_text") is not None else alias
        rule = "; rule " + _display_identifier(row["rule"]) if row.get("rule") is not None else ""
        lines.append(f"- {identifier}, line {location}: {row['classification'].replace('_', ' ')} ({row['severity']}){rule}.")
    omitted = result["omitted_rows"] + len(result["rows"]) - len(visible)
    if omitted:
        lines.append(f"- {omitted} further findings omitted; use JSON for the recorded evidence.")
    custom = result.get("custom_report_receipt")
    if isinstance(custom, dict):
        if custom.get("mapping_sha256") is not None:
            lines.extend(["", "Declarative mapped diagnostics: advisory only; complete analysis is not established."])
        else:
            lines.extend(["", "Neutral custom diagnostics: revision/configuration and scope are caller assertions, not independently verified provenance."])
    external = result.get("external_execution_receipt")
    receipt = result.get("checker_receipt")
    if isinstance(external, dict) and type(external.get("exit_code")) is int:
        lines.extend(["", f"Saved receipt records explicit caller-trusted external execution against selected copied sources (exit {external['exit_code']}). This is not an operating-system sandbox or independent report provenance."])
    elif isinstance(receipt, dict) and receipt.get("tool") in ("ruff", "pyflakes", "flake8", "pycodestyle") and type(receipt.get("source_files")) is int:
        lines.extend(["", f"Fixed {receipt['tool']} checker ran on {receipt['source_files']} selected copied files. Scope is limited to the recorded fixed rules; the runner does not certify the entire project."])
    else:
        lines.extend(["", "This is a saved-report projection, not a historical claim or proof of complete analysis. No checker was run."])
    markdown = "\n".join(lines)
    if output_format == "markdown":
        return markdown
    if output_format != "html":
        raise ValueError(ERROR)
    # Static, offline, inert report: no links, scripts, CSS, forms, or external
    # resources. Escape the entire already privacy-bounded projection.
    heading = "CoverWhy changed-quality review"
    return ('<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; base-uri \'none\'; form-action \'none\'">\n'
            '<title>' + heading + '</title></head><body><main><h1>' + heading + '</h1>\n<pre>'
            + html.escape("\n".join(lines[2:]), quote=True) + '</pre></main></body></html>')


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("report", help="saved checker report (explicit format for new adapters)")
    parser.add_argument("patch", help="saved Git patch")
    parser.add_argument("--format", choices=FORMATS + ADAPTER_FORMATS + EXTRA_FORMATS + ("mapped-json",), default="auto")
    parser.add_argument("--output-format", choices=("json", "markdown", "html"), default="json", help="stdout projection; gate exit code is unchanged")
    parser.add_argument("--source-root", type=Path, help="selected candidate checkout for hunk verification")
    parser.add_argument("--report-root", help="explicit lexical absolute report path prefix")
    parser.add_argument("--normalize-separators", action="store_true")
    parser.add_argument("--analyzed-files", help="explicit JSON array of caller-attested analyzed relative files")
    parser.add_argument("--checker-map", help="explicit bounded declarative JSON adapter; mapped-json only, never a scope assertion")
    parser.add_argument("--attest-complete-scope", action="store_true")
    parser.add_argument("--max-changed-findings", type=int)
    parser.add_argument("--min-clean-changed-percent", help="exact minimum attested clean changed textual line percent")
    parser.add_argument("--show-identifiers", action="store_true", help="include private untrusted paths/rules in JSON")
    args = parser.parse_args(argv)
    try:
        _require((args.checker_map is not None) == (args.format == "mapped-json"))
        report_bytes = read_selected_bytes(args.report, MAX_BYTES)
        patch_bytes = read_selected_bytes(args.patch, MAX_PATCH_BYTES)
        analyzed = read_selected_bytes(args.analyzed_files, MAX_BYTES) if args.analyzed_files is not None else None
        if args.format in ("custom-json", "mapped-json"):
            _require(args.report_root is None and not args.normalize_separators)
            mapping = read_selected_bytes(args.checker_map, MAX_BYTES) if args.checker_map is not None else None
            result = review_custom_quality(report_bytes, patch_bytes, source_root=args.source_root,
                mapping=mapping, analyzed_files=analyzed, attest_complete_scope=args.attest_complete_scope,
                max_changed_findings=args.max_changed_findings, min_clean_changed_percent=args.min_clean_changed_percent,
                show_identifiers=args.show_identifiers)
        else:
            parse_report = parse_more_saved_quality if args.format in EXTRA_FORMATS else parse_saved_quality
            report = parse_report(report_bytes, args.format)
            result = compare_changed_quality(report, patch_bytes, source_root=args.source_root,
                report_root=args.report_root, normalize_separators=args.normalize_separators,
                analyzed_files=analyzed, attest_complete_scope=args.attest_complete_scope,
                max_changed_findings=args.max_changed_findings,
                min_clean_changed_percent=args.min_clean_changed_percent,
                show_identifiers=args.show_identifiers)
        output = render_quality_output(result, args.output_format)
    except (ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError):
        print(ERROR, file=sys.stderr)
        return 2
    rc = emit_stdout(output)
    return rc if rc else int(result.get("changed_quality_gate", {}).get("status") == "fail")


if __name__ == "__main__":
    raise SystemExit(main())
