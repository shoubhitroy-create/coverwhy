"""Exact branch identity OR, under explicit same-source/configuration attestations.

These attestations are provided by the caller, not inferred from coverage
reports; the SHA-256 binds each supplied report to its stated attestation.
Only LCOV BRDA and coverage.py JSON arc identities are eligible.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
from typing import Any, Optional, Sequence

from coverwhy import MAX_REPORT_BYTES
from coverwhy_branch_diff import BranchProfile, _compare_branch_profile, parse_lcov_branch_profile
from coverwhy_python_branch import parse_python_branch_lines
from coverwhy_line_diff import _path

_SHA = re.compile(r"[0-9a-f]{64}")
_REV = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
MAX_SHARDS = 16
MAX_MERGE_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True)
class BranchShard:
    data: bytes
    report_sha256: str
    source_revision: str
    configuration_sha256: str
    producer: str


def _parse(data: bytes, fmt: str) -> BranchProfile:
    if fmt == "lcov":
        return parse_lcov_branch_profile(data, retain_identities=True)
    if fmt == "coverage-py":
        identities: dict[str, dict[tuple[int, str, str], bool]] = {}
        scope: dict[str, Any] = {}
        profile, lines, branches, uncertain, coordinates = parse_python_branch_lines(
            data, identity_records=identities, identity_scope=scope)
        return BranchProfile(profile, lines, branches, uncertain, "coverage_py_distinct_branch_arcs",
                             coordinates, identities, scope)
    raise ValueError("branch merging requires exact LCOV BRDA or coverage.py JSON arc identities")


def _attestation(shard: BranchShard) -> tuple[str, str, str]:
    if (not isinstance(shard, BranchShard) or type(shard.data) is not bytes
            or len(shard.data) > MAX_REPORT_BYTES
            or not isinstance(shard.report_sha256, str) or not _SHA.fullmatch(shard.report_sha256)
            or sha256(shard.data).hexdigest() != shard.report_sha256):
        raise ValueError("branch shard data is oversized or does not match its SHA-256")
    if (not isinstance(shard.source_revision, str) or not _REV.fullmatch(shard.source_revision)
            or not isinstance(shard.configuration_sha256, str) or not _SHA.fullmatch(shard.configuration_sha256)
            or not isinstance(shard.producer, str) or not shard.producer.strip()
            or not shard.producer.isprintable() or len(shard.producer) > 256):
        raise ValueError("branch merge requires a full source revision, configuration digest and producer attestation")
    return shard.source_revision, shard.configuration_sha256, shard.producer


def _merge(shards: Sequence[BranchShard], fmt: str) -> tuple[BranchProfile, dict[str, Any]]:
    if fmt not in ("coverage-py", "lcov"):
        raise ValueError("branch merging requires exact LCOV BRDA or coverage.py JSON arc identities")
    if not 2 <= len(shards) <= MAX_SHARDS:
        raise ValueError("branch merge needs two to sixteen distinct reports")
    attested = _attestation(shards[0])
    seen = set()
    total_bytes = 0
    merged: Optional[BranchProfile] = None
    for shard in shards:
        if _attestation(shard) != attested:
            raise ValueError("branch shard source revision, configuration or producer attestation differs")
        if shard.report_sha256 in seen:
            raise ValueError("duplicate branch shard report")
        seen.add(shard.report_sha256)
        total_bytes += len(shard.data)
        if total_bytes > MAX_MERGE_BYTES:
            raise ValueError("combined branch report byte limit exceeded")
        parsed = _parse(shard.data, fmt)
        if (parsed.identities is None or parsed.identity_scope is None or parsed.uncertain
                or parsed.profile.notes or parsed.profile.incomplete
                or set(parsed.identities) != set(parsed.measured_lines)):
            raise ValueError("branch merge requires complete nonambiguous reports")
        canonical_paths = {_path(path, False) for path in parsed.measured_lines}
        if len(canonical_paths) != len(parsed.measured_lines) or any("\\" in p for p in canonical_paths):
            raise ValueError("branch merge requires exact canonical path identities")
        if merged is None:
            merged = parsed
            continue
        assert merged.identities is not None
        if (parsed.identity_scope != merged.identity_scope
                or parsed.measured_lines.keys() != merged.measured_lines.keys()
                or parsed.identities.keys() != merged.identities.keys()):
            raise ValueError("branch shard source scope or producer metadata differs")
        for path, items in parsed.identities.items():
            prior = merged.identities[path]
            if items.keys() != prior.keys() or parsed.measured_lines[path].keys() != merged.measured_lines[path].keys():
                raise ValueError("branch shard line or branch identity universe differs")
            for key, hit in items.items():
                prior[key] = prior[key] or hit
            for nr, hit in parsed.measured_lines[path].items():
                merged.measured_lines[path][nr] = merged.measured_lines[path][nr] or hit
    assert merged is not None and merged.identities is not None
    branch_counts: dict[str, dict[int, tuple[int, int]]] = {}
    for path, items in merged.identities.items():
        counts: dict[int, tuple[int, int]] = {}
        for (nr, _, _), hit in items.items():
            c, m = counts.get(nr, (0, 0))
            counts[nr] = c + int(hit), m + int(not hit)
        branch_counts[path] = counts
    merged.branches = branch_counts
    # Never publish a merged line percentage through the branch API.
    return merged, dict(report_sha256=sorted(seen), source_revision=attested[0],
                        configuration_sha256=attested[1], producer=attested[2],
                        caller_attested=True, independently_verified=False)


def merge_changed_branches(shards: Sequence[BranchShard], fmt: str, diff_text: str, *,
                           source_root: Optional[Path] = None,
                           report_root: Optional[str] = None,
                           diff_include: Optional[tuple[str, ...]] = None,
                           diff_exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    """OR outcomes only over an exactly identical full measured identity scope."""
    merged, attestation = _merge(shards, fmt)
    result = _compare_branch_profile(merged, fmt, diff_text, source_root=source_root, report_root=report_root,
                                     diff_include=diff_include, diff_exclude=diff_exclude)
    result["merge_attestation"] = attestation
    result["limits"].append("Branch outcomes OR only across identical reported identities. "
                            "Source/configuration/producer attestations are caller-supplied, not independently verified.")
    return result
