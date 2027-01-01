"""Inspect one caller-selected CI evidence ZIP without extracting or executing it.

The archive is a bounded byte snapshot, not an authenticated CI run. Raw names,
member contents, report identities and parser exception messages never enter
its public projection. Existing archive and saved-report readers do the work.
"""
from __future__ import annotations

from collections import Counter
from pathlib import PurePosixPath
import struct
from typing import Any, Iterator
from xml.parsers import expat

from coverwhy_doctor import _single
from coverwhy_evidence_io import EvidenceIOError, read_selected_bytes
from coverwhy_package_artifacts import (
    ArtifactInputError, _ZipRecord, _HEADER, _path_tree, _read_directory_end,
    _sensitive, _zip_payload, _zip_records,
)
from coverwhy_workspace.safeio import allowed

SCHEMA = "coverwhy-report-archive-v1"
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
MAX_MEMBERS = 128
MAX_DIRECTORY_BYTES = 512 * 1024
MAX_MEMBER_BYTES = 8 * 1024 * 1024
MAX_EXPANDED_BYTES = 32 * 1024 * 1024
MAX_SAFE_JSON_INTEGER = (1 << 53) - 1

ARCHIVE_ERROR = (
    "Unable to inspect this ZIP safely. Select a stable local report-only ZIP "
    "with supported regular members, valid checksums and bounded sizes."
)
LIMITATIONS = [
    "Each recognized report is an independent saved observation, not a unique test execution.",
    "Coverage and test counts are not combined; no baseline/current pairing or shared run scope is inferred.",
    "Missing, invalid and unsupported members do not prove that tests were absent or successful.",
    "CRC checks detect archive inconsistencies, not authenticity or a trustworthy CI run.",
    "No member names, paths, report identities, digests or raw report text are exposed. Review even aggregate results before sharing.",
    "Sensitive-name checks are conservative hints, not a secret detector. Use only a deliberately prepared report bundle.",
]
FORMATS = frozenset({"go", "coverage-py", "lcov", "cobertura", "junit"})
COVERAGE_KEYS = ("covered", "measured", "file_count", "files_with_no_covered_measurements")
JUNIT_KEYS = ("records", "executed_records", "aggregate_checks", "suite_count", "retry_marked_records",
              "duplicate_identities", "duplicate_records", "suites_without_tests_count", "summary_mismatches")
OUTCOMES = ("passed", "failure", "error", "skipped", "unknown")
REPORT_SUFFIXES = frozenset({".json", ".xml", ".lcov", ".info", ".out", ".cov", ".cobertura", ".junit", ".coverprofile"})
# Exact ordinary report names also recognized by workspace discovery. An
# empty or damaged report under one of these names remains an unavailable
# candidate rather than silently becoming an unrelated archive member.
REPORT_BASENAMES = frozenset({"coverage", "coverprofile", "coverage.txt", "cover.txt", "lcov"})
ARCHIVE_SUFFIXES = (
    ".zip", ".jar", ".war", ".ear", ".whl", ".nupkg", ".apk", ".ipa", ".tar", ".gz", ".tgz",
    ".bz2", ".tbz", ".tbz2", ".xz", ".txz", ".7z", ".rar", ".zst", ".lz4",
)
ARCHIVE_MAGIC = (
    b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08", b"\x1f\x8b", b"BZh", b"\xfd7zXZ\0",
    b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07", b"\x28\xb5\x2f\xfd", b"\x04\x22\x4d\x18",
)
_EXTRA = struct.Struct("<HH")
_CENTRAL = struct.Struct("<4s6H3L5H2L")


class ReportArchiveError(ValueError):
    """Fixed error, never a raw archive path, name or parser exception."""


def _reject() -> None:
    raise ReportArchiveError(ARCHIVE_ERROR)


def _check_extras(raw: bytes, *, central: bool) -> None:
    """Accept only bounded timestamp and simple UID/GID metadata.

    Unknown path/link/size override extras are intentionally unsupported.
    Local and central timestamp records may legally differ (central commonly
    stores only mtime); no metadata here supplies an identity or a path.
    """
    offset = 0
    seen: set[int] = set()
    while offset < len(raw):
        if offset + _EXTRA.size > len(raw):
            _reject()
        kind, size = _EXTRA.unpack_from(raw, offset)
        offset += _EXTRA.size
        end = offset + size
        if end > len(raw) or kind in seen:
            _reject()
        seen.add(kind)
        field = raw[offset:end]
        offset = end
        if kind == 0x5455:  # Info-ZIP extended timestamp
            if not field or field[0] & ~7:
                _reject()
            flags = field[0]
            expected = 1 + 4 * sum(bool(flags & bit) for bit in (1, 2, 4))
            if len(field) != expected and (not central or len(field) != 1 + 4 * bool(flags & 1)):
                _reject()
        elif kind == 0x7875:  # Info-ZIP UID/GID, version 1 only
            if len(field) < 5 or field[0] != 1 or not 1 <= field[1] <= 8:
                _reject()
            gid_offset = 2 + field[1]
            if gid_offset >= len(field) or not 1 <= field[gid_offset] <= 8:
                _reject()
            if len(field) != gid_offset + 1 + field[gid_offset]:
                _reject()
        elif kind == 0x000A:  # NTFS timestamp, one standard attribute only
            if len(field) != 32 or field[:4] != b"\0" * 4 or field[4:8] != b"\x01\0\x18\0":
                _reject()
        else:
            _reject()


def _checked_records(payload: bytes) -> list[_ZipRecord]:
    count, directory_offset = _read_directory_end(payload)
    # EOCD's counts and central span are checked before zipfile constructs
    # ZipInfo objects, using the established parser's stricter layout rules.
    directory_end = payload.rfind(b"PK\x05\x06", max(0, len(payload) - 65_557))
    if count > MAX_MEMBERS or directory_end - directory_offset > MAX_DIRECTORY_BYTES:
        _reject()
    if count == 0 and directory_offset != 0:
        _reject()
    # ZipFile tolerates some truncated comments/extra fields. Validate the
    # complete raw central spans, not merely the resulting ZipInfo count.
    position = directory_offset
    for _ in range(count):
        if position + _CENTRAL.size > directory_end:
            _reject()
        header = _CENTRAL.unpack_from(payload, position)
        if header[0] != b"PK\x01\x02":
            _reject()
        position += _CENTRAL.size + header[10] + header[11] + header[12]
        if position > directory_end:
            _reject()
    if position != directory_end:
        _reject()
    records = _zip_records(payload)
    _path_tree([(r.info.orig_filename, r.info.is_dir()) for r in records])
    total = 0
    for record in records:
        info = record.info
        total += info.file_size
        if info.file_size > MAX_MEMBER_BYTES or total > MAX_EXPANDED_BYTES:
            _reject()
        if info.external_attr & 0x48 or info.compress_type == 0 and info.flag_bits & 6:
            # DOS volume/device entries and reserved compression bits on
            # stored data are not supported regular report members.
            _reject()
        name = info.orig_filename.rstrip("/")
        if _sensitive(name) or not all(allowed(p) for p in name.split("/")):
            _reject()
        if not info.is_dir() and name.casefold().endswith(ARCHIVE_SUFFIXES):
            _reject()
        # Established package ZIP reader verifies actual raw filename, flags,
        # CRC, size and descriptor layout. Also reject unknown extra metadata
        # and conflicting version bytes, even when zipfile would ignore them.
        local = _HEADER.unpack_from(payload, info.header_offset)
        if local[1] != info.extract_version:
            _reject()
        extra_begin = info.header_offset + _HEADER.size + local[-2]
        _check_extras(payload[extra_begin:record.data_offset], central=False)
        _check_extras(info.extra, central=True)
    return records


def _nested(data: bytes) -> bool:
    return data.startswith(ARCHIVE_MAGIC) or data[257:263] in (b"ustar\0", b"ustar ")


def _candidate(name: str, data: bytes) -> bool:
    filename = PurePosixPath(name)
    if filename.suffix.casefold() in REPORT_SUFFIXES or filename.name.casefold() in REPORT_BASENAMES:
        return True
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return True
    # Content recognition is not a filename guarantee. Skip obvious unrelated
    # bytes, but preserve candidate reports with damaged/missing records.
    prefix = data[:65536].lstrip(b"\xef\xbb\xbf \t\r\n")
    if prefix.startswith((b"{", b"<", b"mode:", b"TN:", b"SF:")):
        return True
    # LCOV permits starting comments and empty lines.
    if prefix.startswith(b"#"):
        first = next((line for line in prefix.splitlines()
                      if line.strip() and not line.startswith(b"#")), b"")
        return first.startswith((b"TN:", b"SF:"))
    return False


def _number(obj: dict[str, Any], key: str, *, default: Any = None) -> int:
    value = obj.get(key, default)
    if type(value) is not int or value < 0 or value.bit_length() > 128:
        raise ValueError("unexpected aggregate metric")
    return value


def _unusable(slot: int, *, other: bool = False) -> dict[str, Any]:
    return {"slot": slot, "format": None, "status": "not_recognized" if other else "unusable",
            "metrics": {}, "review_reasons": [
                "No supported saved report recognized in this member." if other else
                "Candidate report is empty, malformed, unsupported or incomplete; re-export and inspect it separately.",
            ]}


def _project(slot: int, raw: dict[str, Any]) -> dict[str, Any]:
    """Whitelist numbers and fixed labels only, never parser-supplied text."""
    sig = raw.get("signature")
    status = raw.get("status")
    if not isinstance(sig, list) or len(sig) != 3 or sig[0] not in FORMATS or status not in {"current", "partial"}:
        return _unusable(slot)
    fmt = sig[0]
    original = raw["metrics"]
    metrics: dict[str, Any]
    reasons: list[str] = []
    if fmt == "junit":
        metrics = {key: _number(original, key, default=0 if key == "summary_mismatches" else None)
                   for key in JUNIT_KEYS}
        outcomes = original["outcomes"]
        metrics["outcomes"] = {s: _number(outcomes, s) for s in OUTCOMES}
        if metrics["records"] != sum(metrics["outcomes"].values()):
            raise ValueError("unexpected aggregate totals")
        if metrics["summary_mismatches"] or not metrics["records"]:
            reasons.append("Testcase records are missing or inconsistent with declared suite totals.")
            status = "partial"
        if metrics["suites_without_tests_count"]:
            reasons.append("Some suites lack a declared test count; their completeness cannot be checked.")
        if metrics["outcomes"]["unknown"] or metrics["retry_marked_records"]:
            reasons.append("Unknown or retried outcomes require the original test log.")
        if metrics["duplicate_identities"]:
            reasons.append("Duplicate testcase identities prevent an automatic identity match.")
        if metrics["outcomes"]["failure"] + metrics["outcomes"]["error"]:
            reasons.append("Review the recorded failing or errored test records.")
        if metrics["records"] and not metrics["executed_records"]:
            reasons.append("No pass, failure or error records; review skipped and unknown records.")
    else:
        units = {"go": "statements", "coverage-py": "executable lines", "lcov": "lines", "cobertura": "lines"}
        if original.get("unit") != units[fmt]:
            raise ValueError("unexpected coverage unit")
        metrics = {key: _number(original, key) for key in COVERAGE_KEYS}
        metrics["unit"] = units[fmt]
        if metrics["covered"] > metrics["measured"]:
            raise ValueError("unexpected coverage totals")
        if type(original.get("branch_data_ignored")) is not bool:
            raise ValueError("unexpected coverage flag")
        metrics["branch_data_ignored"] = original["branch_data_ignored"]
        excluded = original.get("excluded")
        metrics["excluded"] = None if excluded is None else _number(original, "excluded")
        if fmt == "go":
            if sig[2] not in {"set", "count", "atomic"}:
                raise ValueError("unexpected Go mode")
            metrics["go_mode"] = sig[2]
        if status == "partial":
            reasons.append("The recorded coverage fraction is partial, not full-run coverage.")
        if metrics["branch_data_ignored"]:
            reasons.append("Branch coverage is not included in this line/statement summary.")
        recognized_reasons = {
            "Coverage records are incomplete; do not treat the measured fraction as the full run.",
            "Branch data is not included in this statement/line summary.",
        }
        if any(reason not in recognized_reasons for reason in raw.get("review_reasons", [])):
            reasons.append("The parser reported a consistency concern; inspect the original report locally.")
        # Preserve exact coverage counts for consumers whose JSON numbers are
        # IEEE-754 binary64 (for example JavaScript). The trusted engine and
        # our checks use Python integers; only the public projection changes.
        # Ordinary counts remain JSON numbers, with decimal strings reserved
        # for values beyond the exact interoperable integer range.
        for key in ("covered", "measured"):
            if metrics[key] > MAX_SAFE_JSON_INTEGER:
                metrics[key] = str(metrics[key])
    return {"slot": slot, "format": fmt, "status": status, "metrics": metrics, "review_reasons": reasons}


def _validated_members(payload: bytes, records: list[_ZipRecord]) -> Iterator[tuple[_ZipRecord, bytes]]:
    """CRC-check all records, including nonreports; reject recognized nesting."""
    for record in records:
        data = _zip_payload(payload, record)
        if not record.info.is_dir() and _nested(data):
            _reject()
        yield record, data


def _member_view(slot: int, name: str, data: bytes) -> dict[str, Any]:
    if not _candidate(name, data):
        return _unusable(slot, other=True)
    try:
        return _project(slot, _single(data))
    except (ValueError, LookupError, OverflowError, RecursionError, expat.ExpatError, MemoryError, TypeError):
        return _unusable(slot)


def _inspect_bytes(payload: bytes) -> dict[str, Any]:
    records = _checked_records(payload)
    members: list[dict[str, Any]] = []
    directory_count = 0
    for record, data in _validated_members(payload, records):
        # Only one expanded member is retained at any time; no extraction.
        if record.info.is_dir():
            directory_count += 1
            continue
        members.append(_member_view(len(members) + 1, record.info.orig_filename, data))
    counts = Counter(row["status"] for row in members)
    summary = {status: counts[status] for status in ("current", "partial", "unusable", "not_recognized")}
    summary.update(regular_members=len(members), directories=directory_count)
    recognized_formats = sorted({row["format"] for row in members if row["format"] is not None})
    needs_evidence = not counts["current"] or counts["partial"] or counts["unusable"]
    return {
        "schema": SCHEMA, "status": "needs_evidence" if needs_evidence else "observations_only",
        "archive_format": "zip", "summary": summary, "recognized_formats": recognized_formats,
        "slot_order": "regular_members_in_local_header_order", "members": members,
        "advisory_only": True, "scope_confirmed_by_user": False, "combined_or_paired": False,
        "limitations": LIMITATIONS[:],
    }


def inspect_archive(path: str) -> dict[str, Any]:
    """Return a privacy-safe aggregate projection of one explicit saved ZIP.

    Archive structure/checksum failures raise a fixed ReportArchiveError;
    individual unusable reports remain visible, never treated as passing.
    No report contents or names are returned or written to disk.
    """
    try:
        if path == "-":
            _reject()
        return _inspect_bytes(read_selected_bytes(path, MAX_ARCHIVE_BYTES))
    except (ArtifactInputError, EvidenceIOError, ValueError, OSError, LookupError,
            OverflowError, RecursionError, struct.error, MemoryError, TypeError):
        raise ReportArchiveError(ARCHIVE_ERROR) from None
