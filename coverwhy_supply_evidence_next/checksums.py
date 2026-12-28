"""Verify explicit selected artifact bytes against saved GNU sha256sum rows."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from coverwhy_evidence_io import read_selected_bytes

from .common import EvidenceError, Report, bounded_lines, relative_name, text

MAX_ARTIFACT_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_ARTIFACTS = 64
ROW = re.compile(r"([0-9a-fA-F]{64}) [ *](.+)\Z")


def manifest(raw: bytes) -> dict[str, tuple[int, str]]:
    if not raw.endswith(b"\n"):
        raise EvidenceError("incomplete checksum manifest")
    rows: dict[str, tuple[int, str]] = {}
    for slot, line in enumerate(bounded_lines(text(raw)), 1):
        m = ROW.fullmatch(line)
        if m is None:
            # In particular, GNU escaped filename lines and BSD tag syntax
            # are not silently treated as absent files.
            raise EvidenceError("unsupported checksum row")
        name = relative_name(m[2])
        if name in rows:
            raise EvidenceError("duplicate manifest label")
        rows[name] = slot, m[1].lower()
    if not rows:
        raise EvidenceError("empty checksum manifest")
    return rows


def analyze(raw: bytes, explicit: list[tuple[str, Path]]) -> dict[str, Any]:
    rows = manifest(raw)
    if not explicit or len(explicit) > MAX_ARTIFACTS:
        raise EvidenceError("select bounded explicit artifacts")
    selected: set[str] = set()
    r = Report("checksums")
    total = 0
    verified = 0
    for slot, (name, path) in enumerate(explicit, 1):
        relative_name(name)
        if name in selected:
            raise EvidenceError("duplicate selection label")
        selected.add(name)
        if name not in rows:
            r.add("selected_artifact_not_in_supplied_manifest", slot, uncertain=True)
            # Do not read an unrelated selected file without a reference.
            continue
        limit = min(MAX_ARTIFACT_BYTES, MAX_TOTAL_BYTES - total)
        if limit <= 0:
            raise EvidenceError("aggregate artifact byte budget")
        data = read_selected_bytes(path, limit)
        total += len(data)
        manifest_slot, expected = rows[name]
        if hashlib.sha256(data).hexdigest() == expected:
            verified += 1
        else:
            r.add("actual_selected_bytes_disagree_with_manifest", manifest_slot, slot)
    for name, (slot, _) in rows.items():
        if name not in selected:
            r.add("manifest_artifact_not_explicitly_selected", slot, uncertain=True)
    return {
        **r.result(),
        "selected_artifacts": len(explicit),
        "exact_digest_matches": verified,
        "read_bytes": total,
        "manifest_rows": len(rows),
        "trusted_manifest_required": True,
    }
