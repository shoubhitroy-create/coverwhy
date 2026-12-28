"""Review saved GNU readelf -dW dynamic-section records; never load binaries."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from .common import MAX_ROWS, EvidenceError, Report, bounded_lines, scalar, text

HEADER = re.compile(
    r"Dynamic section at offset 0x[0-9a-fA-F]+ contains ([0-9]+) entr(?:y|ies):\Z"
)
ROW = re.compile(r"\s*0x([0-9a-fA-F]+)\s+\(([A-Z0-9_]+)\)\s+(.*?)\s*\Z")
STRING = {
    "NEEDED": re.compile(r"Shared library: \[(.+)\]\Z"),
    "SONAME": re.compile(r"Library soname: \[(.+)\]\Z"),
    "RPATH": re.compile(r"Library rpath: \[(.*)\]\Z"),
    "RUNPATH": re.compile(r"Library runpath: \[(.*)\]\Z"),
}


TAGS = {0: "NULL", 1: "NEEDED", 14: "SONAME", 15: "RPATH", 29: "RUNPATH"}


def parse(raw: bytes) -> dict[str, list[tuple[int, str]]]:
    rows = [line.strip() for line in bounded_lines(text(raw)) if line.strip()]
    if rows == ["There is no dynamic section in this file."]:
        return {key: [] for key in STRING}
    if len(rows) < 3:
        raise EvidenceError("incomplete dynamic table")
    m = HEADER.fullmatch(rows[0])
    if (
        m is None
        or len(m[1]) > 6
        or not 1 <= int(m[1]) <= MAX_ROWS
        or int(m[1]) != len(rows) - 2
    ):
        raise EvidenceError("dynamic row count not established")
    if not re.fullmatch(r"Tag\s+Type\s+Name/Value", rows[1]):
        raise EvidenceError("unsupported dynamic table header")
    result: dict[str, list[tuple[int, str]]] = {key: [] for key in STRING}
    null_seen = False
    for slot, line in enumerate(rows[2:], 1):
        parsed = ROW.fullmatch(line)
        if parsed is None or null_seen:
            raise EvidenceError("invalid dynamic row")
        number, key, val = parsed.groups()
        if len(number) > 16:
            raise EvidenceError("dynamic tag number limit")
        tag = int(number, 16)
        if (tag in TAGS or key in TAGS.values()) and TAGS.get(tag) != key:
            raise EvidenceError("inconsistent supported dynamic tag identity")
        if key == "NULL":
            null_seen = True
        if key in STRING:
            string = STRING[key].fullmatch(val)
            if string is None:
                raise EvidenceError("unsupported dynamic string row")
            # Empty RPATH/RUNPATH is distinct from absent, and may represent
            # an empty search element; do not normalize or resolve runtime.
            item = scalar(string[1]) if string[1] else ""
            result[key].append((slot, item))
    if not null_seen or any(
        len(result[key]) > 1 for key in ("SONAME", "RPATH", "RUNPATH")
    ):
        raise EvidenceError("incomplete or ambiguous dynamic metadata")
    return result


def analyze(old_raw: bytes, new_raw: bytes, same_scope: bool) -> dict[str, Any]:
    old, new = parse(old_raw), parse(new_raw)
    r = Report("elf-dynamic")
    if not same_scope:
        r.add("dynamic_metadata_comparison_scope_unattested", 1, 2, uncertain=True)
    else:
        old_names = [name for _, name in old["NEEDED"]]
        new_names = [name for _, name in new["NEEDED"]]
        prior, candidate = Counter(old_names), Counter(new_names)
        # Report exact row ordinals and observed occurrences without raw library names.
        lost, gained = prior - candidate, candidate - prior
        for slot, name in old["NEEDED"]:
            if lost[name]:
                r.add("recorded_needed_library_entry_not_in_candidate", slot)
                lost[name] -= 1
        for slot, name in new["NEEDED"]:
            if gained[name]:
                r.add("recorded_needed_library_entry_not_in_prior", slot)
                gained[name] -= 1
        if prior == candidate and old_names != new_names:
            r.add("recorded_needed_library_order_changed", 1, 2)
        if [name for _, name in old["SONAME"]] != [name for _, name in new["SONAME"]]:
            r.add("recorded_shared_object_name_changed", 1, 2)
        if any(
            [name for _, name in old[key]] != [name for _, name in new[key]]
            for key in ("RPATH", "RUNPATH")
        ):
            r.add("recorded_loader_search_path_declarations_changed", 1, 2)
        # Absent vs present runpath differs from old rpath even with equal
        # strings; dynamic loader semantics aren't inferred or simulated.
    return {
        **r.result(),
        "recorded_needed_counts": [len(old["NEEDED"]), len(new["NEEDED"])],
        "scope_attested_by_caller": same_scope,
        "actual_loader_resolution_verified": False,
    }
