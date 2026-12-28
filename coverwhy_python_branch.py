"""Conservative coverage.py JSON branch arc evidence (format 2/3).

Only file-level executed/missing arcs are used, never nested region summaries.
A negative destination is coverage.py's explicit code-region exit coordinate.
"""
from __future__ import annotations

from typing import Any, Optional

from coverwhy import (
    MAX_POSITION, MAX_REPORT_BYTES, Profile, _decode_json, _parse_python_data,
    _is_legacy_coverage_py_version, _resolve_coverage_py_entry,
)


def _arcs(raw: Any) -> set[tuple[int, int]]:
    if not isinstance(raw, list):
        raise ValueError("coverage.py branch arcs must be a list")
    result: set[tuple[int, int]] = set()
    for entry in raw:
        if (not isinstance(entry, list) or len(entry) != 2
                or any(type(n) is not int for n in entry)
                or not 0 < entry[0] <= MAX_POSITION
                or not 0 < abs(entry[1]) <= MAX_POSITION):
            raise ValueError("invalid coverage.py branch arc coordinates")
        arc = entry[0], entry[1]
        if arc in result:
            raise ValueError("duplicate coverage.py branch arc")
        result.add(arc)
    return result


def _summary_matches(summary: Any, covered: int, missed: int) -> bool:
    expected = {"num_branches": covered + missed, "covered_branches": covered,
                "missing_branches": missed}
    return isinstance(summary, dict) and all(type(summary.get(k)) is int and summary[k] == v
                                             for k, v in expected.items())


def parse_python_branch_lines(data: bytes | str, *,
                              identity_records: Optional[dict[str, dict[tuple[int, str, str], bool]]] = None,
                              identity_scope: Optional[dict[str, Any]] = None) -> tuple[
    Profile, dict[str, dict[int, bool]], dict[str, dict[int, tuple[int, int]]],
    frozenset[str], dict[str, dict[int, bool]],
]:
    """Return line evidence, arc-derived metrics, uncertain paths and coordinates."""
    if len(data) > MAX_REPORT_BYTES:
        raise ValueError("coverage.py JSON report exceeds byte limit")
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig")
    if len(data.encode("utf-8")) > MAX_REPORT_BYTES:
        raise ValueError("coverage.py JSON report exceeds byte limit")
    raw = _decode_json(data)
    profile = _parse_python_data(raw)
    meta = raw["meta"]
    legacy = _is_legacy_coverage_py_version(meta)
    if identity_scope is not None:
        if not isinstance(meta.get("version"), str) or not meta["version"] or type(meta.get("format")) is not int:
            raise ValueError("branch merge requires an explicit coverage.py producer and format version")
        identity_scope["producer"] = (meta["version"], meta["format"])
        identity_scope["excluded"] = {}
    lines: dict[str, dict[int, bool]] = {}
    branches: dict[str, dict[int, tuple[int, int]]] = {}
    coordinates: dict[str, dict[int, bool]] = {}
    uncertain: set[str] = set()
    total_covered = total_missed = 0
    for path, entry in raw["files"].items():
        executed, missing, excluded, has_excluded, covered, _, _, _ = _resolve_coverage_py_entry(path, entry, legacy)
        known = {nr: True for nr in executed}
        known.update({nr: False for nr in missing})
        lines[path] = known
        if identity_scope is not None:
            identity_scope["excluded"][path] = frozenset(excluded)
        identities: dict[tuple[int, str, str], bool] = {}
        if identity_records is not None:
            identity_records[path] = identities
        coords = dict(known)
        coordinates[path] = coords
        records: dict[int, tuple[int, int]] = {}
        branches[path] = records
        if (meta.get("branch_coverage") is not True or not has_excluded
                or covered != len(executed)
                or "executed_branches" not in entry or "missing_branches" not in entry):
            uncertain.add(path)
            continue
        hit = _arcs(entry["executed_branches"])
        miss = _arcs(entry["missing_branches"])
        if hit & miss:
            raise ValueError("coverage.py branch arc appears in both executed and missing lists")
        for arcs, was_hit in ((hit, True), (miss, False)):
            for start, end in arcs:
                # Exit addresses are negative; their absolute values are region
                # start coordinates, not additional measured lines.
                if identity_records is not None:
                    identities[(start, "arc", str(end))] = was_hit
                coords[start] = True
                coords[abs(end)] = True
                if start not in known or (was_hit and known.get(start) is False):
                    uncertain.add(path)
                if was_hit and end > 0 and known.get(end) is False:
                    uncertain.add(path)
                c, m = records.get(start, (0, 0))
                records[start] = c + int(was_hit), m + int(not was_hit)
        # A single arc from a line cannot constitute complete branch evidence.
        if any(c + m < 2 for c, m in records.values()):
            uncertain.add(path)
        if not _summary_matches(entry.get("summary"), len(hit), len(miss)):
            uncertain.add(path)
        total_covered += len(hit)
        total_missed += len(miss)
    if not _summary_matches(raw.get("totals"), total_covered, total_missed):
        uncertain.update(lines)
    return profile, lines, branches, frozenset(uncertain), coordinates
