"""Opt-in branch and function gates for ``coverwhy-check``.

Two metrics, never added to lines, statements or each other:

``branches``   branch outcomes the producer reports as taken / outcomes reported
``functions``  functions the producer reports as entered / functions reported

Neither says "fully covered". A file without positive evidence for a metric makes
every gate that includes it inconclusive; a measured file with none is zero
applicable, which is ``not_applicable`` rather than 0% or 100%.
"""
from __future__ import annotations

import ast
import re
from fractions import Fraction
from typing import Any, Callable, Optional

from coverwhy import parse_threshold

# Gate key -> (check kind prefix, formats whose native reports identify it).
METRICS = {
    "branches": ("branch", ("lcov", "coverage-py", "cobertura", "jacoco", "jacoco-grouped")),
    "functions": ("function", ("lcov", "jacoco", "gcov-json", "jacoco-grouped")),
}


def requested(config: dict, flag: str) -> list:
    """Metrics to collect for a flag: totals and selected components use it."""
    shared = [config["gates"], *(c["gates"] for c in config["components"].values()
                                if c.get("flags") is None or flag in c["flags"])]
    return [m for m in METRICS if any(m in gates for gates in (*shared, config["flags"][flag]["gates"]))]


def _functions_module() -> Any:
    import coverwhy_function_evidence

    return coverwhy_function_evidence


def _module(metric: str) -> Any:
    if metric == "branches":
        import coverwhy_branch_evidence

        return coverwhy_branch_evidence
    return _functions_module()


def parse(data: bytes, fmt: str, metric: str) -> tuple:
    """({raw path: evidence}, report-level problem or None)."""
    if fmt not in METRICS[metric][1]:
        return {}, f"{fmt} reports do not identify {metric}"
    module = _module(metric)
    try:
        parsed = (module.parse_branches if metric == "branches" else module.parse_functions)(data, fmt)
    except (ValueError, UnicodeError) as error:
        return {}, str(error)
    return parsed["files"], None


def _parse_validated_lcov(context: tuple, metric: str) -> tuple:
    """Consume the current bounded LCOV report's private validated context."""
    module = _module(metric)
    try:
        return module._validated_lcov_metrics(*context), None
    except (ValueError, UnicodeError) as error:
        return {}, str(error)


def _unknown(fmt: str, reason: str) -> dict:
    return {"status": "unavailable", "reason": reason, "fmt": fmt}


def last_line(metric: str, evidence: dict) -> int:
    """Largest source line the evidence names, to reject stale reports."""
    if evidence.get("status") != "measured":
        return 0
    if metric == "branches":
        return max([key[0] for key in evidence["outcomes"]] + list(evidence["aggregates"]), default=0)
    return max(evidence.get("native_end_line", 0),
               max((line for line, _ in evidence["functions"]), default=0))


def add(target: dict, path: str, evidence: Optional[dict], fmt: str, metric: str) -> None:
    """Merge one shard's evidence for a file. Unknown in any shard stays unknown."""
    if evidence is None:
        incoming = _unknown(fmt, f"no {metric} evidence for this file in one of its reports")
    else:
        incoming = {**evidence, "fmt": fmt}
    old = target.get(path)
    if old is None:
        target[path] = incoming
        return
    if old["status"] != "measured":
        return
    if incoming["status"] != "measured":
        target[path] = incoming
    elif old["fmt"] != fmt:
        target[path] = _unknown(fmt, f"{metric} identities from {old['fmt']} and {fmt} cannot be combined")
    else:
        module = _module(metric)
        merge = module.merge_branches if metric == "branches" else module.merge_functions
        merged, reason = merge(old, incoming)
        target[path] = _unknown(fmt, reason) if reason else {**merged, "fmt": fmt}


def union(flags: dict, metric: str) -> dict:
    files: dict = {}
    for flag in flags.values():
        if flag["carried"] is not None:
            continue
        for path, evidence in flag.get("metrics", {}).get(metric, {}).items():
            add(files, path, evidence, evidence["fmt"], metric)
    return files


def totals(metric: str, evidence: dict, lines: Optional[set]) -> tuple:
    module = _module(metric)
    return (module.branch_totals if metric == "branches" else module.function_totals)(evidence, lines)


def _python_spans(data: bytes, metric: str) -> dict:
    """{line a producer may report: every line of that declaration or condition}."""
    spans: dict = {}
    node: Any
    for node in ast.walk(ast.parse(data.decode("utf-8-sig"))):
        if metric == "functions" and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
            body = node.body[0].lineno
            header = set(range(first, body + 1))
            for line in (node.lineno, body):  # coverage.py reports the first body line
                spans.setdefault(line, set()).update(header)
        elif metric == "branches":
            if isinstance(node, (ast.If, ast.While)):
                end = node.test.end_lineno
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                end = node.iter.end_lineno
            elif type(node).__name__ == "Match":
                # coverage.py records each decision on its own case line.
                subject = set(range(node.lineno, node.subject.end_lineno + 1))
                for case in node.cases:
                    first = case.pattern.lineno
                    last = case.guard.end_lineno if case.guard else case.pattern.end_lineno
                    header = subject | set(range(first, last + 1))
                    for line in (node.lineno, first):
                        spans.setdefault(line, set()).update(header)
                continue
            else:
                continue
            spans.setdefault(node.lineno, set()).update(range(node.lineno, (end or node.lineno) + 1))
    return spans


_C_TOKEN = re.compile(rb'//[^\n]*|/\*.*?\*/|`[^`]*`|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'', re.S)


def _blank(data: bytes) -> list:
    """Source lines with comments removed and literals emptied, line numbers kept."""
    def blank(match):
        text = match.group(0)
        return b"\n" * text.count(b"\n") if text.startswith((b"//", b"/*")) else b"x" + b"\n" * text.count(b"\n")
    return _C_TOKEN.sub(blank, data.replace(b"\r\n", b"\n")).split(b"\n")


def _brace_header(text: list, start: int) -> set:
    """A reported line plus the signature above it (JaCoCo reports the first body line).

    Blank lines are skipped until the opening brace has been passed. The walk
    stops at the end of an earlier statement, block or preprocessor line.
    """
    found = {start}
    opened = False
    for number in range(start - 1, max(start - 41, 0), -1):
        line = text[number - 1].strip() if number <= len(text) else b""
        if not line:
            if opened:
                break
            continue  # a blank line is not part of the signature
        if line.endswith((b";", b"}")) or line.startswith(b"#") or (line.endswith(b"{") and opened):
            break
        opened = opened or line.endswith(b"{")
        found.add(number)
    return found


_CPP_HEADER_SUFFIXES = (".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".h++", ".H",
                        ".inl", ".ipp", ".tpp", ".tcc", ".cppm")
_HEADER_QUALIFIER = re.compile(rb"(?:const|volatile|override|final|noexcept)\b|&&?")
_HEADER_TYPE = re.compile(rb"[A-Za-z_][A-Za-z_0-9:\s<>,*&]*")
_HEADER_NAME = re.compile(rb"[A-Za-z_][A-Za-z_0-9]*(?:::[A-Za-z_][A-Za-z_0-9]*)*")
_HEADER_CONTROLS = {b"if", b"for", b"while", b"switch", b"return", b"co_return", b"catch",
                    b"throw", b"else", b"do", b"case", b"new", b"delete", b"sizeof", b"static_assert"}


def _space(text: bytes, offset: int) -> int:
    while offset < len(text) and text[offset] in b" \t\r\n\v\f":
        offset += 1
    return offset


def _close_delimiter(text: bytes, offset: int, opening: int, closing: int) -> Optional[int]:
    depth = 0
    for i in range(offset, len(text)):
        if text[i] == opening:
            depth += 1
        elif text[i] == closing:
            depth -= 1
            if not depth:
                return i + 1
    return None


def _header_end(text: bytes, offset: int) -> Optional[int]:
    """First top-level brace or statement boundary, ignoring balanced expressions."""
    while offset < len(text):
        token = text[offset]
        if token in (ord("{"), ord("}"), ord(";")):
            return offset
        if token in (ord("("), ord("[")):
            closed = _close_delimiter(text, offset, token, ord(")") if token == ord("(") else ord("]"))
            if closed is None:
                return None
            offset = closed
        else:
            offset += 1
    return None


def _forward_brace_header(text: list, start: int) -> tuple[set, set]:
    """Return (bound header, unresolved plausible header) for a C/C++ LCOV start.

    The scan is bounded to 41 lines / 64 KiB and recognizes ordinary typed
    declarations, simple trailing return types, noexcept expressions and
    constructor initializer lists. Anything plausible but unbound is not
    treated as a measured declaration: an edit in that span is inconclusive.
    Calls and declarations ending in a top-level semicolon are not definitions.
    """
    if not 1 <= start <= len(text):
        return set(), set()
    opening = text[start - 1].find(b"(")
    prefix = text[start - 1][:opening].strip()
    if (opening < 0 or not prefix or any(c in prefix for c in b";{}=.")
            or prefix.split()[0] in _HEADER_CONTROLS):
        return set(), set()
    typed = b" " in prefix or b"\t" in prefix or b"::" in prefix
    if not typed:
        if not _HEADER_NAME.fullmatch(prefix):
            return set(), set()
        # GCC's reported start may be the name below a separate return type.
        for earlier in range(start - 1, max(start - 4, 0), -1):
            previous = text[earlier - 1].strip()
            if previous:
                typed = bool(_HEADER_TYPE.fullmatch(previous)) and previous.split()[0] not in _HEADER_CONTROLS
                break
    stop = min(start + 40, len(text))
    parts = []
    remaining = 65536
    for line in text[start - 1:stop]:
        part = line[:remaining]
        parts.append(part)
        remaining -= len(part) + 1
        if remaining <= 0:
            break
    window = b"\n".join(parts)

    def span(offset: int) -> set:
        return set(range(start, start + window[:offset].count(b"\n") + 1))

    def bound(offset: int) -> tuple[set, set]:
        found = span(offset)
        return (found, set()) if typed else (set(), found)

    def unresolved(offset: int) -> tuple[set, set]:
        ending = _header_end(window, offset)
        if ending is not None:
            if window[ending] in (ord(";"), ord("}")):
                return set(), set()  # ordinary statement or declaration
            return set(), span(ending)
        # The bounded scan could not establish where the definition starts.
        return set(), set(range(start, stop + 1))

    close = _close_delimiter(window, opening, ord("("), ord(")"))
    if close is None:
        return set(), set(range(start, stop + 1))
    cursor = _space(window, close)
    while True:
        qualifier = _HEADER_QUALIFIER.match(window, cursor)
        if qualifier is None:
            break
        cursor = _space(window, qualifier.end())
        if qualifier[0] == b"noexcept" and window[cursor:cursor + 1] == b"(":
            expression = _close_delimiter(window, cursor, ord("("), ord(")"))
            if expression is None:
                return unresolved(close)
            cursor = _space(window, expression)

    if window[cursor:cursor + 2] == b"->":
        ending = _header_end(window, cursor + 2)
        if ending is not None and window[ending] == ord("{") and _HEADER_TYPE.fullmatch(
                window[cursor + 2:ending].strip()):
            return bound(ending)
        return unresolved(close)

    if window[cursor:cursor + 1] == b":" and window[cursor:cursor + 2] != b"::":
        cursor = _space(window, cursor + 1)
        # A constructor initializer brace is not the function's body.
        while cursor < len(window):
            member = _HEADER_NAME.match(window, cursor)
            if member is None:
                return unresolved(close)
            cursor = _space(window, member.end())
            token = window[cursor:cursor + 1]
            if token not in (b"(", b"{"):
                return unresolved(close)
            initializer = _close_delimiter(window, cursor, token[0], ord(")") if token == b"(" else ord("}"))
            if initializer is None:
                return unresolved(close)
            cursor = _space(window, initializer)
            if window[cursor:cursor + 1] != b",":
                break
            cursor = _space(window, cursor + 1)

    if window[cursor:cursor + 1] == b"{":
        return bound(cursor)
    return unresolved(close)


def widen(metric: str, path: str, evidence: dict, added: set, data: Optional[bytes]) -> Optional[set]:
    """Added lines plus the reported lines whose declaration or condition was edited."""
    if data is None:
        return None
    if metric == "functions":
        reported = {line for line, _ in evidence["functions"]}
    else:
        reported = {line for line, _ in evidence["outcomes"]} | set(evidence["aggregates"])
    if path.endswith((".py", ".pyw")):
        try:
            spans = _python_spans(data, metric)
        except (SyntaxError, ValueError, RecursionError):
            return None
    elif metric == "functions":
        text = _blank(data)
        spans = {line: _brace_header(text, line) for line in reported}
        if evidence.get("fmt") in ("lcov", "gcov-json") and path.lower().endswith(_CPP_HEADER_SUFFIXES):
            for line in reported:
                bound, unresolved = _forward_brace_header(text, line)
                if line not in added and unresolved & added:
                    return None
                spans[line].update(bound)
    else:
        return added
    return added | {line for line in reported if spans.get(line, set()) & added}


def count(metric: str, files: dict, paths: dict, read: Callable) -> tuple:
    """(covered, total, problems) over {path: added lines, or None for the whole file}."""
    covered = total = 0
    problems = []
    measured_families: set[str] = set()
    if metric == "functions":
        selected = [files[p] for p in paths if p in files and files[p]["status"] == "measured"]
        native = [item for item in selected if item.get("fmt") == "gcov-json"]
        # Keep the new observed GCC function metric in a compatible producer
        # scope. Do not invent cross-format function-entry percentages.
        if native and (len(native) != len(selected)
                       or len({item.get("native_producer") for item in native}) != 1
                       or any(not item.get("native_producer") for item in native)):
            return 0, 0, [(None, "native gcov function gates require one compatible producer format and version")]
    for path, lines in paths.items():
        evidence = files.get(path)
        if evidence is None or evidence["status"] != "measured":
            reason = evidence.get("reason") if evidence else None
            problems.append((path, f"{METRICS[metric][0]} evidence {evidence['status'] if evidence else 'unavailable'}"
                             + (f": {reason}" if reason else "")))
            continue
        if lines is not None and metric == "functions" and any(line == 0 for line, _ in evidence["functions"]):
            problems.append((path, "functions without a declaration line cannot be matched to changed lines"))
            continue
        if lines is not None:
            lines = widen(metric, path, evidence, lines, read(path))
            if lines is None:
                problems.append((path, "source cannot reliably locate changed declarations or conditions"))
                continue
        found, among = totals(metric, evidence, lines)
        if among:
            fmt = evidence.get("fmt")
            # Group qualification changes source identity, not native JaCoCo
            # outcome/entry semantics. Other known report formats need
            # separate project/patch gates; LCOV cannot identify its producer.
            if fmt is not None:
                measured_families.add("jacoco" if fmt == "jacoco-grouped" else fmt)
        covered += found
        total += among
    if len(measured_families) > 1:
        return 0, 0, [*problems, (None, f"{metric} gate combines different report format families; "
                                  "use separate compatible flag or component gates")]
    return covered, total, problems


def check_scope(metric: str, gates: dict, files: dict, line_files: dict, keep: Callable,
                added: Optional[dict], blocked: bool, percent: Callable, read: Callable) -> tuple:
    """Gate one scope. Returns (row, [(kind, threshold, status, actual)], problems).

    ``line_files`` defines which files belong to the scope; ``added`` is
    {path: set of added lines} or None when there is no diff.
    """
    prefix = METRICS[metric][0]
    row: dict = {}
    checks = []
    problems: list = []
    for kind in ("project", "patch"):
        if "min" not in gates.get(kind, {}):
            continue
        threshold = gates[kind]["min"]
        paths: Optional[dict]
        if kind == "project":
            paths = {p: None for p in line_files if keep(p)}
        else:
            paths = None if added is None else {p: lines for p, lines in added.items() if keep(p)}
        if paths is None:
            covered = total = 0
            found = [(None, f"a diff is required for a {metric} patch gate")]
        else:
            covered, total, found = count(metric, files, paths, read)
            if kind == "project" and not paths:
                found = [(None, f"no measured source files for this {metric} gate")]
        problems.extend(found)
        actual = None
        if blocked or found:
            status = "inconclusive"
        elif not total:
            status = "not_applicable"
        else:
            actual = percent(covered, total)
            minimum = parse_threshold(threshold, name="min")
            status = "pass" if Fraction(covered * 100, total) >= minimum else "fail"
        row[kind] = {"covered": covered, "measured": total, "percent": actual, "status": status}
        checks.append((f"{prefix}_{kind}", threshold, status, actual))
    return row, checks, problems
