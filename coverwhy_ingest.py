"""Validate a bounded exact local report inventory; no parsing, upload or storage."""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Any, Optional

from coverwhy import MAX_REPORT_BYTES
from coverwhy_evidence_io import (
    EvidenceArgumentParser,
    emit_stdout,
    read_selected_bytes,
)
from coverwhy_workspace.safeio import allowed, validate_root

MANIFEST_SCHEMA = "coverwhy-ingest-manifest-v1"
RECEIPT_SCHEMA = "coverwhy-ingest-receipt-v1"
MAX_MANIFEST = 1024 * 1024
MAX_RECEIPT = 2 * MAX_MANIFEST
MAX_FLAGS = 32
MAX_REPORTS_PER_FLAG = 64
MAX_REPORTS = 128
MAX_TOTAL_BYTES = 64 * 1024 * 1024
# Match strict policy's declared format names; this module still validates
# bytes and inventory only, not the coverage syntax or metric compatibility.
# A contract regression test detects enum drift without a semantic dependency.
FORMATS = ("go", "coverage-py", "lcov", "cobertura", "jacoco", "gcov-json", "jacoco-grouped")
ERROR = "Malformed or ambiguous report inventory; no reports accepted."
CONFLICT = "Report inventory conflicts with the supplied previous receipt; use the original declared inventory or a new run."
_STATUSES = ("verified", "unavailable_or_unsafe", "size_mismatch", "digest_mismatch")
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,126}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")


class IngestError(ValueError):
    """Fixed public validation failure; no raw input or filesystem details."""


def _need(ok: bool) -> None:
    if not ok:
        raise IngestError(ERROR)


def _object(value: Any, fields: Optional[set[str]] = None) -> dict:
    _need(type(value) is dict and (fields is None or set(value) == fields))
    return value


def _number(value: Any, minimum: int, maximum: int) -> int:
    _need(type(value) is int and minimum <= value <= maximum)
    return value


def _token(value: Any, *, hierarchical: bool = False) -> str:
    _need(type(value) is str and 0 < len(value) <= (512 if hierarchical else 127))
    parts = value.split("/") if hierarchical else [value]
    _need(len(parts) <= 16 and all(_TOKEN.fullmatch(part) is not None and ".." not in part for part in parts))
    return value


def _hex(value: Any, pattern: re.Pattern) -> str:
    _need(type(value) is str and pattern.fullmatch(value) is not None)
    return value


def _relative(value: Any) -> str:
    _need(type(value) is str and 0 < len(value) <= 1024)
    parts = value.split("/")
    _need(len(parts) <= 64 and all(allowed(part) and not part.startswith("-") for part in parts))
    return value


def _alias(value: str) -> str:
    # Preserve exact names in receipts. Reject aliases conservatively across
    # case-insensitive and Unicode-normalizing local file systems.
    return unicodedata.normalize("NFC", value).casefold()


def _pairs(items: list) -> dict:
    result: dict = {}
    for key, value in items:
        _need(key not in result)
        result[key] = value
    return result


def _invalid(_: str) -> Any:
    raise IngestError(ERROR)


def _decode(data: bytes, limit: int) -> dict:
    _need(type(data) is bytes and len(data) <= limit)
    try:
        return _object(json.loads(data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_invalid))
    except (ValueError, TypeError, RecursionError, UnicodeError, OverflowError) as exc:
        raise IngestError(ERROR) from exc


def _canonical(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def _manifest(raw: dict) -> dict:
    obj = _object(raw, {"schema", "project", "repository", "branch", "commit", "run_id", "scope", "expected_flags", "flags"})
    _need(obj["schema"] == MANIFEST_SCHEMA)
    identity = {key: _token(obj[key], hierarchical=key in ("repository", "branch", "scope"))
                for key in ("project", "repository", "branch", "run_id", "scope")}
    identity["commit"] = _hex(obj["commit"], _COMMIT)
    flags = _object(obj["flags"])
    expected_flags = _number(obj["expected_flags"], 1, MAX_FLAGS)
    _need(len(flags) == expected_flags)
    normalized, flag_aliases, paths, digests = {}, set(), set(), set()
    count = total = 0
    for name in sorted(flags):
        name = _token(name)
        _need(len(name) <= 45 and _alias(name) not in flag_aliases)
        flag_aliases.add(_alias(name))
        group = _object(flags[name], {"format", "expected_reports", "reports"})
        fmt = group["format"]
        _need(type(fmt) is str and fmt in FORMATS)
        listings = _object(group["reports"])
        expected = _number(group["expected_reports"], 1, MAX_REPORTS_PER_FLAG)
        _need(len(listings) == expected)
        entries, ids = {}, set()
        for logical_id in sorted(listings):
            logical_id = _token(logical_id)
            _need(_alias(logical_id) not in ids)
            ids.add(_alias(logical_id))
            report = _object(listings[logical_id], {"path", "size", "sha256"})
            path = _relative(report["path"])
            size = _number(report["size"], 1, MAX_REPORT_BYTES)
            digest = _hex(report["sha256"], _DIGEST)
            count += 1
            total += size
            # A second path alias or identical report byte digest cannot count
            # as another shard even under a different flag/logical identity.
            _need(_alias(path) not in paths and digest not in digests
                  and count <= MAX_REPORTS and total <= MAX_TOTAL_BYTES)
            paths.add(_alias(path))
            digests.add(digest)
            entries[logical_id] = {"path": path, "size": size, "sha256": digest}
        normalized[name] = {"format": fmt, "expected_reports": expected, "reports": entries}
    manifest = {"schema": MANIFEST_SCHEMA, **identity, "expected_flags": expected_flags, "flags": normalized}
    _need(len(_canonical(manifest)) <= MAX_MANIFEST)
    return manifest


def _ids(manifest: dict) -> list[tuple[str, str]]:
    return [(name, logical_id) for name, group in manifest["flags"].items() for logical_id in group["reports"]]


def _receipt(manifest: dict, statuses: list[dict]) -> dict:
    verified = sum(item["status"] == "verified" for item in statuses)
    return {
        "schema": RECEIPT_SCHEMA, "status": "complete" if verified == len(statuses) else "incomplete",
        "manifest": manifest, "inventory_sha256": sha256(_canonical(manifest)).hexdigest(),
        "reports": statuses, "expected_report_count": len(statuses), "verified_report_count": verified,
        "identity_verified": False, "report_provenance_verified": False,
    }


def _previous(data: bytes, manifest: dict) -> str:
    raw = _decode(data, MAX_RECEIPT)
    fields = {"schema", "status", "manifest", "inventory_sha256", "reports",
              "expected_report_count", "verified_report_count", "identity_verified", "report_provenance_verified"}
    _object(raw, fields)
    _need(raw["schema"] == RECEIPT_SCHEMA and raw["identity_verified"] is False
          and raw["report_provenance_verified"] is False)
    prior = _manifest(_object(raw["manifest"]))
    statuses = raw["reports"]
    expected = _ids(prior)
    _need(type(statuses) is list and len(statuses) == len(expected))
    for item, (flag, logical_id) in zip(statuses, expected):
        _object(item, {"flag", "id", "status"})
        _need(item["flag"] == flag and item["id"] == logical_id and item["status"] in _STATUSES)
    _number(raw["expected_report_count"], 1, MAX_REPORTS)
    _number(raw["verified_report_count"], 0, MAX_REPORTS)
    _need(raw == _receipt(prior, statuses))
    if _canonical(prior) != _canonical(manifest):
        raise IngestError(CONFLICT)
    return "retry" if raw["status"] == "complete" else "resume"


@dataclass(frozen=True)
class IngestResult:
    """Validated local snapshot of immutable report bytes, never a service receipt."""

    receipt_bytes: bytes
    reports_by_flag: Mapping[str, Mapping[str, bytes]]
    formats: Mapping[str, str]
    complete: bool
    attempt: str

    @property
    def receipt(self) -> dict:
        # Consumers receive a fresh JSON copy; they cannot silently mutate the
        # canonical receipt while using the immutable report byte inventory.
        return json.loads(self.receipt_bytes)


def validate_manifest(data: bytes, report_root: Path, *, previous_receipt: Optional[bytes] = None) -> IngestResult:
    """Read only the exact declared files through the bounded safe reader.

    A caller must independently trust the declared run/commit/inventory and
    any previous receipt. Duplicate/changed/reordered inventory is not a new
    contribution to a run. Partial reads expose no bytes to an aggregator.
    This validates byte identity, not format semantics or report provenance.
    """
    _need(isinstance(report_root, Path))
    try:
        root = validate_root(report_root)
    except (ValueError, OSError) as exc:
        raise IngestError(ERROR) from exc
    manifest = _manifest(_decode(data, MAX_MANIFEST))
    attempt = _previous(previous_receipt, manifest) if previous_receipt is not None else "new"
    statuses = []
    groups: dict[str, dict[str, bytes]] = {flag: {} for flag in manifest["flags"]}
    for flag, logical_id in _ids(manifest):
        entry = manifest["flags"][flag]["reports"][logical_id]
        try:
            # Declared size is itself a strict per-read ceiling. A too-large
            # or unlinked/unreadable file yields no accepted bytes.
            report = read_selected_bytes(root.joinpath(*entry["path"].split("/")), entry["size"])
        except (ValueError, OSError):
            status = "unavailable_or_unsafe"
        else:
            if len(report) != entry["size"]:
                status = "size_mismatch"
            elif sha256(report).hexdigest() != entry["sha256"]:
                status = "digest_mismatch"
            else:
                status = "verified"
                groups[flag][logical_id] = report
        statuses.append({"flag": flag, "id": logical_id, "status": status})
    receipt = _receipt(manifest, statuses)
    complete = receipt["status"] == "complete"
    encoded = _canonical(receipt)
    _need(len(encoded) <= MAX_RECEIPT)
    immutable = MappingProxyType({flag: MappingProxyType(entries) for flag, entries in groups.items()}
                                 if complete else {})
    return IngestResult(encoded, immutable,
                        MappingProxyType({flag: group["format"] for flag, group in manifest["flags"].items()}),
                        complete, attempt)


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error("duplicate metadata")
        setattr(namespace, self.dest, values)


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("manifest", help="explicit saved expected report inventory JSON")
    parser.add_argument("--root", type=Path, required=True, action=_Once, help="trusted local directory for declared report paths")
    parser.add_argument("--previous-receipt", action=_Once, help="independently trusted prior canonical receipt for this same run")
    args = parser.parse_args(argv)
    try:
        result = validate_manifest(read_selected_bytes(args.manifest, MAX_MANIFEST), args.root,
            previous_receipt=read_selected_bytes(args.previous_receipt, MAX_RECEIPT) if args.previous_receipt else None)
        # Canonical receipt bytes are ASCII JSON plus a single LF, including
        # when redirected on Windows. Avoid the text stream's CRLF/encoding
        # translation while retaining the bounded output helper.
        if isinstance(sys.stdout, io.TextIOWrapper):
            sys.stdout.reconfigure(encoding="ascii", newline="\n")
        return emit_stdout(result.receipt_bytes.decode("ascii").rstrip("\n"), limit_bytes=MAX_RECEIPT) or int(not result.complete)
    except IngestError as error:
        print(str(error), file=sys.stderr)
        return 2
    except (ValueError, TypeError, OSError, KeyError, RecursionError, OverflowError, UnicodeError):
        print(ERROR, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
