"""Bounded saved producer report adapters; no linter or repository execution."""
from __future__ import annotations

from collections import Counter
import io
import re
import xml.etree.ElementTree as ET
from typing import Optional

from coverwhy_quality import (
    MAX_BYTES, MAX_COORD, MAX_FINDINGS, MAX_INVENTORY, MAX_MESSAGE, Finding, QualityError, Report,
    _array, _document, _integer, _location, _message_text, _obj, _str,
    parse_report,
)

ADAPTER_FORMATS = ("pycodestyle", "pyflakes", "flake8", "pylint-json", "checkstyle-xml", "pylint-json2", "pylint-text", "checkstyle-text", "clang-format", "custom-json")
ERROR = "Unsupported, malformed or ambiguous saved checker report."
_POSITION = re.compile(r":([1-9][0-9]{0,9}):([1-9][0-9]{0,9}): ")
_CODE = re.compile(r"([A-Z][0-9]{2,5}) (.+)", re.ASCII)
_PYLINT_CODE = re.compile(r"[CRWEFI][0-9]{4}", re.ASCII)
_PYLINT_LEVELS = {"convention": ("C", "note"), "refactor": ("R", "note"),
                  "warning": ("W", "warning"), "error": ("E", "error"),
                  "fatal": ("F", "error"), "info": ("I", "info")}


def _require(ok: bool) -> None:
    if not ok:
        raise QualityError(ERROR)


def _path(raw: object) -> str:
    value = _str(raw, "checker path")
    # Colon-delimited text cannot distinguish a colon within a filename
    # from a coordinate. Only a native drive prefix is supported.
    tail = value[2:] if re.match(r"^[A-Za-z]:[/\\]", value) else value
    _require(":" not in tail)
    return value


def _coord(value: object, *, zero_based: bool = False) -> int:
    return _integer(value, "checker location", minimum=0 if zero_based else 1,
                    maximum=MAX_COORD - int(zero_based)) + int(zero_based)


def _text(data: bytes, fmt: str) -> Report:
    value = data.decode("utf-8-sig")
    # Do not treat unexpected console output, syntax-error excerpts, progress,
    # blank internal lines, or colored console formatting as a clean report.
    lines = value.split("\n")
    if lines[-1] == "":
        lines.pop()
    _require(len(lines) <= MAX_FINDINGS)
    findings: list[Finding] = []
    complete = True
    for raw in lines:
        raw = raw[:-1] if raw.endswith("\r") else raw
        _require(bool(raw) and len(raw) <= MAX_MESSAGE + 4096)
        matches = list(_POSITION.finditer(raw))
        _require(len(matches) == 1)
        match = matches[0]
        path = _path(raw[:match.start()])
        line = _coord(int(match.group(1)))
        col = _coord(int(match.group(2)))
        message = raw[match.end():]
        code: Optional[str] = None
        if fmt != "pyflakes":
            parsed = _CODE.fullmatch(message)
            _require(parsed is not None)
            assert parsed is not None
            code, message = parsed.groups()
            # E9xx errors in flake8/pycodestyle indicate a potentially
            # unanalyzed file. Keep the finding but prevent a clean gate.
            if code.startswith("E9"):
                complete = False
        _require(bool(message))
        # Native Pyflakes does not emit a stable rule ID; do not invent one.
        findings.append(Finding(("", path), code, "unspecified", line, col, None, None,
                                (_message_text(message, "checker message"),), len(findings) + 1))
    return Report(fmt, fmt, None, tuple(findings), complete=complete,
                  scope_notes=("saved_report_has_no_clean_file_inventory",))


def _pylint(data: bytes, fmt: str) -> Report:
    findings: list[Finding] = []
    complete = True
    document = _document(data)
    counts: Counter[str] = Counter()
    expected: Optional[dict[str, int]] = None
    if fmt == "pylint-json2":
        doc = _obj(document, "pylint json2 report")
        stats = _obj(doc.get("statistics"), "pylint statistics")
        raw_counts = _obj(stats.get("messageTypeCount"), "pylint counts")
        _require(set(raw_counts) == set(_PYLINT_LEVELS))
        expected = {k: _integer(v, "pylint count", maximum=MAX_FINDINGS) for k, v in raw_counts.items()}
        _integer(stats.get("modulesLinted"), "pylint modules")
        document = doc.get("messages")
    for item in _array(document, "pylint messages", MAX_FINDINGS):
        row = _obj(item, "pylint message")
        kind = _str(row.get("type"), "pylint type")
        _require(kind in _PYLINT_LEVELS)
        prefix, severity = _PYLINT_LEVELS[kind]
        counts[kind] += 1
        rule = _str(row.get("messageId" if fmt == "pylint-json2" else "message-id"), "pylint message ID")
        _require(bool(_PYLINT_CODE.fullmatch(rule)) and rule.startswith(prefix))
        path = _path(row.get("path"))
        if fmt == "pylint-json2":
            absolute = _path(row.get("absolutePath")).replace("\\", "/")
            relative = path.replace("\\", "/")
            is_absolute = relative.startswith("/") or bool(re.match(r"^[A-Za-z]:/", relative))
            _require(absolute == relative if is_absolute else absolute.endswith("/" + relative))
            _require(absolute.startswith("/") or bool(re.match(r"^[A-Za-z]:/", absolute)))
        _str(row.get("symbol"), "pylint symbol")
        message = _message_text(row.get("message"), "pylint message")
        line_value = _integer(row.get("line"), "pylint line")
        col: Optional[int] = _coord(row.get("column"), zero_based=True)
        end_line = _coord(row["endLine"]) if row.get("endLine") is not None else None
        end_col = _coord(row["endColumn"], zero_based=True) if row.get("endColumn") is not None else None
        if line_value == 0:
            # Module-level messages cannot be bound to a textual source line.
            _require(end_line is None and end_col is None)
            line: Optional[int] = None
            col = None
            complete = False
        else:
            line = line_value
        if kind == "fatal":
            complete = False
        findings.append(Finding(("", path), rule, severity, *_location(line, col, end_line, end_col),
                                (message,), len(findings) + 1))
    if expected is not None:
        _require(all(counts[k] == v for k, v in expected.items()))
    return Report(fmt, "pylint", None, tuple(findings), complete=complete,
                  scope_notes=("saved_report_has_no_clean_file_inventory",))


def _native_lines(data: bytes, maximum: int) -> list[str]:
    lines = data.decode("utf-8-sig").split("\n")
    if lines[-1] == "":
        lines.pop()
    _require(len(lines) <= maximum)
    result = [line[:-1] if line.endswith("\r") else line for line in lines]
    _require(all(len(line) <= MAX_MESSAGE + 4096 and "\x1b" not in line and "\r" not in line for line in result))
    return result


def _position(raw: str) -> tuple[str, int, int, str]:
    matches = list(_POSITION.finditer(raw))
    _require(len(matches) == 1)
    match = matches[0]
    return _path(raw[:match.start()]), _coord(int(match.group(1))), _coord(int(match.group(2))), raw[match.end():]


def _clang(data: bytes) -> Report:
    lines = _native_lines(data, 3 * MAX_FINDINGS)
    _require(len(lines) % 3 == 0)
    findings: list[Finding] = []
    for i in range(0, len(lines), 3):
        path, line, col, diagnostic = _position(lines[i])
        match = re.fullmatch(r"(error|warning): (.+) \[-Wclang-format-violations\]", diagnostic)
        _require(match is not None and bool(lines[i + 1]) and bool(re.fullmatch(r"[ \t]*\^", lines[i + 2])))
        assert match is not None
        severity, message = match.groups()
        # The excerpt/caret are structurally required but neither rendered nor
        # treated as trustworthy source. Source hunk validation is separate.
        findings.append(Finding(("", path), "-Wclang-format-violations", severity,
                                line, col, None, None, (_message_text(message, "clang diagnostic"),), len(findings) + 1))
    return Report("clang-format", "clang-format", None, tuple(findings),
                  scope_notes=("saved_report_has_no_clean_file_inventory",))


def _checkstyle_text(data: bytes) -> Report:
    lines = _native_lines(data, MAX_FINDINGS + 2)
    _require(len(lines) >= 2 and lines[0] == "Starting audit..." and lines[-1] == "Audit done.")
    findings: list[Finding] = []
    for raw in lines[1:-1]:
        match = re.fullmatch(r"\[(ERROR|WARN|INFO)\] (.+)", raw)
        _require(match is not None)
        assert match is not None
        level, diagnostic = match.groups()
        full = list(_POSITION.finditer(diagnostic))
        if full:
            path, line, col_value, detail = _position(diagnostic)
            col: Optional[int] = col_value
        else:
            positions = list(re.finditer(r":([1-9][0-9]{0,9}): ", diagnostic))
            _require(len(positions) == 1)
            pos = positions[0]
            path, line, col, detail = _path(diagnostic[:pos.start()]), _coord(int(pos.group(1))), None, diagnostic[pos.end():]
        end = re.fullmatch(r"(.+) \[([A-Za-z0-9_.$-]+)\]", detail)
        _require(end is not None)
        assert end is not None
        message, rule = end.groups()
        severity = {"ERROR": "error", "WARN": "warning", "INFO": "info"}[level]
        findings.append(Finding(("", path), rule, severity, line, col, None, None,
                                (_message_text(message, "checkstyle message"),), len(findings) + 1))
    return Report("checkstyle-text", "checkstyle", None, tuple(findings),
                  scope_notes=("saved_report_has_no_clean_file_inventory",))


def _pylint_text(data: bytes) -> Report:
    lines = _native_lines(data, 2 * MAX_FINDINGS)
    findings: list[Finding] = []
    complete = True
    banner = False
    has_finding = False
    for raw in lines:
        if raw.startswith("************* Module "):
            _require(not banner or has_finding)
            _str(raw[len("************* Module "):], "pylint module")
            banner, has_finding = True, False
            continue
        _require(banner and len(findings) < MAX_FINDINGS)
        pattern = r"(.+):([0-9]{1,10}): \[([CRWEFI][0-9]{4})\(([^()]*)\), ([^\]\r\n]*)\] (.+)"
        match = re.fullmatch(pattern, raw)
        _require(match is not None)
        assert match is not None
        path, coord, rule, symbol, _, message = match.groups()
        _str(symbol, "pylint symbol")
        path = _path(path)
        number = _integer(int(coord), "pylint line")
        kind = next(k for k, v in _PYLINT_LEVELS.items() if v[0] == rule[0])
        if number == 0 or kind == "fatal":
            complete = False
        findings.append(Finding(("", path), rule, _PYLINT_LEVELS[kind][1], number or None,
                                None, None, None, (_message_text(message, "pylint message"),), len(findings) + 1))
        has_finding = True
    _require(not banner or has_finding)
    return Report("pylint-text", "pylint", None, tuple(findings), complete=complete,
                  scope_notes=("saved_report_has_no_clean_file_inventory",))


def _xml_coordinate(value: Optional[str], *, allow_zero: bool = False) -> Optional[int]:
    if value is None:
        return None
    _require(bool(re.fullmatch(r"[0-9]{1,10}", value)))
    number = int(value)
    _require(number <= MAX_COORD and (number > 0 or allow_zero))
    return number


def _checkstyle(data: bytes) -> Report:
    text = data.decode("utf-8-sig")
    # No DTDs, custom entities, comments, secondary processing instructions,
    # arbitrary namespaces or non-UTF-8 encodings; use bounded native shape only.
    declaration = re.match(r'<\?xml version="1\.0"(?: encoding="UTF-8")?\?>', text)
    body = text[declaration.end():] if declaration else text
    _require("<!" not in body and "<?" not in body)
    findings: list[Finding] = []
    files: set[tuple[str, str]] = set()
    source: Optional[tuple[str, str]] = None
    version: Optional[str] = None
    complete = True
    depth = 0
    root_seen = False
    for event, elem in ET.iterparse(io.StringIO(body), events=("start", "end")):
        if event == "start":
            depth += 1
            if depth == 1:
                _require(not root_seen and elem.tag == "checkstyle" and set(elem.attrib) == {"version"})
                root_seen = True
                version = _str(elem.attrib["version"], "checkstyle version")
            elif depth == 2:
                _require(elem.tag == "file" and set(elem.attrib) == {"name"})
                source = ("", _path(elem.attrib["name"]))
                _require(source not in files and len(files) < MAX_INVENTORY)
                files.add(source)
            elif depth == 3:
                _require(elem.tag == "error" and source is not None and len(findings) < MAX_FINDINGS)
                required = {"line", "severity", "message", "source"}
                _require(required <= set(elem.attrib) <= required | {"column"})
                level = elem.attrib["severity"]
                _require(level in ("error", "warning", "info"))
                line = _xml_coordinate(elem.attrib["line"], allow_zero=True)
                col = _xml_coordinate(elem.attrib.get("column"))
                if line == 0:
                    line = None
                    col = None
                    complete = False
                assert source is not None
                findings.append(Finding(source, _str(elem.attrib["source"], "checkstyle rule"),
                    level, line, col, None, None, (_message_text(elem.attrib["message"], "checkstyle message"),),
                    len(findings) + 1))
            else:
                raise QualityError(ERROR)
        else:
            _require(not (elem.text or "").strip() and not (elem.tail or "").strip())
            if depth == 2:
                source = None
            elem.clear()
            depth -= 1
    _require(root_seen and depth == 0)
    return Report("checkstyle-xml", "checkstyle", version, tuple(findings),
                  inventory=frozenset(files), complete=complete,
                  scope_notes=("caller_must_attest_checker_scope",))


def parse_saved_quality(data: bytes, fmt: str) -> Report:
    """Explicit format adapter returning the existing immutable Report contract."""
    try:
        _require(type(data) is bytes and len(data) <= MAX_BYTES)
        if fmt == "custom-json":
            from coverwhy_custom_quality import parse_custom_quality
            return parse_custom_quality(data)
        if fmt in ("pycodestyle", "flake8", "pyflakes"):
            return _text(data, fmt)
        if fmt in ("pylint-json", "pylint-json2"):
            return _pylint(data, fmt)
        if fmt == "pylint-text":
            return _pylint_text(data)
        if fmt == "clang-format":
            return _clang(data)
        if fmt == "checkstyle-text":
            return _checkstyle_text(data)
        if fmt == "checkstyle-xml":
            return _checkstyle(data)
        return parse_report(data, fmt)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError, ET.ParseError):
        raise QualityError(ERROR) from None
