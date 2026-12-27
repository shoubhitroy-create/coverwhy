"""Compare saved Git LFS v1 pointer metadata and explicit materialized bytes."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from coverwhy_evidence_io import read_selected_bytes

from .common import EvidenceError, Report

MAX_LFS_BYTES = 16 * 1024 * 1024
POINTER = re.compile(
    rb"version https://git-lfs.github.com/spec/v1\noid sha256:([0-9a-f]{64})\nsize (0|[1-9][0-9]{0,15})\n\Z"
)
PREFIXES = (
    b"version https://git-lfs.github.com/spec/",
    b"version https://hawser.github.com/spec/",
)


def pointer(raw: bytes) -> tuple[str, int]:
    if len(raw) >= 1024:
        raise EvidenceError("unsupported pointer size")
    m = POINTER.fullmatch(raw)
    if m is None or int(m[2]) > 2**53 - 1:
        raise EvidenceError("unsupported LFS pointer")
    return m[1].decode("ascii"), int(m[2])


def analyze(raw: bytes, selected: Path | None) -> dict[str, Any]:
    digest, size = pointer(raw)
    r = Report("lfs")
    if selected is None:
        r.add("materialized_object_not_explicitly_selected", 1, uncertain=True)
    else:
        # Do not infer or open .git/lfs storage. Only caller-supplied file.
        data = read_selected_bytes(selected, MAX_LFS_BYTES)
        if data.startswith(PREFIXES):
            try:
                current = pointer(data)
            except EvidenceError:
                r.add(
                    "selected_bytes_resemble_unsupported_lfs_pointer", 1, uncertain=True
                )
            else:
                r.add(
                    "selected_bytes_are_lfs_pointer_not_materialization",
                    1,
                    uncertain=True,
                )
                if current != (digest, size):
                    r.add("selected_pointer_descriptor_differs", 1)
        else:
            if len(data) != size:
                r.add("materialized_size_disagrees_with_pointer", 1)
            actual_digest = hashlib.sha256(data).hexdigest()
            if actual_digest != digest:
                r.add("materialized_digest_disagrees_with_pointer", 1)
            return {
                **r.result(),
                "actual_object_bytes": len(data),
                "digest_and_size_match": len(data) == size and actual_digest == digest,
                "pointer_declared_bytes": size,
            }
    return {
        **r.result(),
        "actual_object_bytes": None,
        "digest_and_size_match": None,
        "pointer_declared_bytes": size,
    }
