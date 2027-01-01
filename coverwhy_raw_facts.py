"""Experimental source-only verification of explicitly pinned native report facts.

This verifies report bytes and their reported count/scope semantics, not source
authenticity, report completeness beyond the expected scope, or run freshness.
No discovery, source reads, policy evaluation, baseline or diff interpretation.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import re
import sys
from typing import Any

import coverwhy
from coverwhy_evidence_io import (
    EvidenceArgumentParser,
    EvidenceIOError,
    emit_stdout,
    read_selected_bytes,
)
from coverwhy_policy import _parse_report

MAX_REQUEST_BYTES = 1024 * 1024
MAX_FILES = 10000
MAX_COUNT = 2**63 - 1
FORMATS = {"go": "statements", "coverage-py": "lines"}
REQUEST_KEYS = {
    "schema_version",
    "format",
    "sha256",
    "unit",
    "paths",
    "files",
    "covered",
    "measured",
}
_PATH_RE = re.compile(r"[A-Za-z0-9_.@+/-]{1,1024}", re.ASCII)
_HEX_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)
_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class RawFactError(ValueError):
    """Fixed, non-reflective diagnostic safe to report from CLI."""


def _path(value: Any) -> bool:
    # Conservative cross-platform namespace. Never normalize or open paths.
    return (
        type(value) is str
        and _PATH_RE.fullmatch(value) is not None
        and all(
            part not in ("", ".", "..")
            and not part.endswith(".")
            and part.split(".", 1)[0].upper() not in _WINDOWS_RESERVED
            and part.lower() != ".git"
            for part in value.split("/")
        )
    )


def _counts(value: Any) -> bool:
    return (
        type(value) is dict
        and set(value) == {"covered", "measured"}
        and type(value["covered"]) is int
        and type(value["measured"]) is int
        and 0 <= value["covered"] <= value["measured"] <= MAX_COUNT
    )


def _distinct_paths(values: Any) -> bool:
    return all(_path(p) for p in values) and len({p.lower() for p in values}) == len(
        values
    )


def _request(request: Any) -> None:
    if (
        type(request) is not dict
        or set(request) != REQUEST_KEYS
        or type(request["schema_version"]) is not int
        or request["schema_version"] != 1
    ):
        raise RawFactError("Unsupported or incomplete raw fact request.")
    fmt = request["format"]
    if type(fmt) is not str or fmt not in FORMATS or request["unit"] != FORMATS[fmt]:
        raise RawFactError("Unsupported report format or coverage unit.")
    if type(request["sha256"]) is not str or not _HEX_RE.fullmatch(request["sha256"]):
        raise RawFactError("Expected report SHA-256 must be lowercase hexadecimal.")
    paths, files = request["paths"], request["files"]
    if (
        type(paths) is not dict
        or type(files) is not dict
        or not 0 < len(paths) == len(files) <= MAX_FILES
        or not _distinct_paths(paths)
        or not _distinct_paths(list(paths.values()))
        or not _distinct_paths(files)
        or set(paths.values()) != set(files)
    ):
        raise RawFactError(
            "Expected report paths must be a complete unambiguous one-to-one mapping."
        )
    # Reject file/directory conflicts in either namespace, even in case-insensitive contexts.
    for group in (paths, files):
        lower = {p.lower() for p in group}
        if any(
            "/".join(p.split("/")[:i]) in lower
            for p in lower
            for i in range(1, len(p.split("/")))
        ):
            raise RawFactError(
                "Expected report paths contain a file/directory conflict."
            )
    expected = {"covered": request["covered"], "measured": request["measured"]}
    if (
        not _counts(expected)
        or not expected["measured"]
        or not all(_counts(f) for f in files.values())
        or any(sum(f[k] for f in files.values()) != expected[k] for k in expected)
    ):
        raise RawFactError("Expected per-file and report counts are inconsistent.")


def verify_raw_facts(data: bytes, request: dict) -> dict:
    """Verify exact raw hash, native unit, file inventory and exact integer counts.

    Caller must obtain the digest, mapping and expected facts independently of
    the untrusted result. This operation proves no source or producer identity.
    """
    _request(request)
    if type(data) is not bytes or not 0 < len(data) <= coverwhy.MAX_REPORT_BYTES:
        raise RawFactError("Report bytes exceed bounds or are absent.")
    sha = hashlib.sha256(data).hexdigest()
    if not hmac.compare_digest(sha, request["sha256"]):
        raise RawFactError("Raw report SHA-256 does not match expectation.")
    fmt = request["format"]
    try:
        cells, problems = _parse_report(data, fmt)
        # Cross-check the aggregate parser, which additionally checks explicit
        # line-only percentages, and reject any partial/ambiguous policy cells.
        parsed = coverwhy.parse_profile(data.decode("utf-8-sig"), fmt)
    except (ValueError, TypeError, RecursionError, OverflowError, UnicodeError):
        raise RawFactError(
            "Raw report cannot establish consistent native facts."
        ) from None
    if problems or parsed.notes or parsed.incomplete or parsed.format != fmt:
        raise RawFactError("Raw report cannot establish consistent native facts.")
    if set(cells) != set(request["paths"]) or set(parsed.files) != set(cells):
        raise RawFactError("Raw report file inventory differs from expectation.")
    observed = {}
    for raw_path, row in cells.items():
        if fmt == "go":
            covered = sum(size for size, hit in row.values() if hit)
            measured = sum(size for size, hit in row.values())
        else:
            covered = sum(row.values())
            measured = len(row)
        file = request["paths"][raw_path]
        facts = {"covered": covered, "measured": measured}
        if parsed.files[raw_path] != (covered, measured) or not _counts(facts):
            raise RawFactError("Raw report cannot establish consistent native facts.")
        if request["files"][file] != facts:
            raise RawFactError("Raw report counts differ from expectation.")
        observed[file] = facts
    return {
        "kind": "coverwhy-raw-facts",
        "schema_version": 1,
        "format": fmt,
        "sha256": sha,
        "unit": request["unit"],
        "files": observed,
        "covered": request["covered"],
        "measured": request["measured"],
        "verification": "pinned_raw_report_facts",
        "source_authenticated": False,
        "producer_authenticated": False,
        "freshness_verified": False,
        "policy_replayed": False,
    }


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error("Repeated option.")
        setattr(namespace, self.dest, values)


def main(argv: Any = None) -> int:
    parser = EvidenceArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, action=_Once)
    parser.add_argument("--request", required=True, action=_Once)
    args = parser.parse_args(argv)
    try:
        request = coverwhy._decode_json(
            read_selected_bytes(args.request, MAX_REQUEST_BYTES).decode("utf-8")
        )
        verified = verify_raw_facts(
            read_selected_bytes(args.report, coverwhy.MAX_REPORT_BYTES), request
        )
    except RawFactError as error:
        print(str(error), file=sys.stderr)
        return 2
    except (
        EvidenceIOError,
        ValueError,
        TypeError,
        RecursionError,
        OverflowError,
        UnicodeError,
    ):
        print("Unusable raw fact request or report.", file=sys.stderr)
        return 2
    return emit_stdout(
        json.dumps(verified, sort_keys=True, indent=2, ensure_ascii=True) + "\n"
    )


if __name__ == "__main__":
    sys.exit(main())
