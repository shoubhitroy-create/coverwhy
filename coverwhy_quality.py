"""Offline comparison of two explicitly saved static-analysis reports.

No linters are run and no source or artifact locations are opened. Identity is
lexical and location-based, not a semantic diagnosis or proof a bug was fixed.
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import json
import math
import os
import re
import stat
import sys
import unicodedata
from typing import Any, NoReturn, Optional

MAX_BYTES = 16 * 1024 * 1024
MAX_DEPTH = 64
MAX_FINDINGS = 50_000
MAX_INVENTORY = 50_000
MAX_FIELD = 2_048
MAX_MESSAGE = 16_384
MAX_ROWS = 1_000
MAX_REFS = 8
MAX_COORD = 2_147_483_647
FORMATS = ("auto", "sarif", "eslint", "ruff")
LEVELS = ("error", "warning", "note", "info", "none", "unspecified")
INTERPRETATION = (
    "Compares findings printed in two saved reports. Exact reported path, rule and "
    "start location identify candidate matches, not source semantics. Only-in-report "
    "findings are not proof a defect was introduced or fixed. A changed location "
    "may indicate movement or replacement. No reports prove complete analysis scope."
)
PRIVACY = (
    "Path, rule and tool text are withheld by default. IDs are report-pair aliases, "
    "not persistent identities. No message text, source excerpts or external "
    "resources are rendered. Opt-in identifiers are untrusted sensitive log/report "
    "text; inspect locally before sharing; never open automatically."
)


class QualityError(ValueError):
    """Curated safe diagnosis, never arbitrary report content."""


@dataclasses.dataclass(frozen=True)
class Finding:
    source: tuple[str, str]  # SARIF base ID + exact URI; native path has empty base
    rule: Optional[str]
    level: str
    line: Optional[int]
    column: Optional[int]
    end_line: Optional[int]
    end_column: Optional[int]
    message: tuple[str, ...]
    ref: int  # 1-based finding ordinal within the source report

    @property
    def identity(self) -> tuple[Any, ...]:
        return (self.source, self.rule, self.line, self.column)

    @property
    def family(self) -> tuple[Any, ...]:
        return (self.source, self.rule)


@dataclasses.dataclass(frozen=True)
class Report:
    format: str
    producer: str
    version: Optional[str]
    findings: tuple[Finding, ...]
    # Only ESLint explicitly lists clean files in the supported shapes.
    inventory: Optional[frozenset[tuple[str, str]]] = None
    complete: bool = True
    scope_notes: tuple[str, ...] = ()
    uri_bases: tuple[tuple[str, str, str], ...] = ()


def _obj(value: Any, role: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise QualityError(role + " must be an object")
    return value


def _array(value: Any, role: str, maximum: int = MAX_INVENTORY) -> list[Any]:
    if not isinstance(value, list):
        raise QualityError(role + " must be an array")
    if len(value) > maximum:
        raise QualityError(role + " exceeds the supported record limit")
    return value


def _str(value: Any, role: str, *, limit: int = MAX_FIELD, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit or (not allow_empty and not value):
        raise QualityError(role + " must be bounded text")
    # Do not normalize identity-bearing strings. Reject control and formatting
    # characters rather than conflating distinct, possibly hostile paths/rules.
    if any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in value):
        raise QualityError(role + " contains unsupported control characters")
    return value


def _message_text(value: Any, role: str) -> str:
    # Messages may contain newlines and Unicode; they are never displayed.
    if not isinstance(value, str) or len(value) > MAX_MESSAGE or any(
        unicodedata.category(c) == "Cs" for c in value
    ):
        raise QualityError(role + " must be bounded Unicode text")
    return value


def _optional_str(obj: dict[str, Any], key: str, role: str) -> Optional[str]:
    return _str(obj[key], role) if key in obj else None


def _integer(value: Any, role: str, minimum: int = 0, maximum: int = MAX_COORD) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise QualityError(role + " must be a bounded integer")
    return value


def _coord(obj: dict[str, Any], key: str, role: str) -> Optional[int]:
    return _integer(obj[key], role, minimum=1) if key in obj else None


def _location(
    line: Optional[int], col: Optional[int],
    end_line: Optional[int], end_col: Optional[int],
) -> tuple[Optional[int], Optional[int], Optional[int], Optional[int]]:
    if line is None and any(v is not None for v in (col, end_line, end_col)):
        raise QualityError("source location has coordinates without a start line")
    if end_line is not None and line is not None and end_line < line:
        raise QualityError("source location has an end before its start")
    if end_line is None and end_col is not None:
        raise QualityError("source location has end column without end line")
    if line is not None and end_line == line and col is not None and end_col is not None and end_col < col:
        raise QualityError("source location has end column before its start")
    return line, col, end_line, end_col


def _boolean(value: Any, role: str) -> bool:
    if not isinstance(value, bool):
        raise QualityError(role + " must be a boolean")
    return value


def _rule(value: Any) -> Optional[str]:
    return None if value is None else _str(value, "rule identifier")


def _level(value: Any) -> str:
    if value not in ("error", "warning", "note", "none"):
        raise QualityError("SARIF finding has an unsupported level")
    return str(value)


def _duplicate_safe(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise QualityError("JSON contains a duplicate object member")
        result[key] = value
    return result


def _parse_int(text: str) -> int:
    if len(text) > 20:
        raise QualityError("JSON numeric literal exceeds the supported range")
    return int(text)


def _parse_float(text: str) -> float:
    if len(text) > 64:
        raise QualityError("JSON numeric literal exceeds the supported range")
    number = float(text)
    if not math.isfinite(number):
        raise QualityError("JSON number must be finite")
    return number


def _invalid_constant(text: str) -> Any:
    raise QualityError("JSON number must be finite")


def _depth_guard(data: str) -> None:
    depth = 0
    in_string = escaped = False
    for ch in data:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                raise QualityError("JSON nesting exceeds the supported depth")
        elif ch in "]}":
            depth -= 1
            if depth < 0:
                raise QualityError("invalid JSON structure")


def _document(data: bytes) -> Any:
    if len(data) > MAX_BYTES:
        raise QualityError("report exceeds 16 MiB; save a narrower report")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise QualityError("report must be UTF-8 JSON") from None
    _depth_guard(text)
    try:
        return json.loads(text, object_pairs_hook=_duplicate_safe, parse_int=_parse_int,
                          parse_float=_parse_float, parse_constant=_invalid_constant)
    except (json.JSONDecodeError, RecursionError):
        raise QualityError("report is not valid bounded JSON") from None


def _eslint(doc: Any) -> Report:
    findings: list[Finding] = []
    inventory: set[tuple[str, str]] = set()
    complete = True
    notes = set()
    for value in _array(doc, "ESLint report"):
        item = _obj(value, "ESLint file entry")
        source = ("", _str(item.get("filePath"), "ESLint file path"))
        if source in inventory:
            raise QualityError("ESLint report repeats a file entry")
        inventory.add(source)
        messages = _array(item.get("messages"), "ESLint messages", MAX_FINDINGS)
        if len(findings) + len(messages) > MAX_FINDINGS:
            raise QualityError("report exceeds the supported finding limit")
        actual_errors = actual_warnings = actual_fatal = 0
        for raw in messages:
            entry = _obj(raw, "ESLint finding")
            if "ruleId" not in entry:
                raise QualityError("ESLint finding is missing ruleId")
            rule = _rule(entry["ruleId"])
            number = _integer(entry.get("severity"), "ESLint severity", 1, 2)
            fatal = _boolean(entry.get("fatal", False), "ESLint fatal flag")
            if fatal and number != 2:
                raise QualityError("ESLint fatal finding has inconsistent severity")
            actual_errors += number == 2
            actual_warnings += number == 1
            actual_fatal += fatal
            if fatal:
                complete = False
                notes.add("eslint_fatal_diagnostic")
            if rule is None:
                complete = False
                notes.add("eslint_uncoded_diagnostic")
            coords = _location(
                _coord(entry, "line", "ESLint line"),
                _coord(entry, "column", "ESLint column"),
                _coord(entry, "endLine", "ESLint end line"),
                _coord(entry, "endColumn", "ESLint end column"),
            )
            message = _message_text(entry.get("message"), "ESLint message")
            findings.append(Finding(source, rule, "error" if number == 2 else "warning",
                                    *coords, (message,), len(findings) + 1))
        for key, actual in (
            ("errorCount", actual_errors), ("warningCount", actual_warnings),
            ("fatalErrorCount", actual_fatal),
        ):
            if key in item and _integer(item[key], "ESLint file counter") != actual:
                raise QualityError("ESLint file counter disagrees with its messages")
        if "suppressedMessages" in item and _array(item["suppressedMessages"], "ESLint suppressed messages"):
            # Native formatter separates suppressed messages. They are not active
            # findings, but their existence reduces confidence in advisory budgets.
            complete = False
            notes.add("eslint_suppressed_messages_not_counted")
    return Report("eslint", "eslint", None, tuple(findings), frozenset(inventory),
                  complete, tuple(sorted(notes)))


def _ruff(doc: Any) -> Report:
    findings: list[Finding] = []
    complete = True
    for raw in _array(doc, "Ruff report", MAX_FINDINGS):
        item = _obj(raw, "Ruff finding")
        if item.get("cell") is not None:
            raise QualityError("Ruff notebook-cell locations are unsupported")
        if "code" not in item:
            raise QualityError("Ruff finding is missing code")
        rule = _rule(item["code"])
        source = ("", _str(item.get("filename"), "Ruff filename"))
        start = _obj(item.get("location"), "Ruff start location")
        end = _obj(item.get("end_location"), "Ruff end location")
        coords = _location(
            _integer(start.get("row"), "Ruff start row", 1),
            _integer(start.get("column"), "Ruff start column", 1),
            _integer(end.get("row"), "Ruff end row", 1),
            _integer(end.get("column"), "Ruff end column", 1),
        )
        if rule is None or rule == "invalid-syntax":
            complete = False
        message = _message_text(item.get("message"), "Ruff message")
        # Some Ruff releases provide severity; older JSON has no such field.
        # Preserve supported producer labels without inventing a default.
        severity = item.get("severity", "unspecified")
        if severity not in ("error", "warning", "note", "info", "unspecified"):
            raise QualityError("unsupported Ruff severity")
        findings.append(Finding(source, rule, severity, *coords, (message,), len(findings) + 1))
    notes: tuple[str, ...] = ("ruff_clean_file_scope_unknown",)
    if not complete:
        notes += ("ruff_syntax_or_uncoded_diagnostic",)
    return Report("ruff", "ruff", None, tuple(findings), complete=complete, scope_notes=notes)


def _sarif_message(value: Any) -> tuple[str, ...]:
    item = _obj(value, "SARIF result message")
    elements = []
    for key in ("text", "markdown", "id"):
        if key in item:
            elements += [key, _message_text(item[key], "SARIF message field")]
    if not elements:
        raise QualityError("SARIF message has no supported text, markdown or id")
    if "arguments" in item:
        elements.append("arguments")
        elements.extend(_message_text(arg, "SARIF message argument")
                        for arg in _array(item["arguments"], "SARIF message arguments", 128))
    return tuple(elements)


def _sarif_uri(location: dict[str, Any], artifacts: list[Any]) -> tuple[str, str]:
    # Resolve only explicitly provided SARIF artifact indexes, never URI bases
    # or the filesystem. Preserve lexical report URI + base identifier.
    base = _optional_str(location, "uriBaseId", "SARIF URI base") or ""
    uri = _optional_str(location, "uri", "SARIF URI")
    if "index" in location:
        index = _integer(location["index"], "SARIF artifact index")
        if index >= len(artifacts):
            raise QualityError("SARIF artifact index is outside the supplied artifacts")
        artifact = _obj(artifacts[index], "SARIF artifact")
        entry = _obj(artifact.get("location"), "SARIF indexed artifact location")
        if "index" in entry:
            raise QualityError("nested SARIF artifact indexes are unsupported")
        original = _optional_str(entry, "uri", "SARIF indexed URI")
        original_base = _optional_str(entry, "uriBaseId", "SARIF indexed URI base") or ""
        if original is None or (uri is not None and uri != original) or (base and base != original_base):
            raise QualityError("SARIF artifact index and URI disagree")
        uri, base = original, original_base
    if uri is None:
        raise QualityError("SARIF result has no supported artifact URI")
    return base, uri


def _sarif_rule(result: dict[str, Any], rules: list[tuple[str, Optional[str]]]) -> str:
    rule_id = _optional_str(result, "ruleId", "SARIF rule identifier")
    index = _integer(result["ruleIndex"], "SARIF rule index") if "ruleIndex" in result else None
    if "rule" in result:
        ref = _obj(result["rule"], "SARIF rule reference")
        if "toolComponent" in ref or "guid" in ref:
            raise QualityError("SARIF extension/component rule references are unsupported")
        ident = _optional_str(ref, "id", "SARIF rule reference id")
        ref_index = _integer(ref["index"], "SARIF rule reference index") if "index" in ref else None
        if (rule_id is not None and ident is not None and ident != rule_id) or (
            index is not None and ref_index is not None and index != ref_index
        ):
            raise QualityError("SARIF result rule references disagree")
        rule_id = rule_id if rule_id is not None else ident
        index = index if index is not None else ref_index
    if index is not None:
        if index >= len(rules):
            raise QualityError("SARIF rule index is outside the supplied driver rules")
        indexed_id, _ = rules[index]
        if rule_id is not None and rule_id != indexed_id:
            raise QualityError("SARIF rule id and index disagree")
        rule_id = indexed_id
    if rule_id is None:
        raise QualityError("SARIF result requires a rule identifier")
    # ruleId without index is legal; use its default level when available.
    # Lookup supplied by caller to avoid a quadratic scan over driver rules.
    return rule_id


def _sarif(doc: Any) -> Report:
    root = _obj(doc, "SARIF report")
    if root.get("version") != "2.1.0":
        raise QualityError("only SARIF 2.1.0 is supported")
    runs = _array(root.get("runs"), "SARIF runs")
    if len(runs) != 1:
        raise QualityError("select a SARIF report with exactly one run")
    run = _obj(runs[0], "SARIF run")
    tool = _obj(run.get("tool"), "SARIF tool")
    driver = _obj(tool.get("driver"), "SARIF driver")
    producer = _str(driver.get("name"), "SARIF driver name")
    version = _optional_str(driver, "semanticVersion", "SARIF semantic version")
    display_version = _optional_str(driver, "version", "SARIF driver version")
    version = version or display_version
    if "extensions" in tool and _array(tool["extensions"], "SARIF tool extensions"):
        raise QualityError("SARIF tool extensions are not supported")
    if "externalPropertyFileReferences" in run:
        raise QualityError("SARIF external properties are not supported")
    if run.get("columnKind") not in (None, "utf16CodeUnits", "unicodeCodePoints"):
        raise QualityError("SARIF column kind is unsupported")
    uri_bases = []
    for base_id, raw_base in _obj(run.get("originalUriBaseIds", {}), "SARIF URI base definitions").items():
        ident = _str(base_id, "SARIF URI base identifier")
        base = _obj(raw_base, "SARIF URI base definition")
        parent = _optional_str(base, "uriBaseId", "SARIF parent URI base") or ""
        uri = _str(base.get("uri"), "SARIF URI base URI")
        if "index" in base:
            raise QualityError("SARIF indexed URI bases are unsupported")
        uri_bases.append((ident, parent, uri))
    if len(uri_bases) > MAX_INVENTORY:
        raise QualityError("SARIF URI base definitions exceed the supported limit")
    rules: list[tuple[str, Optional[str]]] = []
    levels: dict[str, Optional[str]] = {}
    for raw in _array(driver.get("rules", []), "SARIF driver rules"):
        rule_obj = _obj(raw, "SARIF driver rule")
        ident = _str(rule_obj.get("id"), "SARIF driver rule id")
        if ident in levels:
            raise QualityError("SARIF driver repeats a rule identifier")
        config = _obj(rule_obj.get("defaultConfiguration", {}), "SARIF default rule configuration")
        severity = _level(config["level"]) if "level" in config else None
        rules.append((ident, severity))
        levels[ident] = severity
    artifacts = _array(run.get("artifacts", []), "SARIF artifacts")
    complete = True
    notes = {"sarif_complete_file_scope_unknown"}
    for raw in _array(run.get("invocations", []), "SARIF invocations"):
        inv = _obj(raw, "SARIF invocation")
        if not _boolean(inv.get("executionSuccessful"), "SARIF invocation executionSuccessful"):
            complete = False
            notes.add("sarif_unsuccessful_invocation")
        for field in ("toolExecutionNotifications", "toolConfigurationNotifications"):
            if _array(inv.get(field, []), "SARIF notifications"):
                complete = False
                notes.add("sarif_notifications_present")
    findings: list[Finding] = []
    for raw in _array(run.get("results"), "SARIF results", MAX_FINDINGS):
        result = _obj(raw, "SARIF result")
        if result.get("kind", "fail") != "fail":
            raise QualityError("SARIF result kind other than fail is unsupported")
        if "baselineState" in result:
            raise QualityError("SARIF baseline-annotated results are unsupported; save a full run")
        if _array(result.get("suppressions", []), "SARIF suppressions"):
            raise QualityError("SARIF result suppressions are unsupported; use an unsuppressed complete inventory")
        rule = _sarif_rule(result, rules)
        if producer.casefold() == "ruff" and rule == "invalid-syntax":
            complete = False
            notes.add("ruff_syntax_or_uncoded_diagnostic")
        severity = _level(result["level"]) if "level" in result else (levels.get(rule) or "warning")
        locations = _array(result.get("locations"), "SARIF result locations")
        if len(locations) != 1:
            raise QualityError("SARIF result requires one primary source location")
        location = _obj(locations[0], "SARIF result location")
        physical = _obj(location.get("physicalLocation"), "SARIF physical location")
        source = _sarif_uri(_obj(physical.get("artifactLocation"), "SARIF artifact location"), artifacts)
        region = _obj(physical.get("region", {}), "SARIF source region")
        if any(key in region for key in ("byteOffset", "byteLength", "charOffset", "charLength")):
            raise QualityError("SARIF offset-based regions are unsupported")
        start_line = _coord(region, "startLine", "SARIF start line")
        end_column = _coord(region, "endColumn", "SARIF end column")
        end_line = _coord(region, "endLine", "SARIF end line")
        if end_line is None and end_column is not None:
            end_line = start_line
        coords = _location(start_line, _coord(region, "startColumn", "SARIF start column"),
                           end_line, end_column)
        findings.append(Finding(source, rule, severity, *coords,
                                _sarif_message(result.get("message")), len(findings) + 1))
    if run.get("columnKind") == "unicodeCodePoints":
        notes.add("sarif_unicode_codepoint_columns")
    return Report("sarif", producer, version, tuple(findings),
                  complete=complete, scope_notes=tuple(sorted(notes)), uri_bases=tuple(sorted(uri_bases)))


def parse_report(data: bytes, report_format: str = "auto") -> Report:
    """Parse bounded UTF-8 JSON into an internal report; no filesystem access."""
    if report_format not in FORMATS:
        raise QualityError("unsupported report format")
    doc = _document(data)
    if report_format == "auto":
        if isinstance(doc, dict) and ("runs" in doc or "version" in doc):
            report_format = "sarif"
        elif isinstance(doc, list):
            if not doc:
                raise QualityError("empty JSON array requires explicit ESLint or Ruff format")
            first = _obj(doc[0], "native report entry")
            if "filePath" in first and "messages" in first and "filename" not in first:
                report_format = "eslint"
            elif "filename" in first and "location" in first and "filePath" not in first:
                report_format = "ruff"
            else:
                raise QualityError("could not detect ESLint or Ruff JSON")
        else:
            raise QualityError("could not detect report format")
    return {"eslint": _eslint, "ruff": _ruff, "sarif": _sarif}[report_format](doc)


def load_report(path: str, report_format: str = "auto") -> Report:
    """Read only the explicitly selected bounded local regular file or stdin."""
    try:
        if path == "-":
            if sys.stdin.isatty():
                raise QualityError("'-' requires piped or redirected JSON")
            stream = getattr(sys.stdin, "buffer", sys.stdin)
            data = stream.read(MAX_BYTES + 1)
            if isinstance(data, str):
                data = data.encode("utf-8")
        else:
            if not path or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", path) or path.replace("\\", "/").startswith(("//", "/??/")):
                raise QualityError("select a local regular report file or '-'")
            before = os.lstat(path)
            if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
                stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
            ):
                raise QualityError("report must be a local regular file, not a link or device")
            if before.st_size > MAX_BYTES:
                raise QualityError("report exceeds 16 MiB; save a narrower report")
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(path, flags), "rb") as handle:
                after = os.fstat(handle.fileno())
                if not stat.S_ISREG(after.st_mode) or not os.path.samestat(before, after):
                    raise QualityError("report changed while opening")
                data = handle.read(MAX_BYTES + 1)
                final = os.fstat(handle.fileno())
                if (after.st_size != before.st_size or after.st_mtime_ns != before.st_mtime_ns
                        or final.st_size != after.st_size or final.st_mtime_ns != after.st_mtime_ns
                        or len(data) != after.st_size):
                    raise QualityError("report changed while reading; select a stable saved file")
    except QualityError:
        raise
    except (OSError, ValueError, UnicodeError):
        raise QualityError("cannot read the selected local report") from None
    return parse_report(data, report_format)


def _order(identity: tuple[Any, ...]) -> tuple[Any, ...]:
    source, rule, *coords = identity
    return source, (rule is not None, rule or ""), tuple(v or 0 for v in coords)


def _summary(report: Report) -> dict[str, Any]:
    levels = collections.Counter(f.level for f in report.findings)
    return {
        "format": report.format, "finding_count": len(report.findings),
        "severity": {level: levels[level] for level in LEVELS},
        "reported_file_count": len(report.inventory) if report.inventory is not None else None,
        "findings_file_count": len({f.source for f in report.findings}),
        "no_detected_report_incompleteness": report.complete,
        "notes": list(report.scope_notes),
    }


class _Rows:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.file_ids: dict[tuple[str, str], str] = {}
        self.rule_ids: dict[Optional[str], str] = {}
        self.counts = {name: 0 for name in (
            "same_at_location", "changed_at_location", "only_in_base",
            "only_in_candidate", "ambiguous_groups",
            "ambiguous_base_findings", "ambiguous_candidate_findings", "omitted_rows",
        )}

    def file_id(self, source: tuple[str, str]) -> str:
        if source not in self.file_ids:
            self.file_ids[source] = f"file-{len(self.file_ids) + 1}"
        return self.file_ids[source]

    def rule_id(self, rule: Optional[str]) -> str:
        if rule not in self.rule_ids:
            self.rule_ids[rule] = f"rule-{len(self.rule_ids) + 1}"
        return self.rule_ids[rule]

    @staticmethod
    def refs(findings: list[Finding]) -> list[dict[str, Any]]:
        return [{
            "finding": f.ref, "line": f.line, "column": f.column,
            "end_line": f.end_line, "end_column": f.end_column, "severity": f.level,
        } for f in findings[:MAX_REFS]]

    def add(self, status: str, left: list[Finding], right: list[Finding],
            reason: Optional[str] = None, changes: Optional[list[str]] = None) -> None:
        if status == "ambiguous":
            self.counts["ambiguous_groups"] += 1
            self.counts["ambiguous_base_findings"] += len(left)
            self.counts["ambiguous_candidate_findings"] += len(right)
        else:
            self.counts[status] += 1
        if status == "same_at_location":
            # Counts are sufficient for unchanged pairs; trends still include them.
            return
        if len(self.rows) >= MAX_ROWS:
            self.counts["omitted_rows"] += 1
            return
        f = (left or right)[0]
        self.rows.append({
            "status": status, "file_id": self.file_id(f.source), "rule_id": self.rule_id(f.rule),
            "base_count": len(left), "candidate_count": len(right),
            "base_refs": self.refs(left), "candidate_refs": self.refs(right),
            "reason": reason, "changed_fields": changes or [],
        })


def _compatibility(base: Report, candidate: Report) -> list[str]:
    mismatches = []
    if base.format != candidate.format:
        mismatches.append("different_report_formats")
    if base.producer != candidate.producer:
        mismatches.append("different_report_producers")
    if base.version is not None and candidate.version is not None and base.version != candidate.version:
        mismatches.append("different_reported_producer_versions")
    codepoints = "sarif_unicode_codepoint_columns"
    if (codepoints in base.scope_notes) != (codepoints in candidate.scope_notes):
        mismatches.append("different_reported_column_units")
    return mismatches


def _trend(
    old: collections.Counter[Any], new: collections.Counter[Any], alias: Any,
    order: Any, key: str,
) -> tuple[list[dict[str, Any]], int]:
    items = sorted(set(old) | set(new), key=lambda k: (-abs(new[k] - old[k]), order(k)))
    return [{
        key: alias(k), "base": old[k], "candidate": new[k], "delta": new[k] - old[k],
    } for k in items[:MAX_ROWS]], max(0, len(items) - MAX_ROWS)


def compare_reports(
    base: Report, candidate: Report, *, show_paths: bool = False,
    show_rules: bool = False, confirm_comparable: bool = False,
    max_new: Optional[int] = None,
) -> dict[str, Any]:
    """Compare exact lexical identities and retain uncertain shifted/duplicate groups.

    The optional budget is advisory only. Scope confirmation is the user's
    attestation, never a claim that the saved outputs prove complete scope.
    """
    if max_new is not None:
        _integer(max_new, "advisory budget", 0, MAX_FINDINGS)
    rows = _Rows()
    mismatches = _compatibility(base, candidate)
    scope = "unknown"
    if base.inventory is not None and candidate.inventory is not None:
        scope = "same_reported_file_list" if base.inventory == candidate.inventory else "different_reported_file_lists"
    reasons = list(mismatches)
    if not confirm_comparable:
        reasons.append("same_scope_tool_configuration_not_attested")
    if scope == "different_reported_file_lists":
        reasons.append("different_reported_file_lists")
    if not base.complete or not candidate.complete:
        reasons.append("reported_run_incomplete_or_suppressed")
    if base.inventory is not None and candidate.inventory is not None and not (base.inventory or candidate.inventory):
        reasons.append("empty_reported_file_scope")
    if base.uri_bases != candidate.uri_bases:
        reasons.append("different_reported_uri_base_definitions")
    if any(f.line is None for f in base.findings + candidate.findings):
        reasons.append("unlocated_findings_present")
    if base.format == candidate.format == "ruff" and base.findings and candidate.findings:
        if any(f.level == "unspecified" for f in base.findings) != any(
            f.level == "unspecified" for f in candidate.findings
        ):
            reasons.append("ruff_severity_availability_changed")

    file_trends: list[dict[str, Any]] = []
    rule_trends: list[dict[str, Any]] = []
    omitted_files = omitted_rules = 0
    if not mismatches:
        left: dict[tuple[Any, ...], list[Finding]] = collections.defaultdict(list)
        right: dict[tuple[Any, ...], list[Finding]] = collections.defaultdict(list)
        for f in base.findings:
            left[f.identity].append(f)
        for f in candidate.findings:
            right[f.identity].append(f)
        left_unmatched: dict[tuple[Any, ...], list[Finding]] = collections.defaultdict(list)
        right_unmatched: dict[tuple[Any, ...], list[Finding]] = collections.defaultdict(list)
        for key in sorted(set(left) | set(right), key=_order):
            a, b = left.get(key, []), right.get(key, [])
            both = bool(a and b)
            if len(a) > 1 or len(b) > 1 or key[2] is None:
                # Keep the entire family ambiguous. A duplicate at one location
                # can obscure relocation of another finding from that family.
                left_unmatched[key[:2]].extend(a)
                right_unmatched[key[:2]].extend(b)
            elif both:
                af, bf = a[0], b[0]
                changes = [
                    field for field in ("level", "end_line", "end_column", "message")
                    if getattr(af, field) != getattr(bf, field)
                ]
                fields = ["severity" if x == "level" else x for x in changes]
                rows.add("changed_at_location" if changes else "same_at_location", a, b, changes=fields)
            else:
                left_unmatched[key[:2]].extend(a)
                right_unmatched[key[:2]].extend(b)
        for key in sorted(set(left_unmatched) | set(right_unmatched), key=_order):
            a, b = left_unmatched.get(key, []), right_unmatched.get(key, [])
            duplicate = len({f.identity for f in a}) < len(a) or len({f.identity for f in b}) < len(b)
            unlocated = any(f.line is None for f in a + b)
            if duplicate or unlocated or (a and b):
                reason = ("repeated_exact_location" if duplicate else
                          "missing_start_line" if unlocated else "unmatched_locations_in_same_file_rule")
                rows.add("ambiguous", a, b, reason=reason)
            else:
                for f in a:
                    rows.add("only_in_base", [f], [])
                for f in b:
                    rows.add("only_in_candidate", [], [f])
        if rows.counts["ambiguous_groups"]:
            reasons.append("ambiguous_finding_identity")
        file_trends, omitted_files = _trend(
            collections.Counter(f.source for f in base.findings),
            collections.Counter(f.source for f in candidate.findings),
            rows.file_id, lambda k: k, "file_id",
        )
        rule_trends, omitted_rules = _trend(
            collections.Counter(f.rule for f in base.findings),
            collections.Counter(f.rule for f in candidate.findings),
            rows.rule_id, lambda k: (k is not None, k or ""), "rule_id",
        )

    budget = {"limit": max_new, "status": "not_requested", "basis": None}
    if max_new is not None:
        if reasons:
            budget["status"] = "inconclusive"
        else:
            observed = rows.counts["only_in_candidate"]
            budget["status"] = "within_budget" if observed <= max_new else "exceeds_budget"
            budget["basis"] = observed
    files = [
        dict({"id": alias}, **({"base_uri_id": source[0], "path": source[1]} if show_paths else {}))
        for source, alias in rows.file_ids.items()
    ]
    rules = [
        dict({"id": alias}, **({"rule": rule} if show_rules else {}))
        for rule, alias in rows.rule_ids.items()
    ]
    return {
        "schema_version": 1, "advisory_only": True, "interpretation": INTERPRETATION, "privacy": PRIVACY,
        "base": _summary(base), "candidate": _summary(candidate),
        "identity_comparison_performed": not mismatches,
        "scope_observation": scope, "scope_attested_by_user": confirm_comparable,
        "scope_verified": False, "comparability_limits": reasons,
        "counts": rows.counts if not mismatches else None,
        "changes": rows.rows, "file_trends": file_trends, "rule_trends": rule_trends,
        "severity_trends": [
            {"severity": level, "base": left, "candidate": right, "delta": right - left}
            for level in LEVELS
            for left, right in [(sum(f.level == level for f in base.findings),
                                 sum(f.level == level for f in candidate.findings))]
        ] if not mismatches else [],
        "omitted_file_trends": omitted_files, "omitted_rule_trends": omitted_rules,
        "files": files, "rules": rules, "budget": budget,
        "show_paths": show_paths, "show_rules": show_rules,
    }


def _text(report: dict[str, Any]) -> str:
    initial, final = report["base"], report["candidate"]
    comparable = report["identity_comparison_performed"]
    rows = [f"Reported findings: base {initial['finding_count']}, candidate {final['finding_count']}."]
    if not comparable:
        rows.append("Separate inventories, not comparable: known report mismatch.")
    for level in LEVELS:
        a, b = initial["severity"][level], final["severity"][level]
        if a or b:
            rows.append(f"- {level}: {a} -> {b}." if comparable else f"- {level}: base {a}, candidate {b}.")
    if not comparable:
        rows.append("Identity matching and trends withheld.")
    else:
        counts = report["counts"]
        rows.append(
            f"Only in candidate: {counts['only_in_candidate']}; only in base: {counts['only_in_base']}; "
            f"changed at location: {counts['changed_at_location']}; "
            f"ambiguous groups: {counts['ambiguous_groups']}."
        )
        paths = {entry["id"]: json.dumps(entry["path"], ensure_ascii=True)
                 for entry in report["files"] if "path" in entry}
        rules = {entry["id"]: json.dumps(entry["rule"], ensure_ascii=True)
                 for entry in report["rules"] if "rule" in entry}
        for row in report["changes"][:10]:
            file_id, rule_id = row["file_id"], row["rule_id"]
            refs = row["candidate_refs"] or row["base_refs"]
            sample = refs[0] if refs else {}
            position = f":{sample['line']}" if sample.get("line") is not None else ""
            rows.append(f"- {row['status']}: {paths.get(file_id, file_id)}{position}, "
                        f"{rules.get(rule_id, rule_id)} ({row['base_count']} -> {row['candidate_count']}), "
                        f"{'candidate' if row['candidate_refs'] else 'base'} finding #{sample.get('finding')}.")
        if len(report["changes"]) > 10:
            rows.append("Showing 10 retained changes; --json contains the retained evidence.")
        for field, key, names in (("file_trends", "file_id", paths), ("rule_trends", "rule_id", rules)):
            for trend in report[field][:3]:
                rows.append(f"- {names.get(trend[key], trend[key])}: "
                            f"{trend['base']} -> {trend['candidate']} reported findings.")
    if report["comparability_limits"]:
        rows.append("Comparison limits: " + ", ".join(report["comparability_limits"]) + ".")
    budget = report["budget"]
    if budget["status"] != "not_requested":
        rows.append(f"Advisory only-in-candidate budget: {budget['status']} (limit {budget['limit']}).")
    rows.extend([INTERPRETATION, PRIVACY])
    return "\n".join(rows)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-quality: invalid arguments; see --help\n")


def main(argv: Optional[list[str]] = None) -> int:
    parser = _Parser(prog="coverwhy-quality",
                     description="Compare saved SARIF, ESLint or Ruff JSON reports without running linters.")
    parser.add_argument("base")
    parser.add_argument("candidate")
    parser.add_argument("--format", choices=FORMATS, default="auto", help="format of both inputs")
    parser.add_argument("--base-format", choices=FORMATS)
    parser.add_argument("--candidate-format", choices=FORMATS)
    parser.add_argument("--show-paths", action="store_true", help="include untrusted path identifiers (private)")
    parser.add_argument("--show-rules", action="store_true", help="include untrusted rule identifiers (private)")
    parser.add_argument("--confirm-comparable", action="store_true",
                        help="attest same producer/version, rules, configuration, scope and complete execution")
    parser.add_argument("--max-new", type=int, help="advisory bound on only-in-candidate findings")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.base == args.candidate == "-":
            raise QualityError("only one input may come from stdin")
        left = load_report(args.base, args.base_format or args.format)
        right = load_report(args.candidate, args.candidate_format or args.format)
        result = compare_reports(left, right, show_paths=args.show_paths, show_rules=args.show_rules,
                                 confirm_comparable=args.confirm_comparable, max_new=args.max_new)
    except QualityError as exc:
        print("coverwhy-quality: " + str(exc), file=sys.stderr)
        return 2
    output = json.dumps(result, ensure_ascii=True, indent=2) if args.json else _text(result)
    try:
        print(output, flush=True)
    except BrokenPipeError:
        with open(os.devnull, "w", encoding="utf-8") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0  # advisory results never become an automatic gate


if __name__ == "__main__":
    raise SystemExit(main())
