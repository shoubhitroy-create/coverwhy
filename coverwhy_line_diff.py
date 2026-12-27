"""Advisory changed-line evidence for LCOV and Cobertura candidate reports.

Only the line identities actually present in a saved report can be classified.
This module neither runs tests nor infers which other lines are executable.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, TypeVar

from coverwhy import MAX_REPORT_BYTES, Profile
from coverwhy_evidence_io import EvidenceIOError, read_selected_bytes
from lcov import parse_lcov_lines
from cobertura import parse_cobertura_lines
from pydiff import DiffFile, parse_git_diff

_MAX_SOURCE_BYTES = 8 * 1024 * 1024
_LineValue = TypeVar("_LineValue")


def _path(value: str, separators: bool, *, allow_root: bool = False) -> str:
    if not isinstance(value, str) or not value or not value.isprintable():
        raise ValueError("invalid report/diff path")
    if separators:
        value = value.replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    if allow_root:
        value = value.rstrip("/") or "/"
    parts = value[1:].split("/") if value.startswith("/") else value.split("/")
    if value == "/" and allow_root:
        return value
    if not value or any(part in ("", ".", "..") for part in parts):
        raise ValueError("noncanonical report/diff path")
    return value


def _absolute(value: str) -> bool:
    return value.startswith("/") or (len(value) >= 2 and value[0].isalpha() and value[1] == ":")


def _relative(value: str) -> str:
    if _absolute(value) or ("\\" in value):
        raise ValueError("diff target must be a canonical relative path; explicitly normalize separators if needed")
    return value


def _report_paths(lines: dict[str, dict[int, _LineValue]], uncertain: frozenset[str],
                  report_root: Optional[str], separators: bool) -> tuple[dict[str, dict[int, _LineValue]], set[str]]:
    root = _path(report_root, separators, allow_root=True) if report_root is not None else None
    result: dict[str, dict[int, _LineValue]] = {}
    ambiguous = set()
    for raw, items in lines.items():
        key = _path(raw, separators)
        if root is not None:
            prefix = root if root == "/" else root + "/"
            if not key.startswith(prefix):
                continue  # Outside the explicitly mapped report root; never infer an alias.
            key = key[len(prefix):]
        if not key or _absolute(key) or "\\" in key:
            continue  # Absolute paths require an explicit root mapping.
        if key in result:
            raise ValueError("report path normalization collision")
        result[key] = items
        if raw in uncertain:
            ambiguous.add(key)
    return result, ambiguous


def _checked_source(root: Path, path: str, entry: DiffFile,
                    known: dict[int, bool]) -> bool:
    """Validate literal Git hunk coordinates against a bounded local source file."""
    # Keep the explicit source root lexical. The shared anchored reader
    # rejects linked roots/parents, hardlinks, reparse points, private paths
    # and unstable file identity before accepting any source bytes.
    target = root.joinpath(*path.split("/"))
    try:
        raw = read_selected_bytes(target, _MAX_SOURCE_BYTES)
        if b"\x00" in raw:
            return False
        text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    except (EvidenceIOError, UnicodeError):
        return False
    if "\r" in text:
        return False  # Git and producer line numbering can disagree for bare CR.
    source = text.split("\n")
    if source[-1] == "":
        source.pop()
    for hunk in entry.hunks:
        for number, content in list(hunk.added_lines) + [(new, content) for _, new, content in hunk.context_lines]:
            if number > len(source) or source[number - 1] != content:
                raise ValueError("source does not match candidate Git hunk coordinates")
    if known and max(known) > len(source):
        raise ValueError("reported line numbers exceed supplied candidate source")
    return True


def compare_changed_lines(data: str | bytes, fmt: str, diff_text: str, *,
                          source_root: Optional[Path] = None,
                          report_root: Optional[str] = None,
                          normalize_separators: bool = False,
                          diff_include: Optional[tuple[str, ...]] = None,
                          diff_exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    """Classify candidate added/modified hunk lines; return the measured subset.

    A status of complete only means every changed textual line had an explicit
    measurement and the supplied candidate source matched. It is not proof of
    report provenance, branch coverage, or test completeness.
    """
    if type(normalize_separators) is not bool:
        raise ValueError("normalize_separators must be boolean")
    if fmt == "lcov":
        if isinstance(data, bytes):
            data = data.decode("utf-8-sig")
        profile, raw_lines, ambiguous = parse_lcov_lines(data)
    elif fmt == "cobertura":
        if isinstance(data, str):
            data = data.encode("utf-8")
        profile, raw_lines, ambiguous = parse_cobertura_lines(data)
    else:
        raise ValueError("changed-line evidence supports only LCOV and Cobertura line metrics")
    return _compare_profile(profile, raw_lines, ambiguous, fmt, diff_text, source_root=source_root,
                            report_root=report_root, normalize_separators=normalize_separators,
                            diff_include=diff_include, diff_exclude=diff_exclude)


def _compare_profile(profile: Profile, raw_lines: dict[str, dict[int, bool]],
                     ambiguous: frozenset[str], fmt: str, diff_text: str, *,
                     source_root: Optional[Path], report_root: Optional[str],
                     normalize_separators: bool, diff_include: Optional[tuple[str, ...]] = None,
                     diff_exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    """Shared validated adapter contract; no format-specific metric inference."""
    if not isinstance(diff_text, str) or len(diff_text) > MAX_REPORT_BYTES or len(diff_text.encode("utf-8")) > MAX_REPORT_BYTES:
        raise ValueError("invalid or oversized Git diff")
    if diff_include is not None or diff_exclude:
        from coverwhy_diff_scope import select_patch
        diff = list(select_patch(diff_text, include=diff_include or (), exclude=diff_exclude,
                                 normalize_separators=normalize_separators).entries)
    else:
        diff = parse_git_diff(diff_text)
    # Report-derived missing line identities and ambiguous multi-root aliases
    # must never be presented as exact hit evidence.
    uncertain = frozenset(ambiguous | {path for path, _ in profile.incomplete})
    lines, withheld = _report_paths(raw_lines, uncertain, report_root, normalize_separators)
    counts = dict(covered=0, uncovered=0, unmeasured=0, unknown=0, opaque_files=0)
    rows = []
    seen_targets = set()
    source_verified = source_root is not None
    for entry in diff:
        raw_path = entry.new_path if entry.new_path is not None else entry.old_path
        assert raw_path is not None
        path = _relative(_path(raw_path, normalize_separators))
        if entry.new_path is not None:
            if path in seen_targets:
                raise ValueError("duplicate normalized diff target")
            seen_targets.add(path)
        added = sorted({number for hunk in entry.hunks for number, _ in hunk.added_lines})
        row: dict[str, Any] = dict(path=path, status="no_changed_lines", covered=[], uncovered=[],
                                   unmeasured=[], unknown=[], reason=None)
        if entry.new_path is None:
            pass  # Deleted lines have no candidate measurement.
        elif entry.is_binary or entry.status == "copied":
            row.update(status="opaque", unknown=added, reason="binary or copy has no complete candidate identity evidence")
            counts["opaque_files"] += 1
            counts["unknown"] += len(added)
            source_verified = False
        elif added:
            known = lines.get(path)
            if source_root is None or not _checked_source(Path(source_root), path, entry, known or {}):
                source_verified = False
            if known is None or path in withheld:
                row.update(status="unknown", unknown=added,
                           reason="ambiguous or incomplete report identity" if path in withheld else "no exact report path")
            else:
                row.update(status="observed",
                           covered=[line for line in added if known.get(line) is True],
                           uncovered=[line for line in added if known.get(line) is False],
                           unmeasured=[line for line in added if line not in known])
            for category in ("covered", "uncovered", "unmeasured", "unknown"):
                counts[category] += len(row[category])
        rows.append(row)
    measured = counts["covered"] + counts["uncovered"]
    if counts["unknown"] or counts["unmeasured"] or counts["opaque_files"] or profile.notes or profile.incomplete:
        status = "inconclusive"
    elif not measured:
        status = "no_measured_changed_lines"
    elif not source_verified:
        status = "inconclusive"
    else:
        status = "complete"
    return dict(format=fmt, status=status, counts=counts, files=rows,
                coverage_percent=f"{100 * counts['covered'] / measured:.2f}" if measured else None,
                source_verified=source_verified, report_note_count=len(profile.notes),
                report_incomplete_count=len(profile.incomplete),
                limits=["Only measured candidate lines contribute to the observed percentage.",
                        "Unmeasured lines are not inferred to be executable or non-executable.",
                        "Matching source text is not proof of coverage-report provenance.",
                        "No branch, function, statement, or runtime coverage equivalence is asserted."])
