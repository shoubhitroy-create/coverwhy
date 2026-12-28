"""Additional saved native type, shell and docstring checker report dialects."""
from __future__ import annotations

from dataclasses import replace
import re

from coverwhy_quality import MAX_BYTES, MAX_FINDINGS, Finding, QualityError, Report, _array, _document, _integer, _location, _message_text, _obj, _str
from coverwhy_quality_adapters import _coord, _native_lines, _path, _position, _require, parse_saved_quality
from coverwhy_typechanges import parse_type_report
from coverwhy_quality_java_js_adapters import JAVA_JS_FORMATS, parse_java_js_saved_quality

EXTRA_FORMATS = ("mypy-json", "mypy-text", "shellcheck-json", "shellcheck-json1", "shellcheck-gcc", "pydocstyle") + JAVA_JS_FORMATS
ERROR = "Unsupported, malformed or incomplete additional saved checker report."
_SHELL_LEVELS = {"error": "error", "warning": "warning", "info": "info", "style": "note"}
_MYPY_CODES = re.compile(r"[a-z][a-z0-9-]{0,127}")
_NO_INVENTORY = ("saved_report_has_no_clean_file_inventory",)


def _mypy_json(data: bytes) -> Report:
    # Reuse CoverWhy's already validated native mypy NDJSON parser. Its
    # zero-based coordinate normalization matches this finding contract.
    report = parse_type_report(data, "mypy").inventory
    complete = all(f.line is not None and (f.level != "error" or f.rule not in (None, "syntax"))
                   for f in report.findings)
    for finding in report.findings:
        _path(finding.source[1])
        _require(finding.rule is None or bool(_MYPY_CODES.fullmatch(finding.rule)))
    return replace(report, format="mypy-json", complete=complete, scope_notes=_NO_INVENTORY)


def _mypy_text(data: bytes) -> Report:
    lines = _native_lines(data, MAX_FINDINGS + 1)
    findings: list[Finding] = []
    complete = True
    for i, raw in enumerate(lines):
        # Native summary lines are optional, but when present must end the
        # ledger and agree with observed error-level rows.
        failures = re.fullmatch(r"Found ([0-9]{1,6}) errors? in ([0-9]{1,6}) files? \(checked ([0-9]{1,6}) source files?\)", raw)
        success = re.fullmatch(r"Success: no issues found in ([0-9]{1,6}) source files?", raw)
        if failures or success:
            _require(i == len(lines)-1)
            errors = [f for f in findings if f.level == "error"]
            if failures:
                _require(len(errors) == int(failures[1]) and len({f.source for f in errors}) == int(failures[2]))
            else:
                _require(not errors)
            continue
        # Native mypy text columns are one-based when present.
        # A path may contain a Windows drive colon, but no other delimiter.
        matches = list(re.finditer(r":([1-9][0-9]{0,9})(?::([1-9][0-9]{0,9}))?: (error|warning|note): ", raw))
        _require(len(matches) == 1 and len(findings) < MAX_FINDINGS)
        match = matches[0]
        path, line = _path(raw[:match.start()]), _coord(int(match[1]))
        column = _coord(int(match[2])) if match[2] else None
        level = match[3]
        detail = raw[match.end():]
        code_match = re.fullmatch(r"(.+)  \[([a-z][a-z0-9-]{0,127})\]", detail)
        message, code = code_match.groups() if code_match else (detail, None)
        _require(bool(message))
        if level == "error" and code in (None, "syntax"):
            complete = False
        findings.append(Finding(("",path),code,level,line,column,None,None,(_message_text(message,"mypy message"),),len(findings)+1))
    return Report("mypy-text","mypy",None,tuple(findings),complete=complete,scope_notes=_NO_INVENTORY)


def _shell_json(data: bytes, fmt: str) -> Report:
    doc = _document(data)
    if fmt == "shellcheck-json1":
        doc = _obj(doc,"shellcheck report")
        _require(set(doc)=={"comments"})
        doc=doc["comments"]
    findings: list[Finding] = []
    complete = True
    for raw in _array(doc,"shellcheck findings",MAX_FINDINGS):
        row=_obj(raw,"shellcheck finding")
        path=_path(row.get("file"))
        level=_str(row.get("level"),"shellcheck severity")
        _require(level in _SHELL_LEVELS)
        code=_integer(row.get("code"),"shellcheck numeric code",minimum=1000,maximum=999999)
        coords=_location(_coord(row.get("line")),_coord(row.get("column")),_coord(row.get("endLine")),_coord(row.get("endColumn")))
        if level=="error":
            # Error diagnostics may be parse/check blockers; no complete
            # clean-line gate on an error-bearing ShellCheck ledger.
            complete=False
        findings.append(Finding(("",path),f"SC{code}",_SHELL_LEVELS[level],*coords,
                                (_message_text(row.get("message"),"shellcheck message"),),len(findings)+1))
    return Report(fmt,"shellcheck",None,tuple(findings),complete=complete,scope_notes=_NO_INVENTORY)


def _shell_gcc(data: bytes) -> Report:
    findings: list[Finding] = []
    complete=True
    for raw in _native_lines(data,MAX_FINDINGS):
        path,line,column,detail=_position(raw)
        match=re.fullmatch(r"(error|warning|note): (.+) \[(SC[0-9]{4,6})\]",detail)
        _require(match is not None)
        assert match is not None
        level,message,rule=match.groups()
        if level=="error":
            complete=False
        findings.append(Finding(("",path),rule,level,line,column,None,None,(_message_text(message,"shellcheck message"),),len(findings)+1))
    return Report("shellcheck-gcc","shellcheck",None,tuple(findings),complete=complete,scope_notes=_NO_INVENTORY)


def _pydocstyle(data: bytes) -> Report:
    lines=_native_lines(data,2*MAX_FINDINGS)
    _require(len(lines)%2==0)
    findings: list[Finding]=[]
    for i in range(0,len(lines),2):
        header,detail=lines[i:i+2]
        matches=list(re.finditer(r":([1-9][0-9]{0,9}) (?:in|at) ",header))
        _require(len(matches)==1 and header.endswith(":"))
        match=matches[0]
        path,line=_path(header[:match.start()]),_coord(int(match[1]))
        ident=_str(header[match.end():-1],"pydocstyle subject",limit=2048)
        _require(bool(ident))
        body=re.fullmatch(r"        (D[0-9]{3}): (.+)",detail)
        _require(body is not None)
        assert body is not None
        rule,message=body.groups()
        findings.append(Finding(("",path),rule,"unspecified",line,None,None,None,(_message_text(message,"pydocstyle message"),),len(findings)+1))
    return Report("pydocstyle","pydocstyle",None,tuple(findings),scope_notes=_NO_INVENTORY)


def parse_more_saved_quality(data: bytes, fmt: str) -> Report:
    """Additional explicit saved dialects return the same immutable Report."""
    try:
        _require(type(data) is bytes and len(data)<=MAX_BYTES)
        if fmt=="mypy-json":
            return _mypy_json(data)
        if fmt=="mypy-text":
            return _mypy_text(data)
        if fmt in ("shellcheck-json","shellcheck-json1"):
            return _shell_json(data,fmt)
        if fmt=="shellcheck-gcc":
            return _shell_gcc(data)
        if fmt=="pydocstyle":
            return _pydocstyle(data)
        if fmt in JAVA_JS_FORMATS:
            return parse_java_js_saved_quality(data, fmt)
        return parse_saved_quality(data,fmt)
    except (ValueError,TypeError,KeyError,RecursionError,OverflowError):
        raise QualityError(ERROR) from None
