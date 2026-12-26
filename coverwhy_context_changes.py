"""Relate explicitly mapped saved finding locations to recorded Git patch facts."""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
from typing import Any, NoReturn, Optional

from coverwhy_changes import Change, MAX_BYTES as MAX_PATCH_BYTES, PatchError, parse_patch

MAX_MANIFEST_BYTES = 4 * 1024 * 1024
MAX_FILES = 4096
MAX_REPORTS = 16
MAX_BINDINGS = 10_000
MAX_FINDINGS = 10_000
MAX_DETAILS = 200
MAX_REFERENCES = 8
MAX_JSON_DEPTH = 10
MAX_JSON_TOKENS = 400_000
MAX_LINE = 2_000_000_000
SCHEMA = "coverwhy-change-context-v1"
DOMAINS = ("lint", "typecheck", "compiler", "ci-error", "runtime-error", "security-location", "static-analysis")
STATES = ("new", "changed", "persistent", "resolved", "observed")
SIDES = ("base", "head")
_LABEL = re.compile(r"[A-Za-z0-9_.:@+ -]{1,80}", re.ASCII)
_REV = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", re.ASCII)
_SHA = re.compile(r"[0-9a-f]{64}", re.ASCII)

_SCOPE = (
    "Scope, revisions, report comparison labels, identity bindings and coordinates are caller declarations, "
    "not independently verified source or run provenance. The patch SHA-256 identifies the supplied bytes, "
    "not their authorship or completeness. Only recorded net patch facts are considered; reverted/transient "
    "history and unreported files remain unknown."
)
_LINES = (
    "Head line overlap uses only explicit added (+) lines; base uses only explicit removed (-) lines. "
    "Context lines, deletion-adjacent candidate lines, binary data and recorded non-regular modes do not "
    "establish touched source line overlap. A reported finding may have other locations or indirect causes."
)
_CORRELATION = (
    "Co-location means multiple distinct recorded domains explicitly mapped to the same canonical file or "
    "declared module in the same revision side. It is not statistical correlation, attribution, risk scoring, "
    "or proof a patch caused an issue. Opaque aliases from different reports never match by spelling."
)
_PRIVACY = (
    "Source paths, report/finding aliases, revisions, input digests and scope labels are withheld by default. "
    "Numbered slots refer to caller-supplied records. Explicit path output is private. Counts and location "
    "ranges can also reveal internal context; review before sharing."
)


class ContextInputError(ValueError):
    """Fixed privacy-safe input diagnostic."""


@dataclass(frozen=True)
class Provenance:
    scope: Optional[str]
    base_revision: Optional[str]
    head_revision: Optional[str]


@dataclass(frozen=True)
class FileIdentity:
    key: str
    base_path: Optional[str]
    head_path: Optional[str]
    module: Optional[str]
    attested: bool


@dataclass(frozen=True)
class Binding:
    source_ref: str
    file_id: str
    side: str
    recorded_path: Optional[str]
    identity_attested: bool
    line_coordinates_attested: bool
    slot: int


@dataclass(frozen=True)
class Finding:
    record_id: str
    state: str
    location_ref: Optional[str]
    start: Optional[int]
    end: Optional[int]


@dataclass(frozen=True)
class Report:
    key: str
    domain: str
    provenance: Provenance
    complete: bool
    bindings: dict[str, Binding]
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class Manifest:
    provenance: Provenance
    scope_attested: bool
    patch_sha256: Optional[str]
    patch_complete: bool
    files: tuple[FileIdentity, ...]
    reports: tuple[Report, ...]


@dataclass(frozen=True)
class Interval:
    start: int
    end: int
    hunk_line: int


@dataclass(frozen=True)
class FileMapping:
    compatible: bool
    change: Optional[Change]
    reason: str


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        del message
        self.exit(2, "Invalid arguments. Use --help for supported context options.\n")


def _read_regular(path: str, limit: int) -> bytes:
    if (not path or path == "-" or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", path)
            or path.replace("\\", "/").startswith(("//", "/??/"))):
        raise ContextInputError("Choose an explicit local regular input file")
    try:
        before = os.lstat(path)
        if (not stat.S_ISREG(before.st_mode) or
                getattr(before, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise ContextInputError("Links, directories and special files are unsupported")
        if before.st_size > limit:
            raise ContextInputError("Input exceeds the supported size")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise ContextInputError("Input changed while opening")
            data = stream.read(limit + 1)
            end = os.fstat(stream.fileno())
            if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (
                    end.st_size, end.st_mtime_ns, end.st_ctime_ns):
                raise ContextInputError("Input changed during reading")
    except ContextInputError:
        raise
    except (OSError, ValueError):
        raise ContextInputError("Could not read the selected input") from None
    if len(data) > limit:
        raise ContextInputError("Input exceeds the supported size")
    return data


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in items:
        if key in result:
            raise ContextInputError("Duplicate JSON object key")
        result[key] = value
    return result


def _integer(token: str) -> int:
    if not re.fullmatch(r"[0-9]{1,10}", token, re.ASCII):
        raise ContextInputError("Unsupported integer in context manifest")
    number = int(token)
    if number > MAX_LINE:
        raise ContextInputError("Integer exceeds context manifest range")
    return number


def _bad_number(token: str) -> NoReturn:
    del token
    raise ContextInputError("Only bounded integer JSON numbers are accepted")


def _json_preflight(raw: bytes) -> None:
    depth = tokens = 0
    quoted = escaped = False
    for byte in raw:
        if quoted:
            if escaped:
                escaped = False
            elif byte == 92:
                escaped = True
            elif byte == 34:
                quoted = False
        elif byte == 34:
            quoted = True
            tokens += 1
        elif byte in (91, 123):
            depth += 1
            tokens += 1
            if depth > MAX_JSON_DEPTH:
                raise ContextInputError("JSON nesting exceeds supported limit")
        elif byte in (93, 125):
            depth -= 1
            if depth < 0:
                raise ContextInputError("Invalid JSON structure")
        elif byte in (44, 58):
            tokens += 1
        if tokens > MAX_JSON_TOKENS:
            raise ContextInputError("JSON structural complexity exceeds supported limit")


def _object(value: Any, fields: set[str], context: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != fields:
        raise ContextInputError(f"Unsupported {context} fields")
    return value


def _list(value: Any, maximum: int, context: str) -> list[Any]:
    if not isinstance(value, list) or len(value) > maximum:
        raise ContextInputError(f"Unsupported {context} list or count")
    return value


def _label(value: Any, *, nullable: bool = False) -> Optional[str]:
    if nullable and value is None:
        return None
    if not isinstance(value, str) or not _LABEL.fullmatch(value) or not value.strip() or value.strip() != value:
        raise ContextInputError("Invalid explicit identity or scope label")
    return value


def _required_label(value: Any) -> str:
    result = _label(value)
    assert result is not None
    return result


def _revision(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or not _REV.fullmatch(value) or not int(value, 16):
        raise ContextInputError("Revision must be a full nonzero lowercase hexadecimal object identifier or null")
    return value


def _path(value: Any) -> Optional[str]:
    if value is None:
        return None
    if (not isinstance(value, str) or not value or len(value) > 4096
            or "\\" in value or ":" in value
            or any(part in ("", ".", "..") for part in value.split("/"))
            or any(unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in value)):
        raise ContextInputError("Expected an exact repository-relative slash path or null")
    if len(value.encode("utf-8")) > 4096:
        raise ContextInputError("Canonical path exceeds supported length")
    return value


def _bool(value: Any) -> bool:
    if type(value) is not bool:
        raise ContextInputError("Explicit evidence assertions must be booleans")
    return value


def _prov(value: dict[str, Any]) -> Provenance:
    return Provenance(_label(value["scope"], nullable=True), _revision(value["base_revision"]),
                      _revision(value["head_revision"]))


def _sha(value: Any) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise ContextInputError("Patch SHA-256 must be lowercase full hexadecimal or null")
    return value


def _finding(value: Any) -> Finding:
    obj = _object(value, {"id", "state", "location_ref", "start_line", "end_line"}, "finding")
    if obj["state"] not in STATES:
        raise ContextInputError("Unsupported explicitly recorded finding state")
    start, end = obj["start_line"], obj["end_line"]
    if start is None and end is None:
        pass
    elif (type(start) is not int or type(end) is not int
          or not 1 <= start <= end <= MAX_LINE or obj["location_ref"] is None):
        raise ContextInputError("Invalid or ambiguous finding line range")
    return Finding(_required_label(obj["id"]), obj["state"], _label(obj["location_ref"], nullable=True), start, end)


def _binding(value: Any, slot: int) -> Binding:
    obj = _object(value, {"source_ref", "file_id", "side", "recorded_path", "identity_attested",
                          "line_coordinates_attested"}, "location binding")
    if obj["side"] not in SIDES:
        raise ContextInputError("Unsupported binding revision side")
    return Binding(_required_label(obj["source_ref"]), _required_label(obj["file_id"]), obj["side"],
                   _path(obj["recorded_path"]), _bool(obj["identity_attested"]),
                   _bool(obj["line_coordinates_attested"]), slot)


def parse_manifest(raw: bytes) -> Manifest:
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ContextInputError("Context manifest exceeds 4 MiB")
    _json_preflight(raw)
    try:
        data = json.loads(raw.decode("utf-8"), parse_int=_integer, parse_float=_bad_number,
                          parse_constant=_bad_number, object_pairs_hook=_pairs)
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise ContextInputError("Invalid UTF-8 context manifest JSON") from None
    obj = _object(data, {"schema", "scope", "base_revision", "head_revision", "scope_attested", "patch_sha256",
                         "patch_complete", "files", "reports"}, "context manifest")
    if obj["schema"] != SCHEMA:
        raise ContextInputError("Unsupported context manifest schema")
    files: list[FileIdentity] = []
    file_ids: set[str] = set()
    base_paths: set[str] = set()
    head_paths: set[str] = set()
    for item in _list(obj["files"], MAX_FILES, "canonical file"):
        row = _object(item, {"id", "base_path", "head_path", "module_id", "identity_attested"}, "canonical file")
        key = _required_label(row["id"])
        base, head = _path(row["base_path"]), _path(row["head_path"])
        if (key in file_ids or (base is None and head is None)
                or (base is not None and base in base_paths) or (head is not None and head in head_paths)):
            raise ContextInputError("Duplicate or ambiguous canonical file identity")
        file_ids.add(key)
        if base is not None:
            base_paths.add(base)
        if head is not None:
            head_paths.add(head)
        files.append(FileIdentity(key, base, head, _label(row["module_id"], nullable=True), _bool(row["identity_attested"])))
    reports: list[Report] = []
    report_ids: set[str] = set()
    total_bindings = total_findings = 0
    for item in _list(obj["reports"], MAX_REPORTS, "report"):
        row = _object(item, {"id", "domain", "scope", "base_revision", "head_revision", "complete", "bindings",
                             "findings"}, "report")
        key = _required_label(row["id"])
        if key in report_ids or row["domain"] not in DOMAINS:
            raise ContextInputError("Duplicate report identity or unsupported domain")
        report_ids.add(key)
        bindings: dict[str, Binding] = {}
        items = _list(row["bindings"], MAX_BINDINGS - total_bindings, "binding")
        total_bindings += len(items)
        for slot, record in enumerate(items, 1):
            binding = _binding(record, slot)
            if binding.source_ref in bindings:
                raise ContextInputError("Duplicate local location reference in one report")
            bindings[binding.source_ref] = binding
        findings: list[Finding] = []
        finding_ids: set[str] = set()
        items = _list(row["findings"], MAX_FINDINGS - total_findings, "finding")
        total_findings += len(items)
        for record in items:
            finding = _finding(record)
            if finding.record_id in finding_ids:
                raise ContextInputError("Duplicate finding identity in one report")
            finding_ids.add(finding.record_id)
            findings.append(finding)
        reports.append(Report(key, row["domain"], _prov(row), _bool(row["complete"]), bindings, tuple(findings)))
    if not reports:
        raise ContextInputError("Supply at least one explicit saved report")
    return Manifest(_prov(obj), _bool(obj["scope_attested"]), _sha(obj["patch_sha256"]),
                    _bool(obj["patch_complete"]), tuple(files), tuple(reports))


class RangeIndex:
    """Exact disjoint changed-line intervals with logarithmic count lookup."""
    def __init__(self, intervals: list[Interval]):
        self.intervals = intervals
        self.starts = [row.start for row in intervals]
        self.ends = [row.end for row in intervals]
        self.prefix = [0]
        for row in intervals:
            self.prefix.append(self.prefix[-1] + row.end - row.start + 1)

    def overlap(self, start: int, end: int) -> tuple[int, int, list[dict[str, int]]]:
        first = bisect_left(self.ends, start)
        stop = bisect_right(self.starts, end)
        if first >= stop:
            return 0, 0, []
        count = (self.prefix[stop] - self.prefix[first]
                 - max(0, start - self.intervals[first].start)
                 - max(0, self.intervals[stop - 1].end - end))
        refs = [{"start_line": max(start, row.start), "end_line": min(end, row.end), "patch_hunk_line": row.hunk_line}
                for row in self.intervals[first:min(stop, first + MAX_REFERENCES)]]
        return count, stop - first, refs


def _change_ranges(payload: bytes, changes: list[Change]) -> dict[tuple[int, str], RangeIndex]:
    # parse_patch already thoroughly validates headers, hunk coordinates and
    # counts. Here recover exact + / - ranges from those same bytes, not the
    # hunk's context-inclusive interval. Never inspect actual source files.
    lines = payload.split(b"\n")[:-1] if payload else []
    indexes: dict[tuple[int, str], RangeIndex] = {}
    for change in changes:
        before: list[Interval] = []
        after: list[Interval] = []
        for hunk in change.hunks:
            old, new = hunk.old_start, hunk.new_start
            old_count, new_count = hunk.old_count, hunk.new_count
            index = hunk.patch_line
            plus = minus = 0
            while old_count or new_count:
                record = lines[index]
                index += 1
                if record.startswith(b"\\ No newline at end of file"):
                    continue
                tag = record[:1]
                if tag not in (b" ", b"-", b"+"):
                    raise ContextInputError("Validated patch body disagrees")
                if tag in (b" ", b"-"):
                    if tag == b"-":
                        _append_interval(before, old, hunk.patch_line)
                        minus += 1
                    old += 1
                    old_count -= 1
                if tag in (b" ", b"+"):
                    if tag == b"+":
                        _append_interval(after, new, hunk.patch_line)
                        plus += 1
                    new += 1
                    new_count -= 1
            if plus != hunk.added or minus != hunk.deleted:
                raise ContextInputError("Validated patch line accounting disagrees")
        indexes[(change.patch_line, "base")] = RangeIndex(before)
        indexes[(change.patch_line, "head")] = RangeIndex(after)
    return indexes


def _append_interval(rows: list[Interval], position: int, hunk: int) -> None:
    if rows and rows[-1].end + 1 == position and rows[-1].hunk_line == hunk:
        prior = rows[-1]
        rows[-1] = Interval(prior.start, position, hunk)
    else:
        rows.append(Interval(position, position, hunk))


def _patch_maps(changes: list[Change]) -> tuple[dict[str, list[Change]], dict[str, list[Change]]]:
    before: dict[str, list[Change]] = {}
    after: dict[str, list[Change]] = {}
    for change in changes:
        # A copy's source is not a changed base file merely because it was
        # used as the comparison object for a new destination.
        if change.before is not None and change.kind != "copy":
            before.setdefault(change.before, []).append(change)
        if change.after is not None:
            after.setdefault(change.after, []).append(change)
    return before, after


def _resolve(file: FileIdentity, before: dict[str, list[Change]], after: dict[str, list[Change]]) -> FileMapping:
    if not file.attested:
        return FileMapping(False, None, "file_identity_not_attested")
    old = before.get(file.base_path, []) if file.base_path is not None else []
    new = after.get(file.head_path, []) if file.head_path is not None else []
    if file.base_path == file.head_path:
        if not old and not new:
            return FileMapping(True, None, "no_patch_section_for_declared_path")
        if len(old) == len(new) == 1 and old[0] is new[0] and old[0].kind in ("modify", "mode_only"):
            return FileMapping(True, old[0], "exact_same_path_patch_section")
        return FileMapping(False, None, "path_lifecycle_or_identity_conflict")
    if file.base_path is None:
        if len(new) == 1 and new[0].kind in ("create", "copy"):
            return FileMapping(True, new[0], "exact_new_destination_patch_section")
    elif file.head_path is None:
        if len(old) == 1 and old[0].kind == "delete":
            return FileMapping(True, old[0], "exact_deleted_path_patch_section")
    elif len(old) == len(new) == 1 and old[0] is new[0] and old[0].kind == "rename":
        if (old[0].before, old[0].after) == (file.base_path, file.head_path):
            return FileMapping(True, old[0], "exact_attested_rename_patch_section")
    return FileMapping(False, None, "unverified_or_conflicting_path_transition")


def _scope_reasons(manifest: Manifest, payload: bytes) -> tuple[list[str], str]:
    p = manifest.provenance
    reasons: list[str] = []
    if not manifest.scope_attested:
        reasons.append("scope_not_attested")
    if p.scope is None:
        reasons.append("missing_context_scope")
    if p.base_revision is None or p.head_revision is None:
        reasons.append("missing_context_revisions")
    elif p.base_revision == p.head_revision:
        reasons.append("same_revision_no_distinct_comparison")
    elif len(p.base_revision) != len(p.head_revision):
        reasons.append("revision_hash_algorithm_mismatch")
    actual = hashlib.sha256(payload).hexdigest()
    patch_status = ("missing_declared_digest" if manifest.patch_sha256 is None else
                    "matched_declared_digest" if actual == manifest.patch_sha256 else "digest_mismatch")
    if patch_status != "matched_declared_digest":
        reasons.append("patch_" + patch_status)
    return reasons, patch_status


def _report_reasons(context: Provenance, report: Provenance) -> list[str]:
    reasons = []
    for label, expected, actual in (("scope", context.scope, report.scope),
                                    ("base_revision", context.base_revision, report.base_revision),
                                    ("head_revision", context.head_revision, report.head_revision)):
        if actual is None:
            reasons.append("report_missing_" + label)
        elif expected is None or expected != actual:
            reasons.append("report_conflicting_" + label)
    return reasons


class _Groups:
    def __init__(self) -> None:
        self.groups: dict[tuple[str, int], tuple[Counter[str], list[dict[str, int]]]] = {}

    def add(self, side: str, slot: int, domain: str, ref: dict[str, int]) -> None:
        counts, refs = self.groups.setdefault((side, slot), (Counter(), []))
        counts[domain] += 1
        if len(refs) < MAX_REFERENCES:
            refs.append(ref)

    def render(self, detail: int, key: str) -> dict[str, Any]:
        rows = []
        for (side, slot), (counts, refs) in sorted(self.groups.items()):
            if len(counts) > 1:
                rows.append({key: slot, "side": side, "domain_counts": dict(sorted(counts.items())),
                             "evidence_records": sum(counts.values()), "references": refs,
                             "omitted_references": sum(counts.values()) - len(refs)})
        return {"observed_groups": len(rows), "rows": rows[:detail], "omitted_groups": max(0, len(rows) - detail)}


def correlate(payload: bytes, manifest: Manifest, *, top: int = 40, show_paths: bool = False) -> dict[str, Any]:
    if type(top) is not int or not 1 <= top <= MAX_DETAILS:
        raise ContextInputError("Detail count must be between 1 and 200")
    try:
        changes = parse_patch(payload)
    except PatchError as error:
        raise ContextInputError("Unsupported saved Git patch: " + str(error)) from None
    indexes = _change_ranges(payload, changes)
    before, after = _patch_maps(changes)
    general, patch_status = _scope_reasons(manifest, payload)
    files = {entry.key: (slot, entry, _resolve(entry, before, after))
             for slot, entry in enumerate(manifest.files, 1)}
    modules = {key: slot for slot, key in enumerate(sorted({x.module for x in manifest.files if x.module is not None}), 1)}
    group_files, group_modules = _Groups(), _Groups()
    counts: Counter[str] = Counter()
    reasons_count: Counter[str] = Counter()
    domain_counts: Counter[str] = Counter()
    rows: list[dict[str, Any]] = []
    report_overview = []

    for report_slot, report in enumerate(manifest.reports, 1):
        metadata_reasons = _report_reasons(manifest.provenance, report.provenance)
        report_comparable = not general and not metadata_reasons
        report_overview.append({"report_slot": report_slot, "domain": report.domain, "declared_complete": report.complete,
                                "finding_records": len(report.findings), "binding_records": len(report.bindings),
                                "comparable_declarations": report_comparable, "metadata_gaps": general + metadata_reasons})
        for record_slot, finding in enumerate(report.findings, 1):
            ref = {"report_slot": report_slot, "record_slot": record_slot}
            row: dict[str, Any] = {**ref, "domain": report.domain, "finding_state": finding.state,
                                   "side": None, "file_slot": None, "module_slot": None, "binding_slot": None,
                                   "reported_line_range": [finding.start, finding.end] if finding.start is not None else None,
                                   "recorded_patch_file_line": None, "recorded_patch_kind": None,
                                   "overlap_line_count": None, "overlap_range_count": 0,
                                   "overlap_ranges": [], "omitted_overlap_ranges": 0}
            gaps = list(general) + metadata_reasons
            binding = report.bindings.get(finding.location_ref) if finding.location_ref is not None else None
            identity: Optional[tuple[int, FileIdentity, FileMapping]] = None
            if binding is None:
                gaps.append("location_binding_missing")
            else:
                row["binding_slot"] = binding.slot
                row["side"] = binding.side
                identity = files.get(binding.file_id)
                if (finding.state in ("new", "changed") and binding.side != "head"
                        or finding.state == "resolved" and binding.side != "base"):
                    gaps.append("finding_state_revision_side_conflict")
                if not binding.identity_attested:
                    gaps.append("binding_identity_not_attested")
                if identity is None:
                    gaps.append("canonical_file_binding_unknown")
                else:
                    file_slot, file, mapping = identity
                    expected = file.base_path if binding.side == "base" else file.head_path
                    if expected is None:
                        gaps.append("canonical_side_path_missing")
                    elif binding.recorded_path is not None and binding.recorded_path != expected:
                        gaps.append("recorded_path_mapping_conflict")
                    if not mapping.compatible:
                        gaps.append(mapping.reason)
                    if show_paths and expected is not None:
                        row["declared_canonical_path"] = expected

            relationship = "unknown"
            if not gaps and binding is not None and identity is not None:
                file_slot, file, mapping = identity
                row["file_slot"] = file_slot
                row["module_slot"] = modules.get(file.module) if file.module else None
                group_files.add(binding.side, file_slot, report.domain, ref)
                if file.module is not None:
                    group_modules.add(binding.side, modules[file.module], report.domain, ref)
                change = mapping.change
                if change is None:
                    if manifest.patch_complete:
                        relationship = "outside_recorded_changed_files"
                    else:
                        relationship = "patch_scope_unknown"
                        gaps.append("patch_declared_partial")
                else:
                    row["recorded_patch_file_line"] = change.patch_line
                    row["recorded_patch_kind"] = change.kind
                    mode = change.old_mode if binding.side == "base" else change.new_mode
                    if not binding.line_coordinates_attested:
                        relationship = "changed_file_line_unavailable"
                        gaps.append("line_coordinates_not_attested")
                    elif finding.start is None or finding.end is None:
                        relationship = "changed_file_line_unavailable"
                        gaps.append("recorded_line_range_missing")
                    elif change.binary is not None or mode in ("120000", "160000"):
                        relationship = "changed_file_line_unavailable"
                        gaps.append("line_facts_unavailable_for_binary_or_nonregular_mode")
                    else:
                        count, total, refs = indexes[(change.patch_line, binding.side)].overlap(finding.start, finding.end)
                        row["overlap_line_count"] = count
                        row["overlap_range_count"] = total
                        row["overlap_ranges"] = refs
                        row["omitted_overlap_ranges"] = total - len(refs)
                        if count:
                            relationship = "changed_lines_overlap"
                        elif manifest.patch_complete:
                            relationship = "changed_file_only"
                        else:
                            relationship = "changed_file_line_unavailable"
                            gaps.append("partial_patch_no_overlap_observed")
            if not report.complete:
                gaps.append("report_declared_partial")
            if not manifest.patch_complete and "patch_declared_partial" not in gaps:
                gaps.append("patch_declared_partial")
            row["relationship"] = relationship
            row["evidence_gaps"] = sorted(set(gaps))
            counts[relationship] += 1
            reasons_count.update(row["evidence_gaps"])
            domain_counts[report.domain] += 1
            rows.append(row)
    # Order by recorded evidence type, not finding severity or person.
    order = {"changed_lines_overlap": 0, "changed_file_only": 1, "changed_file_line_unavailable": 2,
             "unknown": 3, "patch_scope_unknown": 4, "outside_recorded_changed_files": 5}
    rows.sort(key=lambda row: (order[row["relationship"]], row["report_slot"], row["record_slot"]))
    next_checks = []
    if counts["changed_lines_overlap"]:
        next_checks.append("Review the cited added or removed patch ranges and the original saved finding in context.")
    if counts["changed_file_only"] or counts["changed_file_line_unavailable"]:
        next_checks.append("Inspect the cited file change and verify the finding's coordinate convention; file association alone is not a line match.")
    if counts["unknown"] or counts["patch_scope_unknown"] or general or any(r["metadata_gaps"] for r in report_overview):
        next_checks.append("Check the declared revisions, scope, patch digest, explicit local bindings and path lifecycle evidence.")
    if not manifest.patch_complete or any(not r.complete for r in manifest.reports):
        next_checks.append("Obtain complete comparable saved evidence before interpreting absence or total counts.")
    if counts["outside_recorded_changed_files"]:
        next_checks.append("Inspect the recorded finding separately; an unlisted file can still be affected by indirect changes or incomplete scope.")
    grouped_files = group_files.render(top, "file_slot")
    grouped_modules = group_modules.render(top, "module_slot")
    if grouped_files["observed_groups"] or grouped_modules["observed_groups"]:
        next_checks.append("Review the explicitly co-located domain records together without inferring cause or summing unlike metrics.")
    return {"schema_version": 1, "kind": "recorded_change_context", "advisory_only": True,
            "scope_status": "caller_attested_declarations_match" if not general else "inconclusive",
            "context_gaps": general, "patch_digest_status": patch_status, "patch_declared_complete": manifest.patch_complete,
            "patch_file_sections": len(changes), "patch_hunks": sum(len(c.hunks) for c in changes),
            "declared_file_identities": len(files), "declared_module_identities": len(modules),
            "reports": report_overview, "finding_records": len(rows), "relationship_counts": dict(sorted(counts.items())),
            "domain_counts": dict(sorted(domain_counts.items())), "evidence_gap_counts": dict(sorted(reasons_count.items())),
            "findings": rows[:top], "omitted_finding_rows": max(0, len(rows) - top),
            "file_cooccurrence": grouped_files, "module_cooccurrence": grouped_modules, "next_checks": next_checks,
            "paths_included": show_paths, "limitations": [_SCOPE, _LINES, _CORRELATION, _PRIVACY]}


def render_text(report: dict[str, Any]) -> str:
    lines = ["Recorded change context (advisory, not a causal or merge verdict)",
             f"Scope: {report['scope_status']}; patch digest: {report['patch_digest_status']}; "
             f"{report['patch_file_sections']} observed file sections, {report['finding_records']} supplied finding records",
             "Finding context counts: " + (", ".join(f"{k}={v}" for k, v in report["relationship_counts"].items()) or "none supplied"),
             "Evidence gaps: " + (", ".join(f"{k}={v}" for k, v in report["evidence_gap_counts"].items()) or "none selected"),
             "Domain / report slot:record slot / revision side / observed relationship:"]
    for row in report["findings"]:
        path = ("; explicitly declared path " + json.dumps(row["declared_canonical_path"], ensure_ascii=True)
                if "declared_canonical_path" in row else "")
        lines.append(f"  {row['domain']} {row['report_slot']}:{row['record_slot']} {row['side'] or 'unknown'}: "
                     f"{row['finding_state']} / {row['relationship']}; file slot {row['file_slot']}; "
                     f"patch section {row['recorded_patch_file_line']}; overlapping lines {row['overlap_line_count']}{path}")
        for interval in row["overlap_ranges"]:
            lines.append(f"    exact range {interval['start_line']}-{interval['end_line']}; "
                         f"patch hunk line {interval['patch_hunk_line']}")
        if row["omitted_overlap_ranges"]:
            lines.append(f"    {row['omitted_overlap_ranges']} overlapping range references omitted")
        if row["evidence_gaps"]:
            lines.append("    gaps: " + ", ".join(row["evidence_gaps"]))
    lines.append(f"  {report['omitted_finding_rows']} finding rows omitted")
    for key, slot_name in (("file_cooccurrence", "file_slot"), ("module_cooccurrence", "module_slot")):
        section = report[key]
        lines.append(f"Recorded {key}: {section['observed_groups']} cross-domain group(s)")
        for row in section["rows"]:
            counts = ", ".join(f"{domain}={count}" for domain, count in row["domain_counts"].items())
            refs = ", ".join(f"{ref['report_slot']}:{ref['record_slot']}" for ref in row["references"])
            lines.append(f"  {slot_name} {row[slot_name]} {row['side']}: {counts}; references {refs}; "
                         f"{row['omitted_references']} references omitted")
        lines.append(f"  {section['omitted_groups']} groups omitted")
    lines.extend("Review: " + check for check in report["next_checks"])
    lines.extend("Limit: " + limit for limit in report["limitations"])
    return "\n".join(lines) + "\n"


def main(argv: Optional[list[str]] = None) -> int:
    parser = _Parser(description=__doc__)
    parser.add_argument("patch", help="Explicit saved standard Git patch")
    parser.add_argument("manifest", help="Explicit normalized finding/context JSON manifest")
    parser.add_argument("--top", type=int, default=40, help="Detail rows per section (1-200)")
    parser.add_argument("--show-paths", action="store_true", help="Opt in to local canonical path display")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        payload = _read_regular(args.patch, MAX_PATCH_BYTES)
        manifest = parse_manifest(_read_regular(args.manifest, MAX_MANIFEST_BYTES))
        result = correlate(payload, manifest, top=args.top, show_paths=args.show_paths)
    except ContextInputError as error:
        if not args.json:
            print("Change context unavailable: " + str(error), file=sys.stderr)
            return 2
        output = json.dumps({"status": "inconclusive", "error": str(error)}, ensure_ascii=True) + "\n"
        code = 2
    else:
        output = json.dumps(result, ensure_ascii=True, indent=2) + "\n" if args.json else render_text(result)
        code = 0
    # Reuse the independently regression-tested platform-safe output handler.
    from coverwhy_profile_changes import _broken_stdout_error, _discard_failed_stdout, _stdout_is_pipe
    pipe = _stdout_is_pipe()
    try:
        sys.stdout.write(output)
        sys.stdout.flush()
    except OSError as error:
        _discard_failed_stdout()
        if _broken_stdout_error(error, pipe):
            return code
        print("Could not write context comparison", file=sys.stderr)
        return 2
    return code


if __name__ == "__main__":
    raise SystemExit(main())
