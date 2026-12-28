"""Advisory changed-line evidence for LCOV and Cobertura candidate reports.

Only the line identities actually present in a saved report can be classified.
This module neither runs tests nor infers which other lines are executable.
"""
from __future__ import annotations

import ast
from bisect import bisect_left, bisect_right
import io
from pathlib import Path
import re
import tokenize
import warnings
from typing import Any, Callable, Optional, TypeVar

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


def _checked_source_bytes(root: Path, path: str, entry: DiffFile,
                          known: dict[int, bool]) -> Optional[tuple[bytes, str]]:
    """Validate literal Git hunk coordinates against a bounded local source file."""
    # Keep the explicit source root lexical. The shared anchored reader
    # rejects linked roots/parents, hardlinks, reparse points, private paths
    # and unstable file identity before accepting any source bytes.
    target = root.joinpath(*path.split("/"))
    try:
        raw = read_selected_bytes(target, _MAX_SOURCE_BYTES)
        if b"\x00" in raw:
            return None
        text = raw.decode("utf-8-sig").replace("\r\n", "\n")
    except (EvidenceIOError, UnicodeError):
        return None
    if "\r" in text:
        return None  # Git and producer line numbering can disagree for bare CR.
    source = text.split("\n")
    if source[-1] == "":
        source.pop()
    for hunk in entry.hunks:
        for number, content in list(hunk.added_lines) + [(new, content) for _, new, content in hunk.context_lines]:
            if number > len(source) or source[number - 1] != content:
                raise ValueError("source does not match candidate Git hunk coordinates")
    if known and max(known) > len(source):
        raise ValueError("reported line numbers exceed supplied candidate source")
    return raw, text


def _checked_source(root: Path, path: str, entry: DiffFile, known: dict[int, bool]) -> bool:
    return _checked_source_bytes(root, path, entry, known) is not None


def _plain_python_non_code(raw: bytes, text: str, added: list[int]) -> set[int]:
    """Prove only plain physical comment/blank lines outside logical statements.

    Tokenization rejects literals and continuation context; the AST must parse
    the whole file, not just the hunk. Non-UTF8 declarations, encoding cookies
    and a first-line shebang conservatively stay outside the proof.
    """
    # AST materialization can be disproportionately expensive on very large
    # inputs. Leave those files unresolved instead of increasing gate risk.
    if len(raw) > 512 * 1024:
        return set()
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
        if encoding not in ("utf-8", "utf-8-sig"):
            return set()
        tree = ast.parse(text)
        # Validate compile-time constraints (e.g. return outside a function)
        # without executing source or emitting source-dependent warnings.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            compile(tree, "<coverwhy-source>", "exec", dont_inherit=True)
        physical = text.split("\n")
        candidates = {number for number in added
                      if number <= len(physical) and
                      (not physical[number - 1].strip() or physical[number - 1].lstrip(" \t").startswith("#"))}
        candidates.difference_update(number for number in (1, 2) if number <= len(physical)
                                     and re.search(r"coding[:=]", physical[number - 1]))
        if physical and physical[0].startswith("#!"):
            candidates.discard(1)
        # Logical lines include intervening comments/whitespace inside a
        # parenthesized expression, multiline string, or escaped continuation.
        # Avoid materializing arbitrary token spans; intersect only additions.
        relevant = sorted(candidates)
        if not relevant:
            return set()
        start: Optional[int] = None
        ignored = {tokenize.ENCODING, tokenize.NL, tokenize.INDENT,
                   tokenize.DEDENT, tokenize.COMMENT, tokenize.ENDMARKER}
        for item in tokenize.generate_tokens(io.StringIO(text).readline):
            if item.type == tokenize.ERRORTOKEN:
                return set()
            if item.type == tokenize.NEWLINE:
                if start is not None:
                    candidates.difference_update(relevant[bisect_left(relevant, start):bisect_right(relevant, item.end[0])])
                start = None
            elif item.type not in ignored and start is None:
                start = item.start[0]
        if start is not None:
            return set()  # incomplete logical line
        return candidates
    except (SyntaxError, ValueError, UnicodeError, tokenize.TokenError, RecursionError, MemoryError):
        return set()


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
                     diff_exclude: tuple[str, ...] = (),
                     python_excluded: Optional[dict[str, dict[int, bool]]] = None,
                     immutable_source_check: Optional[Callable[[str, bytes], bool]] = None) -> dict[str, Any]:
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
    python_proof = fmt == "coverage-py" and python_excluded is not None
    excluded_paths: dict[str, dict[int, bool]] = {}
    if python_proof and python_excluded is not None:
        excluded_paths, _ = _report_paths(python_excluded, uncertain, report_root, normalize_separators)
        counts["non_code"] = 0
    immutable_proved = immutable_source_check is not None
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
        if python_proof:
            row["non_code"] = []
        if entry.new_path is None:
            pass  # Deleted lines have no candidate measurement.
        elif entry.is_binary or entry.status == "copied":
            row.update(status="opaque", unknown=added, reason="binary or copy has no complete candidate identity evidence")
            counts["opaque_files"] += 1
            counts["unknown"] += len(added)
            source_verified = False
        elif added:
            known = lines.get(path)
            excluded = excluded_paths.get(path, {})
            source = (_checked_source_bytes(Path(source_root), path, entry, {**(known or {}), **excluded})
                      if source_root is not None else None)
            if source is None:
                source_verified = False
            if known is None or path in withheld:
                row.update(status="unknown", unknown=added,
                           reason="ambiguous or incomplete report identity" if path in withheld else "no exact report path")
            else:
                row.update(status="observed",
                           covered=[line for line in added if known.get(line) is True],
                           uncovered=[line for line in added if known.get(line) is False],
                           unmeasured=[line for line in added if line not in known])
                if (python_proof and source is not None and Path(path).suffix.lower() in (".py", ".pyw")
                        and not profile.notes and not profile.incomplete):
                    raw, text = source
                    proven = _plain_python_non_code(raw, text, added)
                    if proven.intersection(known):
                        raise ValueError("candidate coverage measures a source-proved plain Python non-code line")
                    if immutable_source_check is not None and proven and not immutable_source_check(path, raw):
                        immutable_proved = False
                        proven.clear()
                    # Explicit producer exclusions are never converted into
                    # a source waiver, even if the text is comment-like.
                    plain = proven.difference(excluded)
                    row["non_code"] = sorted(plain)
                    row["unmeasured"] = [line for line in row["unmeasured"] if line not in plain]
                    counts["non_code"] += len(row["non_code"])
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
    result: dict[str, Any] = dict(format=fmt, status=status, counts=counts, files=rows,
                coverage_percent=f"{100 * counts['covered'] / measured:.2f}" if measured else None,
                source_verified=source_verified, report_note_count=len(profile.notes),
                report_incomplete_count=len(profile.incomplete),
                limits=["Only measured candidate lines contribute to the observed percentage.",
                        "Unmeasured lines are not inferred to be executable or non-executable.",
                        "Matching source text is not proof of coverage-report provenance.",
                        "No branch, function, statement, or runtime coverage equivalence is asserted."])
    if python_proof:
        result["immutable_source_non_code_verified"] = bool(immutable_proved and counts["non_code"] > 0)
        result["limits"].append("Plain Python non-code additions require whole-file AST/token evidence; explicit producer exclusions and other unmeasured text remain unresolved.")
    return result
