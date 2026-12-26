"""Find structured source locations in a saved, sanitized job log.

These are reported locations, not verified files, error counts or causes.
Only exact diagnostic tuples group together, and an un-coded tuple can still
represent several different problems. Traceback frames are kept in call order.
No input path is opened, normalized, resolved or evaluated here.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from typing import Any, NoReturn, Optional

from log_input import LogInputError, read_log

MAX_LINES = 100_000
MAX_LINE_CHARS = 4_096
MAX_PATH = 1_024
MAX_GROUPS = 256
MAX_REFS = 8
MAX_TRACES = 32
MAX_FRAMES = 16
MAX_GAP = 8

NOTE = (
    "These are locations and diagnostic codes printed in this log, not verified source files, "
    "unique defects, final job status or root causes. Source IDs are local to each report. "
    "Grouping uses exact sanitized path, line, column, producer, code and severity; "
    "uncoded occurrences may describe different problems. At most eight log references per group. "
    "Traceback frames preserve order; complete means a terminal exception marker was observed. "
    "Redacted, unrecognized or omitted records can hide evidence. Inspect the cited log lines locally."
)
PATH_NOTE = (
    "Path text, if explicitly included, is sensitive and untrusted. It is not validated "
    "against your checkout or safe to open automatically. Review before sharing any report."
)

_TIMESTAMP = re.compile(
    r"^\[?[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,9})?(?:Z|[+-][0-9]{2}:[0-9]{2})\]?[ \t]"
)
_SKIP = ("$ ", "+ ", "> ", "Run ", "echo ", "printf ", "# ", "::", "##[")
# Restrict relative paths to a single token; explicit relative and absolute
# paths may contain spaces. Colon-delimited shapes below disambiguate drives.
_PATH = r"(?:(?:[A-Za-z]:[/\\]|[/\\]|\.\.?[/\\])[^\r\n]*?|[^\s:]+?)"
_POS = r"[1-9][0-9]{0,8}"
_SEVERITY = r"(?:fatal error|error|warning|note)"
_C_SUFFIX = r"\.(?:[cChH]|cc|hh|cpp|cxx|hpp|hxx|CPP|CXX|m|mm|ixx)"
_JS_SUFFIX = r"\.(?:[cm]?[jt]sx?)"
_C = re.compile(
    rf"(?P<path>{_PATH}{_C_SUFFIX}):(?P<line>{_POS})(?::(?P<col>{_POS}))?: "
    rf"(?P<severity>{_SEVERITY}):(?: |$)"
)
_MSVC = re.compile(
    rf"(?:[0-9]{{1,5}}>)?(?P<path>{_PATH}{_C_SUFFIX})\((?P<line>{_POS})"
    rf"(?:,(?P<col>{_POS}))?\)\s*:\s*(?P<severity>{_SEVERITY}) "
    r"(?P<code>C[0-9]{4,5}):(?: |$)"
)
_TS = re.compile(
    rf"(?P<path>{_PATH}{_JS_SUFFIX})\((?P<line>{_POS}),(?P<col>{_POS})\): "
    r"(?P<severity>error|warning) (?P<code>TS[0-9]{3,5}):(?: |$)"
)
_TS_PRETTY = re.compile(
    rf"(?P<path>{_PATH}{_JS_SUFFIX}):(?P<line>{_POS}):(?P<col>{_POS}) - "
    r"(?P<severity>error|warning) (?P<code>TS[0-9]{3,5}):(?: |$)"
)
_GO = re.compile(
    rf"(?P<path>{_PATH}\.go):(?P<line>{_POS}):(?P<col>{_POS}): "
    r'(?:undefined: |syntax error: |cannot use |declared and not used: |'
    r'not enough arguments in call to |too many arguments in call to |'
    r'missing return\b|cannot import |"[^"]+" imported and not used\b|'
    r'invalid (?:operation|argument|use of)\b|cannot assign to )'
)
_RUST = re.compile(r"^(?P<severity>error|warning)(?:\[(?P<code>E[0-9]{4})\])?: ")
_RUST_ARROW = re.compile(
    rf"-->\s+(?P<path>{_PATH}\.rs):(?P<line>{_POS}):(?P<col>{_POS})\Z"
)
_NODE_SOURCE = re.compile(
    rf"(?P<path>(?:file://)?{_PATH}\.(?:[cm]?js|jsx)):(?P<line>{_POS})\Z"
)
_FRAME = re.compile(rf'File "(?P<path>[^"]+)", line (?P<line>{_POS})(?:, in .+)?\Z')
_EXCEPTION = re.compile(r"^(?P<name>(?:[A-Za-z_][A-Za-z_0-9]*\.)*[A-Za-z_][A-Za-z_0-9]*)(?::|$)")
_KNOWN_EXCEPTIONS = frozenset({
    "AssertionError", "AttributeError", "EOFError", "FileNotFoundError", "IndexError",
    "ImportError", "ModuleNotFoundError", "KeyError", "MemoryError", "NameError", "OSError",
    "PermissionError", "RecursionError", "RuntimeError", "StopIteration", "StopAsyncIteration",
    "SyntaxError", "IndentationError", "TabError", "TypeError", "UnicodeDecodeError",
    "UnicodeEncodeError", "UnicodeError", "ValueError", "ZeroDivisionError", "OverflowError",
    "UnboundLocalError", "NotImplementedError", "TimeoutError", "ConnectionError",
    "ConnectionRefusedError", "ConnectionResetError", "BrokenPipeError", "SystemExit", "Exception",
    "KeyboardInterrupt", "SystemError", "BaseException",
})
# C-family warnings have free-text tags. Preserve only these recognized tags;
# a custom producer can put arbitrary strings in the syntax of a warning flag.
_C_WARNINGS = frozenset({
    "-Wunused-variable", "-Wunused-parameter", "-Wunused-function", "-Wreturn-type",
    "-Wimplicit-function-declaration", "-Wformat", "-Wformat-security",
    "-Wconversion", "-Wsign-conversion", "-Wshadow", "-Wdeprecated-declarations",
    "-Wmisleading-indentation", "-Wuninitialized", "-Wmaybe-uninitialized",
    "-Werror=unused-variable", "-Werror=implicit-function-declaration",
})
_WARNING_TAG = re.compile(r"\[(-W[a-zA-Z0-9_=-]{1,64})\]\Z")
_PRODUCER_LABELS = {
    "c_family": "C/C++ compiler diagnostic",
    "msvc": "MSVC compiler diagnostic",
    "typescript": "TypeScript compiler diagnostic (JS or TS)",
    "node_syntax": "JavaScript syntax exception marker",
    "go": "Go compiler diagnostic",
    "rust": "Rust compiler diagnostic",
}


def _safe_path(path: str) -> bool:
    # The caller supplies sanitized text. Never group redaction collisions or
    # retain terminal control sequences in an optional path view.
    return (
        0 < len(path) <= MAX_PATH
        and "[REDACTED]" not in path
        and all(unicodedata.category(ch) not in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in path)
    )


def _exception_type(line: str) -> Optional[str]:
    if line.startswith((" ", "\t")):
        return None  # likely an excerpt, not an exception line
    match = _EXCEPTION.match(line)
    if match is None:
        return None
    name = match["name"]
    if name in _KNOWN_EXCEPTIONS:
        return name
    if name.endswith(("Error", "Exception", "Interrupt")):
        return "other_exception"  # never leak names of custom classes
    return None


class _Collector:
    def __init__(self, show_paths: bool) -> None:
        self.show_paths = show_paths
        self.groups: dict[tuple[Any, ...], dict[str, Any]] = {}
        self.source_ids: dict[str, str] = {}
        self.sources: list[dict[str, str]] = []
        self.traces: list[dict[str, Any]] = []
        self.counts = {
            "diagnostic_occurrences": 0,
            "retained_diagnostic_occurrences": 0,
            "omitted_diagnostic_occurrences": 0,
            "withheld_locations": 0,
            "tracebacks_seen": 0,
            "omitted_tracebacks": 0,
            "traceback_frames_seen": 0,
            "omitted_frames": 0,
            "uninspected_lines": 0,
        }
        self.active_trace: Optional[dict[str, Any]] = None
        self.trace_gap = 0
        self.pending_rust: Optional[tuple[str, Optional[str], int]] = None
        self.pending_node: Optional[tuple[str, int, int]] = None
        self.node_caret = False
        self.trace_retained = False

    def _source(self, path: str) -> str:
        if path not in self.source_ids:
            sid = f"source-{len(self.source_ids) + 1}"
            self.source_ids[path] = sid
            entry = {"id": sid}
            if self.show_paths:
                entry["path"] = path
            self.sources.append(entry)
        return self.source_ids[path]

    def _diagnostic(
        self, producer: str, severity: str, code: Optional[str], path: str,
        source_line: int, column: Optional[int], log_line: int,
        detail_line: Optional[int] = None, confirmation_line: Optional[int] = None,
    ) -> None:
        self.counts["diagnostic_occurrences"] += 1
        if not _safe_path(path):
            self.counts["withheld_locations"] += 1
            self.counts["omitted_diagnostic_occurrences"] += 1
            return
        key = (producer, path, source_line, column, severity, code)
        if key not in self.groups:
            if len(self.groups) >= MAX_GROUPS:
                self.counts["omitted_diagnostic_occurrences"] += 1
                return
            self.groups[key] = {
                "producer": producer, "description": _PRODUCER_LABELS[producer],
                "severity": severity, "code": code, "source_id": self._source(path),
                "source_line": source_line, "column": column,
                "count": 0, "log_refs": [],
            }
        row = self.groups[key]
        row["count"] += 1
        self.counts["retained_diagnostic_occurrences"] += 1
        if len(row["log_refs"]) < MAX_REFS:
            row["log_refs"].append(
                {"start_line": log_line, "location_line": detail_line or log_line,
                 "confirmation_line": confirmation_line or log_line}
            )

    def _from_match(
        self, match: re.Match[str], producer: str, log_line: int, text: str,
    ) -> None:
        groups = match.groupdict()
        severity = (groups.get("severity") or "error").replace(" ", "_")
        code = groups.get("code")
        if producer == "c_family":
            tag = _WARNING_TAG.search(text)
            if tag and tag[1] in _C_WARNINGS:
                code = tag[1]
        self._diagnostic(
            producer, severity, code, match["path"], int(match["line"]),
            int(match["col"]) if groups.get("col") else None, log_line,
        )

    def _finish_trace(self, exception: Optional[str] = None, line: Optional[int] = None) -> None:
        if self.active_trace is None:
            return
        trace = self.active_trace
        trace["exception_type"] = exception
        trace["exception_log_line"] = line
        trace["complete"] = exception is not None
        self.active_trace = None
        self.trace_retained = False
        self.trace_gap = 0

    def _start_trace(self, n: int) -> None:
        self._finish_trace()
        self.counts["tracebacks_seen"] += 1
        retained = len(self.traces) < MAX_TRACES
        trace: dict[str, Any] = {
            "start_line": n, "complete": False, "exception_type": None,
            "exception_log_line": None, "frames": [], "omitted_frames": 0,
        }
        self.active_trace = trace
        self.trace_retained = retained
        self.trace_gap = 0
        if retained:
            self.traces.append(trace)
        else:
            self.counts["omitted_tracebacks"] += 1

    def _trace_line(self, line: str, text: str, n: int) -> bool:
        """Consume only contiguous ordinary Python traceback records."""
        if text == "Traceback (most recent call last):":
            self._start_trace(n)
            return True
        trace = self.active_trace
        if trace is None:
            return False
        frame = _FRAME.fullmatch(text)
        if frame is not None:
            self.trace_gap = 0
            self.counts["traceback_frames_seen"] += 1
            path = frame["path"]
            usable = _safe_path(path)
            if not usable:
                self.counts["withheld_locations"] += 1
            if not usable or not self.trace_retained or len(trace["frames"]) >= MAX_FRAMES:
                trace["omitted_frames"] += 1
                self.counts["omitted_frames"] += 1
            else:
                trace["frames"].append({
                    "source_id": self._source(path), "source_line": int(frame["line"]),
                    "log_line": n,
                })
            return True
        exception = _exception_type(line)
        if exception is not None:
            self._finish_trace(exception, n)
            return True
        self.trace_gap += 1
        if line.startswith((" ", "\t")) and self.trace_gap <= MAX_GAP:
            return True
        self._finish_trace()
        return False

    def consume(self, raw: str, n: int) -> None:
        if len(raw) > MAX_LINE_CHARS:
            self.counts["uninspected_lines"] += 1
            self._finish_trace()
            self.pending_rust = self.pending_node = None
            return
        line = _TIMESTAMP.sub("", raw, count=1)
        if line.startswith("##[error]"):
            line = line[len("##[error]"):]
        text = line.strip()
        if text.startswith(_SKIP):
            self._finish_trace()
            self.pending_rust = self.pending_node = None
            return
        if self._trace_line(line, text, n):
            self.pending_rust = self.pending_node = None
            return

        if self.pending_rust:
            severity, code, start = self.pending_rust
            self.pending_rust = None
            match = _RUST_ARROW.fullmatch(text)
            if match and n == start + 1:
                self._diagnostic(
                    "rust", severity, code, match["path"], int(match["line"]),
                    int(match["col"]), start, detail_line=n,
                )
                return
        if self.pending_node:
            path, pos, start = self.pending_node
            if 2 <= n - start <= 4 and self.node_caret and line.startswith("SyntaxError:"):
                self.pending_node = None
                self._diagnostic("node_syntax", "error", "SyntaxError", path, pos, None,
                                 start, confirmation_line=n)
                return
            if n - start == 2 and re.fullmatch(r"\^+", text):
                self.node_caret = True
                return
            if n - start >= 4:
                self.pending_node = None
        for regex, producer in (
            (_MSVC, "msvc"), (_C, "c_family"), (_TS, "typescript"),
            (_TS_PRETTY, "typescript"), (_GO, "go"),
        ):
            match = regex.match(text)
            if match is not None:
                self.pending_node = None
                self._from_match(match, producer, n, text)
                return
        if rust := _RUST.match(text):
            self.pending_rust = (rust["severity"], rust["code"], n)
            self.pending_node = None
            return
        if node := _NODE_SOURCE.fullmatch(text):
            self.pending_node = (node["path"], int(node["line"]), n)
            self.node_caret = False

    def result(self) -> dict[str, Any]:
        self._finish_trace()
        return {
            "diagnostics": list(self.groups.values()), "tracebacks": self.traces,
            "sources": self.sources, "counts": self.counts,
            "limited": any(self.counts[key] for key in (
                "omitted_diagnostic_occurrences", "omitted_frames", "omitted_tracebacks",
                "uninspected_lines",
            )),
            "paths_included": self.show_paths, "interpretation": NOTE,
            "path_safety": PATH_NOTE,
        }


def analyze_locations(lines: list[str], *, show_paths: bool = False) -> dict[str, Any]:
    """Analyze physical lines already normalized/redacted by log_input.read_log.

    Never pass unsanitized file content into this API when including paths.
    Paths are omitted by default, not inferred from the machine filesystem.
    """
    state = _Collector(show_paths)
    for index in range(min(MAX_LINES, len(lines))):
        state.consume(lines[index], index + 1)
    state.counts["uninspected_lines"] += max(0, len(lines) - MAX_LINES)
    return state.result()


def _render(result: dict[str, Any]) -> str:
    counts = result["counts"]
    rows = [f"{counts['retained_diagnostic_occurrences']} recognized diagnostic occurrence(s) "
            f"in {len(result['diagnostics'])} retained location group(s)."]
    names = {s["id"]: json.dumps(s["path"], ensure_ascii=True)
             for s in result["sources"] if "path" in s}
    for diag in result["diagnostics"][:10]:
        sid = diag["source_id"]
        position = f"{names.get(sid, sid)}:{diag['source_line']}"
        if diag["column"] is not None:
            position += f":{diag['column']}"
        code = f" ({diag['code']})" if diag["code"] else ""
        refs = ", ".join(str(ref["location_line"]) for ref in diag["log_refs"])
        rows.append(f"- {diag['description']}: {diag['severity']}{code}, {position}; "
                    f"{diag['count']} occurrence(s), log location lines {refs}.")
    if len(result["diagnostics"]) > 10:
        rows.append("Showing 10 retained groups; --json includes all retained groups.")
    rows.append(f"{counts['tracebacks_seen']} traceback header(s).")
    for trace in result["tracebacks"][:3]:
        outcome = trace["exception_type"] or "exception marker unavailable"
        rows.append(f"- Trace starting at log line {trace['start_line']}: {outcome}.")
        for frame in trace["frames"][:4]:
            sid = frame["source_id"]
            rows.append(f"  {names.get(sid, sid)}:{frame['source_line']} (log line {frame['log_line']}).")
        if len(trace["frames"]) > 4:
            rows.append("  Additional retained frames are in --json.")
    if len(result["tracebacks"]) > 3:
        rows.append("Showing 3 retained tracebacks; --json includes all retained tracebacks.")
    if result["limited"]:
        rows.append("Some evidence was omitted or withheld: use --json for counts.")
    rows.extend([NOTE, PATH_NOTE])
    return "\n".join(rows)


class _ArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-logs locations: invalid arguments; see --help\n")


def main(argv: Optional[list[str]] = None) -> int:
    parser = _ArgumentParser(
        prog="coverwhy-logs locations", description="Report locations printed in a saved UTF-8 job log.",
    )
    parser.add_argument("log", help="local log or '-' for piped stdin")
    parser.add_argument("--show-paths", action="store_true", help="include untrusted path text (keep private)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.log == "-" and sys.stdin.isatty():
            raise LogInputError("'-' requires redirected or piped text")
        records = read_log(args.log)
        if not any(line.strip() for line in records):
            raise LogInputError("log contains no nonblank text")
    except LogInputError as exc:
        print(f"coverwhy-logs locations: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError):
        print("coverwhy-logs locations: cannot read this local log", file=sys.stderr)
        return 2
    result = analyze_locations(records, show_paths=args.show_paths)
    output = json.dumps(result, ensure_ascii=True, indent=2) if args.json else _render(result)
    try:
        print(output, flush=True)
    except BrokenPipeError:
        # Stop cleanly without a late stdout flush traceback.
        with open(os.devnull, "w", encoding="utf-8") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
