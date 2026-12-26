"""Normalize explicit saved oasdiff and Buf API compatibility reports offline.

This is an advisory import and release-review tool. It does not parse APIs,
run producer checks, modify their severities, or enforce a release gate.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, NoReturn, Optional, Sequence

MAX_BYTES = 4 * 1024 * 1024
MAX_REPORTS = 8
MAX_RECORDS = 20_000
MAX_NODES = 250_000
MAX_DEPTH = 48
MAX_RECORD_BYTES = 64 * 1024
MAX_OUTPUT = 2_000
MAX_POSITION = 10**9
FORMATS = ("oasdiff-changelog", "oasdiff-breaking", "buf-breaking")
CATEGORIES = ("breaking", "dangerous", "additive", "unclassified")
_URL = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_FINGERPRINT = re.compile(r"[a-f0-9]{12}\Z", re.ASCII)
_SEMVER = re.compile(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\Z")
# Exact producer rule IDs, never inferred by matching a message or "-added".
# INFO alone isn't proof of an additive public API change.
_ADDITIVE_OASDIFF = frozenset({"endpoint-added", "webhook-added"})
# Built-in breaking rule IDs from https://buf.build/docs/breaking/rules/.
# Plugin/custom/unknown types are not guessed, even if they look similar.
_BUF_RULES = frozenset("""
ENUM_NO_DELETE ENUM_SAME_JSON_FORMAT ENUM_SAME_TYPE ENUM_VALUE_NO_DELETE
ENUM_VALUE_NO_DELETE_UNLESS_NAME_RESERVED ENUM_VALUE_NO_DELETE_UNLESS_NUMBER_RESERVED
ENUM_VALUE_SAME_NAME ENUM_VALUE_SAME_JSON_NAME EXTENSION_MESSAGE_NO_DELETE EXTENSION_NO_DELETE
FIELD_NO_DELETE FIELD_NO_DELETE_UNLESS_NAME_RESERVED FIELD_NO_DELETE_UNLESS_NUMBER_RESERVED
FIELD_SAME_CARDINALITY FIELD_SAME_CPP_STRING_TYPE FIELD_SAME_CTYPE FIELD_SAME_DEFAULT
FIELD_SAME_JAVA_UTF8_VALIDATION FIELD_SAME_JSON_NAME FIELD_SAME_JSTYPE FIELD_SAME_LABEL
FIELD_SAME_NAME FIELD_SAME_ONEOF FIELD_SAME_TYPE FIELD_SAME_UTF8_VALIDATION
FIELD_WIRE_COMPATIBLE_CARDINALITY FIELD_WIRE_COMPATIBLE_TYPE FIELD_WIRE_JSON_COMPATIBLE_CARDINALITY
FIELD_WIRE_JSON_COMPATIBLE_TYPE FILE_NO_DELETE FILE_SAME_CC_ENABLE_ARENAS
FILE_SAME_CC_GENERIC_SERVICES FILE_SAME_CSHARP_NAMESPACE FILE_SAME_GO_PACKAGE
FILE_SAME_JAVA_GENERIC_SERVICES FILE_SAME_JAVA_MULTIPLE_FILES FILE_SAME_JAVA_OUTER_CLASSNAME
FILE_SAME_JAVA_PACKAGE FILE_SAME_JAVA_STRING_CHECK_UTF8 FILE_SAME_OBJC_CLASS_PREFIX
FILE_SAME_OPTIMIZE_FOR FILE_SAME_PACKAGE FILE_SAME_PHP_CLASS_PREFIX FILE_SAME_PHP_GENERIC_SERVICES
FILE_SAME_PHP_METADATA_NAMESPACE FILE_SAME_PHP_NAMESPACE FILE_SAME_PY_GENERIC_SERVICES
FILE_SAME_RUBY_PACKAGE FILE_SAME_SWIFT_PREFIX FILE_SAME_SYNTAX MESSAGE_NO_DELETE
MESSAGE_NO_REMOVE_STANDARD_DESCRIPTOR_ACCESSOR MESSAGE_SAME_JSON_FORMAT
MESSAGE_SAME_MESSAGE_SET_WIRE_FORMAT MESSAGE_SAME_REQUIRED_FIELDS ONEOF_NO_DELETE
PACKAGE_ENUM_NO_DELETE PACKAGE_EXTENSION_NO_DELETE PACKAGE_MESSAGE_NO_DELETE PACKAGE_NO_DELETE
PACKAGE_SERVICE_NO_DELETE RESERVED_ENUM_NO_DELETE RESERVED_MESSAGE_NO_DELETE RPC_NO_DELETE
RPC_SAME_CLIENT_STREAMING RPC_SAME_IDEMPOTENCY_LEVEL RPC_SAME_REQUEST_TYPE
RPC_SAME_RESPONSE_TYPE RPC_SAME_SERVER_STREAMING SERVICE_NO_DELETE
""".split())
_LIMITS = [
    "Counts are reported observations, not verified breaks, unique defects, or successful checks.",
    "The saved output does not prove producer version, command, scope, exit status, configuration, or full coverage.",
    "Producer blind spots, ignored rules, conditional schemas and compatibility-policy differences remain outside this tool.",
    "An absent observation or empty report is not evidence of a fix or compatibility.",
    "Oasdiff error and warning are both treated as breaking by its checker; the dangerous warning bucket is not a downgrade.",
    "No default gate, exemptions, releases, API parsing, network access, or code execution are performed.",
    "Review results before sharing; even anonymous counts and findings may reveal internal information.",
]


class ReportError(ValueError):
    """Curated errors without raw paths, source messages or identifiers."""


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in items:
        if key in result:
            raise ReportError("duplicate JSON key")
        result[key] = value
    return result


def _integer(old: str) -> int:
    if len(old) > 20:
        raise ReportError("JSON integer exceeds supported size")
    return int(old)


def _decimal(value: str) -> Decimal:
    if len(value) > 128:
        raise ReportError("JSON number exceeds supported size")
    try:
        number = Decimal(value)
        if not number.is_finite() or abs(number.adjusted()) > 10_000:
            raise ReportError("JSON number exceeds supported size")
        return number
    except InvalidOperation:
        raise ReportError("invalid JSON number") from None


def _bad_constant(_: str) -> NoReturn:
    raise ReportError("non-finite JSON numbers are not supported")


def _structure(value: Any) -> int:
    stack = [(value, 0)]
    count = 0
    while stack:
        item, depth = stack.pop()
        count += 1
        if depth > MAX_DEPTH or count > MAX_NODES:
            raise ReportError("JSON structure exceeds node or depth limit")
        if isinstance(item, dict):
            stack.extend((v, depth + 1) for v in item.values())
        elif isinstance(item, list):
            stack.extend((v, depth + 1) for v in item)
    return count


def _decode(text: str) -> Any:
    try:
        return json.loads(text, object_pairs_hook=_pairs, parse_int=_integer,
                          parse_float=_decimal, parse_constant=_bad_constant)
    except (json.JSONDecodeError, RecursionError):
        raise ReportError("malformed or excessively nested JSON") from None


def _text(data: bytes) -> str:
    if not isinstance(data, bytes) or len(data) > MAX_BYTES:
        raise ReportError("expected bounded UTF-8 JSON input")
    try:
        return data.decode("utf-8-sig")
    except UnicodeError:
        raise ReportError("input is not UTF-8 JSON") from None


def _read(path: str) -> bytes:
    if (not isinstance(path, str) or not path or path == "-" or _URL.match(path)
            or path.replace("\\", "/").startswith(("//", "/??/"))):
        raise ReportError("select an explicit regular local report file")
    try:
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise ReportError("select a regular file, not a link, directory or device")
        if before.st_size > MAX_BYTES:
            raise ReportError("report exceeds byte limit")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise ReportError("report changed while opening")
            content = stream.read(MAX_BYTES + 1)
            after = os.fstat(stream.fileno())
            if (opened.st_size != after.st_size or opened.st_mtime_ns != after.st_mtime_ns
                    or opened.st_ctime_ns != after.st_ctime_ns):
                raise ReportError("report changed during read")
        if len(content) > MAX_BYTES:
            raise ReportError("report exceeds byte limit")
        return content
    except (OSError, ValueError) as exc:
        if isinstance(exc, ReportError):
            raise
        raise ReportError("cannot read selected report file") from None


def _shape(value: Any, required: set[str], optional: set[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or not required <= value.keys() or value.keys() - required - optional:
        raise ReportError("unexpected " + label + " record shape")
    return value


def _label(value: Any, size: int = 1024) -> str:
    if not isinstance(value, str) or len(value) > size or (value and not value.isprintable()):
        raise ReportError("invalid or oversized report identifier")
    return value


def _position(value: Any) -> int:
    if type(value) is not int or not 0 <= value <= MAX_POSITION:
        raise ReportError("invalid producer source position")
    return value


def _source(value: Any) -> dict[str, Any]:
    source = _shape(value, set(), {"file", "line", "column", "endLine", "endColumn"}, "oasdiff source")
    return {k: _label(v) if k == "file" else _position(v) for k, v in source.items()}


@dataclass(frozen=True)
class Finding:
    rule: str
    category: str
    producer_level: str
    identity: Optional[str]
    location: dict[str, Any]
    known_rule: bool
    uncertainty: Optional[str]

    def comparison_key(self) -> tuple[str, str, str, str]:
        return (self.rule, self.location.get("path", ""), self.location.get("operation", ""),
                self.location.get("section", ""))


@dataclass
class ProducerReport:
    format: str
    findings: list[Finding]


def _oasdiff(row: Any, format_name: str) -> Finding:
    item = _shape(row, {"level"},
                  {"id", "text", "comment", "disclaimers", "sharedSchema", "operation", "operationId",
                   "path", "section", "attributes", "baseSource", "revisionSource", "fingerprint"},
                  "oasdiff change")
    if type(item["level"]) is not int:
        raise ReportError("oasdiff level must be an integer")
    for key in ("text", "comment"):
        if key in item and not isinstance(item[key], str):
            raise ReportError("invalid oasdiff message field")
    for key in ("baseSource", "revisionSource"):
        if key in item and not isinstance(item[key], dict):
            raise ReportError("invalid oasdiff source")
    if "attributes" in item and not isinstance(item["attributes"], dict):
        raise ReportError("invalid oasdiff attributes")
    if "disclaimers" in item and (not isinstance(item["disclaimers"], list)
                                  or any(not isinstance(v, str) for v in item["disclaimers"])):
        raise ReportError("invalid oasdiff disclaimer list")
    if "sharedSchema" in item:
        shared = _shape(item["sharedSchema"], {"properties"}, {"name", "count", "cyclic"}, "oasdiff shared schema")
        if (not isinstance(shared["properties"], list) or any(not isinstance(v, str) for v in shared["properties"])
                or "name" in shared and not isinstance(shared["name"], str)
                or "cyclic" in shared and type(shared["cyclic"]) is not bool):
            raise ReportError("invalid oasdiff shared schema")
        if "count" in shared:
            _position(shared["count"])
    rule = _label(item.get("id", ""), 256)
    loc: dict[str, Any] = {k: _label(item[k]) for k in ("operation", "operationId", "path", "section") if k in item}
    for key in ("baseSource", "revisionSource"):
        if key in item:
            loc[key] = _source(item[key])
    raw_id = item.get("fingerprint")
    identity = None
    uncertainty = None
    if raw_id is not None:
        if not isinstance(raw_id, str) or not _FINGERPRINT.fullmatch(raw_id):
            uncertainty = "unsupported_producer_fingerprint"
        else:
            identity = raw_id
    elif "fingerprint" in item:
        uncertainty = "unsupported_producer_fingerprint"
    if not rule:
        uncertainty = "missing_rule_id"
    if item.get("disclaimers"):
        uncertainty = "producer_disclaimer"
    level = item["level"]
    if level == 3:
        classification, producer = "breaking", "error"
    elif level == 2:
        classification, producer = "dangerous", "warning"
    elif level == 1:
        classification = ("additive" if rule in _ADDITIVE_OASDIFF and not uncertainty
                          and format_name == "oasdiff-changelog" else "unclassified")
        producer = "info"
        if classification == "unclassified":
            uncertainty = uncertainty or ("unexpected_breaking_report_level" if format_name == "oasdiff-breaking"
                                          else "information_not_explicitly_additive")
    else:
        classification, producer = "unclassified", "unsupported_level"
        uncertainty = uncertainty or "unsupported_producer_level"
    if not rule:
        classification = "unclassified"
        identity = None
    return Finding(rule, classification, producer, identity, loc, rule in _ADDITIVE_OASDIFF, uncertainty)


def _buf(row: Any) -> Finding:
    item = _shape(row, {"start_line", "start_column", "end_line", "end_column"},
                  {"path", "type", "message", "plugin", "policy"}, "Buf annotation")
    loc: dict[str, Any] = {k: _position(item[k]) for k in ("start_line", "start_column", "end_line", "end_column")}
    if any(v == 0 for v in loc.values()) or (
        loc["end_line"], loc["end_column"]
    ) < (loc["start_line"], loc["start_column"]):
        raise ReportError("invalid Buf one-based source range")
    rule = _label(item.get("type", ""), 256)
    if "message" in item and not isinstance(item["message"], str):
        raise ReportError("invalid Buf message")
    for key in ("path", "plugin", "policy"):
        if key in item:
            loc[key] = _label(item[key])
    if not rule and not item.get("message"):
        raise ReportError("Buf annotation has neither rule nor message")
    known = rule in _BUF_RULES and not item.get("plugin")
    return Finding(rule, "breaking" if known else "unclassified", "breaking_rule" if known else "unknown_annotation",
                   None, loc, known, None if known else "unknown_or_custom_buf_annotation")


def parse_report(format_name: str, data: bytes) -> ProducerReport:
    """Import only explicitly selected producer output shapes."""
    if format_name not in FORMATS:
        raise ReportError("unsupported report format")
    content = _text(data)
    findings = []
    if format_name.startswith("oasdiff-"):
        root = _decode(content)
        _structure(root)
        if not isinstance(root, list) or len(root) > MAX_RECORDS:
            raise ReportError("expected bounded oasdiff CLI JSON array")
        findings = [_oasdiff(row, format_name) for row in root]
    else:
        # Buf's formatter serializes one JSON annotation per line with LF.
        # Empty output may be genuine zero observations; no status is inferred.
        if content and not content.endswith("\n"):
            raise ReportError("Buf NDJSON missing final newline; capture may be truncated")
        lines = content.split("\n")[:-1] if content else []
        if len(lines) > MAX_RECORDS:
            raise ReportError("Buf report exceeds record limit")
        nodes = 0
        for line in lines:
            if not line.strip() or len(line.encode("utf-8")) > MAX_RECORD_BYTES:
                raise ReportError("blank or oversized Buf NDJSON record")
            node = _decode(line)
            nodes += _structure(node)
            if nodes > MAX_NODES:
                raise ReportError("Buf report exceeds JSON node limit")
            findings.append(_buf(node))
    return ProducerReport(format_name, findings)


def _counts(report: ProducerReport) -> dict[str, int]:
    counts = dict.fromkeys(CATEGORIES, 0)
    for row in report.findings:
        counts[row.category] += 1
    return counts


def _sort_key(f: Finding) -> tuple[Any, ...]:
    return (CATEGORIES.index(f.category), f.rule, f.identity or "", f.producer_level,
            json.dumps(f.location, sort_keys=True, ensure_ascii=True), f.uncertainty or "")


def _view(report: ProducerReport, index: int, show: bool, retain: int = MAX_OUTPUT) -> dict[str, Any]:
    rows = []
    rules = {name: f"rule-{i}" for i, name in enumerate(sorted({f.rule for f in report.findings}), 1)}
    for i, item in enumerate(sorted(report.findings, key=_sort_key)[:retain], 1):
        row: dict[str, Any] = dict(slot=f"finding-{index}-{i}", category=item.category,
                                    rule=item.rule if item.known_rule else rules[item.rule],
                                    producer_level=item.producer_level,
                                    stable_id_reported=item.identity is not None, uncertainty=item.uncertainty)
        if show:
            row["identifiers"] = dict(rule=item.rule, fingerprint=item.identity, **item.location)
        rows.append(row)
    unknown = sum(f.uncertainty is not None for f in report.findings)
    return dict(report=f"report-{index}", format=report.format, scope_verified=False,
                capture_status="no_observations" if not report.findings else "observations_only",
                counts=_counts(report), findings=rows,
                omitted_findings=len(report.findings) - len(rows), uncertain_findings=unknown,
                partial=bool(unknown or len(report.findings) > len(rows)))


@dataclass(frozen=True)
class Policy:
    applies: bool
    base: tuple[int, int, int]
    candidate: tuple[int, int, int]
    dangerous: str
    additive: str


def _version(value: Any) -> tuple[int, int, int]:
    match = _SEMVER.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise ReportError("policy requires plain stable MAJOR.MINOR.PATCH versions")
    return int(match[1]), int(match[2]), int(match[3])


def parse_policy(data: bytes) -> Policy:
    root = _decode(_text(data))
    _structure(root)
    item = _shape(root, {"schema_version", "public_api_semver", "base_version", "candidate_version",
                         "minimum_bumps"}, set(), "release policy")
    if type(item["schema_version"]) is not int or item["schema_version"] != 1 or type(item["public_api_semver"]) is not bool:
        raise ReportError("invalid release policy version or public API declaration")
    mapping = _shape(item["minimum_bumps"], set(CATEGORIES), set(), "minimum-bump map")
    # Explicit policy can become stricter or require review. It cannot waive a
    # breaking observation, turn warnings into patches, or resolve unknowns.
    if (mapping["breaking"] != "major" or mapping["dangerous"] not in ("major", "review")
            or mapping["additive"] not in ("minor", "major") or mapping["unclassified"] != "review"):
        raise ReportError("policy would waive or misclassify compatibility observations")
    return Policy(item["public_api_semver"], _version(item["base_version"]), _version(item["candidate_version"]),
                  mapping["dangerous"], mapping["additive"])


def _bump(base: tuple[int, int, int], candidate: tuple[int, int, int]) -> str:
    if candidate < base:
        return "decrease"
    if candidate == base:
        return "none"
    for idx, name in enumerate(("major", "minor", "patch")):
        if candidate[idx] != base[idx]:
            return name
    return "none"


def _policy(policy: Optional[Policy], reports: Sequence[ProducerReport]) -> dict[str, Any]:
    if policy is None:
        return dict(supplied=False, recommendation="not_requested", review_required=True)
    actual = _bump(policy.base, policy.candidate)
    counts: Counter[str] = Counter()
    uncertain = False
    for report in reports:
        counts.update(_counts(report))
        uncertain |= any(row.uncertainty for row in report.findings)
    if not policy.applies or policy.base[0] == 0:
        return dict(supplied=True, recommendation="inconclusive", actual_bump=actual,
                    status="stable_public_semver_not_established", review_required=True)
    minimum = None
    if counts["breaking"] or counts["dangerous"] and policy.dangerous == "major" or (
        counts["additive"] and policy.additive == "major"
    ):
        minimum = "major"
    elif counts["additive"] and not (counts["dangerous"] and policy.dangerous == "review"):
        minimum = "minor"
    review_needed = bool(uncertain or counts["unclassified"] or counts["dangerous"] and policy.dangerous == "review")
    if actual == "decrease":
        status = "candidate_version_decreased"
    elif minimum:
        order = {"decrease": -1, "none": 0, "patch": 1, "minor": 2, "major": 3}
        status = ("below_observed_minimum" if order[actual] < order[minimum] else
                  "minimum_met_but_review_required" if review_needed else "observed_minimum_met_scope_unverified")
    else:
        status = "review_required" if review_needed or counts["dangerous"] else "no_supported_bump_evidence"
    return dict(supplied=True, recommendation=minimum or "inconclusive", actual_bump=actual,
                status=status, review_required=True,
                note="This is an observed candidate minimum, not release authorization or a compatibility guarantee.")


def _header(show: bool) -> dict[str, Any]:
    return dict(schema_version=1, advisory_only=True, scope_verified=False,
                identifiers_included=show, evidence_limits=_LIMITS + (
                    ["Explicit report identifiers included by request; messages and attributes remain omitted."]
                    if show else []))


def summarize_reports(reports: Sequence[ProducerReport], *, policy: Optional[Policy] = None,
                      show_identifiers: bool = False) -> dict[str, Any]:
    if not reports or len(reports) > MAX_REPORTS or type(show_identifiers) is not bool:
        raise ReportError("invalid report set or identifier selection")
    views = []
    quota = MAX_OUTPUT // len(reports)
    quotas = [min(len(r.findings), quota) for r in reports]
    spare = MAX_OUTPUT - sum(quotas)
    for i, report in enumerate(reports):
        extra = min(spare, len(report.findings) - quotas[i])
        quotas[i] += extra
        spare -= extra
    total = dict.fromkeys(CATEGORIES, 0)
    for i, report in enumerate(reports, 1):
        view = _view(report, i, show_identifiers, quotas[i - 1])
        for key, value in view["counts"].items():
            total[key] += value
        views.append(view)
    return dict(_header(show_identifiers), mode="summarize", reports=views, counts=total,
                partial=any(view["partial"] for view in views), policy=_policy(policy, reports),
                count_note="Counts across reports can overlap; no cross-tool deduplication is inferred.")


def _stable_delta(base: ProducerReport, candidate: ProducerReport, same_scope: bool,
                  show: bool) -> dict[str, Any]:
    if base.format != candidate.format or not same_scope:
        return dict(available=False, note="Exact matching requires the same selected format and caller-declared comparable scope.")
    if not base.format.startswith("oasdiff-"):
        return dict(available=False, note="Buf output has no stable per-finding identifier; only aggregate counts can be compared.")
    indexes: list[dict[str, list[Finding]]] = [{}, {}]
    untracked = [0, 0]
    for i, report in enumerate((base, candidate)):
        for finding in report.findings:
            if finding.identity is None:
                untracked[i] += 1
            else:
                indexes[i].setdefault(finding.identity, []).append(finding)
    before, after = indexes
    if not before and not after:
        return dict(available=False, partial=bool(untracked[0] or untracked[1]),
                    base_without_stable_id=untracked[0], candidate_without_stable_id=untracked[1],
                    note="No stable oasdiff fingerprints supplied; exact occurrence comparison is unavailable.")
    counts: Counter[str] = Counter()
    priority = ("ambiguous_duplicate_producer_id", "ambiguous_producer_id_conflict",
                "reported_category_changed", "producer_id_only_in_base",
                "producer_id_only_in_candidate", "same_reported_category")
    by_status: dict[str, list[dict[str, Any]]] = {s: [] for s in priority}
    for i, identity in enumerate(sorted(before.keys() | after.keys()), 1):
        left, right = before.get(identity, []), after.get(identity, [])
        if len(left) > 1 or len(right) > 1:
            status = "ambiguous_duplicate_producer_id"
        elif left and right and left[0].comparison_key() != right[0].comparison_key():
            status = "ambiguous_producer_id_conflict"
        elif left and right:
            status = ("same_reported_category" if left[0].category == right[0].category
                      and left[0].producer_level == right[0].producer_level else "reported_category_changed")
        elif left:
            status = "producer_id_only_in_base"
        else:
            status = "producer_id_only_in_candidate"
        counts[status] += 1
        if len(by_status[status]) >= MAX_OUTPUT:
            continue
        row: dict[str, Any] = dict(slot=f"producer-id-{i}", status=status,
                                   base_occurrences=len(left), candidate_occurrences=len(right))
        if len(left) == 1:
            row["base_category"] = left[0].category
        if len(right) == 1:
            row["candidate_category"] = right[0].category
        if show:
            row["fingerprint"] = identity
            if len(left) == 1:
                row["base_identifiers"] = dict(rule=left[0].rule, **left[0].location)
            if len(right) == 1:
                row["candidate_identifiers"] = dict(rule=right[0].rule, **right[0].location)
        by_status[status].append(row)
    rows = [row for status in priority for row in by_status[status]][:MAX_OUTPUT]
    return dict(available=True, caller_declared_comparable=True, scope_verified=False,
                base_without_stable_id=untracked[0], candidate_without_stable_id=untracked[1],
                counts=dict(sorted(counts.items())), changes=rows, omitted_changes=sum(counts.values()) - len(rows),
                partial=bool(untracked[0] or untracked[1] or counts["ambiguous_duplicate_producer_id"]
                             or counts["ambiguous_producer_id_conflict"] or sum(counts.values()) > len(rows)),
                note="Exact producer fingerprints only, not independently recomputed. Unmatched IDs are observations "
                     "in supplied captures, not evidence a defect appeared or was fixed; missing IDs may conceal matches.")


def compare_reports(base: ProducerReport, candidate: ProducerReport, *, same_scope: bool = False,
                    policy: Optional[Policy] = None, show_identifiers: bool = False) -> dict[str, Any]:
    if type(same_scope) is not bool or type(show_identifiers) is not bool:
        raise ReportError("invalid comparison options")
    old = _view(base, 1, show_identifiers, MAX_OUTPUT // 2)
    new = _view(candidate, 2, show_identifiers, MAX_OUTPUT // 2)
    stable = _stable_delta(base, candidate, same_scope, show_identifiers)
    aggregate = ({key: dict(base=old["counts"][key], candidate=new["counts"][key],
                            delta=new["counts"][key] - old["counts"][key]) for key in CATEGORIES}
                 if base.format == candidate.format else None)
    return dict(_header(show_identifiers), mode="compare", base=old, candidate=new,
                category_count_changes=aggregate, stable_id_comparison=stable,
                partial=bool(old["partial"] or new["partial"] or stable.get("partial") or not same_scope
                             or base.format != candidate.format or same_scope and not stable["available"]),
                policy=_policy(policy, [candidate]),
                count_note="Category counts compare supplied observations, not distinct bugs. Policy reviews the entire "
                           "candidate capture, never waiving findings seen before.")


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs["allow_abbrev"] = False
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> NoReturn:
        super().error("invalid arguments; see --help (input names withheld)")


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="coverwhy-contract-reports", description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    summary = commands.add_parser("summarize", help="normalize one or more explicit reports")
    summary.add_argument("--report", required=True, action="append", metavar="FORMAT=FILE")
    delta = commands.add_parser("compare", help="compare two saved reports")
    delta.add_argument("--format", required=True, choices=FORMATS)
    delta.add_argument("base")
    delta.add_argument("candidate")
    delta.add_argument("--same-scope", action="store_true",
                       help="assert same API, producer, rules and scope (not independently verified)")
    for command in (summary, delta):
        command.add_argument("--policy", help="explicit local stable public SemVer policy JSON")
        command.add_argument("--show-identifiers", action="store_true", help="include explicit producer identifiers")
        command.add_argument("--json", action="store_true", help="versioned structured report")
    return parser


def _text_report(value: dict[str, Any]) -> str:
    lines = ["Advisory API contract-report observations."]
    views = value["reports"] if value["mode"] == "summarize" else [value["base"], value["candidate"]]
    for view in views:
        lines.append(f"{view['report']} ({view['format']}): " + "; ".join(f"{n} {k}" for k, n in view["counts"].items()))
        for finding in view["findings"][:5]:
            row = f"  {finding['slot']}: {finding['category']} ({finding['producer_level']}; {finding['rule']})"
            if finding["uncertainty"]:
                row += f" [{finding['uncertainty']}]"
            if "identifiers" in finding:
                row += " " + json.dumps(finding["identifiers"], ensure_ascii=True, separators=(",", ":"))
            lines.append(row)
        if view["partial"]:
            lines.append("  Partial or uncertain observations.")
    if value["mode"] == "compare":
        delta = value["stable_id_comparison"]
        lines.append(delta["note"])
        if delta["available"]:
            for code, count in delta["counts"].items():
                lines.append(f"  {count} {code}")
    if value["policy"]["supplied"]:
        policy = value["policy"]
        lines.append(f"Candidate version review: {policy['status']}; suggested observed minimum: {policy['recommendation']}.")
    lines.extend(value["evidence_limits"])
    lines.append("Use --json for all retained observations.")
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parser().parse_args(argv)
    try:
        policy = parse_policy(_read(args.policy)) if args.policy is not None else None
        if args.mode == "summarize":
            if len(args.report) > MAX_REPORTS:
                raise ReportError("too many reports")
            reports = []
            for token in args.report:
                fmt, sep, path = token.partition("=")
                if not sep or fmt not in FORMATS or not path:
                    raise ReportError("use a supported FORMAT=FILE")
                reports.append(parse_report(fmt, _read(path)))
            result = summarize_reports(reports, policy=policy, show_identifiers=args.show_identifiers)
        else:
            result = compare_reports(parse_report(args.format, _read(args.base)),
                                     parse_report(args.format, _read(args.candidate)),
                                     same_scope=args.same_scope, policy=policy, show_identifiers=args.show_identifiers)
    except ReportError as exc:
        print(f"coverwhy-contract-reports: {exc}", file=sys.stderr)
        return 2
    output = json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False) if args.json else _text_report(result)
    try:
        print(output)
        sys.stdout.flush()
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    sys.exit(main())
