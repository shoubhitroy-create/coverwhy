"""Explicit saved JSHint, Cppcheck, PMD 7 and SpotBugs 4 report adapters.

Read only bounded, inert local evidence. Never execute a checker or open
reported paths/URLs. No old FindBugs support is implied.
"""
from __future__ import annotations

from hashlib import sha256
import io
import re
from typing import Optional
import xml.etree.ElementTree as ET

from coverwhy_quality import MAX_BYTES, MAX_FINDINGS, MAX_COORD, MAX_INVENTORY, Finding, QualityError, Report, _location, _message_text, _str
from coverwhy_quality_adapters import _coord, _native_lines, _path, _require

JAVA_JS_FORMATS = ("jshint-text", "jshint-checkstyle-xml", "cppcheck-xml", "pmd-xml", "spotbugs-xml")
ERROR = "Unsupported, malformed or incomplete saved Java/JS/C++ checker report."
_NO_INVENTORY = ("saved_report_has_no_clean_file_inventory",)
_MAX_ELEMENTS = 250_000
_PMD = "{http://pmd.sourceforge.net/report/2.0.0}"


def _number(value: Optional[str], *, allow_zero: bool = False, maximum: int = MAX_COORD) -> Optional[int]:
    if value is None:
        return None
    _require(bool(re.fullmatch(r"[0-9]{1,10}", value)))
    result = int(value)
    _require((0 if allow_zero else 1) <= result <= maximum)
    return result


def _xml(data: bytes, *, cdata: bool = False) -> ET.Element:
    body = data.decode("utf-8-sig")
    declaration = re.match(r'''<\?xml version=["']1\.0["'](?: encoding=["']UTF-8["'])?\?>''', body, re.IGNORECASE)
    if declaration:
        body = body[declaration.end():]
    # SpotBugs withMessages embeds HTML as CDATA. It remains inert text; only
    # those sections may contain '<!'. No DTD, entity declaration or PI anywhere.
    visible = re.sub(r"<!\[CDATA\[.*?\]\]>", "", body, flags=re.DOTALL) if cdata else body
    _require("<!" not in visible and "<?" not in visible and "\x00" not in body)
    iterator = ET.iterparse(io.StringIO(body), events=("start", "end"))
    depth = count = 0
    root: Optional[ET.Element] = None
    for event, elem in iterator:
        if event == "start":
            depth += 1
            count += 1
            _require(depth <= 32 and count <= _MAX_ELEMENTS and len(elem.attrib) <= 64)
            if root is None:
                root = elem
        else:
            depth -= 1
    _require(root is not None and depth == 0)
    assert root is not None
    return root


def _append(findings: list[Finding], path: str, rule: Optional[str], level: str,
            line: Optional[int], column: Optional[int], end_line: Optional[int], end_column: Optional[int],
            message: str) -> None:
    _require(len(findings) < MAX_FINDINGS)
    findings.append(Finding(("", path), rule, level, *_location(line, column, end_line, end_column),
                            (_message_text(message, "checker diagnostic"),), len(findings) + 1))


def _jshint_text(data: bytes) -> Report:
    lines = _native_lines(data, MAX_FINDINGS + 2)
    if not lines:
        return Report("jshint-text", "jshint", None, (), scope_notes=_NO_INVENTORY)
    _require(len(lines) >= 3 and not lines[-2])
    summary = re.fullmatch(r"([1-9][0-9]{0,5}) errors?", lines[-1])
    _require(summary is not None)
    assert summary is not None
    _require(int(summary[1]) == len(lines) - 2)
    findings: list[Finding] = []
    for raw in lines[:-2]:
        locations = list(re.finditer(r": line ([1-9][0-9]{0,9}), col ([1-9][0-9]{0,9}), ", raw))
        _require(len(locations) == 1)
        match = locations[0]
        path = _path(raw[:match.start()])
        message = raw[match.end():]
        _require(bool(message))
        _append(findings, path, None, "unspecified", _coord(int(match[1])), _coord(int(match[2])), None, None, message)
    # The human reporter strips W/E rule codes. A diagnostic-bearing report
    # therefore cannot attest complete syntax analysis. Use Checkstyle XML.
    return Report("jshint-text", "jshint", None, tuple(findings), complete=False,
                  scope_notes=_NO_INVENTORY + ("jshint_text_omits_diagnostic_severity",))


def _jshint_xml(data: bytes) -> Report:
    root = _xml(data)
    _require(root.tag == "checkstyle" and root.attrib == {"version": "4.3"})
    findings: list[Finding] = []
    complete = True
    seen: set[str] = set()
    for file in root:
        _require(file.tag == "file" and set(file.attrib) == {"name"})
        path = _path(file.attrib["name"])
        _require(path not in seen and len(seen) < MAX_INVENTORY)
        seen.add(path)
        for entry in file:
            _require(entry.tag == "error" and not len(entry) and set(entry.attrib) == {"line", "column", "severity", "message", "source"})
            rule = _str(entry.attrib["source"], "JSHint source rule")
            severity = entry.attrib["severity"]
            _require(bool(re.fullmatch(r"jshint\.[WE][0-9]{3}", rule)))
            _require(severity == {"W": "warning", "E": "error"}[rule[7]])
            line = _number(entry.attrib["line"], allow_zero=True)
            column = _number(entry.attrib["column"], allow_zero=True)
            if severity == "error" or not line or not column:
                complete = False
            _append(findings, path, rule, severity, line or None, column if line and column else None,
                    None, None, entry.attrib["message"])
    # The JSHint reporter lists only files with diagnostics, NOT checked-clean
    # files; the declared Checkstyle schema version is not JSHint's version.
    _require(all(not (elem.text or "").strip() and not (elem.tail or "").strip() for elem in root.iter()))
    return Report("jshint-checkstyle-xml", "jshint", None, tuple(findings), complete=complete, scope_notes=_NO_INVENTORY)


def _cppcheck_xml(data: bytes) -> Report:
    root = _xml(data)
    _require(root.tag == "results" and root.attrib == {"version": "2"})
    _require([child.tag for child in root] == ["cppcheck", "errors"])
    producer, errors = root
    _require(set(producer.attrib) == {"version"} and not len(producer) and not errors.attrib)
    version = _str(producer.attrib["version"], "Cppcheck version")
    levels = {"error": "error", "warning": "warning", "style": "note", "performance": "note",
              "portability": "warning", "information": "info", "debug": "info"}
    blockers = {"syntaxError", "internalError", "preprocessorErrorDirective", "missingInclude",
                "missingIncludeSystem", "toomanyconfigs", "purgedConfiguration", "checkersReport", "cppcheckError"}
    findings: list[Finding] = []
    complete = True
    for entry in errors:
        _require(entry.tag == "error" and {"id", "severity", "msg", "verbose"} <= set(entry.attrib))
        rule = _str(entry.attrib["id"], "Cppcheck rule")
        severity = entry.attrib["severity"]
        _require(severity in levels)
        _require(all(x.tag in {"location", "symbol"} and not len(x) for x in entry))
        _require(not (entry.text or "").strip() and all(not (x.tail or "").strip() for x in entry))
        locations = [x for x in entry if x.tag == "location"]
        # Multiple locations can denote a defect path, not a precise single
        # changed-line coordinate. Retain it as unresolved rather than choose.
        path = ""
        line = column = None
        if len(locations) == 1:
            location = locations[0]
            path = _path(location.attrib.get("file"))
            line = _number(location.attrib.get("line"), allow_zero=True)
            column = _number(location.attrib.get("column"), allow_zero=True) if line else None
        if not path or not line or rule in blockers or entry.attrib.get("inconclusive") in {"true", "1"} or severity in {"debug", "information"}:
            complete = False
        _append(findings, path, rule, levels[severity], line or None, column or None,
                None, None, entry.attrib["msg"])
    _require(all(not (elem.tail or "").strip() and (elem.tag == "symbol" or not (elem.text or "").strip()) for elem in root.iter()))
    return Report("cppcheck-xml", "cppcheck", version, tuple(findings), complete=complete, scope_notes=_NO_INVENTORY)


def _pmd_xml(data: bytes) -> Report:
    root = _xml(data)
    _require(root.tag == _PMD + "pmd")
    version = _str(root.attrib.get("version"), "PMD version")
    _require(bool(re.fullmatch(r"7\.[0-9]+\.[0-9]+", version)))
    findings: list[Finding] = []
    seen: set[str] = set()
    complete = True
    for file in root:
        if file.tag in {_PMD + "error", _PMD + "configerror", _PMD + "suppressedviolation"}:
            # Analysis/processing errors and intentionally suppressed output
            # cannot prove complete clean-line scope from this file alone.
            complete = False
            continue
        _require(file.tag == _PMD + "file" and set(file.attrib) == {"name"})
        path = _path(file.attrib["name"])
        _require(path not in seen and len(seen) < MAX_INVENTORY)
        seen.add(path)
        for entry in file:
            _require(entry.tag == _PMD + "violation" and not len(entry))
            rule = _str(entry.attrib.get("rule"), "PMD rule")
            _require(_number(entry.attrib.get("priority"), maximum=5) is not None)
            line = _number(entry.attrib.get("beginline"))
            column = _number(entry.attrib.get("begincolumn"))
            finish = _number(entry.attrib.get("endline"))
            # PMD endcolumn is producer-inclusive or parser-specific. Do not
            # invent an exclusive coordinate; conservatively preserve end line.
            _number(entry.attrib.get("endcolumn"))
            _require(line is not None and finish is not None)
            _append(findings, path, rule, "unspecified", line, column, finish, None, (entry.text or "").strip())
    return Report("pmd-xml", "pmd", version, tuple(findings), complete=complete, scope_notes=_NO_INVENTORY)


def _spotbugs_xml(data: bytes) -> Report:
    root = _xml(data, cdata=True)
    _require(root.tag == "BugCollection")
    version = _str(root.attrib.get("version"), "SpotBugs version")
    _require(bool(re.fullmatch(r"4\.[0-9]+\.[0-9]+", version)))
    findings: list[Finding] = []
    complete = True
    errors = [x for x in root if x.tag == "Errors"]
    summaries = [x for x in root if x.tag == "FindBugsSummary"]
    _require(len(errors) == 1 and len(summaries) == 1 and sum(x.tag == "Project" for x in root) == 1)
    counts = (_number(errors[0].attrib.get("errors"), allow_zero=True),
              _number(errors[0].attrib.get("missingClasses"), allow_zero=True))
    if counts != (0, 0) or len(errors[0]):
        complete = False
    for bug in root:
        if bug.tag != "BugInstance":
            _require(bug.tag in {"Project", "BugCategory", "BugPattern", "BugCode", "Errors", "FindBugsSummary", "ClassFeatures", "History"})
            continue
        rule = _str(bug.attrib.get("type"), "SpotBugs bug type")
        _require(_number(bug.attrib.get("priority"), maximum=5) is not None)
        # Direct SourceLine is the bug annotation, not a broad enclosing class
        # or a nested referenced Java library annotation. When messages are
        # present, honor only a unique explicit direct primary line.
        lines = [x for x in bug if x.tag == "SourceLine"]
        primary = [x for x in lines if x.attrib.get("primary") == "true"]
        selected = primary if primary else lines
        path = ""
        line = finish = None
        if len(selected) == 1 and selected[0].attrib.get("sourcepath"):
            entry = selected[0]
            path = _path(entry.attrib["sourcepath"])
            line = _number(entry.attrib.get("start"), allow_zero=True)
            finish = _number(entry.attrib.get("end"), allow_zero=True) if line else None
        if not path or not line or bug.attrib.get("last") is not None:
            complete = False
        # A byte-stable digest of the native bug annotation retains distinct
        # private evidence without leaking long descriptions or source text.
        # Different XML modes may conflict; no cross-mode identity is inferred.
        token = sha256(ET.tostring(bug, encoding="utf-8")).hexdigest()
        _append(findings, path, rule, "unspecified", line or None, None, finish or None, None, token)
    expected = _number(summaries[0].attrib.get("total_bugs"), allow_zero=True, maximum=MAX_FINDINGS)
    if expected != len(findings):
        complete = False
    return Report("spotbugs-xml", "spotbugs", version, tuple(findings), complete=complete, scope_notes=_NO_INVENTORY)


def parse_java_js_saved_quality(data: bytes, fmt: str) -> Report:
    """Return bounded native saved evidence, never execute producer or XML URLs."""
    try:
        _require(type(data) is bytes and len(data) <= MAX_BYTES)
        parser = {"jshint-text": _jshint_text, "jshint-checkstyle-xml": _jshint_xml,
                  "cppcheck-xml": _cppcheck_xml, "pmd-xml": _pmd_xml, "spotbugs-xml": _spotbugs_xml}[fmt]
        return parser(data)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError, ET.ParseError):
        raise QualityError(ERROR) from None
