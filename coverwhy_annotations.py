"""Offline workflow annotation projection from saved, locally checked evidence."""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sys
from typing import Any, Callable, Optional, cast

from coverwhy_changed_quality import MAX_PATCH_BYTES, MAX_SOURCE_BYTES, MAX_TOTAL_SOURCE_BYTES, MAX_DISPLAY_ROWS, _patch
from coverwhy_diff_review_summary import render_markdown
from coverwhy_diff_scope import DiffSelection
from coverwhy_git_diff import GitPatch
from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout, read_selected_bytes
from coverwhy_workspace.safeio import allowed

ERROR = "Unable to project bounded annotations from consistent saved evidence and candidate source."
MAX_INPUT = 16 * 1024 * 1024
MAX_ANNOTATIONS = 100
GITHUB_CHECK_BATCH_LIMIT = 50
MAX_COORD = 2_147_483_647
MAX_ROWS = 20_000
_KINDS = {"line": "Saved CoverWhy report indicates an uncovered changed line.",
          "branch": "Saved CoverWhy report indicates missed branch outcomes on this changed line.",
          "quality": "Saved CoverWhy report indicates a static-analysis finding intersecting this changed line."}


def _need(ok: bool) -> None:
    if not ok:
        raise ValueError(ERROR)


def _int(value: Any, minimum: int = 0) -> int:
    _need(type(value) is int and minimum <= value <= MAX_COORD)
    return value


def _object(value: Any) -> dict:
    _need(type(value) is dict)
    return value


def _rows(value: Any, maximum: int = MAX_ROWS) -> list:
    _need(type(value) is list and len(value) <= maximum)
    return value


def _safe_path(raw: Any) -> str:
    _need(type(raw) is str and 0 < len(raw) <= 1024 and len(raw.split("/")) <= 64 and
          all(allowed(p) and not p.startswith("-") for p in raw.split("/")))
    return raw


def _escape_data(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(value: str) -> str:
    """GitHub workflow command property escaping, not a shell argument."""
    return _escape_data(value).replace(":", "%3A").replace(",", "%2C")


def _coverage_targets(report: dict) -> set[tuple[str, int, str]]:
    render_markdown(report)  # Existing consistency/metric/threshold checks.
    targets: set[tuple[str, int, str]] = set()
    if report.get("mode") == "python-diff":
        for row in _rows(report.get("files")):
            if row.get("status") in ("binary", "path-mismatch"):
                continue
            for line in _rows(row.get("changed_missed"), MAX_COORD):
                targets.add((_safe_path(row.get("file")), _int(line, 1), "line"))
    else:
        evidence = _object(report.get("changed_line_evidence", report))
        for row in _rows(evidence.get("files")):
            if row.get("status") == "observed":
                for line in _rows(row.get("uncovered"), MAX_COORD):
                    targets.add((_safe_path(row.get("path")), _int(line, 1), "line"))
        if "changed_branch_evidence" in report:
            branch = _object(report["changed_branch_evidence"])
            for row in _rows(branch.get("files")):
                if row.get("status") == "observed":
                    for finding in _rows(row.get("branches")):
                        if _int(finding.get("missed")):
                            targets.add((_safe_path(row.get("path")), _int(finding.get("line"), 1), "branch"))
    return targets


def _quality_targets(report: dict, changed: dict) -> set[tuple[str, int, str]]:
    _need(report.get("schema") == "coverwhy-changed-quality-v1")
    _need(report.get("status") in ("complete_attested", "inconclusive", "no_changed_lines"))
    expected = _object(report.get("counts"))
    keys = ("changed", "outside_changed_lines", "outside_patch", "unresolved")
    totals: Counter[str] = Counter()
    for key in keys:
        _int(expected.get(key))
    targets: set[tuple[str, int, str]] = set()
    refs: set[int] = set()
    for raw in _rows(report.get("rows"), MAX_DISPLAY_ROWS):
        row = _object(raw)
        ref = _int(row.get("finding"), 1)
        _need(ref not in refs)
        refs.add(ref)
        state = row.get("classification")
        _need(state in keys)
        totals[cast(str, state)] += 1
        if state != "changed":
            continue
        # Names are absent by default. The original analyzer needs explicit
        # --show-identifiers to provide an exact path, and projection rechecks it.
        path = _safe_path(row.get("path_text"))
        _need(path in changed)
        start = _int(row.get("start_line"), 1)
        finish = _int(row.get("end_line"), 1) if row.get("end_line") is not None else start
        _need(finish >= start)
        lines = changed[path][1]
        pos = bisect_left(lines, start)
        _need(pos < len(lines) and lines[pos] <= finish)
        # One finding can span many lines; only the first verified changed
        # coordinate is annotated, with an explicitly range-related message.
        targets.add((path, lines[pos], "quality"))
    omitted = _int(report.get("omitted_rows"))
    _need(all(totals[k] <= expected[k] for k in keys)
          and sum(expected[k] for k in keys) - sum(totals.values()) == omitted)
    return targets


def _project_annotations(report: dict[str, Any], patch: bytes, source_root: Path, *,
                         normalize_separators: bool, redacted_source_context: bool,
                         eligible_kinds: Optional[set[str]] = None) -> tuple[dict[str, Any], int]:
    """Recheck exact local candidate hunks before allowing annotation paths."""
    _need(type(normalize_separators) is bool and type(redacted_source_context) is bool)
    _need(type(patch) is bytes and isinstance(source_root, Path))
    changed, opaque, _removed = _patch(patch, normalize_separators)
    targets = _quality_targets(report, changed) if report.get("schema") == "coverwhy-changed-quality-v1" else _coverage_targets(report)
    # Never write an annotation for a path absent from the supplied patch, an
    # opaque entry, or a coordinate outside added lines.
    target_paths = {path for path, _, _ in targets}
    _need(not (target_paths & opaque) and target_paths <= set(changed))
    withheld = 0
    if eligible_kinds is not None:
        # Validate saved coordinates even if this stricter export will withhold
        # them. Excluded metrics must not consume the annotation cap or cause
        # reads of source whose evidence is incomplete.
        added = {path: set(changed[path][1]) for path in target_paths}
        _need(all(line in added[path] for path, line, _kind in targets))
        selected = {target for target in targets if target[2] in eligible_kinds}
        withheld = len(targets) - len(selected)
        targets = selected
    by_path: dict[str, set[int]] = {}
    for path, line, _kind in targets:
        by_path.setdefault(path, set()).add(line)
    context: dict[tuple[str, int], dict[str, Any]] = {}
    used = 0
    for path, numbers in by_path.items():
        _need(numbers <= set(changed[path][1]) and used < MAX_TOTAL_SOURCE_BYTES)
        data = read_selected_bytes(source_root/path, min(MAX_SOURCE_BYTES, MAX_TOTAL_SOURCE_BYTES - used))
        used += len(data)
        text = data.decode("utf-8-sig").replace("\r\n", "\n")
        _need("\r" not in text and "\x00" not in text)
        lines = text.split("\n")
        if lines[-1] == "":
            lines.pop()
        for hunk in changed[path][0].hunks:
            for number, content in (*hunk.added_lines, *((new, value) for _, new, value in hunk.context_lines)):
                _need(1 <= number <= len(lines) and lines[number-1] == content)
        if redacted_source_context:
            for line in numbers:
                content = lines[line-1]
                # Deliberately do not emit raw code, hashes of secrets or partial
                # literals. The structural placeholder reveals only indentation
                # (capped), not source characters or source length.
                context[path, line] = {"redacted": True,
                    "snippet": " " * min(16, len(content) - len(content.lstrip(" "))) + "[source text withheld]"}
    annotations = []
    for path, line, kind in sorted(targets)[:MAX_ANNOTATIONS]:
        row: dict[str, Any] = {"path": path, "line": line, "kind": kind, "message": _KINDS[kind]}
        if redacted_source_context:
            row["context"] = context[path, line]
        annotations.append(row)
    return {"schema": "coverwhy-annotations-v1", "annotations": annotations,
            "omitted_annotations": max(0, len(targets) - len(annotations)),
            "annotated_hunks_verified": bool(targets),
            "report_provenance_verified": False,
            "limits": "Advisory saved-report observations only; no source text, tool messages or automatic posting."}, withheld


def project_annotations(report: dict[str, Any], patch: bytes, source_root: Path, *,
                        normalize_separators: bool = False,
                        redacted_source_context: bool = False) -> dict[str, Any]:
    """Recheck exact local candidate hunks before allowing annotation paths."""
    projected, _withheld = _project_annotations(report, patch, source_root,
        normalize_separators=normalize_separators, redacted_source_context=redacted_source_context)
    return projected


def _explicit_zero(obj: dict, *keys: str) -> bool:
    return all(type(obj.get(key)) is int and obj[key] == 0 for key in keys)


def _checks_metrics(report: dict, patch: bytes) -> tuple[set[str], list[str]]:
    """Only complete, source-verified modern evidence is exportable.

    A metric may be withheld independently of another. Saved evidence is
    still untrusted: checking its internal receipt and source hunks does not
    prove the report originated from the supplied patch or a particular run.
    """
    head = _object(report.get("incomplete", {})).get("head", [])
    _need(type(head) in (tuple, list) and all(type(reason) is str for reason in head))
    scope_clean = not head
    if "git_patch" in report:
        receipt = _object(report["git_patch"])
        # When available, don't silently bind a receipt to different bytes.
        _need(receipt.get("sha256") == sha256(patch).hexdigest())
        scope_clean = scope_clean and receipt.get("untracked_paths_omitted") is False

    requested = {}
    if report.get("schema") == "coverwhy-changed-quality-v1":
        requested["quality"] = (scope_clean and report.get("status") == "complete_attested"
            and report.get("scope_attested_by_caller") is True and report.get("report_complete") is True
            and _explicit_zero(report, "changed_files_without_scope_evidence", "changed_files_without_source_proof",
                               "opaque_files", "ambiguous_paths")
            and _explicit_zero(_object(report.get("counts")), "unresolved"))
    elif report.get("mode") == "python-diff":
        # Older saved Python diff results lack the modern integrity fields.
        requested["line"] = False
    else:
        for kind, key in (("line", "changed_line_evidence"), ("branch", "changed_branch_evidence")):
            if kind == "branch" and key not in report:
                continue
            evidence = _object(report.get(key, report))
            requested[kind] = (scope_clean and evidence.get("status") == "complete"
                and evidence.get("source_verified") is True
                and _explicit_zero(evidence, "report_note_count", "report_incomplete_count"))
    return ({kind for kind, eligible in requested.items() if eligible},
            sorted(kind for kind, eligible in requested.items() if not eligible))


def project_github_checks_annotations(report: dict[str, Any], patch: bytes, source_root: Path, *,
                                      normalize_separators: bool = False) -> dict[str, Any]:
    """Produce offline, bounded GitHub Checks API annotation output fragments."""
    _need(type(report) is dict and type(patch) is bytes and len(patch) <= MAX_PATCH_BYTES)
    eligible, withheld_metrics = _checks_metrics(report, patch)
    projected, withheld = _project_annotations(report, patch, source_root,
        normalize_separators=normalize_separators, redacted_source_context=False,
        eligible_kinds=eligible)
    annotations = [{"path": row["path"], "start_line": row["line"], "end_line": row["line"],
                    "annotation_level": "warning", "message": _KINDS[row["kind"]]}
                   for row in projected["annotations"]]
    return {"schema": "coverwhy-github-check-annotations-v1",
            "batch_limit": GITHUB_CHECK_BATCH_LIMIT,
            "annotation_count": len(annotations),
            "omitted_annotations": projected["omitted_annotations"],
            "source_report_omitted_rows": (_int(report.get("omitted_rows"))
                if report.get("schema") == "coverwhy-changed-quality-v1" else 0),
            "withheld_observed_targets": withheld, "withheld_metrics": withheld_metrics,
            "annotated_hunks_verified": projected["annotated_hunks_verified"],
            "report_provenance_verified": False, "supplied_patch_sha256": sha256(patch).hexdigest(),
            "batches": [{"annotations": annotations[i:i + GITHUB_CHECK_BATCH_LIMIT]}
                        for i in range(0, len(annotations), GITHUB_CHECK_BATCH_LIMIT)],
            "limits": "Advisory only; paths are disclosed. No gate verdict, source text, checked head commit, or posting."}


MAX_HIGHLIGHT_FILES = 32
MAX_HIGHLIGHT_ROWS = 1000
MAX_HIGHLIGHT_FILE_BYTES = 512 * 1024
MAX_HIGHLIGHT_TOTAL_BYTES = 4 * 1024 * 1024
HIGHLIGHT_STATES = ("covered", "uncovered", "unmeasured", "unknown", "non_code", "context")


@dataclass(frozen=True)
class SourceHighlightFile:
    path: str
    digest: str
    rows: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class SourceHighlight:
    files: tuple[SourceHighlightFile, ...]
    opaque_omitted: int


def project_source_highlight(report: dict[str, Any], acquisition: GitPatch, selection: DiffSelection,
                             source_root: Path, verify_blob: Callable[[str, bytes], bool]) -> SourceHighlight:
    """Return only safe coordinates/status and full-file digests, never source text.

    This internal live projection requires the same acquired immutable scope
    and validated line evidence used by the candidate analyzer. The protected
    file read and Git blob check occur before any file output. The browser
    independently verifies a deliberately selected file against its digest.
    """
    render_markdown(report)
    _need(report.get("mode") == "candidate-diff")
    receipt = _object(report.get("git_patch"))
    _need(isinstance(acquisition, GitPatch) and acquisition.mode in ("committed", "merge-base")
          and not acquisition.untracked_paths_omitted and acquisition.head_commit is not None
          and receipt.get("mode") == acquisition.mode and receipt.get("head_commit") == acquisition.head_commit
          and receipt.get("base_commit") == acquisition.base_commit and receipt.get("sha256") == acquisition.sha256
          and selection.patch_sha256 == acquisition.sha256
          and sha256(acquisition.text.encode("utf-8")).hexdigest() == acquisition.sha256
          and report.get("diff_scope") == selection.as_dict())
    evidence = _object(report.get("changed_line_evidence"))
    lines = _rows(evidence.get("files"))
    _need(len(lines) == len(selection.entries))
    projected: list[SourceHighlightFile] = []
    used = displayed = opaque = 0
    for entry, raw_row in zip(selection.entries, lines):
        row = _object(raw_row)
        _need(row.get("path") == (entry.new_path or entry.old_path))
        if entry.new_path is None:
            continue
        if entry.is_binary or entry.status == "copied":
            opaque += 1
            continue
        added = {n: value for hunk in entry.hunks for n, value in hunk.added_lines}
        if not added:
            continue
        path = _safe_path(entry.new_path)
        context = {n: value for hunk in entry.hunks for _, n, value in hunk.context_lines}
        _need(not set(added) & set(context))
        states: dict[int, str] = {}
        for state in HIGHLIGHT_STATES[:-1]:
            values = _rows(row.get(state, []) if state == "non_code" else row.get(state))
            for line in values:
                n = _int(line, 1)
                _need(n not in states)
                states[n] = state
        _need(set(states) == set(added))
        _need(len(projected) < MAX_HIGHLIGHT_FILES
              and displayed + len(added) + len(context) <= MAX_HIGHLIGHT_ROWS
              and used < MAX_HIGHLIGHT_TOTAL_BYTES)
        data = read_selected_bytes(source_root / path, min(MAX_HIGHLIGHT_FILE_BYTES,
                                                           MAX_HIGHLIGHT_TOTAL_BYTES - used))
        _need(verify_blob(path, data))
        used += len(data)
        text = data.decode("utf-8-sig").replace("\r\n", "\n")
        _need("\r" not in text and "\x00" not in text)
        source = text.split("\n")
        if source[-1] == "":
            source.pop()
        for number, content in (*added.items(), *context.items()):
            _need(1 <= number <= len(source) and source[number - 1] == content)
        states.update(dict.fromkeys(context, "context"))
        displayed += len(states)
        projected.append(SourceHighlightFile(path, sha256(data).hexdigest(), tuple(sorted(states.items()))))
    return SourceHighlight(tuple(projected), opaque)

MAX_TERMINAL_SOURCE_ROWS = 120
MAX_TERMINAL_SOURCE_CHARS = 240


def render_uncovered_terminal_source(report: dict[str, Any], acquisition: GitPatch, selection: DiffSelection,
                                     source_root: Path, verify_blob: Callable[[str, bytes], bool]) -> str:
    """Show bounded, verified source context for an explicitly local terminal.

    The ordinary HTML projection still returns only coordinates and digests.
    Re-read only files with misses through the same protected reader and
    check the previously verified whole-file digest before revealing text.
    The caller can render this string to an interactive terminal only; it
    is never included in JSON, Markdown, HTML, annotations or a saved report.
    """
    from coverwhy import _printable

    projection = project_source_highlight(report, acquisition, selection, source_root, verify_blob)
    result = ["Local source context (ordinary changed-line misses).",
              "Warning: source may contain secrets; do not share or record this terminal output."]
    displayed = omitted = total_bytes = 0
    for item in projection.files:
        misses = {number for number, state in item.rows if state == "uncovered"}
        if not misses:
            continue
        # Select only rows in literal verified patch hunks and within two
        # lines of a miss. Never include additional source-file content.
        wanted = {n + offset for n in misses for offset in range(-2, 3)}
        rows = [(n, state) for n, state in item.rows if n in wanted]
        selected = rows[:max(0, MAX_TERMINAL_SOURCE_ROWS - displayed)]
        omitted += len(rows) - len(selected)
        if not selected:
            continue
        _need(total_bytes < MAX_HIGHLIGHT_TOTAL_BYTES)
        data = read_selected_bytes(source_root / item.path,
                                   min(MAX_HIGHLIGHT_FILE_BYTES, MAX_HIGHLIGHT_TOTAL_BYTES - total_bytes))
        _need(sha256(data).hexdigest() == item.digest)
        total_bytes += len(data)
        source = data.decode("utf-8-sig").replace("\r\n", "\n").split("\n")
        result.append(f"- {_printable(item.path)}")
        for number, state in selected:
            _need(1 <= number <= len(source))
            # Full line is verified, but only bounded printable text is
            # emitted. A fixed numeric prefix prevents workflow commands;
            # _printable also escapes control chars and Azure log commands.
            raw = source[number - 1]
            snippet = _printable(raw[:MAX_TERMINAL_SOURCE_CHARS])
            if len(snippet) > MAX_TERMINAL_SOURCE_CHARS or len(raw) > MAX_TERMINAL_SOURCE_CHARS:
                snippet = snippet[:MAX_TERMINAL_SOURCE_CHARS] + " [truncated]"
            result.append(f"  {number:>6} [{state}] | {snippet}")
        displayed += len(selected)
    if not displayed:
        result.append("No verified uncovered changed-line source context to display.")
    if omitted:
        result.append(f"Additional source context rows omitted: {omitted}.")
    if projection.opaque_omitted:
        result.append(f"Opaque files omitted from source display: {projection.opaque_omitted}.")
    return "\n".join(result)


def workflow_commands(projected: dict[str, Any]) -> str:
    output = []
    _need(projected.get("schema") == "coverwhy-annotations-v1")
    for raw in _rows(projected.get("annotations"), MAX_ANNOTATIONS):
        row = _object(raw)
        # Only fixed messages, exact checked paths and numeric locations. No
        # raw source, finding text, caller titles or command names.
        _need(row.get("kind") in _KINDS)
        message = _KINDS[row["kind"]]
        path = escape_property(_safe_path(row.get("path")))
        line = _int(row.get("line"), 1)
        output.append(f"::warning file={path},line={line}::{_escape_data(message)}")
    return "\n".join(output)


def _pairs(values: list[tuple[str, Any]]) -> dict:
    result = {}
    for k, v in values:
        _need(k not in result)
        result[k] = v
    return result


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("report", help="explicit saved CoverWhy changed-diff or changed-quality JSON")
    parser.add_argument("patch", help="explicit saved Git patch")
    parser.add_argument("--source-root", type=Path, required=True, help="candidate source checkout to verify")
    parser.add_argument("--normalize-separators", action="store_true")
    parser.add_argument("--output-format", choices=("json", "github", "github-checks"), default="json")
    parser.add_argument("--redacted-source-context", action="store_true", help="local structural placeholder only, no source text")
    args = parser.parse_args(argv)
    try:
        _need(not args.redacted_source_context or args.output_format == "json")
        report = json.loads(read_selected_bytes(args.report, MAX_INPUT).decode("utf-8-sig"), object_pairs_hook=_pairs)
        patch = read_selected_bytes(args.patch, MAX_PATCH_BYTES)
        if args.output_format == "github-checks":
            projected = project_github_checks_annotations(_object(report), patch,
                args.source_root, normalize_separators=args.normalize_separators)
        else:
            projected = project_annotations(_object(report), patch, args.source_root,
                normalize_separators=args.normalize_separators,
                redacted_source_context=args.redacted_source_context)
        output = workflow_commands(projected) if args.output_format == "github" else json.dumps(projected, ensure_ascii=True, sort_keys=True)
    except (ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError):
        print(ERROR, file=sys.stderr)
        return 2
    return emit_stdout(output)


if __name__ == "__main__":
    raise SystemExit(main())
