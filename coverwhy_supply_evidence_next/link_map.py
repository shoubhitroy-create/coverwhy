"""Review selected native GNU ld map inclusion and discarded-section records."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from .common import EvidenceError, Report, bounded_lines, scalar, text

ARCHIVE = "Archive member included to satisfy reference by file (symbol)"
SHARED = "As-needed library included to satisfy reference by file (symbol)"
DISCARDED = "Discarded input sections"
INCLUSION = re.compile(r"(\S+)\s+(\S+)\s+\((.+)\)\Z")
WRAPPED_REFS = re.compile(r"(\S+)\s+\((.+)\)\Z")
ARCHIVE_ID = re.compile(r"\S+\.a\([^()\s]+\)\Z")
SECTION = re.compile(r"(\S+)\s+0x[0-9a-fA-F]{1,16}\s+0x([0-9a-fA-F]{1,16})\s+(\S+)\Z")
WRAPPED_SECTION = re.compile(r"0x[0-9a-fA-F]{1,16}\s+0x([0-9a-fA-F]{1,16})\s+(\S+)\Z")
OUTPUT = re.compile(r"OUTPUT\(.+\)\Z")
MAX_SAFE = (1 << 53) - 1


def block(lines: list[str], header: str) -> list[str] | None:
    indexes = [i for i, value in enumerate(lines) if value == header]
    if len(indexes) > 1:
        raise EvidenceError("ambiguous repeated linker map section")
    if not indexes:
        return None
    i = indexes[0] + 1
    boundaries = {
        ARCHIVE,
        SHARED,
        DISCARDED,
        "Merging program properties",
        "Allocating common symbols",
        "Memory Configuration",
        "Linker script and memory map",
    }
    result = []
    while (
        i < len(lines) and lines[i] not in boundaries and not OUTPUT.fullmatch(lines[i])
    ):
        if lines[i]:
            result.append(lines[i])
        i += 1
    if not result:
        raise EvidenceError("unsupported empty linker map record section")
    return result


def inclusions(
    rows: list[str] | None, archive: bool
) -> list[tuple[str, str, str]] | None:
    if rows is None:
        return None
    result = []
    pending = None
    for row in rows:
        if pending is not None:
            m = WRAPPED_REFS.fullmatch(row)
            if m is None:
                raise EvidenceError("unsupported wrapped inclusion record")
            item, ref, symbol = pending, m[1], m[2]
            pending = None
        else:
            m = INCLUSION.fullmatch(row)
            if m is None:
                if not row or any(c.isspace() for c in row):
                    raise EvidenceError("unsupported linker inclusion record")
                pending = row
                continue
            item, ref, symbol = m[1], m[2], m[3]
        if archive and not ARCHIVE_ID.fullmatch(item):
            raise EvidenceError("unsupported archive member identity")
        result.append((scalar(item), scalar(ref), scalar(symbol)))
    if pending is not None:
        raise EvidenceError("incomplete wrapped inclusion record")
    return result


def discards(rows: list[str] | None) -> list[tuple[str, str, int]] | None:
    if rows is None:
        return None
    result = []
    pending = None
    total = 0
    for row in rows:
        if pending is not None:
            wrapped = WRAPPED_SECTION.fullmatch(row)
            if wrapped is None:
                raise EvidenceError("unsupported wrapped discarded-section record")
            section, size, object_name = pending, int(wrapped[1], 16), wrapped[2]
            pending = None
        else:
            m = SECTION.fullmatch(row)
            if m is None:
                if not row or any(c.isspace() for c in row):
                    raise EvidenceError("unsupported discarded-section record")
                pending = row
                continue
            section, size, object_name = m[1], int(m[2], 16), m[3]
        total += size
        if total > MAX_SAFE:
            raise EvidenceError("discarded section byte count exceeds exact range")
        result.append((scalar(section), scalar(object_name), size))
    if pending is not None:
        raise EvidenceError("incomplete wrapped discarded section")
    return result


@dataclass
class Map:
    archives: list[tuple[str, str, str]] | None
    shared: list[tuple[str, str, str]] | None
    discarded: list[tuple[str, str, int]] | None


def parse(raw: bytes) -> Map:
    lines = [line.strip() for line in bounded_lines(text(raw))]
    while lines and not lines[-1]:
        lines.pop()
    if (
        not lines
        or not OUTPUT.fullmatch(lines[-1])
        or lines.count("Linker script and memory map") != 1
    ):
        raise EvidenceError("selected complete GNU linker map not established")
    script = lines.index("Linker script and memory map")
    # These native report sections are pre-layout records. Finding a
    # syntactically similar block in the output layout is not supported
    # evidence of a complete inclusion/discard section.
    memory = [
        index for index, line in enumerate(lines) if line == "Memory Configuration"
    ]
    if len(memory) > 1 or (memory and memory[0] >= script):
        raise EvidenceError("unsupported linker memory section placement")
    end = memory[0] if memory else script
    if any(
        index >= end and line in (ARCHIVE, SHARED, DISCARDED)
        for index, line in enumerate(lines)
    ):
        raise EvidenceError("unsupported linker record section placement")
    return Map(
        inclusions(block(lines, ARCHIVE), True),
        inclusions(block(lines, SHARED), False),
        discards(block(lines, DISCARDED)),
    )


def differences(
    r: Report,
    mode: str,
    old: list[tuple[Any, ...]] | None,
    new: list[tuple[Any, ...]] | None,
    same: bool,
) -> None:
    if old is None or new is None:
        r.add(
            f"{mode}_record_section_unavailable_on_one_or_both_sides",
            1,
            2,
            uncertain=True,
        )
        return
    if not same:
        return
    # Exact observed records, including duplicates. Input names are never
    # normalized, and a missing discard record does not establish retention.
    a, b = Counter(old), Counter(new)
    lost = a - b
    gained = b - a
    for slot, item in enumerate(old, 1):
        if lost[item]:
            r.add(f"prior_{mode}_record_not_observed_in_candidate", slot)
            lost[item] -= 1
    for slot, item in enumerate(new, 1):
        if gained[item]:
            r.add(f"candidate_{mode}_record_newly_observed", slot)
            gained[item] -= 1


def analyze(a: bytes, b: bytes, same: bool) -> dict[str, Any]:
    old, new = parse(a), parse(b)
    r = Report("link-map")
    if not same:
        r.add("linker_map_scope_unattested", 1, 2, uncertain=True)
    for mode, x, y in (
        ("archive_inclusion", old.archives, new.archives),
        ("as_needed_inclusion", old.shared, new.shared),
        ("discarded_section", old.discarded, new.discarded),
    ):
        differences(r, mode, x, y, same)
    # No causal GC or code-size claim: these are reported discarded inputs,
    # not unique runtime or on-disk memory usage.
    return {
        **r.result(),
        "archive_inclusion_record_counts": [
            len(old.archives) if old.archives is not None else None,
            len(new.archives) if new.archives is not None else None,
        ],
        "as_needed_inclusion_record_counts": [
            len(old.shared) if old.shared is not None else None,
            len(new.shared) if new.shared is not None else None,
        ],
        "discarded_section_record_counts": [
            len(old.discarded) if old.discarded is not None else None,
            len(new.discarded) if new.discarded is not None else None,
        ],
        "recorded_discarded_section_bytes": [
            sum(item[2] for item in old.discarded)
            if old.discarded is not None
            else None,
            sum(item[2] for item in new.discarded)
            if new.discarded is not None
            else None,
        ],
        "scope_attested_by_caller": same,
        "actual_link_execution_or_section_retention_verified": False,
    }
