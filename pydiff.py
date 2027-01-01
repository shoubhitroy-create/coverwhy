"""Optional source-aware Python coverage comparison using a Git unified diff and coverage.py JSON."""
import ast
import heapq
import hashlib
import io
import os
import re
import stat
import tokenize
from fractions import Fraction
from pathlib import Path
from typing import Dict, FrozenSet, Iterator, List, NamedTuple, Optional, Tuple

from coverwhy import (
    FORMAT_CHOICES,
    UNITS,
    Profile,
    _check_summary_count,
    _decode_json,
    _format_score,
    _html_escape,
    _html_shell,
    _is_int,
    _is_legacy_coverage_py_version,
    _percent_text,
    _printable,
    _resolve_coverage_py_entry,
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
    covered_counts: Optional[Dict[str, int]] = None

    def to_profile(self) -> Profile:
        cc = self.covered_counts or {}
        counts = {p: (cc.get(p, len(fl.executed)), cc.get(p, len(fl.executed)) + len(fl.missing)) for p, fl in self.files.items()}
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
    data = _decode_json(text)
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

    legacy = _is_legacy_coverage_py_version(meta)

    raw_files = data.get("files")
    if not isinstance(raw_files, dict):
        raise ValueError("missing or invalid 'files' object in coverage.py JSON")
    if not raw_files:
        raise ValueError("no measurable executable lines")

    parsed: Dict[str, FileLines] = {}
    covered_counts: Dict[str, int] = {}
    all_have_excluded = True
    total_covered = 0
    total_statements = 0
    total_missing = 0
    total_excluded = 0

    for file_path, entry in raw_files.items():
        eff_exec, miss_lines, excl_lines, has_excl, cov, miss, tot, excl_count = _resolve_coverage_py_entry(
            file_path, entry, legacy
        )
        if not has_excl:
            all_have_excluded = False
        parsed[file_path] = FileLines(
            executed=frozenset(eff_exec),
            missing=frozenset(miss_lines),
            excluded=frozenset(excl_lines),
        )
        if cov != len(eff_exec):
            covered_counts[file_path] = cov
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

    return PythonLineProfile(
        files=parsed,
        branch_data_present=branch_data_present,
        covered_counts=covered_counts or None,
    )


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
        if "/dev/null" in parts or parts[0] == "a/" or parts[1] == "b/":
            raise ValueError(f"invalid path in 'diff --git {rest}'")
        return parts[0], parts[1]
    # Git quotes each path independently: spaces alone do not trigger quoting,
    # while e.g. a non-ASCII path can be C-quoted. That quote delimits the pair.
    left_quoted = re.fullmatch(r'("a/(?:[^"\\]|\\.)+") (b/[^"]+)', rest)
    if left_quoted:
        return _unescape_git_path(left_quoted[1]), left_quoted[2]
    right_quoted = re.fullmatch(r'(a/[^"]+) ("b/(?:[^"\\]|\\.)+")', rest)
    if right_quoted:
        return right_quoted[1], _unescape_git_path(right_quoted[2])
    # Fallback for unquoted paths containing spaces: split on " b/" when unique
    idx = rest.find(" b/")
    if idx != -1 and rest.startswith("a/") and rest.find(" b/", idx + 1) == -1:
        old_p = rest[2:idx]
        new_p = rest[idx + 3 :]
        if old_p and new_p:
            return "a/" + old_p, "b/" + new_p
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

    def map_new_to_old(self, new_ln: int) -> Optional[int]:
        if new_ln >= self._tail_old_start + self._tail_delta:
            return new_ln - self._tail_delta
        lo, hi = 0, len(self._segments) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            s, e, d = self._segments[mid]
            if new_ln < s + d:
                hi = mid - 1
            elif new_ln >= e + d:
                lo = mid + 1
            else:
                return new_ln - d
        return None


def _file_headers(
    lines: List[str], idx: int, prefixes: Tuple[str, str] = ("a/", "b/"),
) -> Tuple[Optional[str], Optional[str]]:
    old_path = _parse_header_path(lines[idx][4:], prefixes[0])
    if idx + 1 >= len(lines) or not lines[idx + 1].startswith("+++ "):
        raise ValueError(f"missing '+++' header after '{lines[idx]}' on line {idx + 2}")
    return old_path, _parse_header_path(lines[idx + 1][4:], prefixes[1])


def _git_status(paths: Tuple[str, str], headers: Optional[Tuple[Optional[str], Optional[str]]],
                metadata: Dict[str, str]) -> str:
    """Check every representation of the paths before accepting a status."""
    git_old, git_new = paths
    old, new = headers if headers is not None else paths
    if (old is not None and old != git_old) or (new is not None and new != git_new):
        raise ValueError("contradictory diff --git and ---/+++ file paths")
    statuses = {key.split()[0] for key in metadata}
    if len(statuses) > 1:
        raise ValueError("conflicting creation/deletion/rename/copy metadata")
    status = next(iter(statuses), "")
    if status in ("rename", "copy"):
        if (metadata.get(status + " from"), metadata.get(status + " to")) != paths:
            raise ValueError(f"incomplete or contradictory {status} paths")
    if headers is not None and (
        (status == "new" and old is not None) or (status == "deleted" and new is not None)
        or (status in ("rename", "copy") and (old is None or new is None))
    ):
        raise ValueError("conflicting file status and ---/+++ file headers")
    return status


# The source/destination prefixes of git's diff.mnemonicPrefix (git-config documentation),
# and the same pairs swapped as "git diff -R" writes them.
_MNEMONIC_PAIRS = tuple(
    pair for old, new in (("i", "w"), ("c", "w"), ("c", "i"), ("o", "w"), ("1", "2"))
    for pair in ((old, new), (new, old))
)


def _reject_mnemonic_prefixes(header: str, paths: Optional[Tuple[str, str]], metadata: Dict[str, str]) -> None:
    """Such paths match no report, and identity would then ignore the patch's line shifts.

    With --no-prefix, real folders called i, w, c, o, 1 or 2 give the same name on both
    sides, or a rename whose "rename from/to" lines repeat the folder.
    """
    if header.startswith(("a/", '"a/')):
        return
    for old, new in _MNEMONIC_PAIRS:
        if paths is None:
            # Unparseable header, typically a mnemonic pair around a name with spaces.
            found = re.fullmatch(rf"{old}/(.+) {new}/\1", header) is not None
        else:
            old_path, new_path = paths
            if not (old_path.startswith(old + "/") and new_path.startswith(new + "/")):
                continue
            moved = next((s for s in ("rename", "copy") if s + " from" in metadata), None)
            names = (metadata[moved + " from"], metadata.get(moved + " to")) if moved else (old_path[2:],) * 2
            found = names == (old_path[2:], new_path[2:])
        if found:
            raise ValueError(
                f"the diff uses git's mnemonic prefixes ({old}/ and {new}/), which do not match report paths; "
                "regenerate it with: git -c diff.mnemonicPrefix=false diff ..."
            )


def _git_prefixes(paths: Tuple[str, str], metadata: Dict[str, str]) -> Tuple[str, str]:
    """Return the path prefixes a "diff --git" header proves: git's a/ b/, or none.

    Git writes one name on both sides except for renames and copies, whose
    "rename from/to" lines give the names without any prefix. So equal sides carry
    no prefix (--no-prefix, even for folders called a or b). Anything else must be
    exactly a/ and b/; custom or reversed prefixes would name the wrong files.
    """
    old, new = paths
    moved = next((s for s in ("rename", "copy") if s + " from" in metadata or s + " to" in metadata), None)
    if moved:
        source, target = metadata.get(moved + " from"), metadata.get(moved + " to")
        if source is None or target is None or not (old.endswith(source) and new.endswith(target)):
            return "a/", "b/"  # _git_status reports the incomplete or contradictory lines.
        found = old[:len(old) - len(source)], new[:len(new) - len(target)]
        if found in (("a/", "b/"), ("", "")):
            return found
    elif old == new:
        return "", ""
    elif old.startswith("a/") and new.startswith("b/"):
        return "a/", "b/"
    raise ValueError(
        f"cannot tell which path prefixes 'diff --git {old} {new}' uses; only git's a/ b/ or none are read. "
        "Regenerate the patch without -R using: git diff --default-prefix "
        "(git older than 2.41: git diff --src-prefix=a/ --dst-prefix=b/)"
    )


_EMPTY_BLOBS = (hashlib.sha1(b"blob 0\0").hexdigest(), hashlib.sha256(b"blob 0\0").hexdigest())
_MODE_VALUES = {"100644", "100755", "120000", "160000"}


def _validate_no_content_git_entry(action: str, metadata: Dict[str, str], records: Dict[str, str]) -> None:
    """A no-hunk text entry needs evidence of a legitimate metadata-only change.

    A common truncated saved diff stops at the Git index record before the
    unified file headers. Do not call that empty or mode-only. This checks
    structural metadata, not the authenticity or completeness of a patch.
    """
    error = "Git diff entry has no content evidence or complete metadata (truncated diff?)"
    index = records.get("index")
    match = None if index is None else re.fullmatch(
        r"([0-9a-fA-F]{4,64})\.\.([0-9a-fA-F]{4,64})(?: ([0-9]{6}))?", index)
    if index is not None and (match is None or (match[3] is not None and match[3] not in _MODE_VALUES)):
        raise ValueError(error)
    ids = None if match is None else (match[1].lower(), match[2].lower())
    old_mode, new_mode = records.get("old mode"), records.get("new mode")
    mode_change = old_mode is not None or new_mode is not None
    if mode_change and (old_mode not in _MODE_VALUES or new_mode not in _MODE_VALUES or old_mode == new_mode
                        or (match is not None and match[3] is not None)):
        raise ValueError(error)
    if "dissimilarity index" in records:
        raise ValueError(error)
    if action in ("new", "deleted"):
        raw_mode = metadata.get(action, "").rsplit(" ", 1)[-1]
        if (mode_change or raw_mode not in _MODE_VALUES or ids is None
                or (match is not None and match[3] is not None) or "similarity index" in records):
            raise ValueError(error)
        absent, present = ids if action == "new" else ids[::-1]
        if any(c != "0" for c in absent) or not any(blob.startswith(present) for blob in _EMPTY_BLOBS):
            raise ValueError(error)
        return
    if ids is not None and (ids[0] != ids[1] or not int(ids[0], 16)):
        raise ValueError(error)
    if action in ("rename", "copy"):
        if records.get("similarity index") != "100%":
            raise ValueError(error)
        return
    if not mode_change or "similarity index" in records:
        raise ValueError(error)


def _parse_diff_entry(lines: List[str], idx: int) -> Tuple[DiffFile, bool, int]:
    """Return one file, its copy flag (also for binary copies), and the next index."""
    line = lines[idx]
    headers = None
    paths = None
    metadata: Dict[str, str] = {}
    records: Dict[str, str] = {}
    binary = False
    hunks: List[Hunk] = []
    header = ""
    if line.startswith("diff --git "):
        header = line[len("diff --git "):]
        try:
            paths = _parse_diff_git_header(header)
        except ValueError:
            _reject_mnemonic_prefixes(header, None, {})
            raise
        idx += 1
    elif line.startswith("--- "):
        headers = _file_headers(lines, idx)
        idx += 2
    else:
        raise ValueError(f"malformed diff on line {idx + 1}: expected 'diff --git' or '--- ', got {line!r}")

    while idx < len(lines) and not lines[idx].startswith("diff --git "):
        cur = lines[idx]
        if cur.startswith("@@ "):
            if binary:
                raise ValueError(f"unexpected hunk in binary diff entry on line {idx + 1}")
            if headers is None:
                raise ValueError(f"hunk without '---'/'+++' headers on line {idx + 1}")
            hunk, idx = _parse_hunk(lines, idx)
            hunks.append(hunk)
            continue
        if cur.startswith("--- "):
            if paths is None:
                break
            if headers is not None:
                raise ValueError("duplicate ---/+++ file headers in Git diff entry")
            headers = _file_headers(lines, idx, ("", ""))
            idx += 2
            continue
        if not cur.strip():
            idx += 1
            continue
        if paths is None:
            raise ValueError(f"unexpected line in diff on line {idx + 1}: {cur!r}")
        if cur.startswith(("new file mode ", "deleted file mode ")):
            metadata[cur.split()[0]] = cur
        elif cur.startswith(("rename from ", "rename to ", "copy from ", "copy to ")):
            action, side, value = cur.split(" ", 2)
            metadata[f"{action} {side}"] = _unescape_git_path(value) if value.startswith('"') else value
        elif cur.startswith("Binary files ") and cur.endswith(" differ"):
            binary = True
        elif cur == "GIT binary patch":
            binary = True
            idx += 1
            while idx < len(lines) and not lines[idx].startswith("diff --git "):
                idx += 1
            break
        else:
            prefix = next((p for p in ("old mode", "new mode", "index", "similarity index", "dissimilarity index")
                           if cur.startswith(p + " ")), None)
            if prefix is None:
                raise ValueError(f"unexpected line in diff on line {idx + 1}: {cur!r}")
            if prefix in records:
                raise ValueError(f"duplicate Git metadata on line {idx + 1}")
            records[prefix] = cur[len(prefix) + 1:]
        idx += 1

    if paths is not None:
        _reject_mnemonic_prefixes(header, paths, metadata)
        prefixes = _git_prefixes(paths, metadata)
        old_name, new_name = (
            path[len(prefix):] if path.startswith(prefix) else path for path, prefix in zip(paths, prefixes)
        )
        paths = old_name, new_name
        if headers is not None:
            old_header, new_header = (
                path[len(prefix):] if path is not None and path.startswith(prefix) else path
                for path, prefix in zip(headers, prefixes)
            )
            headers = old_header, new_header
    action = _git_status(paths, headers, metadata) if paths is not None else ""
    pair = headers if headers is not None else paths
    assert pair is not None
    old, new = pair
    if action == "new":
        old = None
    if action == "deleted":
        new = None
    if old is None and new is None:
        raise ValueError("diff entry has neither old nor new path")

    if headers is not None and not hunks:
        raise ValueError("diff entry has ---/+++ headers but no hunk (truncated diff?)")
    if headers is None and not hunks and not binary:
        _validate_no_content_git_entry(action, metadata, records)
    if binary:
        status = "binary"
    elif old is None:
        status = "added"
    elif new is None:
        status = "deleted"
    elif action in ("rename", "copy"):
        status = "renamed" if action == "rename" else "copied"
    else:
        status = "modified" if hunks else "mode-only"
    return DiffFile(old, new, status, binary, tuple(hunks)), action == "copy", idx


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

        entry, is_copy, idx = _parse_diff_entry(lines, idx)
        old_path, new_path, status, _, hunks = entry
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
            _validate_hunks_and_build_mapper(hunks, label)
            if status == "added" and any(h.old_count != 0 for h in hunks):
                raise ValueError(f"{label}: added file hunk must have old line count 0")
            if status == "deleted" and any(h.new_count != 0 for h in hunks):
                raise ValueError(f"{label}: deleted file hunk must have new line count 0")

        entries.append(entry)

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


def _linked_source(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _prevalidate_source_path(root: Path, relative: Path) -> None:
    """Apply protected reader syntax/private/drive policy before metadata probes."""
    from coverwhy_evidence_io import EvidenceIOError, _check_windows_drive, _lexical_path
    from coverwhy_workspace.safeio import validate_root

    selected = root / relative
    windows = os.name == "nt"
    try:
        _lexical_path(selected, windows=windows)
        target = validate_root(selected)
        _lexical_path(target, windows=windows)
        if windows:
            _check_windows_drive(target)
    except (EvidenceIOError, ValueError, OSError) as exc:
        raise ValueError("candidate source failed bounded, unlinked source verification under --source-root") from exc


def _checked_source_root(source_root: Path) -> Path:
    """The caller chooses the root, but it must itself be a real directory."""
    _prevalidate_source_path(source_root, Path("__coverwhy_source_probe__.py"))
    try:
        info = source_root.lstat()
    except OSError as exc:
        raise ValueError(f"--source-root is not a directory: {source_root}") from exc
    if _linked_source(info):
        raise ValueError("--source-root must not be a symbolic link or reparse point")
    if not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"--source-root is not a directory: {source_root}")
    # Ancestor aliases outside the explicitly selected root (such as macOS /var)
    # are resolved as part of the caller's root choice; no report path is followed.
    return source_root.resolve()


def _safe_source_file(source_root: Path, rel_path: str) -> Optional[Path]:
    if not rel_path or rel_path.startswith("/") or "\x00" in rel_path:
        return None
    # Reject Windows drive prefixes like C:/foo.
    if len(rel_path) >= 2 and rel_path[1] == ":" and rel_path[0].isalpha():
        return None
    relative = Path(rel_path.replace("\\", "/"))
    if relative.anchor or (os.name == "nt" and ":" in str(relative)):
        return None
    parts = relative.parts
    if any(p == ".." for p in parts):
        raise ValueError(f"unsafe path traversal in diff/report path {rel_path!r} relative to --source-root")
    _prevalidate_source_path(source_root, relative)
    root_resolved = _checked_source_root(source_root)
    candidate = root_resolved
    for i, part in enumerate(parts):
        candidate = candidate / part
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            return None
        if _linked_source(info):
            # Even an in-root alias lacks a unique source identity. Never
            # resolve the report-supplied link or inspect its destination.
            raise ValueError(f"path {rel_path!r} contains a symbolic link or reparse point that may resolve outside --source-root")
        if i < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            return None
    if not parts or not stat.S_ISREG(info.st_mode):
        return None
    if info.st_nlink != 1:
        raise ValueError(f"path {rel_path!r} is not a single-link source file under --source-root")
    return candidate


_MAX_SOURCE_BYTES = 8 * 1024 * 1024


def _read_source_bytes(root: Path, path: str) -> Optional[bytes]:
    """Read through the shared protected reader; prechecks are not authorization."""
    from coverwhy_evidence_io import EvidenceIOError, read_selected_bytes

    source = _safe_source_file(root, path)
    if source is None:
        return None
    # Do not use the resolved path returned by the advisory static precheck.
    # The original lexical root and path must be anchored and revalidated by
    # the protected reader, including every ancestor and the opened handle.
    selected = root / Path(path.replace("\\", "/"))
    try:
        return read_selected_bytes(selected, _MAX_SOURCE_BYTES)
    except EvidenceIOError as exc:
        raise ValueError("candidate source failed bounded, unlinked source verification under --source-root") from exc


_BARE_CR = re.compile(rb"\r(?!\n|\Z)")


def _has_bare_cr(hunks: Tuple[Hunk, ...], root: Optional[Path], path: str) -> bool:
    """Python ends a line at a bare CR and Git does not, so their line numbers then differ."""
    for hunk in hunks:
        lines = [t for _, t in hunk.added_lines + hunk.deleted_lines] + [t for _, _, t in hunk.context_lines]
        # parse_git_diff has already removed the CR of a CRLF ending.
        if any("\r" in text for text in lines):
            return True
    if root is None:
        return False
    # A bare CR outside the hunks shifts the numbers too; only the source shows it.
    try:
        raw = _read_source_bytes(root, path)
        return raw is not None and _BARE_CR.search(raw) is not None
    except (OSError, ValueError):
        return False  # Reported where the source is read for mapping.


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


def _innermost_statements(stmts: List[Tuple[int, int, ast.stmt]], lines: List[int]) -> Dict[int, int]:
    """Map each line to the index of the shortest, then latest-starting, statement holding it.

    Ties keep the order of stmts. One sweep over both sorted lists, so the cost
    does not grow with lines times statements.
    """
    order = sorted(range(len(stmts)), key=lambda i: stmts[i][0])
    open_stmts: List[Tuple[int, int, int, int]] = []  # (length, -start, index, end)
    owners: Dict[int, int] = {}
    position = 0
    for ln in sorted(set(lines)):
        while position < len(order) and stmts[order[position]][0] <= ln:
            index = order[position]
            start, end, _ = stmts[index]
            heapq.heappush(open_stmts, (end - start, -start, index, end))
            position += 1
        # A finished statement below the top stays until it surfaces; later lines cannot use it.
        while open_stmts and open_stmts[0][3] < ln:
            heapq.heappop(open_stmts)
        if open_stmts:
            owners[ln] = open_stmts[0][2]
    return owners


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

    owners = _innermost_statements(stmts, target_lines)
    mapping: Dict[int, int] = {}
    for ln in target_lines:
        if ln in non_code or ln in known_lines or ln not in owners:
            continue
        start, _, stmt = stmts[owners[ln]]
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


def _measurement_changes(base_fl: FileLines, head_fl: FileLines, mapper: _LineMapper) -> Tuple[List[dict], List[dict]]:
    """Unchanged source lines that only one of the two reports measured or excluded."""
    base_lines = sorted(base_fl.executed | base_fl.missing | base_fl.excluded)
    head_lines = sorted(head_fl.executed | head_fl.missing | head_fl.excluded)
    left = [
        {"old_line": old, "new_line": new, "status": _classify_line(old, base_fl)}
        for old in base_lines
        if (new := mapper.map_old_to_new(old)) is not None and _classify_line(new, head_fl) is None
    ]
    entered = [
        {"old_line": old, "new_line": new, "status": _classify_line(new, head_fl)}
        for new in head_lines
        if (old := mapper.map_new_to_old(new)) is not None and _classify_line(old, base_fl) is None
    ]
    return left, entered


def _candidate_source(
    root: Path, new_key: str, hunks: Tuple[Hunk, ...], h_fl: FileLines,
    added_lines: List[Tuple[int, str]], source_warnings: List[str],
) -> Optional[str]:
    """Read the candidate and reject inconsistent patch or coverage coordinates."""
    try:
        raw = _read_source_bytes(root, new_key)
        if raw is None:
            source_warnings.append(f"{new_key}: source file not found under --source-root")
            return None
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
        with io.TextIOWrapper(io.BytesIO(raw), encoding=encoding, newline=None) as stream:
            src_text = stream.read()
    except (OSError, UnicodeError, SyntaxError) as exc:
        source_warnings.append(f"{new_key}: could not read source for multiline mapping ({exc})")
        return None
    known_lines = h_fl.executed | h_fl.missing | h_fl.excluded
    source_lines = src_text.split("\n")
    if source_lines[-1] == "":
        source_lines.pop()
    for hunk in hunks:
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
    return src_text


def _without_bom(hunk: Hunk) -> Hunk:
    """Python drops a UTF-8 byte order mark when it reads source; Git keeps it on line 1."""
    def text(number: int, value: str) -> str:
        return value[1:] if number == 1 and value.startswith("\ufeff") else value

    return hunk._replace(
        added_lines=tuple((n, text(n, t)) for n, t in hunk.added_lines),
        context_lines=tuple((o, n, text(n, t)) for o, n, t in hunk.context_lines),
    )


def _unmapped_lines(lines: List[int]) -> dict:
    return {
        "changed_covered": [], "changed_missed": [], "changed_excluded": [],
        "changed_unmapped": lines, "changed_skipped_non_code": [], "multiline_mappings": [],
    }


def _added_lines(
    hunks: Tuple[Hunk, ...], head: Optional[FileLines], new_key: Optional[str],
    root: Optional[Path], warnings: List[str],
    *, uncertain_executed: FrozenSet[int] = frozenset(),
) -> dict:
    """Resolve direct measurements first, then conservative multiline mappings."""
    hunks = tuple(_without_bom(hunk) for hunk in hunks)
    added = [line for hunk in hunks for line in hunk.added_lines]
    result: dict = {
        "changed_covered": [], "changed_missed": [], "changed_excluded": [],
        "changed_unmapped": [], "changed_skipped_non_code": [], "multiline_mappings": [],
    }
    if not added:
        return result
    source = None
    if root is not None and new_key is not None and head is not None:
        source = _candidate_source(root, new_key, hunks, head, added, warnings)
    unresolved = []
    for ln, content in added:
        if ln in uncertain_executed:
            # Old coverage.py reports can include non-statements in this set.
            # Neither direct membership nor AST mapping restores their identity.
            result["changed_unmapped"].append(ln)
            continue
        status = _classify_line(ln, head) if head is not None else None
        if status is None:
            unresolved.append((ln, content))
        else:
            result["changed_" + status].append(ln)

    ast_map: Dict[int, int] = {}
    non_code: FrozenSet[int] = frozenset()
    if unresolved and source is not None and head is not None:
        try:
            ast_map, non_code = map_multiline_statements(
                source, [ln for ln, _ in unresolved], head.executed | head.missing | head.excluded,
                covered_lines=head.executed,
            )
        except SyntaxError as exc:
            warnings.append(f"{new_key}: could not parse source for multiline mapping ({exc})")
    for ln, _ in unresolved:
        # An empty physical line can still be data inside a multiline literal.
        # Only tokenized candidate source can establish that it is non-code;
        # otherwise let the existing statement mapper (or unknown category)
        # retain that changed line.
        if ln in non_code:
            result["changed_skipped_non_code"].append(ln)
        elif ln in ast_map and head is not None:
            target = ast_map[ln]
            if target in uncertain_executed:
                result["changed_unmapped"].append(ln)
                continue
            status = _classify_line(target, head)
            result["multiline_mappings"].append({"line": ln, "mapped_to": target, "status": status})
            result["changed_" + (status or "unmapped")].append(ln)
        else:
            result["changed_unmapped"].append(ln)
    for key in ("changed_covered", "changed_missed", "changed_excluded", "changed_unmapped"):
        result[key].sort()
    return result


def _deleted_lines(hunks: Tuple[Hunk, ...], base: Optional[FileLines], status: str) -> dict:
    result: dict = {"deleted_covered": [], "deleted_missed": [], "deleted_excluded": []}
    if base is None or status == "copied":
        return result
    deleted = [ln for hunk in hunks for ln, _ in hunk.deleted_lines]
    if status == "deleted" and not deleted:
        return {
            "deleted_covered": sorted(base.executed),
            "deleted_missed": sorted(base.missing),
            "deleted_excluded": sorted(base.excluded),
        }
    for ln in deleted:
        classification = _classify_line(ln, base)
        if classification:
            result["deleted_" + classification].append(ln)
    return result


# Names found in most folders: alone they say nothing about two paths being one file.
_COMMON_BASENAMES = frozenset({"__init__.py", "__main__.py", "conftest.py", "setup.py"})
_MAX_PATH_PARTS = 256


def _path_suffixes(path: str) -> List[Tuple[str, ...]]:
    """Every trailing run of whole path components, longest first."""
    parts = tuple(p for p in re.split(r"[\\/]", path) if p and p != ".")
    return [parts[i:] for i in range(len(parts))] if len(parts) <= _MAX_PATH_PARTS else []


def _possible_path_mismatches(
    edited: List[str], measured: List[str], paths_match: bool,
) -> Tuple[Dict[str, List[str]], Dict[str, List[str]]]:
    """Find edited patch files that may be a report file under another root.

    Paths are related when one ends with all components of the other. Returns
    ({report file: patch files} to withhold, {patch file: report files} to only
    mention). Nothing is matched or renamed here.
    """
    edited_suffixes = {path: _path_suffixes(path) for path in edited}
    measured_suffixes = {path: _path_suffixes(path) for path in measured}
    whole_edited: Dict[Tuple[str, ...], List[str]] = {}
    whole_measured: Dict[Tuple[str, ...], List[str]] = {}
    for suffixes_of, whole in ((edited_suffixes, whole_edited), (measured_suffixes, whole_measured)):
        for path, suffixes in suffixes_of.items():
            if suffixes:
                whole.setdefault(suffixes[0], []).append(path)
    pairs = {(name, path) for path, suffixes in edited_suffixes.items()
             for suffix in suffixes for name in whole_measured.get(suffix, ())}
    pairs |= {(name, path) for name, suffixes in measured_suffixes.items()
              for suffix in suffixes for path in whole_edited.get(suffix, ())}
    names_per_edit: Dict[str, int] = {}
    edits_per_name: Dict[str, int] = {}
    for name, path in pairs:
        names_per_edit[path] = names_per_edit.get(path, 0) + 1
        edits_per_name[name] = edits_per_name.get(name, 0) + 1

    withhold: Dict[str, List[str]] = {}
    mention: Dict[str, List[str]] = {}
    for name, path in sorted(pairs):
        one, other = measured_suffixes[name], edited_suffixes[path]
        shared = min(len(one), len(other))
        if one[0] == other[0]:
            certain = True  # Only the separators or a leading slash differ.
        elif paths_match:
            # Other patch paths match the report, so both use one root and these are
            # most likely two files (for example src/pkg/a.py and old/src/pkg/a.py).
            if shared == 1:
                continue
            # A match elsewhere cannot establish that every input came from
            # the same report root. A unique multi-component suffix remains
            # plausible even in mixed-root reports, so do not assert identity.
            certain = names_per_edit[path] == edits_per_name[name] == 1
        else:
            certain = shared > 1 or (names_per_edit[path] == edits_per_name[name] == 1
                                     and one[-1][0] not in _COMMON_BASENAMES)
        if certain:
            withhold.setdefault(name, []).append(path)
        else:
            mention.setdefault(path, []).append(name)
    return withhold, {path: left for path, names in mention.items()
                      if (left := [name for name in names if name not in withhold])}


_PATH_REMEDY = ("make the paths match: run git diff --relative in the folder where coverage ran, "
                "or write the reports with paths from the repository root (for backslashes, use --normalize-separators)")


def _some(names: List[str]) -> str:
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _file_row(
    path: Optional[str], old_path: Optional[str], status: str,
    base: Optional[FileLines], head: Optional[FileLines], warnings: List[str],
    root: Optional[Path], *, entry: Optional[DiffFile] = None,
    base_covered_count: Optional[int] = None, head_covered_count: Optional[int] = None,
    withheld: bool = False,
) -> Optional[dict]:
    """Use one schema for patched files, mode changes and files outside the patch."""
    hunks = entry.hunks if entry is not None else ()
    changed: List[int] = []
    # A legacy summary can give the exact count without identifying which
    # executed lines are statements. Preserve totals, but never credit those
    # ambiguous lines in changed, existing, or deleted identity metrics.
    base_identity = base
    head_identity = head
    if base is not None and base_covered_count is not None:
        base_identity = base._replace(executed=frozenset())
    if head is not None and head_covered_count is not None:
        head_identity = head._replace(executed=frozenset())
    before_covered = (base_covered_count if base_covered_count is not None
                      else len(base.executed) if base else 0)
    after_covered = (head_covered_count if head_covered_count is not None
                     else len(head.executed) if head else 0)
    before = [before_covered, before_covered + (len(base.missing) if base else 0)]
    after = [after_covered, after_covered + (len(head.missing) if head else 0)]
    shifted = bool(
        hunks and path is not None and (base is not None or head is not None)
        and _has_bare_cr(hunks, root, path)
    )
    if shifted:
        warnings.append(f"{path}: a bare carriage return is a line break to Python but not to Git; "
                        "line identities in this file are not proven, so changed lines are unmapped")
    existing: Tuple[List[dict], List[dict], List[dict], List[dict]] = ([], [], [], [])
    measurement: Tuple[List[dict], List[dict]] = ([], [])
    if shifted:
        changed = sorted(n for hunk in hunks for n, _ in hunk.added_lines)
        base_identity = head_identity = None
    if base_identity is not None and head_identity is not None and status != "copied" and not withheld:
        mapper = _validate_hunks_and_build_mapper(hunks, path or "<file>") if hunks else _LineMapper([], 1, 0)
        existing = _compare_existing_lines(base_identity, head_identity, mapper)
        # Ambiguous legacy lines were removed above; they did not leave the report.
        if base_covered_count is None and head_covered_count is None:
            measurement = _measurement_changes(base_identity, head_identity, mapper)
    if status in ("unchanged", "mode-only") and not any(existing) and not any(measurement) and before == after:
        return None
    return {
        "file": path,
        "old_path": old_path,
        "status": status,
        "in_diff": entry is not None,
        "in_base": base is not None,
        "in_head": head is not None,
        "before": before,
        "after": after,
        "excluded_before": len(base.excluded) if base else 0,
        "excluded_after": len(head.excluded) if head else 0,
        **(_unmapped_lines(changed) if shifted else _added_lines(
            hunks, head, path, root, warnings,
            uncertain_executed=head.executed if head is not None and head_covered_count is not None else frozenset(),
        )),
        "existing_newly_covered": existing[0],
        "existing_lost_coverage": existing[1],
        "newly_excluded": existing[2],
        "no_longer_excluded": existing[3],
        "no_longer_measured": measurement[0],
        "newly_measured": measurement[1],
        **_deleted_lines(hunks, base_identity, status),
    }


_EXISTING_FIELDS = ("existing_newly_covered", "existing_lost_coverage", "newly_excluded", "no_longer_excluded")


def _summarize_rows(rows: List[dict], withheld: bool = False) -> dict:
    changed = (
        "changed_covered", "changed_missed", "changed_excluded", "changed_unmapped",
        "changed_skipped_non_code",
    )
    existing = _EXISTING_FIELDS + ("deleted_covered", "deleted_missed", "deleted_excluded")
    totals: Dict[str, Optional[int]] = {field: sum(len(row[field]) for row in rows) for field in changed + existing}
    covered = sum(len(row["changed_covered"]) for row in rows)
    measured = covered + sum(len(row["changed_missed"]) for row in rows)
    pct = None
    if measured and not totals["changed_unmapped"]:
        pct = float(100 * Fraction(covered, measured))
    if withheld:
        # A total over only some of the files would read as "nothing was lost".
        totals.update(dict.fromkeys(_EXISTING_FIELDS))
    return {
        **{key: totals[key] for key in changed},
        "changed_line_coverage_pct": pct,
        **{key: totals[key] for key in existing},
        **{key: sum(len(row[key]) for row in rows) for key in ("no_longer_measured", "newly_measured")},
    }


def _scope_changed(base_files: Dict[str, FileLines], head_files: Dict[str, FileLines],
                   renamed_files: List[dict]) -> bool:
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
    return one_sided_rename or unrenamed_base != unrenamed_head


def _normalized_entries(
    diff_files: List[DiffFile], normalize_separators: bool, exclude_tuple: Tuple[str, ...],
) -> Iterator[Tuple[DiffFile, Optional[str], Optional[str]]]:
    from coverwhy import _compile_globs, _matches_any

    compiled = _compile_globs(exclude_tuple)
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
            if _matches_any(display_path, compiled):
                continue
        yield df, old_key, new_key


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

    base_cc = (
        {_norm_key(k, normalize_separators): v for k, v in (base.covered_counts or {}).items()}
    )
    head_cc = (
        {_norm_key(k, normalize_separators): v for k, v in (head.covered_counts or {}).items()}
    )
    x = sum(base_cc.get(k, len(fl.executed)) for k, fl in base_files.items())
    n = sum(base_cc.get(k, len(fl.executed)) + len(fl.missing) for k, fl in base_files.items())
    y = sum(head_cc.get(k, len(fl.executed)) for k, fl in head_files.items())
    m = sum(head_cc.get(k, len(fl.executed)) + len(fl.missing) for k, fl in head_files.items())
    eb = sum(len(fl.excluded) for fl in base_files.values())
    ea = sum(len(fl.excluded) for fl in head_files.values())
    if not n or not m:
        raise ValueError("no measurable executable lines after exclusions in " + ("base" if not n else "head") + " profile")
    delta_pp = float(100 * (Fraction(y, m) - Fraction(x, n)))

    source_root_path = Path(source_root) if source_root is not None else None
    if source_root_path is not None:
        _checked_source_root(source_root_path)

    exclude_tuple = tuple(p for p in exclude if p)

    handled_base_keys = set()
    handled_head_keys = set()
    renamed_files: List[dict] = []
    unmatched_diff_files: List[str] = []
    unmatched_edits: List[str] = []
    matched_binary: List[str] = []
    source_warnings: List[str] = []
    file_rows: List[dict] = []

    diff_code_files = 0
    matched_diff_code_files = 0

    for df, old_key, new_key in _normalized_entries(diff_files, normalize_separators, exclude_tuple):
        display_path = new_key if new_key is not None else old_key
        b_fl = base_files.get(old_key) if old_key is not None else None
        h_fl = head_files.get(new_key) if new_key is not None else None
        # A copy introduces a destination. The source keeps its own history and counts.
        # A binary entry does not say "copied", but a renamed source would be gone from head.
        if df.status == "copied" or (df.status == "binary" and old_key != new_key and old_key in head_files):
            b_fl = None
        elif b_fl is not None and old_key is not None:
            handled_base_keys.add(old_key)
        if h_fl is not None and new_key is not None:
            handled_head_keys.add(new_key)
        # An added, deleted, renamed or copied file cannot be one that both reports measure.
        if b_fl is None and h_fl is None and new_key is not None and old_key == new_key and df.status in ("modified", "binary"):
            unmatched_edits.append(new_key)
        if df.status == "binary":
            if b_fl is None and h_fl is None:
                continue
            matched_binary.append(str(display_path))
            if h_fl is not None:
                source_warnings.append(
                    f"{display_path}: the patch has no text for this measured file (Git calls it binary, for example because of "
                    "a -diff or binary attribute), so its changed and existing lines are not classified. "
                    "Regenerate the patch with: git diff --text"
                )
            row = _file_row(
                display_path, old_key, df.status, b_fl, h_fl, source_warnings, None, entry=df,
                base_covered_count=base_cc.get(old_key) if b_fl is not None and old_key is not None else None,
                head_covered_count=head_cc.get(new_key) if h_fl is not None and new_key is not None else None,
                withheld=True,
            )
            if row is not None:
                file_rows.append(row)
            continue
        if df.status == "mode-only":
            if old_key != new_key:
                continue
        else:
            diff_code_files += 1
            if df.status == "renamed" and old_key is not None and new_key is not None:
                renamed_files.append({"old_path": old_key, "new_path": new_key})
            if b_fl is not None or h_fl is not None or (df.status == "copied" and old_key in base_files):
                matched_diff_code_files += 1
            elif display_path is not None:
                unmatched_diff_files.append(display_path)
        row = _file_row(
            display_path, old_key, df.status, b_fl, h_fl, source_warnings, source_root_path, entry=df,
            base_covered_count=base_cc.get(old_key) if b_fl is not None and old_key is not None else None,
            head_covered_count=head_cc.get(new_key) if h_fl is not None and new_key is not None else None,
        )
        if row is not None:
            file_rows.append(row)
            if df.status == "copied" and h_fl is not None:
                missed = h_fl.missing - {ln for hunk in df.hunks for ln, _ in hunk.added_lines}
                if missed:
                    source_warnings.append(
                        f"{display_path}: this file is a copy of {old_key}. {len(missed)} missed line(s) copied without edits are "
                        "new to the totals but are not counted as changed lines. To count the whole file as new, "
                        "regenerate the patch with git diff -M instead of -C"
                    )

    # Check all remaining files NOT in diff (catches unchanged-code swaps even on empty diffs!)
    remaining_keys = sorted((base_files.keys() - handled_base_keys) | (head_files.keys() - handled_head_keys))
    in_both = [k for k in remaining_keys if k in base_files and k in head_files]
    withheld, mentioned = _possible_path_mismatches(unmatched_edits, in_both, bool(matched_diff_code_files or matched_binary))
    for key, edits in withheld.items():
        source_warnings.append(f"{key}: the patch edits {_some(edits)}, which may be this file under another path, so "
                               f"existing-line results for {key} are withheld. If it is the same file, {_PATH_REMEDY}.")
    for path, names in mentioned.items():
        source_warnings.append(f"{path}: this edited file is in neither report. If it is {_some(names)} under another path, "
                               f"the existing-line results for that file are wrong; {_PATH_REMEDY}.")
    for key in remaining_keys:
        in_b = key in base_files and key not in handled_base_keys
        in_h = key in head_files and key not in handled_head_keys
        b_fl = base_files[key] if in_b else None
        h_fl = head_files[key] if in_h else None
        status = "unchanged" if in_b and in_h else ("base-only" if in_b else "head-only")
        if key in withheld:
            status = "path-mismatch"
        row = _file_row(
            key, key if in_b else None, status, b_fl, h_fl, source_warnings, source_root_path,
            base_covered_count=base_cc.get(key) if in_b else None,
            head_covered_count=head_cc.get(key) if in_h else None, withheld=key in withheld,
        )
        if row is not None:
            file_rows.append(row)

    binary_in_both = [row["file"] for row in file_rows if row["status"] == "binary" and row["in_base"] and row["in_head"]]
    summary = _summarize_rows(file_rows, bool(withheld or binary_in_both))
    if any(row["status"] == "binary" and row["in_head"] for row in file_rows):
        # Some changed lines were never seen, so no percentage describes the change.
        summary["changed_line_coverage_pct"] = None
    disjoint_paths = bool(diff_code_files > 0 and matched_diff_code_files == 0 and not matched_binary)
    report = {
        "mode": "python-diff",
        "format": "coverage-py",
        "unit": UNITS["coverage-py"],
        "before": [x, n],
        "after": [y, m],
        "delta_pp": delta_pp,
        "scope_changed": _scope_changed(base_files, head_files, renamed_files),
        "excluded_before": eb,
        "excluded_after": ea,
        "source_aware": source_root_path is not None,
        "disjoint_paths": disjoint_paths,
        "summary": summary,
        "renamed_files": renamed_files,
        "unmatched_diff_files": unmatched_diff_files,
        "source_warnings": source_warnings,
        "files": file_rows,
    }
    if base.covered_counts or head.covered_counts:
        side_parts = []
        if base.covered_counts:
            side_parts.append(f"base ({len(base.covered_counts)} file(s))")
        if head.covered_counts:
            side_parts.append(f"head ({len(head.covered_counts)} file(s))")
        source_warnings.append(
            f"coverage.py < 7.13.1 reported non-statement lines inside executed_lines in {', '.join(side_parts)}; "
            "totals use summary.covered_lines. Ambiguous executed line identities are not credited in changed, existing or deleted line metrics; upgrade to coverage.py >= 7.13.1 and regenerate both reports."
        )
    if base.branch_data_present or head.branch_data_present:
        report["branch_data_ignored"] = True
    unmeasured = [k for k in sorted(base_files.keys() & head_files.keys())
                  if (base_files[k].executed or base_files[k].missing)
                  and not (head_files[k].executed or head_files[k].missing)]
    if unmeasured:
        report["unmeasured_in_head"] = unmeasured
    if withheld or binary_in_both:
        report["identity_withheld"] = sorted({*withheld, *binary_in_both})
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


def _measurement_text(report: dict) -> str:
    """Explain lines that moved the totals without any change to their source."""
    parts = []
    for key, label in (("no_longer_measured", "no longer measured"), ("newly_measured", "newly measured")):
        lines = [line for row in report["files"] for line in row.get(key, ())]
        if lines:
            counts = ", ".join(f"{count} {status}" for status in ("covered", "missed", "excluded")
                               if (count := sum(line["status"] == status for line in lines)))
            parts.append(f"{len(lines)} {label} ({counts})")
    if not parts:
        return ""
    advice = ("both runs used the same coverage.py version, configuration and Python options "
              "(-O removes assert statements); an edit inside a multi-line statement can also do this.")
    effect = "This moves the totals but is not by itself lost or gained coverage."
    if report["unmatched_diff_files"]:
        # The patch may have edited this very file under another path, which only shifts its lines.
        return (f"Lines that no matched patch entry changed: {', '.join(parts)}. {effect} First check the unmatched diff files: "
                "if one is the same file under another path, these lines may only have moved. Otherwise check that " + advice)
    return f"Lines the patch did not change: {', '.join(parts)}. {effect} Check that {advice}"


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


def _existing_counts(report: dict) -> Tuple[int, dict]:
    """Return the number of withheld files and the counts that hold for the other files."""
    held = len(report.get("identity_withheld", ()))
    if not held:
        return 0, report["summary"]
    return held, {key: sum(len(row[key]) for row in report["files"]) for key in _EXISTING_FIELDS}


def render_python_diff(report: dict) -> None:
    x, n = report["before"]
    y, m = report["after"]
    s = report["summary"]
    print(f"{_format_score((x, n))} -> {_format_score((y, m))} {report['unit']}  {report['delta_pp']:+.3f} pp")
    if report["excluded_before"] or report["excluded_after"]:
        print(f"Excluded lines: {report['excluded_before']} -> {report['excluded_after']}")
    if report.get("branch_data_ignored"):
        print("Note: branch data is present in these reports; v1 measures executable-line coverage only.")
    if report["disjoint_paths"]:
        print("Warning: diff paths do not match any file in the coverage reports; changed-line coverage is N/A (not 100%).")
    elif s["changed_unmapped"] > 0:
        print(
            f"Warning: {s['changed_unmapped']} changed line(s) are unmapped (no unambiguous statement identity); "
            "they are not counted as covered."
        )
    print(
        "Changed lines: "
        f"{s['changed_covered']} covered, {s['changed_missed']} missed, "
        f"{s['changed_excluded']} excluded, {s['changed_unmapped']} unmapped "
        f"({format_pct(s['changed_line_coverage_pct'])})"
    )
    held, e = _existing_counts(report)
    print(
        "Existing mapped lines: "
        + (f"withheld for {held} file(s) (see source warnings); all other files: " if held else "")
        + f"{e['existing_newly_covered']} newly covered, {e['existing_lost_coverage']} lost coverage, "
        f"{e['newly_excluded']} newly excluded, {e['no_longer_excluded']} no longer excluded"
    )
    print(
        "Deleted lines: "
        f"{s['deleted_covered']} covered, {s['deleted_missed']} missed, {s['deleted_excluded']} excluded"
    )
    if _measurement_text(report):
        print(_measurement_text(report))
    if report["renamed_files"]:
        print("Renamed files:")
        for item in report["renamed_files"]:
            print(f"  - {_printable(item['old_path'])} -> {_printable(item['new_path'])}")
    if report["unmatched_diff_files"]:
        print("Unmatched diff files:")
        for path in report["unmatched_diff_files"]:
            print(f"  - {_printable(path)}")
    for warn in report["source_warnings"]:
        print(f"Source warning: {_printable(warn)}")
    if report["files"]:
        print("\nBy file:")
    for row in report["files"]:
        tag = f"{row['old_path']} -> {row['file']}" if row["status"] == "renamed" and row["old_path"] else row["file"]
        print(f"  [{row['status']}] {_printable(tag)}  ({row['before'][0]}/{row['before'][1]} -> {row['after'][0]}/{row['after'][1]})")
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
        if row["no_longer_measured"]:
            print(f"    no longer measured: {_fmt_pair_list(row['no_longer_measured'])}")
        if row["newly_measured"]:
            print(f"    newly measured: {_fmt_pair_list(row['newly_measured'])}")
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
    held, e = _existing_counts(report)
    held_text = f"withheld for {held} file(s) (see source warnings); all other files: " if held else ""
    parts = [
        "<h1>CoverWhy · Source-Aware Python Coverage Diff</h1>",
        "<section>",
        '<div class="kpis">'
        f'<div class="kpi"><small>Baseline</small><strong>{_percent_text(100 * x / n, x in (0, n))}%</strong></div>'
        f'<div class="kpi"><small>Head</small><strong>{_percent_text(100 * y / m, y in (0, m))}%</strong></div>'
        f'<div class="kpi"><small>Delta</small><strong class="{cls}">{report["delta_pp"]:+.3f} pp</strong></div>'
        f'<div class="kpi"><small>Changed lines %</small><strong>{_html_escape(changed_pct_str)}</strong></div>'
        f'<div class="kpi"><small>Unmapped</small><strong>{s["changed_unmapped"]}</strong></div>'
        "</div>",
        f'<p class="verdict">Changed lines: {s["changed_covered"]} covered, {s["changed_missed"]} missed, '
        f'{s["changed_excluded"]} excluded, {s["changed_unmapped"]} unmapped · '
        f'Existing mapped: {held_text}{e["existing_newly_covered"]} newly covered, {e["existing_lost_coverage"]} lost · '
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
    if _measurement_text(report):
        parts.append(f'<p class="notice">{_html_escape(_measurement_text(report))}</p>')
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
            e_txt = ("withheld" if row["file"] in report.get("identity_withheld", ())
                     else f"+{len(row['existing_newly_covered'])}/-{len(row['existing_lost_coverage'])}")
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
