"""Explain coverage changes between two reports: Go, coverage.py JSON, LCOV or Cobertura XML."""
import argparse
import contextlib
import errno
import fnmatch
import html
import io
import json
import os
import re
import stat
import sys
from fractions import Fraction
from pathlib import Path
from xml.parsers import expat
from typing import Dict, NamedTuple, Tuple

__version__ = "1.0.0"

BLOCK = re.compile(r"(.+):([0-9]+)\.([0-9]+),([0-9]+)\.([0-9]+) ([0-9]+) ([0-9]+)")
NATIVE_SUFFIXES = {".out", ".cov", ".json"}
_FORMAT_SUFFIXES = {"lcov": {".info", ".lcov"}, "cobertura": {".xml"}}
PROFILE_SUFFIXES = {".out", ".cov", ".json", ".info", ".lcov", ".xml"}
FORMAT_CHOICES = ("auto", "go", "coverage-py", "lcov", "cobertura")
MAX_REPORT_BYTES = 32 * 1024 * 1024
# Go's own profile reader holds counts in 64-bit integers, which have at most 19 digits.
MAX_GO_COUNT_DIGITS = 19
MAX_GO_COUNT = 2**63 - 1
# Largest line or column number accepted in Go and coverage.py reports. Go holds them as
# uint32 (internal/coverage.CoverableUnit). Without a limit, chosen larger integers can
# share one hash value and make parsing take quadratic time.
MAX_POSITION = 2**32 - 1
UNITS = {
    "go": "statements",
    "coverage-py": "executable lines",
    "lcov": "lines",
    "cobertura": "lines",
}
LABELS = {
    "go": "Go coverprofile",
    "coverage-py": "Python coverage.py JSON",
    "lcov": "LCOV tracefile",
    "cobertura": "Cobertura XML",
}


class Profile(NamedTuple):
    files: Dict[str, Tuple[int, int]]
    format: str
    unit: str
    excluded: Dict[str, int]
    branch_data_present: bool = False
    notes: Tuple[str, ...] = ()
    # (file, reason) where line records are missing by the report's own summary.
    incomplete: Tuple[Tuple[str, str], ...] = ()


def _reject_duplicate_json_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def _reject_json_constant(token):
    raise ValueError(f"invalid JSON constant {token!r}; expected strict RFC 8259 JSON")


def _is_int(value):
    return type(value) is int


def _validate_line_list(raw, field, file_path, allow_zero=False):
    if not isinstance(raw, list):
        raise ValueError(f"{file_path!r}: {field} must be a list of positive integers")
    seen = set()
    for item in raw:
        if not _is_int(item) or item < (0 if allow_zero else 1):
            raise ValueError(f"{file_path!r}: {field} contains invalid line number {item!r}")
        if item > MAX_POSITION:
            raise ValueError(f"{file_path!r}: {field} contains a line number above the limit of {MAX_POSITION}")
        if item in seen:
            raise ValueError(f"{file_path!r}: {field} contains duplicate line number {item}")
        seen.add(item)
    # Line 0 is not a source line.
    seen.discard(0)
    return seen


def _check_summary_count(summary, field, expected, label):
    if field in summary:
        actual = summary[field]
        if not _is_int(actual) or actual != expected:
            raise ValueError(f"{label}: summary.{field} ({actual!r}) does not match line data ({expected})")


def _check_statement_percent(summary, covered, measured, label):
    # coverage.py's explicit line-only raw percentage is separate from its
    # blended percent_covered and rounded display strings. Never use it as a
    # denominator or override the reported line records.
    field = "percent_statements_covered"
    if field not in summary:
        return
    actual = summary[field]
    if type(actual) not in (int, float) or not 0 <= actual <= 100:
        raise ValueError(f"{label}: summary.{field} must be a finite number from 0 to 100")
    expected = (100.0 * covered) / measured if measured else 100.0
    # A raw producer float can differ slightly after serialization; this
    # absolute tolerance is in percentage points, not display rounding.
    if abs(actual - expected) > 1e-9:
        raise ValueError(f"{label}: summary.{field} disagrees with line data")


def parse(lines):
    """Parse a Go coverprofile and return {file: (covered_statements, total_statements)}."""
    lines = iter(lines)
    if next(lines, "").strip() not in {"mode: set", "mode: count", "mode: atomic"}:
        raise ValueError("missing or invalid profile mode")
    match_fn = BLOCK.fullmatch
    by_file = {}
    for number, line in enumerate(lines, 2):
        match = match_fn(line.rstrip("\r\n"))
        if not match:
            raise ValueError(f"invalid block on line {number}")
        name, a_s, b_s, c_s, d_s, size_s, hits_s = match.groups()
        if len(size_s) > MAX_GO_COUNT_DIGITS or len(hits_s) > MAX_GO_COUNT_DIGITS:
            raise ValueError(f"statement or hit count on line {number} has more than "
                             f"{MAX_GO_COUNT_DIGITS} digits; Go cannot produce it")
        a, b, c, d, size, hits = int(a_s), int(b_s), int(c_s), int(d_s), int(size_s), int(hits_s)
        if size > MAX_GO_COUNT or hits > MAX_GO_COUNT:
            raise ValueError(f"statement or hit count on line {number} exceeds signed 64-bit range")
        if a < 1 or b < 1 or c < 1 or d < 1 or (a, b) > (c, d) or not name.isprintable():
            raise ValueError(f"invalid location on line {number}")
        blocks = by_file.get(name)
        if blocks is None:
            blocks = {}
            by_file[name] = blocks
        if a < 65536 and b < 65536 and c < 65536 and d < 65536:
            key = (a << 48) | (b << 32) | (c << 16) | d
        else:
            if a > MAX_POSITION or b > MAX_POSITION or c > MAX_POSITION or d > MAX_POSITION:
                raise ValueError(f"line {number} has a line or column number above the limit of {MAX_POSITION}")
            key = (a, b, c, d)
        seen = 1 if hits > 0 else 0
        packed = (size << 1) | seen
        old = blocks.get(key)
        if old is None:
            blocks[key] = packed
        else:
            if (old >> 1) != size:
                raise ValueError(f"conflicting statement counts on line {number}")
            if seen and not (old & 1):
                blocks[key] = packed
    files = {}
    for name, blocks in by_file.items():
        covered = total = 0
        for val in blocks.values():
            size = val >> 1
            total += size
            if val & 1:
                covered += size
        files[name] = (covered, total)
    if not any(n for _, n in files.values()):
        raise ValueError("no measurable statements")
    return files


def parse_go(lines):
    """Parse a Go coverprofile into a format-tagged Profile."""
    return Profile(files=parse(lines), format="go", unit=UNITS["go"], excluded={}, branch_data_present=False)


def parse_coverage_py_json(text):
    """Parse a Python coverage.py JSON report (executable-line coverage only)."""
    return _parse_python_data(_decode_json(text))


def _decode_json(text):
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
    except RecursionError as error:
        raise ValueError("JSON report is nested too deeply") from error
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})") from exc
    return data


_COVERAGE_PY_VER_RE = re.compile(
    r"^(\d+)\.(\d+)(?:\.(\d+))?((?:a|b|rc|\.dev)\d*)?(?:\.[a-zA-Z0-9]+|\+[a-zA-Z0-9._-]+)?$"
)


def _is_legacy_coverage_py_version(meta):
    """Return True iff meta.version parses as coverage.py < 7.13.1 (pre coveragepy#2105)."""
    ver = meta.get("version")
    if not isinstance(ver, str):
        return False
    match = _COVERAGE_PY_VER_RE.fullmatch(ver.strip())
    if not match:
        return False
    major, minor, patch_s, pre = match.groups()
    triple = (int(major), int(minor), int(patch_s or 0))
    return triple < (7, 13, 1) or (triple == (7, 13, 1) and bool(pre))


def _resolve_coverage_py_entry(file_path, entry, legacy):
    if not isinstance(file_path, str) or not file_path or not file_path.isprintable():
        raise ValueError(f"invalid file path {file_path!r} in coverage.py JSON")
    if not isinstance(entry, dict):
        raise ValueError(f"{file_path!r}: file entry must be an object")
    if "executed_lines" not in entry or "missing_lines" not in entry:
        raise ValueError(f"{file_path!r}: missing 'executed_lines' or 'missing_lines'")
    # coverage.py < 7.13.1 on Python 3.11+ writes "executed_lines": [0] for an empty or
    # comment-only module. Line 0 is dropped there; every other list and version rejects it.
    exec_lines = _validate_line_list(entry["executed_lines"], "executed_lines", file_path, allow_zero=legacy)
    miss_lines = _validate_line_list(entry["missing_lines"], "missing_lines", file_path)
    overlap = exec_lines & miss_lines
    if overlap:
        sample = min(overlap)
        raise ValueError(f"{file_path!r}: line {sample} appears in both executed_lines and missing_lines")

    has_excl = "excluded_lines" in entry
    excl_lines = set()
    if has_excl:
        excl_lines = _validate_line_list(entry["excluded_lines"], "excluded_lines", file_path)
        if excl_lines & miss_lines:
            sample = min(excl_lines & miss_lines)
            raise ValueError(f"{file_path!r}: line {sample} appears in both missing_lines and excluded_lines")
        if not legacy and (excl_lines & exec_lines):
            sample = min(excl_lines & exec_lines)
            raise ValueError(f"{file_path!r}: line {sample} appears in both executed_lines and excluded_lines")

    # coverage.py < 7.13.1 (fixed in coveragepy#2105) did not intersect analysis.executed
    # with statements before writing JSON; excluded lines and non-statement lines (e.g.
    # module docstrings or PEP 649 annotations) could appear in executed_lines while
    # summary.covered_lines reflected len(statements & executed).
    eff_exec = exec_lines - excl_lines if legacy else exec_lines
    miss = len(miss_lines)
    excl_count = len(excl_lines)
    summary = entry.get("summary")
    if summary is not None and not isinstance(summary, dict):
        raise ValueError(f"{file_path!r}: summary must be an object")

    if legacy and summary is not None and "covered_lines" in summary:
        raw_cov = summary["covered_lines"]
        if not _is_int(raw_cov) or raw_cov < 0 or raw_cov > len(eff_exec):
            raise ValueError(
                f"{file_path!r}: summary.covered_lines ({raw_cov!r}) does not match line data (0..{len(eff_exec)})"
            )
        cov = raw_cov
    else:
        cov = len(eff_exec)
    tot = cov + miss

    if summary is not None:
        if not legacy:
            _check_summary_count(summary, "covered_lines", cov, repr(file_path))
        _check_summary_count(summary, "num_statements", tot, repr(file_path))
        _check_summary_count(summary, "missing_lines", miss, repr(file_path))
        _check_statement_percent(summary, cov, tot, repr(file_path))
        if has_excl:
            _check_summary_count(summary, "excluded_lines", excl_count, repr(file_path))

    return eff_exec, miss_lines, excl_lines, has_excl, cov, miss, tot, excl_count


def _unsupported_coverage_json_hint(data):
    """Recognize unsupported coverage reports, without accepting their metrics."""
    if data.get("type") == "llvm.coverage.json.export" and isinstance(data.get("data"), list):
        return ("this looks like LLVM coverage JSON (not supported); "
                "export LCOV using llvm-cov export --format=lcov with the same binary and profile")
    # Coverlet JSON is modules -> source documents -> classes -> methods. Require
    # a real method-shaped leaf and an assembly filename, not just a generic
    # Lines field or a coverage.json filename. Empty/ambiguous objects are not named.
    for module_name, documents in data.items():
        if not module_name.lower().endswith((".dll", ".exe")) or not isinstance(documents, dict):
            continue
        for classes in documents.values():
            if not isinstance(classes, dict):
                continue
            for methods in classes.values():
                if not isinstance(methods, dict):
                    continue
                if any(isinstance(method, dict) and isinstance(method.get("Lines"), dict)
                       and isinstance(method.get("Branches"), list) for method in methods.values()):
                    return ("this looks like Coverlet JSON (not supported); "
                            "configure Coverlet to emit Cobertura XML or LCOV and compare those reports")
    return None


def _other_json_hint(data):
    """Name another tool's JSON report, only where its structure is unmistakable."""
    entries = list(data.values())
    if entries and all(isinstance(e, dict) for e in entries):
        if all("statementMap" in e and "s" in e for e in entries):
            return ("this is an Istanbul coverage-final.json (Jest, Vitest, nyc); "
                    "use the tool's lcov or cobertura reporter and compare those reports")
        if all(isinstance(e.get("coverage"), dict) and "timestamp" in e for e in entries):
            return ("this is a SimpleCov .resultset.json; "
                    "use an LCOV or Cobertura formatter for SimpleCov and compare those reports")
    total = data.get("total")
    if isinstance(total, dict) and isinstance(total.get("lines"), dict) and "pct" in total["lines"]:
        return ("this is an Istanbul coverage-summary.json, which holds totals only; "
                "use the tool's lcov or cobertura reporter and compare those reports")
    return None


def _parse_python_data(data):
    if not isinstance(data, dict):
        raise ValueError("coverage.py JSON root must be an object")

    meta = data.get("meta")
    if not isinstance(meta, dict):
        unsupported = _unsupported_coverage_json_hint(data)
        if unsupported:
            raise ValueError(unsupported)
        hint = _other_json_hint(data)
        raise ValueError("missing or invalid 'meta' object in coverage.py JSON" + (f": {hint}" if hint else ""))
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

    files = {}
    excluded_map = {}
    all_have_excluded = True
    total_covered = 0
    total_statements = 0
    total_missing = 0
    total_excluded = 0

    for file_path, entry in raw_files.items():
        _eff, _miss_set, _excl_set, has_excl, cov, miss, tot, excl_count = _resolve_coverage_py_entry(
            file_path, entry, legacy
        )
        if not has_excl:
            all_have_excluded = False
        files[file_path] = (cov, tot)
        excluded_map[file_path] = excl_count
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
        _check_statement_percent(raw_totals, total_covered, total_statements, "totals")
        if all_have_excluded:
            _check_summary_count(raw_totals, "excluded_lines", total_excluded, "totals")

    if total_statements <= 0:
        raise ValueError("no measurable executable lines")

    return Profile(
        files=files,
        format="coverage-py",
        unit=UNITS["coverage-py"],
        excluded=excluded_map,
        branch_data_present=branch_data_present,
    )


def _is_lcov_start(text):
    """LCOV allows blank and '#' lines anywhere; the first other line decides."""
    position = 0
    while position < len(text):
        end = text.find("\n", position)
        end = len(text) if end < 0 else end
        # Slice a bounded piece: only the start of a line matters.
        line = text[position:min(end, position + 256)].strip("\ufeff \t\r\f\v")
        if line and not line.startswith("#"):
            return line.startswith(("TN:", "SF:"))
        if not line and end - position > 256 and text[position:end].strip():
            return False
        position = end + 1
    return False


def detect_format(text, path=None):
    stripped = text.lstrip("\ufeff")
    first_nonempty = stripped.lstrip()
    if not first_nonempty:
        if path is not None and Path(path).suffix.lower() in {".out", ".cov"}:
            raise ValueError("missing or invalid profile mode: the file is empty; check that the test run wrote it")
        raise ValueError("empty coverage profile")
    if first_nonempty.startswith("{"):
        return "coverage-py"
    if first_nonempty.startswith("<"):
        return "cobertura"
    if first_nonempty.startswith("mode:"):
        # Only the first line can declare Go's mode. Match the same line
        # boundaries as str.splitlines() without allocating all report rows.
        end = re.search(r"[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]", stripped)
        first_line = (stripped[:end.start()] if end else stripped).strip()
        if first_line in {"mode: set", "mode: count", "mode: atomic"}:
            return "go"
    if _is_lcov_start(stripped):
        return "lcov"
    if path is not None and Path(path).suffix.lower() in {".out", ".cov"}:
        return "go"
    raise ValueError(
        "unrecognized coverage format; expected Go coverprofile (mode: set|count|atomic), "
        "Python coverage.py JSON, LCOV tracefile or Cobertura XML"
    )


def _nuget_input_kind(path, content):
    """Recognize likely NuGet filenames/syntax for recovery messages only.

    Called on rejected inputs, not to accept, parse, or infer dependencies.
    Do not guess from arbitrary XML/JSON or report any package identifiers.
    """
    if path is None:
        return None
    name = Path(path).name.lower()
    if name not in ("packages.config", "packages.lock.json") and not name.endswith((".csproj", ".nuspec")):
        return None
    prefix = content[:4096]
    if isinstance(prefix, bytes):
        encoding = "utf-16" if prefix.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        prefix = prefix.decode(encoding, errors="ignore")
    prefix = prefix.lstrip("\ufeff \t\r\n")
    if name == "packages.lock.json":
        if prefix.startswith("{") and re.search(r'"version"\s*:', prefix) and re.search(r'"dependencies"\s*:', prefix):
            return "NuGet packages.lock.json"
        return None
    if prefix.startswith("<?xml"):
        end = prefix.find("?>")
        if end == -1:
            return None
        prefix = prefix[end + 2:].lstrip()
    while prefix.startswith("<!--"):
        end = prefix.find("-->")
        if end == -1:
            return None
        prefix = prefix[end + 3:].lstrip()
    root = re.match(r"<(packages|Project|package)(?=[\s/>])", prefix)
    if not root:
        return None
    if name == "packages.config" and root[1] == "packages":
        return "NuGet packages.config"
    if name.endswith(".csproj") and root[1] == "Project":
        return ".NET project (.csproj)"
    if name.endswith(".nuspec") and root[1] == "package":
        return "NuGet .nuspec"
    return None


def _nuget_package_guidance(kind):
    if kind == "NuGet packages.config":
        return ("For legacy projects, inspect installed packages with Get-Package in the Visual Studio "
                "NuGet Package Manager Console.")
    if kind == "NuGet .nuspec":
        return "Inspect the NuGet package's metadata and declared dependencies; a .nuspec is not a resolved inventory."
    return ("For an already-restored PackageReference project, use dotnet package list --include-transitive "
            "--no-restore (.NET 10+) or dotnet list package --include-transitive (earlier .NET SDKs) "
            "to inspect resolved packages; for legacy projects use NuGet's installed-package list.")


def _nuget_coverage_guidance(kind):
    return (f"This looks like {kind}, not a coverage report. NuGet package inputs are unsupported; "
            "export a saved Cobertura coverage report from your .NET test runner. " + _nuget_package_guidance(kind))


def parse_profile(text, fmt="auto", path=None, *, check_lcov_source_versions=False):
    if fmt not in FORMAT_CHOICES:
        raise ValueError(f"unsupported format {fmt!r}; expected one of {', '.join(FORMAT_CHOICES)}")
    chosen = detect_format(text, path=path) if fmt == "auto" else fmt
    if chosen == "coverage-py":
        try:
            return parse_coverage_py_json(text)
        except ValueError:
            kind = _nuget_input_kind(path, text)
            if kind is None:
                raise
            raise ValueError(_nuget_coverage_guidance(kind)) from None
    if chosen == "lcov":
        import lcov

        return lcov.parse_lcov(text, check_source_versions=check_lcov_source_versions)
    if chosen == "cobertura":
        import cobertura

        try:
            return cobertura.parse_cobertura(text.encode("utf-8"))
        except ValueError:
            kind = _nuget_input_kind(path, text)
            if kind is None:
                raise
            raise ValueError(_nuget_coverage_guidance(kind)) from None
    stripped = text.lstrip("\ufeff")
    return parse_go(stripped.splitlines())


def _read_cobertura(target, path=None):
    import cobertura

    with target.open("rb") as binary:
        data = binary.read(MAX_REPORT_BYTES + 1)
    try:
        return cobertura.parse_cobertura(data)
    except ValueError:
        kind = _nuget_input_kind(path, data)
        if kind is None or len(data) > MAX_REPORT_BYTES:
            raise
        raise ValueError(_nuget_coverage_guidance(kind)) from None


def _starts_as_xml(target):
    with target.open("rb") as binary:
        return binary.read(512).lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<")


def _read_bounded_text(target):
    with target.open("rb") as binary:
        data = binary.read(MAX_REPORT_BYTES + 1)
    if len(data) > MAX_REPORT_BYTES:
        raise ValueError(f"report exceeds {MAX_REPORT_BYTES} bytes")
    return data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


class _Replay(io.RawIOBase):
    """Reads of a pipe, keeping what was read so that a later open starts at the beginning."""

    def __init__(self, source, kept):
        self.source = source
        self.kept = kept
        self.position = 0

    def readable(self):
        return True

    def readinto(self, buffer):
        if self.position == len(self.kept):
            self.kept += self.source.read1(len(buffer))
        chunk = self.kept[self.position:self.position + len(buffer)]
        buffer[:len(chunk)] = chunk
        self.position += len(chunk)
        return len(chunk)


class _Pipe:
    """The parts of Path that read_profile uses, for input that can only be read once.

    Nothing is read before it is asked for, so the size limits stay those of a file.
    """

    def __init__(self, path, source):
        self.suffix = path.suffix
        self.source = source
        self.kept = bytearray()

    def open(self, mode="r", encoding=None):
        stream = io.BufferedReader(_Replay(self.source, self.kept))
        return stream if "b" in mode else io.TextIOWrapper(stream, encoding=encoding)

    def read_text(self, encoding):
        with self.open(encoding=encoding) as stream:
            return stream.read()


def _check_utf16(target, fmt):
    """Only the XML parser reads UTF-16; name the encoding instead of failing inside a parser."""
    with target.open("rb") as binary:
        data = binary.read(512)
    if fmt == "cobertura" or data[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        return
    if fmt == "auto" and data.decode("utf-16", "ignore").lstrip().startswith("<"):
        return
    raise ValueError("report is UTF-16 encoded; save it as UTF-8 and run again")


def read_profile(path, fmt="auto", *, check_lcov_source_versions=False):
    if fmt not in FORMAT_CHOICES:
        raise ValueError(f"unsupported format {fmt!r}; expected one of {', '.join(FORMAT_CHOICES)}")
    target = Path(path)
    try:
        # A pipe or device (/dev/stdin, <(...)) cannot be opened again from the start.
        if target.exists() and not target.is_file() and not target.is_dir():
            with target.open("rb") as source:
                return _read_report(_Pipe(target, source), fmt, path, check_lcov_source_versions=check_lcov_source_versions)
        return _read_report(target, fmt, path, check_lcov_source_versions=check_lcov_source_versions)
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


def _read_report(target, fmt, path, *, check_lcov_source_versions=False):
    with target.open("rb") as binary:
        if binary.read(16) == b"SQLite format 3\x00":
            raise ValueError("this is a database file, such as coverage.py's .coverage data file, not a report; "
                             "run `coverage json` and compare the JSON files")
    _check_utf16(target, fmt)
    if fmt == "go":
        with target.open(encoding="utf-8-sig") as stream:
            return parse_go(stream)
    if fmt == "auto":
        with target.open("rb") as binary:
            bom = binary.read(2)
        if bom in (b"\xff\xfe", b"\xfe\xff") or _starts_as_xml(target):
            return _read_cobertura(target, path)
        with target.open(encoding="utf-8-sig") as stream:
            first_line = stream.readline()
            if first_line.strip() in {"mode: set", "mode: count", "mode: atomic"}:
                def _iter_lines():
                    yield first_line
                    yield from stream
                return parse_go(_iter_lines())
    with target.open("rb") as binary:
        head = binary.read(512).lstrip(b"\xef\xbb\xbf \t\r\n")
    lcov_like = head.startswith((b"TN:", b"SF:", b"#")) or target.suffix.lower() in (".info", ".lcov")
    if fmt == "cobertura" or (fmt == "auto" and head.startswith(b"<")):
        return _read_cobertura(target, path)
    if fmt == "lcov" or (fmt == "auto" and lcov_like):
        text = _read_bounded_text(target)
    else:
        text = target.read_text(encoding="utf-8-sig")
    return parse_profile(text, fmt=fmt, path=path, check_lcov_source_versions=check_lcov_source_versions)


def read(path):
    """Read a Go coverprofile and return {file: (covered_statements, total_statements)}."""
    try:
        with Path(path).open(encoding="utf-8-sig") as stream:
            return parse(stream)
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


def _as_profile(obj, default_format="go"):
    if isinstance(obj, Profile):
        return obj
    return Profile(files=obj, format=default_format, unit=UNITS[default_format], excluded={}, branch_data_present=False)


def _check_compatible_profiles(base_profile, head_profile):
    if base_profile.format != head_profile.format or base_profile.unit != head_profile.unit:
        raise ValueError(
            f"incompatible coverage metrics: cannot compare "
            f"{LABELS[base_profile.format]} ({base_profile.unit}) with "
            f"{LABELS[head_profile.format]} ({head_profile.unit})"
        )


def totals(files, unit="statements"):
    if not files:
        raise ValueError(f"no measurable {unit}")
    covered = sum(c for c, _ in files.values())
    total = sum(n for _, n in files.values())
    if total <= 0:
        raise ValueError(f"no measurable {unit}")
    return covered, total


def _normalize_paths(files, side, excluded=None):
    normalized = {}
    original_names = {}
    norm_excluded = {} if excluded is not None else None
    for name, counts in files.items():
        path = name.replace(chr(92), "/")
        if path in normalized:
            raise ValueError(
                f"{side} profile separator normalization collision: "
                f"{original_names[path]!r} and {name!r} both map to {path!r}"
            )
        normalized[path] = counts
        original_names[path] = name
        if norm_excluded is not None:
            norm_excluded[path] = excluded.get(name, 0)
    if excluded is not None:
        return normalized, norm_excluded
    return normalized


def package_of(path):
    normalized = path.replace(chr(92), "/")
    if "/" not in normalized:
        return "."
    return normalized.rsplit("/", 1)[0] or "/"


def _compile_globs(patterns):
    """Compile each glob once, matching as fnmatch.fnmatchcase does.

    fnmatch keeps only 256 compiled patterns before Python 3.11, so longer
    --exclude lists would be recompiled for every file.
    """
    return [(re.compile(fnmatch.translate(p)).match,
             re.compile(fnmatch.translate(p.replace(chr(92), "/"))).match) for p in patterns]


def _matches_any(name, compiled):
    normalized = name.replace(chr(92), "/")
    return any(match(name) or match_normalized(normalized) for match, match_normalized in compiled)


def filter_files(files, exclude=(), unit="statements"):
    patterns = [p for p in exclude if p]
    if not patterns:
        return dict(files)
    compiled = _compile_globs(patterns)
    kept = {name: counts for name, counts in files.items() if not _matches_any(name, compiled)}
    if not kept:
        raise ValueError(f"no measurable {unit} after exclusions")
    return kept


def _prepare_profile(profile, side, *, normalize_separators=False, exclude=()):
    files = profile.files
    excluded = dict(profile.excluded)
    if normalize_separators:
        files, excluded = _normalize_paths(files, side, excluded=excluded)
    if exclude:
        files = filter_files(files, exclude, unit=profile.unit)
        excluded = {name: excluded.get(name, 0) for name in files}
    cov, tot = totals(files, unit=profile.unit)
    return files, excluded, (cov, tot)


# Virtual component selectors are intentionally literal prefixes, not globs
# or upload labels. Limit work and output independently of ordinary reports.
_MAX_COMPONENT_SELECTORS = 64
_MAX_COMPONENTS = 32
_MAX_COMPONENT_FILES = 100_000
_COMPONENT_NAME = re.compile(r"[A-Za-z0-9_.-]{1,45}")


def _component_path(raw, separators, *, selector=False):
    from coverwhy_line_diff import _path

    if separators:
        raw = raw.replace("\\", "/")
    if selector:
        raw = raw.rstrip("/")
        if not 0 < len(raw) <= 512 or any(char in raw for char in "*?[]"):
            raise ValueError("component prefix must be a literal path of 1–512 characters, not a glob")
    key = _path(raw, False)
    if "\\" in key or re.match(r"^[A-Za-z]:(?!/)", key):
        raise ValueError("component path is not a canonical slash-separated identity")
    return key


def _component_specs(values, separators):
    if len(values) > _MAX_COMPONENT_SELECTORS:
        raise ValueError("at most 64 component path selectors are supported")
    groups = {}
    for value in values:
        name, delimiter, raw = value.partition("=")
        if not delimiter or not _COMPONENT_NAME.fullmatch(name):
            raise ValueError("--component expects NAME=PREFIX; name uses 1–45 ASCII letters, digits, dots, hyphens or underscores")
        prefix = _component_path(raw, separators, selector=True)
        prefixes = groups.setdefault(name, set())
        if prefix in prefixes:
            raise ValueError("duplicate component path selector")
        prefixes.add(prefix)
    if len(groups) > _MAX_COMPONENTS:
        raise ValueError("at most 32 named components are supported")
    return {name: sorted(prefixes) for name, prefixes in sorted(groups.items())}


def _component_prepare(profile, side, *, normalize_separators, exclude):
    files, excluded, _ = _prepare_profile(profile, side, normalize_separators=normalize_separators, exclude=exclude)
    if len(files) > _MAX_COMPONENT_FILES:
        raise ValueError("component view supports at most 100000 reported files per side")
    mapped, mapped_excluded, aliases = {}, {}, set()
    unresolved = 0
    for raw, counts in files.items():
        try:
            path = _component_path(raw, normalize_separators)
        except ValueError:
            unresolved += 1
            continue
        if path in aliases:
            unresolved += 1
        elif path in mapped:
            # Never sum two reports' spellings of the same apparent file.
            # Withhold both identities; unknown scope is propagated globally.
            aliases.add(path)
            del mapped[path], mapped_excluded[path]
            unresolved += 2
        else:
            mapped[path] = counts
            mapped_excluded[path] = excluded.get(raw, 0)
    return {"files": mapped, "excluded": mapped_excluded, "membership": {},
            "unresolved_files": unresolved, "parser_uncertain": bool(profile.notes or profile.incomplete)}


def _component_select(state, prefixes):
    matched, present, measured = set(), set(), set()
    covered = total = 0
    for path, (c, n) in state["files"].items():
        selectors = [prefix for prefix in prefixes if path == prefix or path.startswith(prefix + "/")]
        if not selectors:
            continue
        matched.add(path)
        present.update(selectors)
        if n:
            measured.update(selectors)
        covered += c
        total += n
        membership = state["membership"]
        membership[path] = membership.get(path, 0) + 1
    return matched, {"matched_files": len(matched), "observed_covered": covered if matched else None,
                     "observed_measured": total if matched else None, "coverage_percent": None,
                     "unmatched_prefixes": sorted(set(prefixes) - present),
                     "unmeasured_prefixes": sorted(present - measured)}


def _component_evidence(groups, head, base=None, *, normalize_separators=False, exclude=()):
    """Explain named, overlapping report subsets without inventing totals or mappings."""
    profiles = {"head": head} if base is None else {"base": base, "head": head}
    states = {side: _component_prepare(profile, side, normalize_separators=normalize_separators, exclude=exclude)
              for side, profile in profiles.items()}
    components = []
    for name, prefixes in groups.items():
        row = {"name": name, "prefixes": prefixes, "reasons": [], "delta_pp": None}
        selected = {}
        for side, state in states.items():
            selected[side], observed = _component_select(state, prefixes)
            row[side] = observed
            if state["unresolved_files"]:
                row["reasons"].append(f"{side} contains unresolved or aliased report paths")
            if state["parser_uncertain"]:
                row["reasons"].append(f"{side} report has incomplete or inconsistent producer evidence")
            if observed["unmatched_prefixes"]:
                row["reasons"].append(f"{side} has component prefixes with no reported files")
            if observed["unmeasured_prefixes"]:
                row["reasons"].append(f"{side} has component prefixes with no measured coverage")
        if base is not None:
            base_only = selected["base"] - selected["head"]
            head_only = selected["head"] - selected["base"]
            row["base_only_file_count"] = len(base_only)
            row["head_only_file_count"] = len(head_only)
            row["base_only_file_sample"] = sorted(base_only)[:10]
            row["head_only_file_sample"] = sorted(head_only)[:10]
            if base_only or head_only:
                row["reasons"].append("reported component file scope differs between the reports")
            b, h = states["base"], states["head"]
            changed_counts = sum(b["files"][path][1] != h["files"][path][1]
                                 or b["excluded"][path] != h["excluded"][path]
                                 for path in selected["base"] & selected["head"])
            row["changed_file_measurement_count"] = changed_counts
            if changed_counts:
                row["reasons"].append("one or more common files have different measured or excluded counts")
        if row["reasons"]:
            row["status"] = "inconclusive"
        else:
            # Scores concern the reported literals only. Equal reported file
            # and measurement counts are not proof of equal source lines.
            row["status"] = "reported" if base is None else "matching_reported_scope"
            for side in states:
                item = row[side]
                c, n = item["observed_covered"], item["observed_measured"]
                item["coverage_percent"] = _percent_text(float(100 * Fraction(c, n)), c in (0, n))
            if base is not None:
                b, h = row["base"], row["head"]
                row["delta_pp"] = float(100 * (Fraction(h["observed_covered"], h["observed_measured"])
                                                - Fraction(b["observed_covered"], b["observed_measured"])))
        components.append(row)
    membership = {}
    for side, state in states.items():
        memberships = state["membership"]
        membership[side] = {"mapped_files": len(state["files"]), "unresolved_files": state["unresolved_files"],
                            "overlapping_mapped_files": sum(value > 1 for value in memberships.values()),
                            "unassigned_mapped_files": len(state["files"]) - len(memberships)}
    return {"schema_version": 1, "format": head.format, "unit": head.unit,
            "status": "inconclusive" if any(row["reasons"] for row in components) else "reported",
            "components": components, "membership": membership,
            "limitations": ["Components are overlapping virtual report-path subsets; their counts are not additive.",
                            "Only observed report identities are counted; files absent from both reports cannot be detected.",
                            "Matching file and measurement counts do not prove identical line identities, source revisions or complete CI execution."]}


def _path_notes(base_files, head_files):
    """Say why names may not pair. Files are never matched or renamed here."""
    import lcov

    notes = []
    style = lcov.path_style_note(base_files, head_files)
    if style:
        notes.append(style)
    # Only unmatched names, compared exactly after \ -> /. With --normalize-separators none are left.
    base_only = {name.replace("\\", "/") for name in base_files.keys() - head_files.keys()}
    head_only = {name.replace("\\", "/") for name in head_files.keys() - base_files.keys()}
    count = len(base_only & head_only)
    if count:
        subject = "1 file path differs" if count == 1 else f"{count} file paths differ"
        notes.append(f"{subject} only in \\ and / between the reports, so files are counted as removed and added. "
                     "If they are the same files, compare again with --normalize-separators.")
    return notes


def _incomplete_reasons(profile, files):
    """Reasons for the files that are still part of the comparison."""
    reasons = (reason for name, reason in profile.incomplete
               if name in files or name.replace("\\", "/") in files)
    # One reason can cover many files; say it once.
    return list(dict.fromkeys(reasons))[:5]


def aggregate_packages(files):
    packages = {}
    for name, (covered, total) in files.items():
        pkg = package_of(name)
        old_cov, old_tot = packages.get(pkg, (0, 0))
        packages[pkg] = old_cov + covered, old_tot + total
    return packages


def _aggregate_excluded(excluded):
    packages = {}
    for name, count in excluded.items():
        pkg = package_of(name)
        packages[pkg] = packages.get(pkg, 0) + count
    return packages


def _diff_entries(base, head, rate, total_head, key_name, base_excl=None, head_excl=None):
    rows = []
    # The base rate is a Fraction common to all entries. Compute the exact
    # integer ratio directly, then convert once to the reported float.
    # Sorting only the changed rows avoids ordering the full file inventory
    # on comparisons where most files remain unchanged.
    rate_num, rate_den = rate.numerator, rate.denominator
    impact_den = rate_den * total_head
    for name in base.keys() | head.keys():
        a, b = base.get(name, (0, 0))
        c, d = head.get(name, (0, 0))
        eb = base_excl.get(name, 0) if base_excl is not None else 0
        eh = head_excl.get(name, 0) if head_excl is not None else 0
        status = "head-only" if name not in base else "base-only" if name not in head else "both"
        if status == "both" and (a, b) == (c, d) and eb == eh:
            continue
        impact = 100 * ((c - a) * rate_den - rate_num * (d - b)) / impact_den
        row = {
            key_name: name,
            "scope": status,
            "before": [a, b],
            "after": [c, d],
            "impact_pp": float(impact),
        }
        if base_excl is not None and head_excl is not None:
            row["excluded_before"] = eb
            row["excluded_after"] = eh
        rows.append(row)
    rows.sort(key=lambda row: (-abs(row["impact_pp"]), row[key_name]))
    return rows


class _CoberturaFileCounts(dict):
    """Ordinary file-count mapping with in-memory producer scope metadata.

    Keep the public seven-member Profile tuple unchanged. Metadata is not a
    mapping key, not a counted file, and does not alter mapping equality.
    """
    __slots__ = ("_relative_root",)

    def __init__(self, files=(), relative_root=""):
        super().__init__(files)
        self._relative_root = relative_root

    @property
    def relative_root(self):
        return self._relative_root

    def copy(self):
        return type(self)(self, self.relative_root)


def _relative_cobertura_label(value):
    """Conservative lexical label; never resolve a source root on this machine."""
    if (not value or value != value.strip() or not value.isprintable()
            or ":" in value):
        return ""
    value = value.replace("\\", "/")
    if value.startswith("/") or ".." in value.split("/"):
        return ""
    return "/".join(part for part in value.split("/") if part not in ("", ".")) or "."


_COBERTURA_ROOT_CONFLICT = (
    "Cobertura reports name different relative source roots but share relative filenames. "
    "Those labels cannot establish the same files; use matching roots or project-relative "
    "coverage JSON/LCOV before interpreting the comparison or applying coverage thresholds."
)


def compare(base, head, *, normalize_separators=False, exclude=(), by_package=False):
    """Compare two Go file dicts or two compatible Profile objects."""
    base_p = _as_profile(base)
    head_p = _as_profile(head)
    _check_compatible_profiles(base_p, head_p)

    base_files, base_excl, (x, n) = _prepare_profile(
        base_p, "base", normalize_separators=normalize_separators, exclude=exclude
    )
    head_files, head_excl, (y, m) = _prepare_profile(
        head_p, "head", normalize_separators=normalize_separators, exclude=exclude
    )
    rate = Fraction(x, n)
    include_excl = base_p.format == "coverage-py"
    rows = _diff_entries(
        base_files, head_files, rate, m, "file",
        base_excl=base_excl if include_excl else None,
        head_excl=head_excl if include_excl else None,
    )
    report = {
        "before": [x, n],
        "after": [y, m],
        "delta_pp": float(100 * (Fraction(y, m) - rate)),
        "scope_changed": base_files.keys() != head_files.keys(),
        "files": rows,
    }
    if base_p.format != "go":
        report["format"] = base_p.format
        report["unit"] = base_p.unit
        if include_excl:
            report["excluded_before"] = sum(base_excl.values())
            report["excluded_after"] = sum(head_excl.values())
        if base_p.branch_data_present or head_p.branch_data_present:
            report["branch_data_ignored"] = True
    notes = [f"base: {n}" for n in base_p.notes] + [f"head: {n}" for n in head_p.notes]
    notes += _path_notes(base_files, head_files)
    base_root = base_p.files.relative_root if isinstance(base_p.files, _CoberturaFileCounts) else ""
    head_root = head_p.files.relative_root if isinstance(head_p.files, _CoberturaFileCounts) else ""
    root_conflict = bool(
        base_p.format == "cobertura"
        and base_root and head_root and base_root != head_root
        and any(_relative_cobertura_label(name) for name in base_files.keys() & head_files.keys())
    )
    if root_conflict:
        # Preserve the report's literal names and observed counts. A shared label
        # under two distinct declared relative roots is not evidence of the
        # same project file (even if a producer already includes the prefix).
        report["scope_changed"] = True
        notes.append(_COBERTURA_ROOT_CONFLICT)
    if base_p.format == "cobertura" and base_files.keys().isdisjoint(head_files):
        # A different source root can change every reported name in a multi-project run.
        # Use the full post-filter file sets, not the changed rows (which omit identical files).
        notes.append("No file paths match between these Cobertura reports. Check that both runs included "
                     "the same projects and used the same source roots before interpreting files as added "
                     "or missing. CoverWhy does not match paths by suffix.")
    if notes:
        report["notes"] = notes
    incomplete = {side: reasons for side, reasons in (("base", _incomplete_reasons(base_p, base_files)),
                                                      ("head", _incomplete_reasons(head_p, head_files))) if reasons}
    if root_conflict:
        for side in ("base", "head"):
            incomplete.setdefault(side, []).insert(0, _COBERTURA_ROOT_CONFLICT)
            del incomplete[side][5:]
    if incomplete:
        report["incomplete"] = incomplete
    if by_package:
        base_pkgs = aggregate_packages(base_files)
        head_pkgs = aggregate_packages(head_files)
        report["packages"] = _diff_entries(
            base_pkgs, head_pkgs, rate, m, "package",
            base_excl=_aggregate_excluded(base_excl) if include_excl else None,
            head_excl=_aggregate_excluded(head_excl) if include_excl else None,
        )
    return report


def inspect_profile(files, *, normalize_separators=False, exclude=()):
    """Inspect a single Go file dict or Profile object."""
    profile = _as_profile(files)
    prepared, excl_map, (covered, total) = _prepare_profile(
        profile, "head", normalize_separators=normalize_separators, exclude=exclude
    )
    include_excl = profile.format == "coverage-py"
    pkg_excl = _aggregate_excluded(excl_map) if include_excl else {}

    def ranked_rows(counts, key):
        rows = []
        for name, (cov, tot) in counts.items():
            row = {
                key: name,
                "covered": cov,
                "total": tot,
                "pct": float(100 * Fraction(cov, tot)) if tot else None,
            }
            if key == "file":
                row["package"] = package_of(name)
                if include_excl:
                    row["excluded"] = excl_map.get(name, 0)
            elif include_excl:
                row["excluded"] = pkg_excl.get(name, 0)
            rows.append(row)
        # Unmeasurable rows are not failures: list them after measured rows.
        rows.sort(key=lambda r: (not r["total"],
                                 Fraction(r["covered"], r["total"]) if r["total"] else 0,
                                 r["covered"] - r["total"], r[key]))
        return rows

    report = {
        "mode": "single",
        "total": [covered, total],
        "pct": float(100 * Fraction(covered, total)),
        "packages": ranked_rows(aggregate_packages(prepared), "package"),
        "files": ranked_rows(prepared, "file"),
    }
    if profile.format != "go":
        report["format"] = profile.format
        report["unit"] = profile.unit
        if include_excl:
            report["excluded_total"] = sum(excl_map.values())
        if profile.branch_data_present:
            report["branch_data_ignored"] = True
        if profile.notes:
            report["notes"] = list(profile.notes)
        reasons = _incomplete_reasons(profile, prepared)
        if reasons:
            report["incomplete"] = {"head": reasons}
    return report


def _scan_profiles(directory):
    root = Path(directory)
    found = {}

    def unreadable(error):
        raise error

    for dirpath, dirnames, filenames in os.walk(root, onerror=unreadable):
        dirnames.sort()
        for dirname in dirnames:
            if (Path(dirpath) / dirname).is_symlink():
                print(_printable(f"Warning: not following symlinked folder {str(Path(dirpath) / dirname)!r}; "
                                 "reports inside it are not compared"), file=sys.stderr)
        for filename in sorted(filenames):
            full = Path(dirpath) / filename
            if full.suffix.lower() in PROFILE_SUFFIXES:
                rel = full.relative_to(root).as_posix()
                found[rel] = full
    return found


def _looks_like_coverage(data):
    """Keep partial reports for strict validation, even with missing metadata."""
    if not isinstance(data, dict):
        return False
    meta = data.get("meta")
    files = data.get("files")
    if "meta" in data and "files" in data:
        return True
    if isinstance(meta, dict) and ("branch_coverage" in meta or "format" in meta):
        return True
    totals = data.get("totals")
    if isinstance(totals, dict) and ("num_statements" in totals or "covered_lines" in totals):
        return True
    return isinstance(files, dict) and any(
        isinstance(entry, dict) and ("executed_lines" in entry or "missing_lines" in entry)
        for entry in files.values()
    )


class _RootFound(Exception):
    pass


def _is_cobertura_candidate(path):
    """Judge an .xml file by its elements, not a fixed-size prefix.

    Skips other XML, including Clover (also rooted at <coverage>). Anything
    uncertain is kept so that the bounded parser reports it instead of a
    report silently dropping out of a threshold check.
    """
    names = []

    def start(name, attrs):
        names.append(name.rpartition(":")[2])
        if len(names) == 1 and (names[0] != "coverage" or "clover" in attrs):
            raise _RootFound(False)
        if len(names) == 2:
            raise _RootFound(names[1] != "project")

    parser = expat.ParserCreate()
    parser.StartElementHandler = start
    size = 0
    try:
        with path.open("rb") as stream:
            while size <= MAX_REPORT_BYTES:
                chunk = stream.read(65536)
                size += len(chunk)
                parser.Parse(chunk, not chunk)
                if not chunk:
                    break
    except _RootFound as found:
        return found.args[0]
    except (expat.ExpatError, LookupError, ValueError):
        pass
    return True


def _is_lcov_candidate(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_REPORT_BYTES + 1)
    if len(data) > MAX_REPORT_BYTES:
        return True
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        data = data.decode("utf-16", "ignore").encode("utf-8")
    data = data[3:] if data.startswith(b"\xef\xbb\xbf") else data
    return data.startswith(b"SF:") or b"\nSF:" in data or b"\rSF:" in data


def _has_native_report(profiles):
    """Whether v0.6.3 would have found a Go or coverage.py report here."""
    for path in profiles.values():
        suffix = path.suffix.lower()
        if suffix in (".out", ".cov"):
            return True
        if suffix == ".json":
            try:
                text = path.read_text(encoding="utf-8-sig")
                if text.lstrip().startswith("mode:") or _looks_like_coverage(_decode_json(text)):
                    return True
            except ValueError:
                return True  # reported when the file itself is read
    return False


def _looks_like_other_report(path):
    try:
        return _is_cobertura_candidate(path) if path.suffix.lower() == ".xml" else _is_lcov_candidate(path)
    except OSError:
        return False  # v0.6.3 never opened these files


def _select_reports(base_profiles, head_profiles, fmt):
    """Choose which file types one directory comparison covers.

    An explicit format covers only its own file types. In auto mode, directories
    with Go or coverage.py reports are compared exactly as in v0.6.3, and LCOV or
    Cobertura files are named in a warning instead of joining the comparison.
    """
    suffixes = _FORMAT_SUFFIXES.get(fmt, NATIVE_SUFFIXES)
    if fmt == "auto":
        others = [[p for p in side.values() if p.suffix.lower() not in NATIVE_SUFFIXES]
                  for side in (base_profiles, head_profiles)]
        if not any(others):
            return base_profiles, head_profiles
        native = _has_native_report(base_profiles), _has_native_report(head_profiles)
        if not any(native):
            return base_profiles, head_profiles
        # JUnit and other XML is not a coverage report and never changes the choice.
        found = [[p for p in side if _looks_like_other_report(p)] for side in others]
        if any(found[side] and not native[side] for side in (0, 1)):
            raise ValueError("one directory has Go or coverage.py reports and the other has only LCOV/XML files; "
                             "pass --format to choose which reports to compare")
        count = len(found[0]) + len(found[1])
        if count:
            print(f"Warning: {count} LCOV/XML file(s) beside Go or coverage.py reports were not compared; "
                  "run again with --format lcov or --format cobertura to compare them", file=sys.stderr)
    return tuple({rel: p for rel, p in side.items() if p.suffix.lower() in suffixes}
                 for side in (base_profiles, head_profiles))


def _directory_profile(path, fmt):
    if path is None:
        return None
    suffix = path.suffix.lower()
    if (suffix == ".xml" and not _is_cobertura_candidate(path)) or (
        suffix in (".info", ".lcov") and not _is_lcov_candidate(path)
    ):
        print(_printable(f"Warning: skipping unrelated {suffix} file {str(path)!r}"), file=sys.stderr)
        return None
    if suffix != ".json":
        return read_profile(path, fmt=fmt)
    try:
        text = path.read_text(encoding="utf-8-sig")
        # A Go profile may also be stored with a .json suffix.
        if not text.lstrip().startswith("mode:"):
            data = _decode_json(text)
            if not _looks_like_coverage(data):
                print(_printable(f"Warning: skipping unrelated JSON file {str(path)!r}"), file=sys.stderr)
                return None
            if fmt in ("auto", "coverage-py"):
                return _parse_python_data(data)
        return parse_profile(text, fmt=fmt, path=path)
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


def compare_dirs(base_dir, head_dir, *, normalize_separators=False, exclude=(), by_package=False, fmt="auto"):
    base_profiles = _scan_profiles(base_dir)
    head_profiles = _scan_profiles(head_dir)
    base_profiles, head_profiles = _select_reports(base_profiles, head_profiles, fmt)
    missing_in_head = []
    missing_in_base = []
    unusable_in_head = []
    unusable_in_base = []
    incomplete_added = {}
    added_notes = []
    profiles = {}
    head_only_totals = {}
    for rel in sorted(base_profiles.keys() | head_profiles.keys()):
        base = _directory_profile(base_profiles.get(rel), fmt)
        head = _directory_profile(head_profiles.get(rel), fmt)
        if head is None:
            if base is not None:
                missing_in_head.append(rel)
                if rel in head_profiles:
                    unusable_in_head.append(rel)
        elif base is None:
            missing_in_base.append(rel)
            if rel in base_profiles:
                unusable_in_base.append(rel)
            try:
                added_files, _, pair = _prepare_profile(
                    head, "head", normalize_separators=normalize_separators, exclude=exclude
                )
                head_only_totals[rel] = list(pair)
                added_notes += [f"{rel}: {note}" for note in head.notes]
                if _incomplete_reasons(head, added_files):
                    incomplete_added[rel] = _incomplete_reasons(head, added_files)
            except ValueError as error:
                raise ValueError(f"{head_profiles[rel]}: {error}") from error
        else:
            profiles[rel] = compare(
                base, head, normalize_separators=normalize_separators, exclude=exclude, by_package=by_package
            )
    if not (profiles or missing_in_head or missing_in_base):
        raise ValueError("no coverage profiles (*.out, *.cov, *.json, *.info, *.lcov, *.xml) found in either directory")
    scope_changed = bool(missing_in_head or missing_in_base or any(
        r["scope_changed"] for r in profiles.values()
    ))
    report = {
        "mode": "directory",
        "scope_changed": scope_changed,
        "missing_in_head": missing_in_head,
        "missing_in_base": missing_in_base,
        "head_only_totals": head_only_totals,
        "profiles": profiles,
    }
    if unusable_in_head:
        report["unusable_in_head"] = unusable_in_head
    if unusable_in_base:
        report["unusable_in_base"] = unusable_in_base
    if added_notes:
        report["notes"] = added_notes
    if incomplete_added:
        report["incomplete_added"] = incomplete_added
    return report


def parse_threshold(raw, *, name, maximum=None):
    text = str(raw).strip()
    # Fraction() builds 10**exponent in full, so a few typed characters can hang the run.
    exponent = re.search(r"[eE][+-]?(\d+)$", text)
    if len(text) > 100 or (exponent and int(exponent[1]) > 100):
        raise ValueError(f"invalid {name} value: use at most 100 characters and an exponent from -100 to 100")
    if not text or "_" in text:
        raise ValueError(f"invalid {name} value: {raw!r}")
    try:
        value = Fraction(text)
    except (ValueError, ZeroDivisionError) as exc:
        hint = f" (give a number without %, for example {text[:-1].strip()})" if re.fullmatch(r"[0-9.]+ ?%", text) else ""
        raise ValueError(f"invalid {name} value: {raw!r}{hint}") from exc
    if value < 0:
        raise ValueError(f"{name} must be >= 0")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be <= {maximum}")
    return value


def _fixed_decimal(value, precision):
    sign = "-" if value < 0 else ""
    whole, part = divmod(abs(value), 10 ** precision)
    return f"{sign}{whole}.{part:0{precision}d}"


def _distinct_values(lower, upper, places):
    """Show enough decimal places to explain an exact threshold failure."""
    for precision in range(places, 13):
        scale = 10 ** precision
        low, high = round(lower * scale), round(upper * scale)
        if low != high and (low or not lower):  # a nonzero value must not read as zero
            return _fixed_decimal(low, precision), _fixed_decimal(high, precision)
    return str(lower), str(upper)


def _check_single_thresholds(pair, min_coverage, label=""):
    prefix = f"{label}: " if label else ""
    failures = []
    if min_coverage is not None:
        cov, tot = pair
        pct = Fraction(cov, tot) * 100
        if pct < min_coverage:
            actual, minimum = _distinct_values(pct, min_coverage, 2)
            failures.append(
                f"{prefix}coverage {actual}% ({cov}/{tot}) is below minimum {minimum}%"
            )
    return failures


def _check_incomplete(report, label="", sides=("base", "head")):
    prefix = f"{label}: " if label else ""
    return [f"{prefix}{side} report is incomplete: {reason}"
            for side in sides for reason in report.get("incomplete", {}).get(side, ())]


def _check_pair_thresholds(report, min_coverage, max_drop_pp, label=""):
    prefix = f"{label}: " if label else ""
    failures = _check_single_thresholds(report["after"], min_coverage, label)
    if min_coverage is not None or max_drop_pp is not None:
        failures += _check_incomplete(report, label, ("base", "head") if max_drop_pp is not None else ("head",))
    if max_drop_pp is not None:
        x, n = report["before"]
        y, m = report["after"]
        delta = (Fraction(y, m) - Fraction(x, n)) * 100
        if delta < -max_drop_pp:
            limit, drop = _distinct_values(max_drop_pp, -delta, 3)
            failures.append(
                f"{prefix}coverage delta -{drop} pp exceeds max drop {limit} pp"
            )
    return failures


def evaluate_thresholds(report, *, min_coverage=None, max_drop_pp=None):
    min_cov = parse_threshold(min_coverage, name="--min-coverage", maximum=Fraction(100)) if min_coverage is not None else None
    max_drop = parse_threshold(max_drop_pp, name="--max-drop-pp") if max_drop_pp is not None else None
    mode = report.get("mode")
    if mode == "single":
        if max_drop is not None:
            raise ValueError("--max-drop-pp requires both base and head profiles")
        failures = _check_single_thresholds(report["total"], min_cov)
        return failures + (_check_incomplete(report) if min_cov is not None else [])
    if mode == "directory":
        failures = []
        matched = report["profiles"]
        if max_drop is not None and not matched:
            raise ValueError("--max-drop-pp needs at least one matched profile across the directories")
        if min_cov is not None:
            added = report["missing_in_base"]
            if not matched and not added:
                raise ValueError("--min-coverage needs at least one candidate profile")
            for name in added:
                pair = report.get("head_only_totals", {}).get(name)
                if pair is None:
                    raise ValueError(f"{name}: no candidate totals; regenerate the directory report")
                failures.extend(_check_single_thresholds(pair, min_cov, name))
                failures.extend(_check_incomplete(
                    {"incomplete": {"head": report.get("incomplete_added", {}).get(name, ())}}, name))
        for name, sub in matched.items():
            failures.extend(_check_pair_thresholds(sub, min_cov, max_drop, label=name))
        if min_cov is not None or max_drop is not None:
            # A file that was a report in base but is not one in head was not measured.
            for name in report.get("unusable_in_head", ()):
                failures.append(f"{name!r}: base is a coverage report but the head file is not; cannot check it")
        return failures
    return _check_pair_thresholds(report, min_cov, max_drop)


def _percent_text(pct, boundary):
    """Two decimals, but only an exact 0 or 100 (boundary) may read as 0 or 100."""
    if boundary:
        return f"{pct:.2f}"
    for places in range(2, 13):
        text = f"{pct:.{places}f}"
        if float(text) not in (0, 100):
            return text
    return "99.999999999999" if pct > 50 else "0.000000000001"


def _format_score(pair):
    a, b = pair
    return f"{a}/{b} ({_percent_text(100 * a / b, a in (0, b))}%)"


def format_pct(pct):
    return "N/A" if pct is None else f"{_percent_text(pct, pct in (0, 100))}%"


def _report_unit(report):
    return report.get("unit", "statements")


def _fmt_excl_suffix(before, after):
    if before == 0 and after == 0:
        return ""
    if before == after:
        return f"  [excl {after}]"
    return f"  [excl {before}->{after}]"


def render_single(report):
    unit = _report_unit(report)
    print(f"Total: {_format_score(report['total'])} {unit}")
    if report.get("excluded_total"):
        print(f"Excluded lines: {report['excluded_total']}")
    if report.get("branch_data_ignored"):
        print("Note: branch data is present in this report; v1 measures executable-line coverage only.")
    for note in report.get("notes", ()):
        print(f"Note: {note}")
    print("\nPackages:")
    for row in report["packages"]:
        excl = f"  [excl {row['excluded']}]" if row.get("excluded") else ""
        print(f"{format_pct(row['pct']):>7}  {row['covered']}/{row['total']}  {row['package']}{excl}")
    print("\nFiles:")
    for row in report["files"]:
        excl = f"  [excl {row['excluded']}]" if row.get("excluded") else ""
        print(f"{format_pct(row['pct']):>7}  {row['covered']}/{row['total']}  {row['file']}{excl}")


def scope_hint(report):
    if report.get("format") in ("lcov", "cobertura"):
        return "File lists differ. Check test selection, CI shards, coverage include/exclude settings, renames and deletions."
    if report.get("format") == "coverage-py":
        return "File lists differ. Check --source, --omit, exclusions, renames and deletions."
    return "File lists differ. Check build tags, package filters, renames and deletions."


def explain_delta(report):
    x, n = report["before"]
    y, m = report["after"]
    unit = _report_unit(report)
    eb = report.get("excluded_before", 0)
    ea = report.get("excluded_after", 0)
    dx = y - x
    dn = m - n
    excl_note = f" Excluded lines changed {eb} -> {ea} ({ea - eb:+d})." if eb != ea else ""
    id_note = (
        "Line identity is unknown without source/diff data."
        if report.get("format") in ("coverage-py", "lcov", "cobertura", "jacoco", "clover")
        else "Statement identity is unknown without source/diff data."
    )
    if dx == 0 and dn == 0:
        return f"No net change in covered ({y}) or total measured ({m}) {unit}.{excl_note} {id_note}"
    if dx == 0 and dn < 0:
        return (
            f"Net covered {unit} unchanged ({x} -> {y}); total measured {unit} dropped by {-dn} "
            f"({n} -> {m}).{excl_note} {id_note}"
        )
    if dx == 0 and dn > 0:
        return (
            f"Net covered {unit} unchanged ({x} -> {y}); total measured {unit} grew by {dn} "
            f"({n} -> {m}).{excl_note} {id_note}"
        )
    if dx > 0 and dn == 0:
        return f"Net gain in covered {unit}: {dx:+d} ({x} -> {y}) with unchanged total ({m}).{excl_note} {id_note}"
    if dx < 0 and dn == 0:
        return f"Net drop in covered {unit}: {dx:+d} ({x} -> {y}) with unchanged total ({m}).{excl_note} {id_note}"
    return (
        f"Net covered {unit}: {x} -> {y} ({dx:+d}); total measured {unit}: {n} -> {m} ({dn:+d})."
        f"{excl_note} {id_note}"
    )


def render_pair(report, *, by_package=False):
    unit = _report_unit(report)
    print(f"{_format_score(report['before'])} -> {_format_score(report['after'])} {unit}  {report['delta_pp']:+.3f} pp")
    eb = report.get("excluded_before", 0)
    ea = report.get("excluded_after", 0)
    import diagnose

    if diagnose.coverage_evidence_uncertain(report):
        print(f"Warning: {diagnose.COVERAGE_EVIDENCE_WARNING}")
    # Preserve historical Go output; equal-count line comparisons must still
    # disclose that an aggregate ratio cannot prove equal covered identities.
    if (report["before"] != report["after"] or eb != ea or
            report.get("format") in ("coverage-py", "lcov", "cobertura", "jacoco", "clover")):
        print(explain_delta(report))
    if ("excluded_before" in report or "excluded_after" in report) and (eb or ea):
        print(f"Excluded lines: {eb} -> {ea}")
    if report.get("branch_data_ignored"):
        print("Note: branch data is present in these reports; v1 measures executable-line coverage only.")
    for note in report.get("notes", ()):
        print(f"Note: {note}")
    if report["scope_changed"]:
        print(scope_hint(report))
    if by_package and "packages" in report:
        print("\nBy package:")
        for row in report["packages"]:
            a, b = row["before"]
            c, d = row["after"]
            excl = _fmt_excl_suffix(row.get("excluded_before", 0), row.get("excluded_after", 0))
            print(f"{row['impact_pp']:+9.3f} pp  {row['scope']:9} {a}/{b} -> {c}/{d}  {row['package']}{excl}")
        print("\nBy file:")
    for row in report["files"]:
        a, b = row["before"]
        c, d = row["after"]
        excl = _fmt_excl_suffix(row.get("excluded_before", 0), row.get("excluded_after", 0))
        print(f"{row['impact_pp']:+9.3f} pp  {row['scope']:9} {a}/{b} -> {c}/{d}  {row['file']}{excl}")


def _printable(name):
    """Report text for a log line: no control characters and no "##[" runner command."""
    text = "".join(c if c.isprintable() else repr(c)[1:-1] for c in str(name))
    return text.replace("##[", "#\\x23[")


def render_directory(report, *, by_package=False):
    if report["missing_in_head"]:
        print("Missing in head:")
        for name in report["missing_in_head"]:
            print(f"  - {_printable(name)}")
    if report["missing_in_base"]:
        print("Missing in base:")
        head_totals = report.get("head_only_totals", {})
        for name in report["missing_in_base"]:
            pair = head_totals.get(name)
            extra = f"  {_format_score(pair)}" if pair else ""
            print(f"  - {_printable(name)}{extra}")
    for note in report.get("notes", ()):
        print(f"Note: {_printable(note)}")
    for name, sub in report["profiles"].items():
        print(f"\n[{_printable(name)}]")
        render_pair(sub, by_package=by_package)


def render(report, *, by_package=False):
    mode = report.get("mode")
    if mode == "single":
        render_single(report)
    elif mode == "directory":
        render_directory(report, by_package=by_package)
    else:
        render_pair(report, by_package=by_package)


def _html_escape(value):
    return html.escape(str(value), quote=True)


def _html_shell(title, body):
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\">\n"
        f"<title>{_html_escape(title)}</title>\n"
        "<style>\n"
        "*{box-sizing:border-box}body{margin:0;background:#f4f6f2;color:#173a36;font:15px/1.5 system-ui,sans-serif}"
        "main{max-width:960px;margin:auto;padding:20px}h1{font-size:28px;margin:0 0 8px;letter-spacing:-.03em}"
        "h2{font-size:19px;margin:20px 0 10px}section{background:#fff;border:1px solid #d6e0d9;border-radius:14px;"
        "padding:18px;margin-top:16px}.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));"
        "gap:10px;margin:14px 0}.kpi{background:#f4f6f2;border:1px solid #d6e0d9;border-radius:10px;padding:12px}"
        ".kpi small{display:block;font:600 11px monospace;letter-spacing:.06em;color:#41635f;text-transform:uppercase}"
        ".kpi strong{font-size:22px}.notice{background:#fff2d9;color:#764210;padding:12px;border-radius:8px;margin:12px 0}"
        ".verdict{background:#e7f6f1;color:#0f5147;padding:12px;border-radius:8px;margin:12px 0}"
        "table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:8px 6px;"
        "border-bottom:1px solid #dae6de;overflow-wrap:anywhere}th{font-size:12px;color:#41635f}"
        ".num{font-variant-numeric:tabular-nums;white-space:nowrap}.pos{color:#0f6f5e}.neg{color:#b34b33}.warn{color:#764210}"
        ".track{background:#e6ece7;height:10px;border-radius:4px;overflow:hidden;min-width:60px}"
        ".fill{height:100%;background:#13836f}.fill.neg{background:#b34b33}.wrap{overflow-x:auto}"
        "footer{margin:20px 0;font-size:12px;color:#41635f}\n"
        "</style>\n"
        "</head>\n"
        f"<body><main>{body}<footer>Generated by CoverWhy v{_html_escape(__version__)} · "
        "Static offline report.</footer></main></body>\n"
        "</html>\n"
    )


def _html_delta_table(rows, key_name, heading, tone=None, include_excl=False):
    if not rows:
        return f"<h2>{_html_escape(heading)}</h2><p>No changes.</p>"
    max_abs = max((abs(r["impact_pp"]) for r in rows), default=1.0) or 1.0
    excl_th = "<th>Excluded</th>" if include_excl else ""
    out = [
        f"<h2>{_html_escape(heading)}</h2>",
        '<div class="wrap"><table><thead><tr>'
        f"<th>{_html_escape(key_name.title())}</th><th>Scope</th>"
        f"<th>Before</th><th>After</th>{excl_th}<th>Impact</th><th>Bar</th>"
        "</tr></thead><tbody>",
    ]
    for row in rows:
        impact = row["impact_pp"]
        # Positive arithmetic impact can come from a smaller measured scope, not better tests.
        cls = "neg" if impact < 0 else "pos"
        bar_color = ""
        if tone is not None:
            if tone == "warn" and impact < 0:
                cls, bar_color = "warn", "background:#a96500;"
            elif tone != "pos" and impact >= 0:
                cls, bar_color = "neutral", "background:#627978;"
        width = min(100.0, 100.0 * abs(impact) / max_abs)
        a, b = row["before"]
        c, d = row["after"]
        excl_td = ""
        if include_excl:
            excl_td = f'<td class="num">{row.get("excluded_before", 0)} → {row.get("excluded_after", 0)}</td>'
        out.append(
            "<tr>"
            f"<td><code>{_html_escape(row[key_name])}</code></td>"
            f"<td>{_html_escape(row['scope'])}</td>"
            f'<td class="num">{a}/{b}</td>'
            f'<td class="num">{c}/{d}</td>'
            f"{excl_td}"
            f'<td class="num {cls}">{impact:+.3f} pp</td>'
            f'<td><div class="track"><div class="fill {cls}" style="{bar_color}width:{width:.1f}%"></div></div></td>'
            "</tr>"
        )
    out.append("</tbody></table></div>")
    return "".join(out)


def _html_single_coverage(pct):
    bar = (f'<div class="track"><div class="fill" style="width:{pct:.1f}%"></div></div>'
           if pct is not None else "")
    return f'<td class="num">{format_pct(pct)}</td><td>{bar}</td>'


def _html_notes(report):
    return "".join(f'<p class="notice">Note: {_html_escape(note)}</p>' for note in report.get("notes", ()))


def _html_single_section(report):
    cov, tot = report["total"]
    unit = _report_unit(report)
    include_excl = "excluded_total" in report
    excl_kpi = (
        f'<div class="kpi"><small>Excluded</small><strong>{report["excluded_total"]}</strong></div>'
        if include_excl else ""
    )
    excl_th = "<th>Excluded</th>" if include_excl else ""
    notice = (
        '<p class="notice">Branch data is present in this report. CoverWhy v1 measures executable-line coverage only.</p>'
        if report.get("branch_data_ignored") else ""
    )
    parts = [
        "<h1>CoverWhy · Coverage Report</h1>",
        '<section><div class="kpis">'
        f'<div class="kpi"><small>Total</small><strong>{format_pct(report["pct"])}</strong></div>'
        f'<div class="kpi"><small>{_html_escape(unit.title())}</small><strong>{cov}/{tot}</strong></div>'
        f"{excl_kpi}"
        f'<div class="kpi"><small>Packages</small><strong>{len(report["packages"])}</strong></div>'
        f'<div class="kpi"><small>Files</small><strong>{len(report["files"])}</strong></div>'
        "</div>",
        notice,
        _html_notes(report),
        '<h2>By package</h2><div class="wrap"><table><thead><tr>'
        f"<th>Package</th><th>{_html_escape(unit.title())}</th>{excl_th}<th>Coverage</th><th>Bar</th>"
        "</tr></thead><tbody>",
    ]
    for row in report["packages"]:
        excl_td = f'<td class="num">{row.get("excluded", 0)}</td>' if include_excl else ""
        parts.append(
            "<tr>"
            f"<td><code>{_html_escape(row['package'])}</code></td>"
            f'<td class="num">{row["covered"]}/{row["total"]}</td>'
            f"{excl_td}"
            f'{_html_single_coverage(row["pct"])}'
            "</tr>"
        )
    parts.append("</tbody></table></div>")
    parts.append(
        '<h2>By file</h2><div class="wrap"><table><thead><tr>'
        f"<th>File</th><th>{_html_escape(unit.title())}</th>{excl_th}<th>Coverage</th><th>Bar</th>"
        "</tr></thead><tbody>"
    )
    for row in report["files"]:
        excl_td = f'<td class="num">{row.get("excluded", 0)}</td>' if include_excl else ""
        parts.append(
            "<tr>"
            f"<td><code>{_html_escape(row['file'])}</code></td>"
            f'<td class="num">{row["covered"]}/{row["total"]}</td>'
            f"{excl_td}"
            f'{_html_single_coverage(row["pct"])}'
            "</tr>"
        )
    parts.append("</tbody></table></div></section>")
    return "".join(parts)


_HTML_SEVERITIES = {
    "better": ("pos", "Better", "#e7f6f1"), "worse": ("neg", "Worse", "#fdeae6"),
    "caution": ("warn", "Caution", "#fff2d9"), "neutral": ("neutral", "Neutral", "#f1f4f5"),
}


def _html_pair_section(report, heading=None):
    x, n = report["before"]
    y, m = report["after"]
    delta = report["delta_pp"]
    unit = _report_unit(report)
    include_excl = "excluded_before" in report or "excluded_after" in report
    # Share the actual diagnostic with the CLI; a positive delta alone is not an improvement.
    import diagnose

    diagnosis = report.get("diagnosis") or diagnose.diagnose(report)
    cls, label, bg = _HTML_SEVERITIES[diagnosis["severity"]]
    scope_label = "File list" if "diagnosis" in report else "Scope"
    excl_kpi = (
        f'<div class="kpi"><small>Excluded</small><strong>{report.get("excluded_before", 0)} → {report.get("excluded_after", 0)}</strong></div>'
        if include_excl else ""
    )
    parts = ["<section>"]
    if heading:
        parts.append(f"<h2>{_html_escape(heading)}</h2>")
    parts.append(
        '<div class="kpis">'
        f'<div class="kpi"><small>Baseline ({_html_escape(unit)})</small><strong>{_percent_text(100 * x / n, x in (0, n))}%</strong></div>'
        f'<div class="kpi"><small>Head ({_html_escape(unit)})</small><strong>{_percent_text(100 * y / m, y in (0, m))}%</strong></div>'
        f'<div class="kpi"><small>Delta</small><strong class="{cls}">{delta:+.3f} pp</strong></div>'
        f"{excl_kpi}"
        f'<div class="kpi"><small>{scope_label}</small><strong>{"Changed" if report["scope_changed"] else "Unchanged"}</strong></div>'
        "</div>"
    )
    verdict = _html_escape(explain_delta(report))
    if "diagnosis" not in report and diagnose.coverage_evidence_uncertain(report):
        parts.append(f'<p class="notice">{_html_escape(diagnose.COVERAGE_EVIDENCE_WARNING)}</p>')
    if "diagnosis" in report:
        parts.append(f'<p class="verdict {cls}" style="background:{bg}"><strong>{label}:</strong> {verdict}</p>')
    else:
        verdict_cls = "notice" if (y == x and m < n) else "verdict"
        parts.append(f'<p class="{verdict_cls}">{verdict}</p>')
    parts.append(_html_notes(report))
    if report.get("branch_data_ignored"):
        parts.append(
            '<p class="notice">Branch data is present in these reports. CoverWhy v1 measures executable-line coverage only.</p>'
        )
    if report["scope_changed"]:
        parts.append(f'<p class="notice">{_html_escape(scope_hint(report))}</p>')
    row_tone = cls if "diagnosis" in report else None
    if "packages" in report:
        parts.append(_html_delta_table(report["packages"], "package", "Impact by package", row_tone, include_excl=include_excl))
    parts.append(_html_delta_table(report["files"], "file", "Impact by file", row_tone, include_excl=include_excl))
    parts.append("</section>")
    return "".join(parts)


def render_html(report):
    mode = report.get("mode")
    if mode == "single":
        return _html_shell("CoverWhy · Coverage Report", _html_single_section(report))
    if mode == "directory":
        parts = ["<h1>CoverWhy · Multi-Module Report</h1>"]
        if report["missing_in_head"]:
            items = "".join(f"<li><code>{_html_escape(p)}</code></li>" for p in report["missing_in_head"])
            parts.append(f'<div class="notice"><strong>Missing in head:</strong><ul>{items}</ul></div>')
        if report["missing_in_base"]:
            head_totals = report.get("head_only_totals", {})
            items = []
            for p in report["missing_in_base"]:
                pair = head_totals.get(p)
                extra = f" — {_format_score(pair)}" if pair else ""
                items.append(f"<li><code>{_html_escape(p)}</code>{_html_escape(extra)}</li>")
            parts.append(f'<div class="notice"><strong>Missing in base:</strong><ul>{"".join(items)}</ul></div>')
        parts.append(_html_notes(report))
        for name, sub in report["profiles"].items():
            parts.append(_html_pair_section(sub, heading=name))
        return _html_shell("CoverWhy · Multi-Module Report", "".join(parts))
    return _html_shell("CoverWhy · Coverage Diff", "<h1>CoverWhy · Coverage Diff</h1>" + _html_pair_section(report))


def _with_html_diagnosis(content, diagnosis):
    import diagnose

    cls, _, bg = _HTML_SEVERITIES[diagnosis["severity"]]
    text = _html_escape(diagnose.render_text(diagnosis))
    block = f'<p class="verdict {cls}" style="background:{bg};white-space:pre-wrap">{text}</p>'
    return content.replace("</h1>", "</h1>" + block, 1)


def _argument_parser():
    parser = argparse.ArgumentParser(description=__doc__, epilog="Command inventory: coverwhy-platform installed (if available).")
    parser.add_argument("base", type=Path, help="baseline profile/directory, or single profile to inspect")
    parser.add_argument("head", type=Path, nargs="?", help="candidate profile or directory")
    parser.add_argument("--format", dest="fmt", choices=FORMAT_CHOICES + ("jacoco", "clover"), default="auto",
                        help="input format (Java formats are explicit --diff only; default auto-detect unchanged)")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="emit machine-readable output")
    output.add_argument("--quiet", "-q", action="store_true", help="only errors and failed thresholds; requested HTML still written")
    parser.add_argument("--strict-scope", action="store_true", help="exit 1 when file or profile lists differ")
    parser.add_argument("--normalize-separators", action="store_true",
                        help="compare backslashes and forward slashes as equivalent")
    parser.add_argument("--by-package", action="store_true",
                        help="include weighted per-package/directory deltas")
    parser.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                        help="exclude files matching glob pattern (repeatable)")
    parser.add_argument("--component", action="append", default=[], metavar="NAME=PREFIX",
                        help="named virtual literal report-path subset (repeatable); incomplete component evidence exits 1")
    parser.add_argument("--min-coverage", metavar="PCT",
                        help="exit 1 if coverage percent is below PCT (exact Fraction, 0..100)")
    parser.add_argument("--min-changed-coverage", metavar="PCT",
                        help="with --diff, exit 1 when changed-line coverage is below PCT or unverifiable (exact 0..100)")
    parser.add_argument("--changed-branches", action="store_true",
                        help="with --diff, report explicit changed branch outcomes for LCOV/Cobertura/JaCoCo/OpenClover")
    parser.add_argument("--min-changed-branch-coverage", metavar="PCT",
                        help="with --diff, fail on low or inconclusive changed branch outcome coverage (exact 0..100)")
    parser.add_argument("--project-prefix", metavar="PREFIX",
                        help="JaCoCo package source path prefix relative to Git root; use an empty string if identical")
    parser.add_argument("--max-drop-pp", metavar="PP",
                        help="exit 1 if coverage drops by more than PP percentage points (exact Fraction, >=0)")
    parser.add_argument("--html", type=Path, metavar="FILE",
                        help="write a standalone escaped, CSP-locked HTML report")
    parser.add_argument("--diff", type=Path, metavar="PATCH",
                        help="Git unified diff for Python coverage.py JSON, or explicit LCOV/Cobertura/JaCoCo/OpenClover candidate-line evidence")
    parser.add_argument("--git-root", type=Path, metavar="DIR",
                        help="explicit trusted local Git worktree root, instead of --diff")
    parser.add_argument("--git-mode", choices=("committed", "merge-base", "staged", "working-tree", "unstaged", "merge-base-staged", "merge-base-working-tree"),
                        help="explicit local Git patch scope")
    parser.add_argument("--git-base", metavar="REF", help="literal local base ref")
    parser.add_argument("--git-head", metavar="REF", help="literal local head ref (immutable modes only)")
    parser.add_argument("--detect-renames", action="store_true",
                        help="opt-in immutable local Git rename-only patch with exact candidate source proof")
    parser.add_argument("--include-untracked", action="store_true",
                        help="explicitly capture bounded nonignored untracked files in working-tree/unstaged or merge-base-working-tree Git mode only")
    parser.add_argument("--diff-include", action="append", default=[], metavar="GLOB",
                        help="include canonical repository-relative changed paths (repeatable)")
    parser.add_argument("--diff-exclude", action="append", default=[], metavar="GLOB",
                        help="exclude canonical repository-relative changed paths (repeatable; wins)")
    parser.add_argument("--allow-no-applicable", action="store_true",
                        help="explicitly permit proved zero-addition immutable Git line scope; no coverage score")
    parser.add_argument("--source-root", type=Path, metavar="DIR",
                        help="candidate source root for --diff (required for strict generic changed-line/branch evidence)")
    parser.add_argument("--indirect-coverage", action="store_true",
                        help="review mapped existing lines in paired LCOV/Cobertura reports at immutable native Git endpoints")
    parser.add_argument("--max-indirect-loss", metavar="COUNT",
                        help="fail if mapped existing lines losing coverage exceed COUNT, or evidence is inconclusive")
    parser.add_argument("--base-report-root", metavar="PREFIX",
                        help="exact LCOV/Cobertura baseline report path prefix for indirect review")
    parser.add_argument("--head-report-root", metavar="PREFIX",
                        help="explicit LCOV/Cobertura/OpenClover candidate report path prefix to remove, only with --diff")
    parser.add_argument("--explain", action="store_true",
                        help="put a plain-language diagnosis first (advisory)")
    parser.add_argument("--tests", nargs=2, type=Path, metavar=("BASE.xml", "HEAD.xml"),
                        help="add JUnit outcome changes to the diagnosis (experimental, advisory; implies --explain)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _has_diff(args):
    return args.diff is not None or args.git_root is not None


def _prepare_diff(args):
    """Capture one exact patch. Scope selection never guesses report provenance."""
    include_untracked = getattr(args, "include_untracked", False)
    detect_renames = getattr(args, "detect_renames", False)
    if detect_renames and (args.git_root is None or args.git_mode not in ("committed", "merge-base")
                           or args.source_root is None or include_untracked):
        raise ValueError("--detect-renames requires immutable native Git scope and explicit --source-root")
    if include_untracked and (args.git_root is None or args.git_mode not in ("working-tree", "unstaged", "merge-base-working-tree")):
        raise ValueError("--include-untracked requires --git-root with a tracked working-tree comparison mode")
    git_options = any(value is not None for value in (args.git_mode, args.git_base, args.git_head))
    if args.git_root is None and git_options:
        raise ValueError("Git options require --git-root and --git-mode")
    if args.git_root is not None and (args.diff is not None or args.git_mode is None):
        raise ValueError("--git-root requires --git-mode and cannot be combined with --diff")
    if (args.diff_include or args.diff_exclude or args.allow_no_applicable) and not _has_diff(args):
        raise ValueError("changed-path selection requires --diff or explicit local Git scope")
    if args.exclude and (args.diff_include or args.diff_exclude or args.git_root is not None):
        raise ValueError("use --diff-exclude for changed-path scope; do not combine with legacy --exclude")
    if args.allow_no_applicable and (args.git_mode not in ("committed", "merge-base")
            or (args.fmt not in ("lcov", "cobertura", "jacoco", "clover")
                and not getattr(args, "candidate_python_noncode", False))
            or args.min_changed_coverage is None):
        raise ValueError("--allow-no-applicable requires immutable local Git scope, explicit supported line format and threshold")
    args.git_patch = None
    args.git_untracked_scope = None
    args.git_rename_verified = None
    args.diff_selection = None
    args.diff_text = None
    if args.git_root is not None:
        if include_untracked:
            from coverwhy_git_untracked import acquire_git_diff_with_untracked
            captured = acquire_git_diff_with_untracked(args.git_root, mode=args.git_mode,
                                                       base=args.git_base, head=args.git_head,
                                                       include_untracked=True)
            args.git_patch = captured.patch
            # Report only counts and aggregate digest, never source bytes or
            # private path names. This is not an immutable worktree snapshot.
            args.git_untracked_scope = {
                "inclusion_requested": captured.inclusion_requested,
                "included_files": captured.included_files,
                "textual_added_lines": captured.textual_added_lines,
                "opaque_files": captured.opaque_files,
                "snapshot_sha256": captured.snapshot_sha256,
                "atomic_snapshot": captured.atomic_snapshot,
                "nonignored_only": True,
            }
        else:
            from coverwhy_git_diff import acquire_git_diff
            args.git_patch = acquire_git_diff(args.git_root, mode=args.git_mode,
                                              base=args.git_base, head=args.git_head, detect_renames=detect_renames)
        args.diff_text = args.git_patch.text


def _read_diff(args):
    if args.diff is not None:
        # Preserve CR inside patch lines and bound newly filtered input.
        with args.diff.open("rb") as stream:
            raw = stream.read(MAX_REPORT_BYTES + 1)
        if len(raw) > MAX_REPORT_BYTES:
            raise ValueError("Git patch exceeds maximum report size")
        args.diff_text = raw.decode("utf-8-sig")
    if args.git_root is not None or args.diff_include or args.diff_exclude:
        from coverwhy_diff_scope import select_patch
        args.diff_selection = select_patch(args.diff_text, include=args.diff_include,
                                           exclude=args.diff_exclude,
                                           normalize_separators=args.normalize_separators)
    if getattr(args, "detect_renames", False):
        from coverwhy_diff_scope import verify_native_rename_sources
        args.git_rename_verified = verify_native_rename_sources(
            args.diff_selection, acquisition=args.git_patch, repo_root=args.git_root, source_root=args.source_root)


def _scope_notices(report):
    notices = []
    if "git_patch" in report:
        git = report["git_patch"]
        notices.append(f"Local Git patch scope: {git['mode']}; report-to-commit provenance unverified")
        if "rename_detection" in git:
            notices.append(f"Explicit Git rename detection (50% similarity); {git['rename_sources_verified']} selected rename source(s) verified against pinned Git blobs")
        if "comparison_head_commit" in git:
            notices.append("Merge base selected against resolved local HEAD; candidate remains mutable, not an immutable commit")
        if git["untracked_paths_omitted"]:
            notices.append("Untracked paths omitted by Git; explicit changed coverage gates are inconclusive")
    if "git_untracked_scope" in report:
        captured = report["git_untracked_scope"]
        notices.append(f"Explicit nonignored untracked scope: {captured['included_files']} files, "
                       f"{captured['textual_added_lines']} added textual lines, {captured['opaque_files']} opaque; "
                       "not an atomic snapshot")
    if "diff_scope" in report:
        scope = report["diff_scope"]
        notices.append(f"Changed-path scope: {scope['selected']['entries']} of {scope['unfiltered']['entries']} entries selected")
    if "no_applicable_decision" in report:
        notices.append("No-applicable policy: " + report["no_applicable_decision"]["reason"])
    return notices


def _label_diff_scope(args, report):
    if args.git_patch is not None:
        from dataclasses import asdict
        receipt = asdict(args.git_patch)
        del receipt["text"]
        if receipt["comparison_head_commit"] is None:
            del receipt["comparison_head_commit"]  # preserve prior JSON shape
        if getattr(args, "detect_renames", False):
            # Recheck source after the analyzer has read it and before emitting
            # a gate or any report. This is not an atomic filesystem snapshot.
            from coverwhy_diff_scope import verify_native_rename_sources
            count = verify_native_rename_sources(
                args.diff_selection, acquisition=args.git_patch, repo_root=args.git_root, source_root=args.source_root)
            if count != args.git_rename_verified:
                raise ValueError("Native rename source scope changed during review")
            receipt["rename_sources_verified"] = count
        report["git_patch"] = receipt
        if args.git_untracked_scope is not None:
            report["git_untracked_scope"] = args.git_untracked_scope
        if receipt["untracked_paths_omitted"]:
            for key in ("changed_line_gate", "changed_branch_gate"):
                if key in report:
                    gate = report[key]
                    gate["complete"] = False
                    gate["status"] = "fail"
                    gate["failures"].append("untracked paths omitted by Git; cannot verify complete changed coverage")
            if "changed_line_evidence" in report:
                evidence = report["changed_line_evidence"]
                evidence["status"] = "inconclusive"
                evidence["observed_subset_coverage_percent"] = evidence["coverage_percent"] or evidence.get("observed_subset_coverage_percent")
                evidence["coverage_percent"] = None
            elif "summary" in report:
                report["summary"]["changed_line_coverage_pct"] = None
            if "changed_branch_evidence" in report:
                report["changed_branch_evidence"]["status"] = "inconclusive"
                report["changed_branch_evidence"]["coverage_percent"] = None
    if args.diff_selection is not None:
        from coverwhy_diff_scope import attach_scope_evidence
        for key in ("changed_line_evidence", "changed_branch_evidence"):
            if key in report:
                report[key] = attach_scope_evidence(args.diff_selection, report[key])
        report["diff_scope"] = args.diff_selection.as_dict()
    return report


def _python_diff_report(args):
    if args.head is None:
        raise ValueError("--diff requires both base and head Python coverage.py JSON profiles")
    if args.base.is_dir() or args.head.is_dir():
        raise ValueError("--diff supports single base/head profile files, not directories")
    if args.by_package:
        raise ValueError("--by-package is not yet supported with --diff")
    import pydiff

    base_py = pydiff.read_python_line_profile(args.base, fmt=args.fmt)
    head_py = pydiff.read_python_line_profile(args.head, fmt=args.fmt)
    # Not read_text(): universal newlines would turn a bare CR inside a line into a line break.
    _read_diff(args)
    diff_text = args.diff_text
    try:
        diff_entries = (list(args.diff_selection.entries) if args.diff_selection is not None
                        else pydiff.parse_git_diff(diff_text))
    except ValueError as error:
        raise ValueError(f"{args.diff}: {error}") from error
    report = pydiff.compare_python_diff(
        base_py,
        head_py,
        diff_entries,
        source_root=args.source_root,
        normalize_separators=args.normalize_separators,
        exclude=tuple(args.exclude),
    )
    if args.min_changed_coverage is not None:
        minimum = parse_threshold(args.min_changed_coverage, name="--min-changed-coverage", maximum=Fraction(100))
        summary = report["summary"]
        covered = summary["changed_covered"]
        measured = covered + summary["changed_missed"]
        failures = _check_incomplete(report, sides=("head",))
        # The existing report omits entirely unmeasured binary files and may
        # exclude a copy's unedited destination lines. An explicit gate must
        # not certify either as covered. Reuse the comparison's exact path,
        # alias and exclusion rules, without reading any additional files.
        entries = pydiff._normalized_entries(diff_entries, args.normalize_separators,
                                             tuple(p for p in args.exclude if p))
        for entry, _, target in entries:
            if target is None:  # deleted file: no candidate lines to cover
                continue
            if entry.is_binary:
                failures.append(f"{target}: binary patch has no changed-line evidence; regenerate with git diff --text or explicitly exclude")
            elif entry.status == "copied":
                failures.append(f"{target}: copy patch may omit introduced lines; regenerate with git diff --no-renames to include the full destination")
        if args.source_root is not None:
            # An explicitly requested source check must not quietly degrade to
            # report-only evidence; the advisory renderer may otherwise do so.
            for warning in report["source_warnings"]:
                if (warning.endswith(": source file not found under --source-root")
                        or ": could not read source for multiline mapping (" in warning
                        or ": could not parse source for multiline mapping (" in warning):
                    failures.append(f"source verification incomplete: {warning}")
        if summary["changed_unmapped"]:
            failures.append(f"{summary['changed_unmapped']} changed line(s) are unmapped; cannot verify changed coverage")
        if report.get("disjoint_paths") or report.get("identity_withheld"):
            failures.append("patch and report line identities are not comparable; cannot verify changed coverage")
        if not measured:
            failures.append("no measured changed executable lines; cannot verify changed coverage")
        elif not failures and summary["changed_line_coverage_pct"] is None:
            failures.append("changed-line coverage is unavailable; cannot verify changed coverage")
        complete = not failures
        if complete:
            failures.extend(_check_single_thresholds((covered, measured), minimum, "changed-line"))
        else:
            # Do not display a deceptively complete percentage for the measured
            # subset when the requested gate cannot assess the full patch.
            summary["changed_line_coverage_pct"] = None
        report["changed_line_gate"] = {
            "complete": complete,
            "status": "fail" if failures else "pass",
            "covered": covered,
            "measured": measured,
            "threshold": args.min_changed_coverage,
            "failures": failures,
        }
    return report


def _line_diff_report(args):
    """Existing pair totals plus separate candidate-only changed-line evidence."""
    import coverwhy_line_diff
    if args.head is None or not args.base.is_file() or not args.head.is_file():
        raise ValueError("explicit generic --diff requires regular base, head and Git patch files")
    if args.exclude:
        raise ValueError("--exclude is not supported with generic --diff; use --diff-exclude to select changed paths")
    if args.by_package:
        raise ValueError("--by-package is not supported with --diff")

    def saved_bytes(path):
        with path.open("rb") as stream:
            data = stream.read(MAX_REPORT_BYTES + 1)
        if len(data) > MAX_REPORT_BYTES:
            raise ValueError(f"{path}: input exceeds the supported report size")
        return data

    def profile(data):
        if args.fmt == "lcov":
            import lcov
            return lcov.parse_lcov(data.decode("utf-8-sig"))
        if args.fmt in ("jacoco", "clover"):
            from coverwhy_java_line_profiles import parse_java_line_profile
            return parse_java_line_profile(data, args.fmt).profile
        import cobertura
        return cobertura.parse_cobertura(data)

    base_data, head_data = saved_bytes(args.base), saved_bytes(args.head)
    report = compare(profile(base_data), profile(head_data), normalize_separators=args.normalize_separators)
    _read_diff(args)
    diff_text = args.diff_text
    scope_kwargs = (dict(diff_include=tuple(args.diff_include), diff_exclude=tuple(args.diff_exclude))
                    if args.diff_selection is not None else {})
    if args.fmt in ("jacoco", "clover"):
        from coverwhy_java_line_profiles import compare_java_changed_lines
        evidence = compare_java_changed_lines(
            head_data, args.fmt, diff_text,
            source_root=args.source_root, report_root=args.head_report_root,
            project_prefix=args.project_prefix, normalize_separators=args.normalize_separators, **scope_kwargs,
        )
        report["coverage_metric"] = evidence["metric"]
        # Java parser-level caution cannot silently certify a total threshold.
        if args.min_coverage is not None or args.max_drop_pp is not None:
            if report.get("notes"):
                report.setdefault("incomplete", {}).setdefault("head", []).append(
                    "Java coverage evidence has parser or identity warnings")
    else:
        evidence = coverwhy_line_diff.compare_changed_lines(
            head_data, args.fmt, diff_text,
            source_root=args.source_root, report_root=args.head_report_root,
            normalize_separators=args.normalize_separators, **scope_kwargs,
        )
    complete = evidence["status"] == "complete"
    observed_covered = evidence["counts"]["covered"]
    observed_measured = observed_covered + evidence["counts"]["uncovered"]
    if observed_measured:
        evidence["coverage_percent"] = _percent_text(
            100 * observed_covered / observed_measured,
            observed_covered in (0, observed_measured),
        )
    if not complete:
        evidence["observed_subset_coverage_percent"] = evidence["coverage_percent"]
        evidence["coverage_percent"] = None
    report["changed_line_evidence"] = evidence
    if args.min_changed_coverage is not None:
        minimum = parse_threshold(args.min_changed_coverage, name="--min-changed-coverage", maximum=Fraction(100))
        counts = evidence["counts"]
        covered = counts["covered"]
        measured = covered + counts["uncovered"]
        failures = _check_incomplete(report, sides=("head",))
        waived = False
        if args.allow_no_applicable:
            from dataclasses import asdict
            from coverwhy_diff_scope import verified_no_applicable
            decision = verified_no_applicable(args.diff_selection, acquisition=args.git_patch, evidence=evidence, allow=True,
                                                  rename_sources_verified=args.git_rename_verified)
            report["no_applicable_decision"] = asdict(decision)
            waived = decision.allowed and not failures
        if not measured and not waived:
            failures.append("no measured changed lines; cannot verify changed coverage")
        if evidence["status"] == "inconclusive":
            failures.append("changed-line evidence is inconclusive: "
                            f"{counts['unmeasured']} unmeasured, {counts['unknown']} unknown, "
                            f"{counts['opaque_files']} opaque file(s); source verified: {evidence['source_verified']}; "
                            f"report notes: {evidence['report_note_count']}, incomplete: {evidence['report_incomplete_count']}")
        gate_complete = complete and bool(measured) and not failures
        if gate_complete:
            failures.extend(_check_single_thresholds((covered, measured), minimum, "changed-line"))
        report["changed_line_gate"] = {
            "complete": gate_complete, "status": "not_applicable" if waived else ("fail" if failures else "pass"),
            "covered": covered, "measured": measured, "threshold": args.min_changed_coverage,
            "failures": failures,
        }
    if args.changed_branches or args.min_changed_branch_coverage is not None:
        from coverwhy_branch_diff import compare_changed_branches, evaluate_changed_branch_threshold
        branches = compare_changed_branches(
            head_data, args.fmt, diff_text,
            source_root=args.source_root, report_root=args.head_report_root,
            project_prefix=args.project_prefix, normalize_separators=args.normalize_separators, **scope_kwargs,
        )
        report["changed_branch_evidence"] = branches
        if args.min_changed_branch_coverage is not None:
            status = evaluate_changed_branch_threshold(branches, args.min_changed_branch_coverage)
            counts = branches["counts"]
            total = counts["covered"] + counts["missed"]
            failures = []
            if status == "inconclusive":
                failures.append(f"changed branch outcome coverage is inconclusive ({branches['status']}); cannot verify threshold")
            elif status == "failed":
                minimum = parse_threshold(args.min_changed_branch_coverage, name="--min-changed-branch-coverage", maximum=Fraction(100))
                failures.extend(_check_single_thresholds((counts["covered"], total), minimum, "changed-branch outcome"))
            report["changed_branch_gate"] = {
                "complete": status != "inconclusive", "status": "fail" if failures else "pass",
                "covered": counts["covered"], "measured": total,
                "threshold": args.min_changed_branch_coverage, "failures": failures,
            }
    if args.indirect_coverage or args.max_indirect_loss is not None:
        indirect = coverwhy_line_diff.compare_indirect_coverage(
            base_data, head_data, args.fmt, acquisition=args.git_patch,
            repo_root=args.git_root, base_report_root=args.base_report_root,
            head_report_root=args.head_report_root, normalize_separators=args.normalize_separators)
        report["indirect_coverage_evidence"] = indirect
        if args.max_indirect_loss is not None:
            maximum = int(args.max_indirect_loss)
            complete = indirect["status"] == "complete"
            failures = []
            if not complete:
                failures.append("indirect coverage evidence is inconclusive; cannot verify loss limit")
            elif indirect["complete_loss_count"] > maximum:
                failures.append(f"{indirect['complete_loss_count']} surviving measured line(s) lost coverage; maximum {maximum}")
            report["indirect_coverage_gate"] = {"complete": complete, "status": "fail" if failures else "pass",
                                                  "max_loss": maximum, "failures": failures}
    return report


def _build_report(args):
    component_values = getattr(args, "component", ()) or ()
    groups = _component_specs(component_values, args.normalize_separators) if component_values else {}
    if groups and (_has_diff(args) or args.base.is_dir() or (args.head is not None and args.head.is_dir())):
        raise ValueError("--component requires ordinary compatible saved report files, not a diff or directory mode")
    generic_diff = _has_diff(args) and args.fmt in ("lcov", "cobertura", "jacoco", "clover")
    indirect_requested = args.indirect_coverage or args.max_indirect_loss is not None
    if args.base_report_root is not None and not indirect_requested:
        raise ValueError("--base-report-root requires indirect coverage review")
    if indirect_requested and (args.fmt not in ("lcov", "cobertura") or args.git_root is None
            or args.git_mode not in ("committed", "merge-base") or args.detect_renames
            or args.diff_include or args.diff_exclude or args.exclude):
        raise ValueError("indirect coverage requires paired explicit LCOV/Cobertura reports and unfiltered immutable native Git scope without rename detection")
    if args.max_indirect_loss is not None and (not args.max_indirect_loss.isascii()
            or not args.max_indirect_loss.isdecimal() or len(args.max_indirect_loss) > 6):
        raise ValueError("--max-indirect-loss requires an integer count from 0 to 999999")
    if args.fmt in ("jacoco", "clover") and not generic_diff:
        raise ValueError("JaCoCo/OpenClover require explicit --diff with two reports")
    if args.project_prefix is not None and not (generic_diff and args.fmt == "jacoco"):
        raise ValueError("--project-prefix requires --diff and explicit --format jacoco")
    if args.head_report_root is not None and not (generic_diff and args.fmt in ("lcov", "cobertura", "clover")):
        raise ValueError("--head-report-root requires --diff and explicit --format lcov, cobertura or clover")
    if (args.changed_branches or args.min_changed_branch_coverage is not None) and not (generic_diff and args.fmt in ("lcov", "cobertura", "jacoco", "clover")):
        raise ValueError("changed branch outcomes require --diff and explicit --format lcov, cobertura, jacoco or clover")
    if args.min_changed_coverage is not None and not _has_diff(args):
        raise ValueError("--min-changed-coverage requires --diff with two compatible reports")
    if generic_diff:
        return _label_diff_scope(args, _line_diff_report(args))
    if args.source_root is not None and not _has_diff(args):
        raise ValueError("--source-root requires --diff")
    if _has_diff(args):
        return _label_diff_scope(args, _python_diff_report(args))
    if args.head is None:
        if args.strict_scope:
            raise ValueError("--strict-scope requires both base and head profiles")
        if args.max_drop_pp is not None:
            raise ValueError("--max-drop-pp requires both base and head profiles")
        if args.base.is_dir():
            raise ValueError("single-profile mode expects a file, not a directory")
        profile = read_profile(args.base, fmt=args.fmt)
        report = inspect_profile(profile, normalize_separators=args.normalize_separators, exclude=args.exclude)
        if groups:
            report["component_evidence"] = _component_evidence(groups, profile,
                normalize_separators=args.normalize_separators, exclude=args.exclude)
        return report
    if args.base.is_dir() or args.head.is_dir():
        if not (args.base.is_dir() and args.head.is_dir()):
            raise ValueError("both arguments must be directories when comparing directories")
        return compare_dirs(
            args.base,
            args.head,
            normalize_separators=args.normalize_separators,
            exclude=args.exclude,
            by_package=args.by_package,
            fmt=args.fmt,
        )
    base = read_profile(args.base, fmt=args.fmt)
    head = read_profile(args.head, fmt=args.fmt)
    report = compare(base, head, normalize_separators=args.normalize_separators,
                     exclude=args.exclude, by_package=args.by_package)
    if groups:
        report["component_evidence"] = _component_evidence(groups, head, base,
            normalize_separators=args.normalize_separators, exclude=args.exclude)
    return report


def _add_diagnosis(args, report):
    if not (args.explain or args.tests):
        return None
    if args.head is None or _has_diff(args) or report.get("mode") is not None:
        hint = ""
        if args.tests and args.head is None:
            hint = (". --tests takes the two arguments after it, both JUnit XML: "
                    "coverwhy BASE HEAD --tests BASE.xml HEAD.xml")
        raise ValueError("--explain/--tests need one base file and one head file (no --diff or directories)" + hint)
    import diagnose

    test_report = None
    if args.tests:
        import testhealth

        path = None
        side = ""
        try:
            reports = []
            for side, path in zip(("base", "head"), args.tests):
                if not path.is_file():
                    raise OSError(f"{side} JUnit input {path}: test report is missing or is not a regular file")
                reports.append(testhealth.read_report(path, strict_totals=False))
            test_report = testhealth.compare_reports(*reports)
            report["test_health"] = test_report
        except ValueError as error:
            # Advisory input must not cost the user the coverage result.
            report["test_health_error"] = f"{path}: {error}"
            print(f"Warning: test results were not compared. {side} JUnit input {_printable(path)}: {_printable(error)}", file=sys.stderr)
    report["diagnosis"] = diagnose.diagnose(report, test_report)
    return report["diagnosis"]


def _input_files(args):
    """Every report, patch and test file this run was asked to read."""
    for path in (args.base, args.head, args.diff, *(args.tests or ())):
        if path is None:
            continue
        if not path.is_dir():
            yield path
            continue
        for dirpath, _, filenames in os.walk(path):
            for filename in filenames:
                if os.path.splitext(filename)[1].lower() in PROFILE_SUFFIXES:
                    yield Path(dirpath, filename)


def _same_file(one, other):
    try:
        return os.path.samefile(one, other)
    except OSError:
        return False


def _writes_in_place(path, info):
    """Devices, pipes and this process's own streams cannot be replaced by renaming."""
    if not stat.S_ISREG(info.st_mode) or os.path.abspath(path).startswith(("/dev/", "/proc/")):
        return True
    for descriptor in (1, 2):
        with contextlib.suppress(OSError):
            if os.path.samestat(info, os.fstat(descriptor)):
                return True
    return False


def _write_html(path, content, inputs=()):
    """Write the HTML report whole or not at all, and never over one of the inputs."""
    # A file name that is not valid text must not cost the report.
    data = content.replace("\n", os.linesep).encode("utf-8", "backslashreplace")
    try:
        info = os.stat(path)
    except FileNotFoundError:
        info = None
    if info is not None:
        if stat.S_ISREG(info.st_mode) and any(_same_file(path, source) for source in inputs):
            raise ValueError(f"--html {path} is one of the input files; choose another output file")
        # Replacing needs only a writable folder, so keep refusing a read-only report.
        # It would also detach a hard-linked report from its other names.
        if _writes_in_place(path, info) or info.st_nlink > 1 or not os.access(path, os.W_OK):
            path.write_bytes(data)
            return
    target = os.path.realpath(path)  # through a link, update what it points to
    staged = os.path.join(os.path.dirname(target), f".coverwhy-{os.urandom(8).hex()}.tmp")
    try:
        try:
            # Mode 0o666 lets the umask apply, as it does for any new file.
            descriptor = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o666)
        except PermissionError:
            if info is None:
                raise
            path.write_bytes(data)  # a writable report in a read-only folder
            return
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
            if info is not None:
                created = os.stat(staged)
                if (created.st_uid, created.st_gid) != (info.st_uid, info.st_gid):
                    # Replacing would change the owner, for example when run as root.
                    os.unlink(staged)
                    path.write_bytes(data)
                    return
                os.chmod(staged, stat.S_IMODE(info.st_mode))
            try:
                os.replace(staged, target)
            except OSError as error:
                # A mounted file, a sticky folder, or a page open in another Windows program.
                if info is None or error.errno not in (errno.EBUSY, errno.EPERM, errno.EACCES):
                    raise
                os.unlink(staged)
                path.write_bytes(data)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(staged)
            raise
    except OSError as error:  # name the report, not the temporary file
        raise OSError(error.errno, error.strerror, str(path)) from error


def _print_report(args, report):
    # GitHub's log reader obeys "##[command]" anywhere in a line, and names come from the reports.
    # The JSON escape decodes to the same text.
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        _write_report(args, report)
    sys.stdout.write(buffer.getvalue().replace("##[", "#\\u0023[" if args.json else "#\\x23["))


def _write_report(args, report):
    if not args.json and "diagnosis" in report:
        import diagnose

        print(diagnose.render_text(report["diagnosis"]))
        print()
    if args.json:
        print(json.dumps(report, indent=2))
    elif _has_diff(args):
        if "changed_line_evidence" in report:
            render(report, by_package=args.by_package)
            evidence = report["changed_line_evidence"]
            counts = evidence["counts"]
            percentage = evidence["coverage_percent"]
            display = f"{percentage}%" if percentage is not None else "N/A (incomplete evidence)"
            if "coverage_metric" in report:
                print(f"Line metric: {report['coverage_metric']} (not branch outcomes or native Clover TPC)")
            print(f"Candidate changed lines only: {counts['covered']} covered, {counts['uncovered']} missed, "
                  f"{counts['unmeasured']} unmeasured, {counts['unknown']} unknown, "
                  f"{counts['opaque_files']} opaque files ({display})")
        else:
            import pydiff

            pydiff.render_python_diff(report)
        if "changed_line_gate" in report:
            gate = report["changed_line_gate"]
            print(f"Changed-line gate: {gate['status']} ({gate['covered']}/{gate['measured']} measured; "
                  f"minimum {gate['threshold']}%)")
        for line in _scope_notices(report) + _branch_notices(report) + _indirect_notices(report):
            print(line)
    else:
        render(report, by_package=args.by_package)
        for line in _component_notices(report):
            print(line)


def _component_notices(report):
    evidence = report.get("component_evidence")
    if evidence is None:
        return []
    lines = [f"Named component evidence ({evidence['status']}), unit: {evidence['unit']}"]
    for item in evidence["components"]:
        samples = []
        for side in ("base", "head"):
            if side not in item:
                continue
            obs = item[side]
            counts = (f"{obs['observed_covered']}/{obs['observed_measured']} observed"
                      if obs["observed_measured"] is not None else "no reported files")
            score = (f" ({obs['coverage_percent']}%)" if obs["coverage_percent"] is not None
                     else " (score unavailable)")
            samples.append(f"{side}: {counts}{score}")
        lines.append(f"  {item['name']}: " + "; ".join(samples) + f" [{item['status']}]")
        if "base_only_file_count" in item:
            lines.append(f"    Base-only mapped files: {item['base_only_file_count']}; head-only mapped files: {item['head_only_file_count']}; "
                         f"common files with changed measurement counts: {item['changed_file_measurement_count']}")
        for reason in item["reasons"]:
            lines.append(f"    {reason}")
    for side, counts in evidence["membership"].items():
        lines.append(f"  {side}: {counts['overlapping_mapped_files']} overlapping mapped files; "
                     f"{counts['unassigned_mapped_files']} unassigned mapped files; {counts['unresolved_files']} unresolved files")
    return lines + evidence["limitations"]


def _indirect_notices(report):
    evidence = report.get("indirect_coverage_evidence")
    if evidence is None:
        return []
    counts = evidence["counts"]
    lines = [f"Indirect coverage review ({evidence['status']}): {counts['compared']} surviving measured lines compared; "
             f"{counts['lost']} observed losses, {counts['gained']} gains; "
             f"{counts['no_longer_measured']} left measurement, {counts['newly_measured']} entered measurement; "
             f"{counts['unknown_files']} unknown files, {counts['unmapped_report_paths']} unmapped report paths.",
             evidence["limitation"]]
    if evidence["cross_path_identity_uncertain"]:
        lines.append("Introduced/removed paths may conceal a moved identity; no cross-path loss claim is made.")
    if "indirect_coverage_gate" in report:
        gate = report["indirect_coverage_gate"]
        lines.append(f"Indirect loss gate: {gate['status']} (maximum {gate['max_loss']} surviving measured losses)")
    return lines


def _branch_notices(report):
    if "changed_branch_evidence" not in report:
        return []
    evidence = report["changed_branch_evidence"]
    counts = evidence["counts"]
    percentage = evidence["coverage_percent"]
    display = f"{percentage}%" if percentage is not None else "N/A (no complete evidence)"
    lines = [f"Changed branch outcomes ({evidence['metric']}): {counts['covered']} covered, "
             f"{counts['missed']} missed; {counts['branchless_lines']} branchless, "
             f"{counts['unknown_lines']} unknown, {counts['unmeasured_lines']} unmeasured changed lines; "
             f"{counts['opaque_files']} opaque files ({display})"]
    if "changed_branch_gate" in report:
        gate = report["changed_branch_gate"]
        lines.append(f"Changed-branch gate: {gate['status']} ({gate['covered']}/{gate['measured']} outcomes; minimum {gate['threshold']}%)")
        lines.extend(gate["failures"])
    return lines


def coverage_gaps(report, *, strict=False):
    """What a passing check on this report did not measure. Advisory text only."""
    messages = []
    hint = "A missing CI shard or partial report can cause this."
    if not strict:
        hint += " Use --strict-scope to fail when file or report lists differ."
    gone = emptied = 0
    noted = bool(report.get("notes"))
    for part in report["profiles"].values() if report.get("mode") == "directory" else (report,):
        for row in part.get("files", ()):
            if "base-only" in (row.get("scope"), row.get("status")):
                gone += 1
            elif row.get("scope") == "both" and row["before"][1] and not row["after"][1]:
                emptied += 1
        emptied += len(part.get("unmeasured_in_head", ()))
        noted = noted or bool(part.get("notes"))
    if noted:
        messages.append("used a report whose own summary disagrees with its line records, or that has other "
                        "consistency notes. Read the Note lines before relying on the result.")
    if gone:
        messages.append(f"did not cover {gone} file(s) that are only in the base report. {hint}")
    if emptied:
        messages.append(f"did not cover {emptied} file(s) that have no measured lines in head but had some in base. "
                        "--strict-scope does not detect this.")
    broken = report.get("unusable_in_base", ())
    if broken:
        messages.append(f"could not compare {len(broken)} report(s) whose base file is not a coverage report: "
                        f"{', '.join(map(repr, broken[:5]))}{', ...' if len(broken) > 5 else ''}.")
    absent = [n for n in report.get("missing_in_head", ()) if n not in report.get("unusable_in_head", ())]
    if absent:
        more = ", ..." if len(absent) > 5 else ""
        messages.append(f"did not cover {len(absent)} report(s) missing in head: "
                        f"{', '.join(map(repr, absent[:5]))}{more}. {hint}")
    return messages


def _escape_unprintable_output():
    """Show names a legacy console encoding lacks as escapes instead of crashing."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        # Windows redirected streams may use surrogateescape, which still
        # raises for valid Unicode names outside the stream's code page.
        if reconfigure is not None and getattr(stream, "errors", None) in ("strict", "surrogateescape"):
            reconfigure(errors="backslashreplace")


def _discard(stream):
    """Point a broken stream at devnull so that flushing it at exit cannot change the exit code."""
    with contextlib.suppress(OSError, ValueError), open(os.devnull, "w") as sink:
        os.dup2(sink.fileno(), stream.fileno())


class _ErrorStream:
    """stderr whose reader may leave early, as with 2>&1 | head, without changing the verdict."""

    def __init__(self, stream):
        self._stream = stream

    def write(self, text):
        try:
            return self._stream.write(text)
        except BrokenPipeError:
            _discard(self._stream)
            return len(text)

    def flush(self):
        try:
            self._stream.flush()
        except BrokenPipeError:
            _discard(self._stream)

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _report_failure(message):
    try:
        print(_printable(message), file=sys.stderr)
    except (OSError, ValueError):
        pass  # stderr is the broken stream; the exit code still reports the failure


def _exit_code(run, prefix):
    """Return run()'s exit code, or 2 when the run could not be completed or reported.

    Exit 1 means that a check failed, so an unwritable stream or exhausted memory must not end there.
    """
    original = sys.stderr
    if original is not None:
        sys.stderr = _ErrorStream(original)
    code, problem, stop = 2, None, None
    try:
        try:
            code = run()
        except SystemExit as error:  # argparse: usage errors, --help and --version
            stop, code = error, error.code
        except OverflowError:
            problem = "report counts are too large to compare"
        except MemoryError:
            problem = "out of memory"
        except OSError as error:
            problem = str(error)
        # Reported outside the handlers, after the failed run's frames are released.
        if problem is not None:
            _report_failure(f"{prefix}: {problem}")
        for stream in (sys.stdout, original):
            if stream is None:
                continue
            try:
                stream.flush()
            except BrokenPipeError:
                _discard(stream)
            except (OSError, ValueError) as error:
                _discard(stream)
                if code != 2:
                    _report_failure(f"{prefix}: cannot write output: {error}")
                    code, stop = 2, None
    finally:
        sys.stderr = original
    if stop is not None:
        raise stop
    return code


def main(argv=None):
    _escape_unprintable_output()
    return _exit_code(lambda: _run(argv), "coverwhy: error")


def _run(argv):
    parser = _argument_parser()
    # argparse echoes unrecognized arguments, which a glob can fill with a crafted file name.
    usage_error = parser.error
    parser.error = lambda message: usage_error(_printable(message))
    args = parser.parse_args(argv)
    try:
        if getattr(args, "component", ()) and _has_diff(args):
            raise ValueError("--component requires ordinary saved report files, not a diff")
        _prepare_diff(args)
        report = _build_report(args)
        failures = evaluate_thresholds(
            report, min_coverage=args.min_coverage, max_drop_pp=args.max_drop_pp
        )
        if "changed_line_gate" in report:
            failures.extend(report["changed_line_gate"]["failures"])
        if "changed_branch_gate" in report:
            failures.extend(report["changed_branch_gate"]["failures"])
        if "indirect_coverage_gate" in report:
            failures.extend(report["indirect_coverage_gate"]["failures"])
        _add_diagnosis(args, report)
        if args.html is not None:
            if _has_diff(args):
                if "changed_line_evidence" in report:
                    content = render_html(report)
                    evidence = report["changed_line_evidence"]
                    counts = evidence["counts"]
                    percentage = evidence["coverage_percent"]
                    display = f"{percentage}%" if percentage is not None else "N/A (incomplete evidence)"
                    notice = (f"Candidate changed lines only: {counts['covered']} covered, {counts['uncovered']} missed, "
                              f"{counts['unmeasured']} unmeasured, {counts['unknown']} unknown, "
                              f"{counts['opaque_files']} opaque files ({display})")
                    content = content.replace("</h1>", f'</h1><p class="notice">{_html_escape(notice)}</p>', 1)
                else:
                    import pydiff

                    content = pydiff.render_python_diff_html(report)
                if "changed_line_gate" in report:
                    gate = report["changed_line_gate"]
                    text = (f"Changed-line gate: {gate['status']} ({gate['covered']}/{gate['measured']} measured; "
                            f"minimum {gate['threshold']}%)")
                    block = f'<p class="notice">{_html_escape(text)}</p>'
                    for failure in gate["failures"]:
                        block += f'<p class="notice">{_html_escape(failure)}</p>'
                    content = content.replace("</h1>", "</h1>" + block, 1)
            else:
                content = render_html(report)
                if "diagnosis" in report:
                    content = _with_html_diagnosis(content, report["diagnosis"])
            metric_notices = _scope_notices(report) + _branch_notices(report) + _indirect_notices(report) + _component_notices(report)
            if "coverage_metric" in report:
                metric_notices.insert(0, f"Line metric: {report['coverage_metric']} (not branch outcomes or native Clover TPC)")
            if metric_notices:
                block = "".join(f'<p class="notice">{_html_escape(line)}</p>' for line in metric_notices)
                content = content.replace("</h1>", "</h1>" + block, 1)
            inputs = list(_input_files(args))
            if args.source_root is not None and (args.html.suffix.lower() == ".py" or
                    args.fmt in ("lcov", "cobertura", "jacoco", "clover")):
                root = args.source_root.resolve()
                if root in args.html.resolve().parents and args.html.exists():
                    raise ValueError(f"--html {args.html} is a source file under --source-root")
            if args.git_root is not None:
                root = args.git_root.resolve()
                output = args.html.resolve()
                # Native Git acquisition must not mutate the selected repository;
                # require output outside this worktree (and its metadata).
                if output == root or root in output.parents:
                    raise ValueError("--html must be outside --git-root for native Git acquisition")
            _write_html(args.html, content, inputs)
    except (ValueError, OSError) as error:
        parser.error(_printable(error))

    if not args.quiet:
        if sys.stdout is None:
            raise OSError("standard output is closed")
        try:
            _print_report(args, report)
            sys.stdout.flush()
        except BrokenPipeError:
            # A consumer such as head exited. Prevent a second flush at shutdown
            # without changing the result of the coverage and scope checks.
            _discard(sys.stdout)

    for message in failures:
        print(f"Threshold failed: {_printable(message)}", file=sys.stderr)
    if args.min_coverage is not None or args.max_drop_pp is not None or args.strict_scope:
        for message in coverage_gaps(report, strict=args.strict_scope):
            print(f"Warning: thresholds {_printable(message)}", file=sys.stderr)

    scope_fail = bool(args.strict_scope and report.get("scope_changed", False))
    component_fail = report.get("component_evidence", {}).get("status") == "inconclusive"
    if component_fail:
        print("Named component evidence is inconclusive; component scores and deltas were withheld where necessary.", file=sys.stderr)
    return int(bool(failures) or scope_fail or component_fail)


if __name__ == "__main__":
    sys.modules.setdefault("coverwhy", sys.modules[__name__])
    raise SystemExit(main())
