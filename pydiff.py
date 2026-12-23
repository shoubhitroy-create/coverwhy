"""Optional source-aware Python coverage comparison using a Git unified diff and coverage.py JSON."""
import ast
import io
import json
import re
import tokenize
from fractions import Fraction
from pathlib import Path
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Tuple

from coverwhy import (
    FORMAT_CHOICES,
    UNITS,
    Profile,
    _check_summary_count,
    _html_escape,
    _html_shell,
    _is_int,
    _reject_duplicate_json_keys,
    _reject_json_constant,
    _validate_line_list,
    detect_format,
    filter_files,
    format_pct,
    parse_threshold,
)

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?$")
_COMPOUND_WITH_HEADER = tuple(
    cls
    for cls in (
        ast.FunctionDef,
        ast.AsyncFunctionDef,
        ast.ClassDef,
        ast.If,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.With,
        ast.AsyncWith,
        ast.Try,
        getattr(ast, "TryStar", None),
        getattr(ast, "Match", None),
    )
    if cls is not None
)


class FileLines(NamedTuple):
    executed: FrozenSet[int]
    missing: FrozenSet[int]
    excluded: FrozenSet[int]


class PythonLineProfile(NamedTuple):
    files: Dict[str, FileLines]
    branch_data_present: bool = False

    def to_profile(self) -> Profile:
        counts = {p: (len(fl.executed), len(fl.executed) + len(fl.missing)) for p, fl in self.files.items()}
        excl = {p: len(fl.excluded) for p, fl in self.files.items()}
        return Profile(
            files=counts,
            format="coverage-py",
            unit=UNITS["coverage-py"],
            excluded=excl,
            branch_data_present=self.branch_data_present,
        )


class Hunk(NamedTuple):
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    added_lines: Tuple[Tuple[int, str], ...]
    deleted_lines: Tuple[Tuple[int, str], ...]
    context_lines: Tuple[Tuple[int, int, str], ...]


class DiffFile(NamedTuple):
    old_path: Optional[str]
    new_path: Optional[str]
    status: str  # modified | added | deleted | renamed | copied | mode-only | binary
    is_binary: bool
    hunks: Tuple[Hunk, ...]


def parse_coverage_py_lines(text: str) -> PythonLineProfile:
    """Parse strict Python coverage.py JSON while preserving exact per-file line-number sets."""
    if not isinstance(text, str):
        raise ValueError("expected JSON text")
    stripped = text.lstrip("\ufeff")
    if not stripped.strip():
        raise ValueError("empty JSON report")
    try:
        data = json.loads(
            stripped,
            object_pairs_hook=_reject_duplicate_json_keys,
            parse_constant=_reject_json_constant,
        )
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})") from exc
    if not isinstance(data, dict):
        raise ValueError("coverage.py JSON root must be an object")

    meta = data.get("meta")
    if not isinstance(meta, dict):
        raise ValueError("missing or invalid 'meta' object in coverage.py JSON")
    if "format" in meta:
        fmt_ver = meta["format"]
        if not _is_int(fmt_ver) or fmt_ver not in (2, 3):
            raise ValueError(f"unsupported coverage.py JSON format version {fmt_ver!r} (supported: 2, 3)")
    elif not (isinstance(meta.get("version"), str) or type(meta.get("branch_coverage")) is bool):
        raise ValueError("invalid 'meta' object: missing 'format', 'version', or 'branch_coverage'")

    branch_data_present = False
    if "branch_coverage" in meta:
        if type(meta["branch_coverage"]) is not bool:
            raise ValueError("meta.branch_coverage must be a boolean")
        branch_data_present = meta["branch_coverage"]

    raw_files = data.get("files")
    if not isinstance(raw_files, dict):
        raise ValueError("missing or invalid 'files' object in coverage.py JSON")
    if not raw_files:
        raise ValueError("no measurable executable lines")

    parsed: Dict[str, FileLines] = {}
    all_have_excluded = True
    total_covered = 0
    total_statements = 0
    total_missing = 0
    total_excluded = 0

    for file_path, entry in raw_files.items():
        if not isinstance(file_path, str) or not file_path or not file_path.isprintable():
            raise ValueError(f"invalid file path {file_path!r} in coverage.py JSON")
        if not isinstance(entry, dict):
            raise ValueError(f"{file_path!r}: file entry must be an object")
        if "executed_lines" not in entry or "missing_lines" not in entry:
            raise ValueError(f"{file_path!r}: missing 'executed_lines' or 'missing_lines'")
        exec_lines = _validate_line_list(entry["executed_lines"], "executed_lines", file_path)
        miss_lines = _validate_line_list(entry["missing_lines"], "missing_lines", file_path)
        overlap = exec_lines & miss_lines
        if overlap:
            sample = min(overlap)
            raise ValueError(f"{file_path!r}: line {sample} appears in both executed_lines and missing_lines")

        if "excluded_lines" in entry:
            excl_lines = _validate_line_list(entry["excluded_lines"], "excluded_lines", file_path)
            if excl_lines & exec_lines:
                sample = min(excl_lines & exec_lines)
                raise ValueError(f"{file_path!r}: line {sample} appears in both executed_lines and excluded_lines")
            if excl_lines & miss_lines:
                sample = min(excl_lines & miss_lines)
                raise ValueError(f"{file_path!r}: line {sample} appears in both missing_lines and excluded_lines")
        else:
            all_have_excluded = False
            excl_lines = set()

        cov = len(exec_lines)
        miss = len(miss_lines)
        tot = cov + miss
        excl_count = len(excl_lines)

        summary = entry.get("summary")
        if summary is not None:
            if not isinstance(summary, dict):
                raise ValueError(f"{file_path!r}: summary must be an object")
            _check_summary_count(summary, "covered_lines", cov, repr(file_path))
            _check_summary_count(summary, "num_statements", tot, repr(file_path))
            _check_summary_count(summary, "missing_lines", miss, repr(file_path))
            if "excluded_lines" in entry:
                _check_summary_count(summary, "excluded_lines", excl_count, repr(file_path))

        parsed[file_path] = FileLines(
            executed=frozenset(exec_lines),
            missing=frozenset(miss_lines),
            excluded=frozenset(excl_lines),
        )
        total_covered += cov
        total_statements += tot
        total_missing += miss
        total_excluded += excl_count

    raw_totals = data.get("totals")
    if raw_totals is not None:
        if not isinstance(raw_totals, dict):
            raise ValueError("top-level 'totals' must be an object")
        _check_summary_count(raw_totals, "covered_lines", total_covered, "totals")
        _check_summary_count(raw_totals, "num_statements", total_statements, "totals")
        _check_summary_count(raw_totals, "missing_lines", total_missing, "totals")
        if all_have_excluded:
            _check_summary_count(raw_totals, "excluded_lines", total_excluded, "totals")

    if total_statements <= 0:
        raise ValueError("no measurable executable lines")

    return PythonLineProfile(files=parsed, branch_data_present=branch_data_present)


def read_python_line_profile(path: Path, fmt: str = "auto") -> PythonLineProfile:
    if fmt not in FORMAT_CHOICES:
        raise ValueError(f"unsupported format {fmt!r}; expected one of {', '.join(FORMAT_CHOICES)}")
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
        chosen = detect_format(text, path=path) if fmt == "auto" else fmt
        if chosen != "coverage-py":
            raise ValueError(
                "--diff requires Python coverage.py JSON profiles "
                "(Go coverprofiles measure statements and cannot be mixed with line-level Python diffs)"
            )
        return parse_coverage_py_lines(text)
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


def _unescape_git_path(token: str) -> str:
    if not token.startswith('"'):
        return token
    if not token.endswith('"') or len(token) < 2:
        raise ValueError(f"malformed quoted path in diff: {token!r}")
    inner = token[1:-1]
    out = bytearray()
    i = 0
    escapes = {
        "a": 7,
        "b": 8,
        "f": 12,
        "n": 10,
        "r": 13,
        "t": 9,
        "v": 11,
        "\\": ord("\\"),
        '"': ord('"'),
    }
    while i < len(inner):
        ch = inner[i]
        if ch == "\\":
            i += 1
            if i >= len(inner):
                raise ValueError(f"trailing escape in quoted diff path: {token!r}")
            nxt = inner[i]
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 1
            elif nxt in "01234567" and i + 2 < len(inner) and all(c in "01234567" for c in inner[i : i + 3]):
                val = int(inner[i : i + 3], 8)
                if val > 255:
                    raise ValueError(f"invalid octal escape in quoted diff path: {token!r}")
                out.append(val)
                i += 3
            else:
                raise ValueError(f"unsupported escape '\\{nxt}' in quoted diff path: {token!r}")
        else:
            out.extend(ch.encode("utf-8"))
            i += 1
    return out.decode("utf-8")


def _strip_diff_prefix(path: str, prefix: str) -> Optional[str]:
    if path == "/dev/null":
        return None
    if path.startswith(prefix):
        stripped = path[len(prefix) :]
        if not stripped:
            raise ValueError(f"empty path after '{prefix}' prefix in diff")
        return stripped
    return path


def _parse_diff_git_header(rest: str) -> Tuple[str, str]:
    rest = rest.strip()
    if not rest:
        raise ValueError("empty 'diff --git' header")
    parts: List[str] = []
    i = 0
    n = len(rest)
    while i < n:
        if rest[i] == '"':
            j = i + 1
            while j < n:
                if rest[j] == "\\":
                    j += 2
                    continue
                if rest[j] == '"':
                    j += 1
                    break
                j += 1
            else:
                raise ValueError(f"unterminated quoted path in 'diff --git {rest}'")
            parts.append(_unescape_git_path(rest[i:j]))
            i = j
        else:
            j = rest.find(" ", i)
            if j == -1:
                parts.append(rest[i:])
                i = n
            else:
                parts.append(rest[i:j])
                i = j
        while i < n and rest[i] == " ":
            i += 1
    if len(parts) == 2:
        old_p = _strip_diff_prefix(parts[0], "a/")
        new_p = _strip_diff_prefix(parts[1], "b/")
        if old_p is None or new_p is None:
            raise ValueError(f"invalid path in 'diff --git {rest}'")
        return old_p, new_p
    # Git quotes each path independently: spaces alone do not trigger quoting,
    # while e.g. a non-ASCII path can be C-quoted. That quote delimits the pair.
    left_quoted = re.fullmatch(r'("a/(?:[^"\\]|\\.)+") (b/[^"]+)', rest)
    if left_quoted:
        return _unescape_git_path(left_quoted[1])[2:], left_quoted[2][2:]
    right_quoted = re.fullmatch(r'(a/[^"]+) ("b/(?:[^"\\]|\\.)+")', rest)
    if right_quoted:
        return right_quoted[1][2:], _unescape_git_path(right_quoted[2])[2:]
    # Fallback for unquoted paths containing spaces: split on " b/" when unique
    idx = rest.find(" b/")
    if idx != -1 and rest.startswith("a/") and rest.find(" b/", idx + 1) == -1:
        old_p = rest[2:idx]
        new_p = rest[idx + 3 :]
        if old_p and new_p:
            return old_p, new_p
    raise ValueError(f"cannot parse 'diff --git {rest}' header")


def _parse_header_path(raw: str, prefix: str) -> Optional[str]:
    # Unified diffs may append a tab-separated timestamp after the path.
    value = raw.split("\t", 1)[0].strip()
    if not value:
        raise ValueError(f"empty path in diff header '{prefix}' line")
    if value.startswith('"'):
        value = _unescape_git_path(value)
    return _strip_diff_prefix(value, prefix)


def _parse_hunk(lines: List[str], idx: int, line_no_offset: int = 1) -> Tuple[Hunk, int]:
    header = lines[idx]
    match = HUNK_RE.fullmatch(header)
    if not match:
        raise ValueError(f"invalid hunk header on line {idx + line_no_offset}: {header!r}")
    old_start = int(match.group(1))
    old_count = int(match.group(2)) if match.group(2) is not None else 1
    new_start = int(match.group(3))
    new_count = int(match.group(4)) if match.group(4) is not None else 1
    if (old_count > 0 and old_start < 1) or (new_count > 0 and new_start < 1):
        raise ValueError(f"invalid hunk line range on line {idx + line_no_offset}: {header!r}")

    idx += 1
    seen_old = 0
    seen_new = 0
    cur_old = old_start
    cur_new = new_start
    added: List[Tuple[int, str]] = []
    deleted: List[Tuple[int, str]] = []
    context: List[Tuple[int, int, str]] = []

    while idx < len(lines) and (seen_old < old_count or seen_new < new_count):
        line = lines[idx]
        if line == "\\ No newline at end of file":
            idx += 1
            continue
        if not line:
            raise ValueError(f"unexpected empty line inside hunk on line {idx + line_no_offset}")
        tag = line[0]
        content = line[1:]
        if tag == " ":
            context.append((cur_old, cur_new, content))
            cur_old += 1
            cur_new += 1
            seen_old += 1
            seen_new += 1
        elif tag == "+":
            added.append((cur_new, content))
            cur_new += 1
            seen_new += 1
        elif tag == "-":
            deleted.append((cur_old, content))
            cur_old += 1
            seen_old += 1
        else:
            raise ValueError(f"invalid hunk line prefix on line {idx + line_no_offset}: {line!r}")
        idx += 1

    # Consume trailing "\ No newline at end of file" right after hunk end.
    while idx < len(lines) and lines[idx] == "\\ No newline at end of file":
        idx += 1

    if seen_old != old_count or seen_new != new_count:
        raise ValueError(
            f"hunk line count mismatch for {header!r}: "
            f"expected (-{old_count}, +{new_count}), got (-{seen_old}, +{seen_new})"
        )

    return Hunk(
        old_start=old_start,
        old_count=old_count,
        new_start=new_start,
        new_count=new_count,
        added_lines=tuple(added),
        deleted_lines=tuple(deleted),
        context_lines=tuple(context),
    ), idx


def _validate_hunks_and_build_mapper(hunks: Tuple[Hunk, ...], label: str) -> "_LineMapper":
    old_cursor = 1
    new_cursor = 1
    segments: List[Tuple[int, int, int, int]] = []  # (old_end_excl, old_delta, new_start_incl, new_end_excl)
    for h in hunks:
        old_anchor = h.old_start + 1 if h.old_count == 0 else h.old_start
        new_anchor = h.new_start + 1 if h.new_count == 0 else h.new_start
        if old_anchor < old_cursor or new_anchor < new_cursor:
            raise ValueError(f"{label}: overlapping or out-of-order hunks")
        old_gap = old_anchor - old_cursor
        new_gap = new_anchor - new_cursor
        if old_gap != new_gap:
            raise ValueError(
                f"{label}: inconsistent hunk line offsets before @@ -{h.old_start},{h.old_count} +{h.new_start},{h.new_count} @@"
            )
        if old_gap > 0:
            segments.append((old_anchor, new_cursor - old_cursor, new_cursor, new_anchor))
        for old_ln, new_ln, _ in h.context_lines:
            segments.append((old_ln + 1, new_ln - old_ln, new_ln, new_ln + 1))
        old_cursor = old_anchor + h.old_count
        new_cursor = new_anchor + h.new_count
    return _LineMapper(segments=segments, tail_old_start=old_cursor, tail_delta=new_cursor - old_cursor)


class _LineMapper:
    """Piecewise-linear mapping between unchanged old and new line numbers across hunks."""

    def __init__(self, segments: List[Tuple[int, int, int, int]], tail_old_start: int, tail_delta: int):
        # Coalesce adjacent segments with identical offset delta for speed.
        coalesced: List[Tuple[int, int, int]] = []  # (old_start_incl, old_end_excl, delta)
        for old_end_excl, delta, new_start_incl, _new_end_excl in segments:
            old_start_incl = new_start_incl - delta
            if coalesced and coalesced[-1][1] == old_start_incl and coalesced[-1][2] == delta:
                prev_s, _, prev_d = coalesced[-1]
                coalesced[-1] = (prev_s, old_end_excl, prev_d)
            else:
                coalesced.append((old_start_incl, old_end_excl, delta))
        self._segments = coalesced
        self._tail_old_start = tail_old_start
        self._tail_delta = tail_delta

    def map_old_to_new(self, old_ln: int) -> Optional[int]:
        if old_ln >= self._tail_old_start:
            return old_ln + self._tail_delta
        lo, hi = 0, len(self._segments) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            s, e, d = self._segments[mid]
            if old_ln < s:
                hi = mid - 1
            elif old_ln >= e:
                lo = mid + 1
            else:
                return old_ln + d
        return None


def parse_git_diff(text: str) -> List[DiffFile]:
    """Parse and strictly validate a Git unified diff (including empty diffs, renames, copies, and binary files)."""
    if not isinstance(text, str):
        raise ValueError("expected diff text")
    cleaned = text.lstrip("\ufeff")
    if not cleaned.strip():
        return []
    # Git uses LF, not form feeds or Unicode paragraph separators, to end a line.
    lines = cleaned.replace("\r\n", "\n").split("\n")
    entries: List[DiffFile] = []
    seen_new_paths = set()
    seen_old_non_copy = set()
    idx = 0
    total_lines = len(lines)

    while idx < total_lines:
        line = lines[idx]
        if not line.strip():
            idx += 1
            continue

        old_path: Optional[str] = None
        new_path: Optional[str] = None
        is_new = False
        is_deleted = False
        is_rename = False
        is_copy = False
        is_binary = False
        rename_from: Optional[str] = None
        rename_to: Optional[str] = None
        copy_from: Optional[str] = None
        copy_to: Optional[str] = None
        saw_minus = False
        saw_plus = False
        hunks: List[Hunk] = []

        if line.startswith("diff --git "):
            git_old, git_new = _parse_diff_git_header(line[len("diff --git ") :])
            old_path, new_path = git_old, git_new
            idx += 1
            while idx < total_lines and not lines[idx].startswith("diff --git "):
                cur = lines[idx]
                if cur.startswith("new file mode "):
                    is_new = True
                    idx += 1
                elif cur.startswith("deleted file mode "):
                    is_deleted = True
                    idx += 1
                elif cur.startswith("rename from "):
                    is_rename = True
                    rename_from = _unescape_git_path(cur[len("rename from ") :]) if cur[len("rename from ") :].startswith('"') else cur[len("rename from ") :]
                    idx += 1
                elif cur.startswith("rename to "):
                    is_rename = True
                    rename_to = _unescape_git_path(cur[len("rename to ") :]) if cur[len("rename to ") :].startswith('"') else cur[len("rename to ") :]
                    idx += 1
                elif cur.startswith("copy from "):
                    is_copy = True
                    copy_from = _unescape_git_path(cur[len("copy from ") :]) if cur[len("copy from ") :].startswith('"') else cur[len("copy from ") :]
                    idx += 1
                elif cur.startswith("copy to "):
                    is_copy = True
                    copy_to = _unescape_git_path(cur[len("copy to ") :]) if cur[len("copy to ") :].startswith('"') else cur[len("copy to ") :]
                    idx += 1
                elif cur.startswith(("old mode ", "new mode ", "index ", "similarity index ", "dissimilarity index ")):
                    idx += 1
                elif cur.startswith("Binary files ") and cur.endswith(" differ"):
                    is_binary = True
                    idx += 1
                elif cur == "GIT binary patch":
                    is_binary = True
                    idx += 1
                    while idx < total_lines and not lines[idx].startswith("diff --git "):
                        idx += 1
                elif cur.startswith("--- "):
                    if saw_minus or saw_plus:
                        raise ValueError("duplicate ---/+++ file headers in Git diff entry")
                    old_path = _parse_header_path(cur[4:], "a/")
                    saw_minus = True
                    idx += 1
                    if idx >= total_lines or not lines[idx].startswith("+++ "):
                        raise ValueError(f"missing '+++' header after '{cur}' on line {idx + 1}")
                    new_path = _parse_header_path(lines[idx][4:], "b/")
                    saw_plus = True
                    idx += 1
                elif cur.startswith("@@ "):
                    if is_binary:
                        raise ValueError(f"unexpected hunk in binary diff entry on line {idx + 1}")
                    if not (saw_minus and saw_plus):
                        raise ValueError(f"hunk without '---'/'+++' headers on line {idx + 1}")
                    hunk, idx = _parse_hunk(lines, idx)
                    hunks.append(hunk)
                elif not cur.strip():
                    idx += 1
                else:
                    raise ValueError(f"unexpected line in diff on line {idx + 1}: {cur!r}")
            # Git may use /dev/null on one side of the unified headers for an
            # add/delete. Otherwise all representations must identify the same file.
            if ((old_path is not None and old_path != git_old) or
                    (new_path is not None and new_path != git_new)):
                raise ValueError("contradictory diff --git and ---/+++ file paths")
            if sum((is_new, is_deleted, is_rename, is_copy)) > 1:
                raise ValueError("conflicting creation/deletion/rename/copy metadata")
            if is_rename and (rename_from, rename_to) != (git_old, git_new):
                raise ValueError("incomplete or contradictory rename paths")
            if is_copy and (copy_from, copy_to) != (git_old, git_new):
                raise ValueError("incomplete or contradictory copy paths")
            if saw_minus and ((is_new and old_path is not None) or
                              (is_deleted and new_path is not None) or
                              ((is_rename or is_copy) and (old_path is None or new_path is None))):
                raise ValueError("conflicting file status and ---/+++ file headers")
        elif line.startswith("--- "):
            old_path = _parse_header_path(line[4:], "a/")
            saw_minus = True
            idx += 1
            if idx >= total_lines or not lines[idx].startswith("+++ "):
                raise ValueError(f"missing '+++' header after '{line}' on line {idx + 1}")
            new_path = _parse_header_path(lines[idx][4:], "b/")
            saw_plus = True
            idx += 1
            while idx < total_lines and not lines[idx].startswith(("diff --git ", "--- ")):
                cur = lines[idx]
                if cur.startswith("@@ "):
                    hunk, idx = _parse_hunk(lines, idx)
                    hunks.append(hunk)
                elif not cur.strip():
                    idx += 1
                else:
                    raise ValueError(f"unexpected line in diff on line {idx + 1}: {cur!r}")
        else:
            raise ValueError(f"malformed diff on line {idx + 1}: expected 'diff --git' or '--- ', got {line!r}")

        if is_rename:
            old_path = rename_from if rename_from is not None else old_path
            new_path = rename_to if rename_to is not None else new_path
        if is_copy:
            old_path = copy_from if copy_from is not None else old_path
            new_path = copy_to if copy_to is not None else new_path
        if is_new:
            old_path = None
        if is_deleted:
            new_path = None
        if old_path is None and new_path is None:
            raise ValueError("diff entry has neither old nor new path")

        if is_binary:
            status = "binary"
        elif is_new or old_path is None:
            status = "added"
        elif is_deleted or new_path is None:
            status = "deleted"
        elif is_rename:
            status = "renamed"
        elif is_copy:
            status = "copied"
        elif not hunks:
            status = "mode-only"
        else:
            status = "modified"

        if new_path is not None:
            if new_path in seen_new_paths:
                raise ValueError(f"duplicate diff entry for target path {new_path!r}")
            seen_new_paths.add(new_path)
        if old_path is not None and not is_copy:
            if old_path in seen_old_non_copy:
                raise ValueError(f"duplicate diff entry for source path {old_path!r}")
            seen_old_non_copy.add(old_path)

        label = new_path or old_path or "<unknown>"
        if hunks:
            _validate_hunks_and_build_mapper(tuple(hunks), label)
            if status == "added" and any(h.old_count != 0 for h in hunks):
                raise ValueError(f"{label}: added file hunk must have old line count 0")
            if status == "deleted" and any(h.new_count != 0 for h in hunks):
                raise ValueError(f"{label}: deleted file hunk must have new line count 0")

        entries.append(
            DiffFile(
                old_path=old_path,
                new_path=new_path,
                status=status,
                is_binary=is_binary,
                hunks=tuple(hunks),
            )
        )

    return entries


def _norm_key(path: str, normalize_separators: bool) -> str:
    value = path.replace("\\", "/") if normalize_separators else path
    while value.startswith("./"):
        value = value[2:]
    return value


def _normalize_line_profile(
    profile: PythonLineProfile,
    side: str,
    normalize_separators: bool,
    exclude: Tuple[str, ...],
) -> Dict[str, FileLines]:
    out: Dict[str, FileLines] = {}
    orig: Dict[str, str] = {}
    for name, fl in profile.files.items():
        key = _norm_key(name, normalize_separators)
        if key in out:
            raise ValueError(
                f"{side} profile path normalization collision: {orig[key]!r} and {name!r} both map to {key!r}"
            )
        out[key] = fl
        orig[key] = name
    if exclude:
        kept_keys = filter_files(
            {k: (len(v.executed), len(v.executed) + len(v.missing)) for k, v in out.items()},
            exclude,
            unit=UNITS["coverage-py"],
        )
        out = {k: out[k] for k in kept_keys}
    return out


def _safe_source_file(source_root: Path, rel_path: str) -> Optional[Path]:
    if not rel_path or rel_path.startswith("/") or "\x00" in rel_path:
        return None
    # Reject Windows drive prefixes like C:/foo
    if len(rel_path) >= 2 and rel_path[1] == ":" and rel_path[0].isalpha():
        return None
    parts = Path(rel_path.replace("\\", "/")).parts
    if any(p == ".." for p in parts):
        raise ValueError(f"unsafe path traversal in diff/report path {rel_path!r} relative to --source-root")
    root_resolved = source_root.resolve()
    candidate = (root_resolved / Path(*parts)).resolve()
    try:
        candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(
            f"path {rel_path!r} resolves outside --source-root {str(source_root)!r}"
        ) from exc
    if not candidate.is_file():
        return None
    return candidate


def _non_code_lines(source_text: str) -> FrozenSet[int]:
    """Return 1-indexed line numbers that contain only whitespace/newlines/comments."""
    # Token positions count physical newlines, not form feeds or Unicode separators.
    line_count = source_text.count("\n") + int(bool(source_text) and not source_text.endswith("\n"))
    code_lines: set[int] = set()
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source_text).readline))
    except (tokenize.TokenError, IndentationError):
        # With incomplete tokenization a blank-looking line could be in a string.
        return frozenset()
    ignored = {
        tokenize.ENCODING,
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.COMMENT,
        tokenize.ENDMARKER,
    }
    for tok in tokens:
        if tok.type in ignored:
            continue
        code_lines.update(range(tok.start[0], tok.end[0] + 1))
    return frozenset(i for i in range(1, line_count + 1) if i not in code_lines)


def _first_body_lineno(stmt: ast.stmt) -> Optional[int]:
    body = getattr(stmt, "body", None)
    if body:
        first = body[0]
        # A nested definition starts executing at its first decorator, not its def.
        return min([first.lineno] + [d.lineno for d in getattr(first, "decorator_list", ())])
    if hasattr(stmt, "cases") and stmt.cases:
        return stmt.cases[0].pattern.lineno
    return None


def _covered_continuation_is_syntax(stmt: ast.stmt, line: int) -> bool:
    # Reaching a statement does not mean all of its expressions ran: a prior
    # call can raise, boolean operands short-circuit, generators run later.
    # Only inherit positive coverage for syntax with no independent evaluation.
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
        args = stmt.args
        if args.defaults or any(default is not None for default in args.kw_defaults):
            return False
        params = [arg for arg in [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg] if arg is not None]
        return (not any(arg.annotation for arg in params)
                and stmt.returns is None
                and not getattr(stmt, "type_params", ())
                and any(arg.lineno == line for arg in params))
    if isinstance(stmt, (ast.Assign, ast.Expr, ast.Return)):
        value = stmt.value
        return isinstance(value, ast.Constant) and value.end_lineno is not None and value.lineno <= line <= value.end_lineno
    return False


def map_multiline_statements(
    source_text: str,
    target_lines: List[int],
    known_lines: FrozenSet[int],
    *,
    covered_lines: Optional[FrozenSet[int]] = None,
) -> Tuple[Dict[int, int], FrozenSet[int]]:
    """Map unmapped added lines to enclosing coverage.py statement start lines via Python AST.

    Returns (line_to_statement_start, non_code_lines). Lines that cannot be safely mapped
    to a known statement start line are omitted from the returned dict.
    """
    non_code = _non_code_lines(source_text)
    if not target_lines:
        return {}, non_code
    tree = ast.parse(source_text)
    # Callers without statuses must use the conservative positive-coverage rule.
    if covered_lines is None:
        covered_lines = known_lines
    stmts: List[Tuple[int, int, ast.stmt]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt):
            start = getattr(node, "lineno", None)
            end = getattr(node, "end_lineno", None)
            if start is None or end is None or start not in known_lines:
                continue
            if isinstance(node, _COMPOUND_WITH_HEADER):
                first_body = _first_body_lineno(node)
                if first_body is not None:
                    header_end = first_body - 1
                    if header_end >= start:
                        stmts.append((start, header_end, node))
                    continue
            stmts.append((start, end, node))

    mapping: Dict[int, int] = {}
    for ln in target_lines:
        if ln in non_code or ln in known_lines:
            continue
        candidates = (item for item in stmts if item[0] <= ln <= item[1])
        owner = min(candidates, key=lambda item: (item[1] - item[0], -item[0]), default=None)
        if owner is not None:
            start, _, stmt = owner
            if start not in covered_lines or _covered_continuation_is_syntax(stmt, ln):
                mapping[ln] = start
    return mapping, non_code


def _classify_line(ln: int, fl: FileLines) -> Optional[str]:
    if ln in fl.executed:
        return "covered"
    if ln in fl.missing:
        return "missed"
    if ln in fl.excluded:
        return "excluded"
    return None


def _compare_existing_lines(
    base_fl: FileLines,
    head_fl: FileLines,
    mapper: _LineMapper,
) -> Tuple[List[dict], List[dict], List[dict], List[dict]]:
    newly_covered: List[dict] = []
    lost_coverage: List[dict] = []
    newly_excluded: List[dict] = []
    no_longer_excluded: List[dict] = []

    all_base_lines = sorted(base_fl.executed | base_fl.missing | base_fl.excluded)
    for old_ln in all_base_lines:
        new_ln = mapper.map_old_to_new(old_ln)
        if new_ln is None:
            continue
        b_status = _classify_line(old_ln, base_fl)
        h_status = _classify_line(new_ln, head_fl)
        if b_status == h_status or h_status is None:
            continue
        pair = {"old_line": old_ln, "new_line": new_ln}
        if b_status == "missed" and h_status == "covered":
            newly_covered.append(pair)
        elif b_status == "covered" and h_status == "missed":
            lost_coverage.append(pair)
        elif b_status in ("covered", "missed") and h_status == "excluded":
            newly_excluded.append(pair)
        elif b_status == "excluded" and h_status in ("covered", "missed"):
            no_longer_excluded.append(pair)
    return newly_covered, lost_coverage, newly_excluded, no_longer_excluded


def compare_python_diff(
    base: PythonLineProfile,
    head: PythonLineProfile,
    diff_files: List[DiffFile],
    *,
    source_root: Optional[Path] = None,
    normalize_separators: bool = False,
    exclude: Tuple[str, ...] = (),
) -> dict:
    """Compare two Python coverage.py line profiles using a validated Git unified diff."""
    base_files = _normalize_line_profile(base, "base", normalize_separators, tuple(exclude))
    head_files = _normalize_line_profile(head, "head", normalize_separators, tuple(exclude))

    x = sum(len(fl.executed) for fl in base_files.values())
    n = sum(len(fl.executed) + len(fl.missing) for fl in base_files.values())
    y = sum(len(fl.executed) for fl in head_files.values())
    m = sum(len(fl.executed) + len(fl.missing) for fl in head_files.values())
    eb = sum(len(fl.excluded) for fl in base_files.values())
    ea = sum(len(fl.excluded) for fl in head_files.values())
    if not n or not m:
        raise ValueError("no measurable executable lines after exclusions in " + ("base" if not n else "head") + " profile")
    delta_pp = float(100 * (Fraction(y, m) - Fraction(x, n)))

    source_root_path = Path(source_root) if source_root is not None else None
    if source_root_path is not None and not source_root_path.is_dir():
        raise ValueError(f"--source-root is not a directory: {source_root_path}")

    exclude_tuple = tuple(p for p in exclude if p)

    handled_base_keys = set()
    handled_head_keys = set()
    renamed_files: List[dict] = []
    unmatched_diff_files: List[str] = []
    source_warnings: List[str] = []
    file_rows: List[dict] = []

    diff_code_files = 0
    matched_diff_code_files = 0

    tot_cc = tot_cm = tot_ce = tot_cu = tot_skip = 0
    tot_enc = tot_elc = tot_ne = tot_nle = 0
    tot_dc = tot_dm = tot_de = 0

    diff_targets = set()
    diff_source_spelling: Dict[str, Optional[str]] = {}
    for df in diff_files:
        old_key = _norm_key(df.old_path, normalize_separators) if df.old_path is not None else None
        new_key = _norm_key(df.new_path, normalize_separators) if df.new_path is not None else None
        display_path = new_key if new_key is not None else old_key

        # parse_git_diff checks raw duplicates. Recheck after applying the same
        # path normalization used to look up the coverage: aliases are ambiguous.
        if new_key is not None:
            if new_key in diff_targets:
                raise ValueError(f"duplicate normalized diff target path {new_key!r}")
            diff_targets.add(new_key)
        if old_key is not None:
            # Git can name the same source repeatedly when making copies,
            # including binary copies whose status is just "binary".
            if old_key in diff_source_spelling and diff_source_spelling[old_key] != df.old_path:
                raise ValueError(f"duplicate normalized diff source path {old_key!r}")
            diff_source_spelling[old_key] = df.old_path

        # Skip excluded diff paths if they match --exclude consistently
        if exclude_tuple and display_path is not None:
            from coverwhy import _matches_any

            if _matches_any(display_path, exclude_tuple):
                continue

        if df.status in ("binary", "mode-only"):
            if old_key in base_files:
                handled_base_keys.add(old_key)
            if new_key in head_files:
                handled_head_keys.add(new_key)
            if df.status == "mode-only" and old_key is not None and new_key is not None and old_key == new_key:
                # Mode-only change still can have unchanged-code coverage swaps!
                b_fl = base_files.get(old_key)
                h_fl = head_files.get(new_key)
                if b_fl is not None and h_fl is not None:
                    ident = _LineMapper([], 1, 0)
                    enc, elc, ne, nle = _compare_existing_lines(b_fl, h_fl, ident)
                    if enc or elc or ne or nle:
                        file_rows.append({
                            "file": new_key,
                            "old_path": old_key,
                            "status": "mode-only",
                            "in_diff": True,
                            "in_base": True,
                            "in_head": True,
                            "before": [len(b_fl.executed), len(b_fl.executed) + len(b_fl.missing)],
                            "after": [len(h_fl.executed), len(h_fl.executed) + len(h_fl.missing)],
                            "excluded_before": len(b_fl.excluded),
                            "excluded_after": len(h_fl.excluded),
                            "changed_covered": [],
                            "changed_missed": [],
                            "changed_excluded": [],
                            "changed_unmapped": [],
                            "changed_skipped_non_code": [],
                            "multiline_mappings": [],
                            "existing_newly_covered": enc,
                            "existing_lost_coverage": elc,
                            "newly_excluded": ne,
                            "no_longer_excluded": nle,
                            "deleted_covered": [],
                            "deleted_missed": [],
                            "deleted_excluded": [],
                        })
                        tot_enc += len(enc)
                        tot_elc += len(elc)
                        tot_ne += len(ne)
                        tot_nle += len(nle)
            continue

        diff_code_files += 1
        b_fl = base_files.get(old_key) if old_key is not None else None
        h_fl = head_files.get(new_key) if new_key is not None else None

        if df.status == "renamed" and old_key is not None and new_key is not None:
            renamed_files.append({"old_path": old_key, "new_path": new_key})

        # A copy introduces a destination; its source still has its own history.
        if b_fl is not None and old_key is not None and df.status != "copied":
            handled_base_keys.add(old_key)
        if h_fl is not None and new_key is not None:
            handled_head_keys.add(new_key)

        has_match = (b_fl is not None) or (h_fl is not None)
        if has_match:
            matched_diff_code_files += 1
        elif display_path is not None:
            unmatched_diff_files.append(display_path)

        cc: List[int] = []
        cm: List[int] = []
        ce: List[int] = []
        cu: List[int] = []
        skip_non_code: List[int] = []
        ml_maps: List[dict] = []

        added_lines = [(ln, content) for h in df.hunks for ln, content in h.added_lines]
        deleted_lines = [ln for h in df.hunks for ln, _ in h.deleted_lines]

        # Classify added lines
        if added_lines:
            if h_fl is None:
                # Never fabricate 100% or drop unmatched added lines!
                for ln, content in added_lines:
                    if not content.strip():
                        skip_non_code.append(ln)
                    else:
                        cu.append(ln)
            else:
                known_lines = h_fl.executed | h_fl.missing | h_fl.excluded
                src_text = None
                if source_root_path is not None and new_key is not None:
                    src_path = _safe_source_file(source_root_path, new_key)
                    if src_path is None:
                        source_warnings.append(f"{new_key}: source file not found under --source-root")
                    else:
                        try:
                            # Respect Python's encoding declaration and normalize CRLF.
                            with tokenize.open(str(src_path)) as stream:
                                src_text = stream.read()
                        except (OSError, UnicodeError, SyntaxError) as exc:
                            source_warnings.append(f"{new_key}: could not read source for multiline mapping ({exc})")
                    if src_text is not None:
                        source_lines = src_text.split("\n")
                        if source_lines[-1] == "":
                            source_lines.pop()
                        for hunk in df.hunks:
                            head_text = list(hunk.added_lines) + [(new, text) for _, new, text in hunk.context_lines]
                            for ln, text in head_text:
                                if ln > len(source_lines) or source_lines[ln - 1] != text:
                                    raise ValueError(f"{new_key}:{ln}: --source-root does not match patch head; use the candidate revision")
                        if known_lines and max(known_lines) > len(source_lines):
                            raise ValueError(f"{new_key}: head coverage extends past the end of --source-root file; check the candidate revision")
                        # A directly measured line can still contradict this revision.
                        # Never mistake a '#' or blank inside a multiline string for a comment.
                        if Path(new_key).suffix.lower() in (".py", ".pyw"):
                            suspect = {ln for ln, text in added_lines
                                       if (ln in h_fl.executed or ln in h_fl.missing)
                                       and (not text.strip() or text.lstrip().startswith("#"))}
                            if suspect:
                                conflict = suspect.intersection(_non_code_lines(src_text))
                                if conflict:
                                    raise ValueError(f"{new_key}:{min(conflict)}: head coverage measures a non-code "
                                                     "line; check the candidate revision")
                unresolved: List[Tuple[int, str]] = []
                for ln, content in added_lines:
                    cls = _classify_line(ln, h_fl)
                    if cls == "covered":
                        cc.append(ln)
                    elif cls == "missed":
                        cm.append(ln)
                    elif cls == "excluded":
                        ce.append(ln)
                    else:
                        unresolved.append((ln, content))

                if unresolved:
                    ast_map: Dict[int, int] = {}
                    non_code: FrozenSet[int] = frozenset()
                    if src_text is not None:
                        try:
                            ast_map, non_code = map_multiline_statements(
                                src_text, [ln for ln, _ in unresolved], known_lines, covered_lines=h_fl.executed,
                            )
                        except SyntaxError as exc:
                            source_warnings.append(f"{new_key}: could not parse source for multiline mapping ({exc})")

                    for ln, content in unresolved:
                        if ln in non_code or not content.strip():
                            skip_non_code.append(ln)
                        elif ln in ast_map:
                            target_ln = ast_map[ln]
                            target_status = _classify_line(target_ln, h_fl)
                            ml_maps.append({"line": ln, "mapped_to": target_ln, "status": target_status})
                            if target_status == "covered":
                                cc.append(ln)
                            elif target_status == "missed":
                                cm.append(ln)
                            elif target_status == "excluded":
                                ce.append(ln)
                            else:
                                cu.append(ln)
                        else:
                            cu.append(ln)

        # Classify deleted lines (explicit diff deletions or deleted file entries)
        dc: List[int] = []
        dm: List[int] = []
        de: List[int] = []
        if b_fl is not None and df.status != "copied":
            if df.status == "deleted" and not deleted_lines:
                dc = sorted(b_fl.executed)
                dm = sorted(b_fl.missing)
                de = sorted(b_fl.excluded)
            else:
                for ln in deleted_lines:
                    cls = _classify_line(ln, b_fl)
                    if cls == "covered":
                        dc.append(ln)
                    elif cls == "missed":
                        dm.append(ln)
                    elif cls == "excluded":
                        de.append(ln)

        # Classify unchanged mapped existing lines (catches swaps, shifts, renames, pragma shifts)
        enc, elc, ne, nle = [], [], [], []
        if b_fl is not None and h_fl is not None and df.status != "copied":
            mapper = _validate_hunks_and_build_mapper(df.hunks, display_path or "<file>") if df.hunks else _LineMapper([], 1, 0)
            enc, elc, ne, nle = _compare_existing_lines(b_fl, h_fl, mapper)

        row = {
            "file": display_path,
            "old_path": old_key,
            "status": df.status,
            "in_diff": True,
            "in_base": b_fl is not None,
            "in_head": h_fl is not None,
            "before": [len(b_fl.executed), len(b_fl.executed) + len(b_fl.missing)] if b_fl is not None else [0, 0],
            "after": [len(h_fl.executed), len(h_fl.executed) + len(h_fl.missing)] if h_fl is not None else [0, 0],
            "excluded_before": len(b_fl.excluded) if b_fl is not None else 0,
            "excluded_after": len(h_fl.excluded) if h_fl is not None else 0,
            "changed_covered": sorted(cc),
            "changed_missed": sorted(cm),
            "changed_excluded": sorted(ce),
            "changed_unmapped": sorted(cu),
            "changed_skipped_non_code": sorted(skip_non_code),
            "multiline_mappings": sorted(ml_maps, key=lambda r: r["line"]),
            "existing_newly_covered": enc,
            "existing_lost_coverage": elc,
            "newly_excluded": ne,
            "no_longer_excluded": nle,
            "deleted_covered": sorted(dc),
            "deleted_missed": sorted(dm),
            "deleted_excluded": sorted(de),
        }
        file_rows.append(row)

        tot_cc += len(cc)
        tot_cm += len(cm)
        tot_ce += len(ce)
        tot_cu += len(cu)
        tot_skip += len(skip_non_code)
        tot_enc += len(enc)
        tot_elc += len(elc)
        tot_ne += len(ne)
        tot_nle += len(nle)
        tot_dc += len(dc)
        tot_dm += len(dm)
        tot_de += len(de)

    # Check all remaining files NOT in diff (catches unchanged-code swaps even on empty diffs!)
    remaining_keys = sorted((base_files.keys() - handled_base_keys) | (head_files.keys() - handled_head_keys))
    for key in remaining_keys:
        in_b = key in base_files and key not in handled_base_keys
        in_h = key in head_files and key not in handled_head_keys
        b_fl = base_files[key] if in_b else None
        h_fl = head_files[key] if in_h else None
        if in_b and in_h:
            assert b_fl is not None and h_fl is not None
            enc, elc, ne, nle = _compare_existing_lines(b_fl, h_fl, _LineMapper([], 1, 0))
            if not (enc or elc or ne or nle):
                continue
            status = "unchanged"
        elif in_b:
            status = "base-only"
            enc = elc = ne = nle = []
        else:
            status = "head-only"
            enc = elc = ne = nle = []
        file_rows.append({
            "file": key,
            "old_path": key if in_b else None,
            "status": status,
            "in_diff": False,
            "in_base": in_b,
            "in_head": in_h,
            "before": [len(b_fl.executed), len(b_fl.executed) + len(b_fl.missing)] if b_fl is not None else [0, 0],
            "after": [len(h_fl.executed), len(h_fl.executed) + len(h_fl.missing)] if h_fl is not None else [0, 0],
            "excluded_before": len(b_fl.excluded) if b_fl is not None else 0,
            "excluded_after": len(h_fl.excluded) if h_fl is not None else 0,
            "changed_covered": [],
            "changed_missed": [],
            "changed_excluded": [],
            "changed_unmapped": [],
            "changed_skipped_non_code": [],
            "multiline_mappings": [],
            "existing_newly_covered": enc,
            "existing_lost_coverage": elc,
            "newly_excluded": ne,
            "no_longer_excluded": nle,
            "deleted_covered": [],
            "deleted_missed": [],
            "deleted_excluded": [],
        })
        tot_enc += len(enc)
        tot_elc += len(elc)
        tot_ne += len(ne)
        tot_nle += len(nle)

    # Never report unmapped changed code (or zero mapped changed lines) as 100% covered!
    changed_measured = tot_cc + tot_cm
    changed_pct: Optional[float] = float(100 * Fraction(tot_cc, changed_measured)) if changed_measured and not tot_cu else None
    disjoint_paths = bool(diff_code_files > 0 and matched_diff_code_files == 0)

    # Renames preserve measured scope only when the corresponding report on
    # each side actually contains that file. A Git rename is not a measurement.
    unrenamed_base = set(base_files)
    unrenamed_head = set(head_files)
    one_sided_rename = False
    for rename in renamed_files:
        old, new = rename["old_path"], rename["new_path"]
        if old in base_files and new in head_files:
            unrenamed_base.remove(old)
            unrenamed_head.remove(new)
        elif (old in base_files) != (new in head_files):
            one_sided_rename = True
    scope_changed = one_sided_rename or unrenamed_base != unrenamed_head

    report = {
        "mode": "python-diff",
        "format": "coverage-py",
        "unit": UNITS["coverage-py"],
        "before": [x, n],
        "after": [y, m],
        "delta_pp": delta_pp,
        "scope_changed": scope_changed,
        "excluded_before": eb,
        "excluded_after": ea,
        "source_aware": source_root_path is not None,
        "disjoint_paths": disjoint_paths,
        "summary": {
            "changed_covered": tot_cc,
            "changed_missed": tot_cm,
            "changed_excluded": tot_ce,
            "changed_unmapped": tot_cu,
            "changed_skipped_non_code": tot_skip,
            "changed_line_coverage_pct": changed_pct,
            "existing_newly_covered": tot_enc,
            "existing_lost_coverage": tot_elc,
            "newly_excluded": tot_ne,
            "no_longer_excluded": tot_nle,
            "deleted_covered": tot_dc,
            "deleted_missed": tot_dm,
            "deleted_excluded": tot_de,
        },
        "renamed_files": renamed_files,
        "unmatched_diff_files": unmatched_diff_files,
        "source_warnings": source_warnings,
        "files": file_rows,
    }
    if base.branch_data_present or head.branch_data_present:
        report["branch_data_ignored"] = True
    return report


def evaluate_python_diff_thresholds(
    report: dict,
    *,
    min_coverage: Optional[str] = None,
    max_drop_pp: Optional[str] = None,
) -> List[str]:
    from coverwhy import _check_pair_thresholds

    min_cov = parse_threshold(min_coverage, name="--min-coverage", maximum=Fraction(100)) if min_coverage is not None else None
    max_drop = parse_threshold(max_drop_pp, name="--max-drop-pp") if max_drop_pp is not None else None
    return _check_pair_thresholds(report, min_cov, max_drop)


def _fmt_line_list(items: List[int]) -> str:
    return ", ".join(str(x) for x in items)


def _fmt_pair_list(items: List[dict]) -> str:
    out = []
    for p in items:
        if p["old_line"] == p["new_line"]:
            out.append(str(p["new_line"]))
        else:
            out.append(f"{p['old_line']}->{p['new_line']}")
    return ", ".join(out)


def render_python_diff(report: dict) -> None:
    x, n = report["before"]
    y, m = report["after"]
    s = report["summary"]
    print(f"{x}/{n} ({100 * x / n:.2f}%) -> {y}/{m} ({100 * y / m:.2f}%) {report['unit']}  {report['delta_pp']:+.3f} pp")
    if report["excluded_before"] or report["excluded_after"]:
        print(f"Excluded lines: {report['excluded_before']} -> {report['excluded_after']}")
    if report.get("branch_data_ignored"):
        print("Note: branch data is present in these reports; v1 measures executable-line coverage only.")
    if report["disjoint_paths"]:
        print("Warning: diff paths do not match any file in the coverage reports; changed-line coverage is N/A (not 100%).")
    elif s["changed_unmapped"] > 0:
        print(
            f"Warning: {s['changed_unmapped']} changed line(s) are unmapped (not in coverage.py JSON line sets); "
            "they are not counted as covered."
        )
    print(
        "Changed lines: "
        f"{s['changed_covered']} covered, {s['changed_missed']} missed, "
        f"{s['changed_excluded']} excluded, {s['changed_unmapped']} unmapped "
        f"({format_pct(s['changed_line_coverage_pct'])})"
    )
    print(
        "Existing mapped lines: "
        f"{s['existing_newly_covered']} newly covered, {s['existing_lost_coverage']} lost coverage, "
        f"{s['newly_excluded']} newly excluded, {s['no_longer_excluded']} no longer excluded"
    )
    print(
        "Deleted lines: "
        f"{s['deleted_covered']} covered, {s['deleted_missed']} missed, {s['deleted_excluded']} excluded"
    )
    if report["renamed_files"]:
        print("Renamed files:")
        for item in report["renamed_files"]:
            print(f"  - {item['old_path']} -> {item['new_path']}")
    if report["unmatched_diff_files"]:
        print("Unmatched diff files:")
        for path in report["unmatched_diff_files"]:
            print(f"  - {path}")
    for warn in report["source_warnings"]:
        print(f"Source warning: {warn}")
    if report["files"]:
        print("\nBy file:")
    for row in report["files"]:
        tag = f"{row['old_path']} -> {row['file']}" if row["status"] == "renamed" and row["old_path"] else row["file"]
        print(f"  [{row['status']}] {tag}  ({row['before'][0]}/{row['before'][1]} -> {row['after'][0]}/{row['after'][1]})")
        if row["changed_covered"]:
            print(f"    changed covered: {_fmt_line_list(row['changed_covered'])}")
        if row["changed_missed"]:
            print(f"    changed missed: {_fmt_line_list(row['changed_missed'])}")
        if row["changed_excluded"]:
            print(f"    changed excluded: {_fmt_line_list(row['changed_excluded'])}")
        if row["changed_unmapped"]:
            print(f"    changed unmapped: {_fmt_line_list(row['changed_unmapped'])}")
        if row["multiline_mappings"]:
            desc = ", ".join(f"{mm['line']}->stmt {mm['mapped_to']} ({mm['status']})" for mm in row["multiline_mappings"])
            print(f"    multiline mapped: {desc}")
        if row["existing_newly_covered"]:
            print(f"    existing newly covered: {_fmt_pair_list(row['existing_newly_covered'])}")
        if row["existing_lost_coverage"]:
            print(f"    existing lost coverage: {_fmt_pair_list(row['existing_lost_coverage'])}")
        if row["newly_excluded"]:
            print(f"    newly excluded: {_fmt_pair_list(row['newly_excluded'])}")
        if row["no_longer_excluded"]:
            print(f"    no longer excluded: {_fmt_pair_list(row['no_longer_excluded'])}")
        if row["deleted_covered"] or row["deleted_missed"] or row["deleted_excluded"]:
            print(
                f"    deleted: {len(row['deleted_covered'])} covered, "
                f"{len(row['deleted_missed'])} missed, {len(row['deleted_excluded'])} excluded"
            )


def render_python_diff_html(report: dict) -> str:
    x, n = report["before"]
    y, m = report["after"]
    s = report["summary"]
    cls = "neg" if report["delta_pp"] < 0 else "pos"
    changed_pct_str = format_pct(s["changed_line_coverage_pct"])
    parts = [
        "<h1>CoverWhy · Source-Aware Python Coverage Diff</h1>",
        "<section>",
        '<div class="kpis">'
        f'<div class="kpi"><small>Baseline</small><strong>{100 * x / n:.2f}%</strong></div>'
        f'<div class="kpi"><small>Head</small><strong>{100 * y / m:.2f}%</strong></div>'
        f'<div class="kpi"><small>Delta</small><strong class="{cls}">{report["delta_pp"]:+.3f} pp</strong></div>'
        f'<div class="kpi"><small>Changed lines %</small><strong>{_html_escape(changed_pct_str)}</strong></div>'
        f'<div class="kpi"><small>Unmapped</small><strong>{s["changed_unmapped"]}</strong></div>'
        "</div>",
        f'<p class="verdict">Changed lines: {s["changed_covered"]} covered, {s["changed_missed"]} missed, '
        f'{s["changed_excluded"]} excluded, {s["changed_unmapped"]} unmapped · '
        f'Existing mapped: {s["existing_newly_covered"]} newly covered, {s["existing_lost_coverage"]} lost · '
        f'Deleted: {s["deleted_covered"]} covered, {s["deleted_missed"]} missed, {s["deleted_excluded"]} excluded.</p>',
    ]
    if report.get("branch_data_ignored"):
        parts.append(
            '<p class="notice">Branch data is present in these reports. CoverWhy v1 measures executable-line coverage only.</p>'
        )
    if report["disjoint_paths"]:
        parts.append(
            '<p class="notice">Diff paths do not match any file in the coverage reports; changed-line coverage is N/A (not 100%).</p>'
        )
    elif s["changed_unmapped"] > 0:
        parts.append(
            f'<p class="notice">{s["changed_unmapped"]} changed line(s) are unmapped and are not counted as covered.</p>'
        )
    for warn in report["source_warnings"]:
        parts.append(f'<p class="notice">{_html_escape(warn)}</p>')
    if report["files"]:
        parts.append(
            '<h2>By file</h2><div class="wrap"><table><thead><tr>'
            "<th>File</th><th>Status</th><th>Before</th><th>After</th>"
            "<th>Changed (C/M/E/U)</th><th>Existing (+/-)</th><th>Deleted (C/M/E)</th>"
            "</tr></thead><tbody>"
        )
        for row in report["files"]:
            label = f"{row['old_path']} → {row['file']}" if row["status"] == "renamed" and row["old_path"] else row["file"]
            c_txt = f"{len(row['changed_covered'])}/{len(row['changed_missed'])}/{len(row['changed_excluded'])}/{len(row['changed_unmapped'])}"
            e_txt = f"+{len(row['existing_newly_covered'])}/-{len(row['existing_lost_coverage'])}"
            d_txt = f"{len(row['deleted_covered'])}/{len(row['deleted_missed'])}/{len(row['deleted_excluded'])}"
            parts.append(
                "<tr>"
                f"<td><code>{_html_escape(label)}</code></td>"
                f"<td>{_html_escape(row['status'])}</td>"
                f'<td class="num">{row["before"][0]}/{row["before"][1]}</td>'
                f'<td class="num">{row["after"][0]}/{row["after"][1]}</td>'
                f'<td class="num">{c_txt}</td>'
                f'<td class="num">{e_txt}</td>'
                f'<td class="num">{d_txt}</td>'
                "</tr>"
            )
        parts.append("</tbody></table></div>")
    else:
        parts.append("<p>No file or line-level changes detected.</p>")
    parts.append("</section>")
    return _html_shell("CoverWhy · Source-Aware Python Coverage Diff", "".join(parts))
