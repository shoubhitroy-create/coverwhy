"""Review explicit flat Source Map v3 JSON and optional selected source text."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from coverwhy_evidence_io import read_selected_bytes

from . import json_input
from .common import MAX_TEXT_BYTES, EvidenceError, Report, scalar, text

ALPHABET = {
    c: i
    for i, c in enumerate(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    )
}
MAX_COORD = (1 << 31) - 1
MAX_ENTRIES = 100_000
MAX_LINES = 100_000
MAX_SOURCES = 10_000
MAX_EXPLICIT_SOURCES = 16
MAX_SOURCE_BYTES = 32 * 1024 * 1024
MAX_QUERIES = 128

Position = tuple[int, int]
# A one-field generated-only segment is represented by None.
Original = tuple[int, int, int, Optional[int]]
Target = Optional[Original]


def string(value: Any) -> str:
    if not isinstance(value, str):
        raise EvidenceError("expected source map text")
    return scalar(value)


def string_list(value: Any) -> list[str]:
    if not isinstance(value, list) or len(value) > MAX_SOURCES:
        raise EvidenceError("source map list limit")
    return [string(item) for item in value]


def vlq(value: str) -> list[int]:
    if not value or len(value) > 35:
        raise EvidenceError("unsupported Base64 VLQ segment extent")
    result: list[int] = []
    number = shift = 0
    for char in value:
        digit = ALPHABET.get(char)
        if digit is None:
            raise EvidenceError("invalid Base64 VLQ character")
        number |= (digit & 31) << shift
        if digit & 32:
            shift += 5
            if shift > 30:
                raise EvidenceError("VLQ precision limit")
        else:
            # Negative zero and the special min-int encoding aren't
            # supported by this narrow diagnostic.
            if number == 1 or number >> 1 > MAX_COORD:
                raise EvidenceError("unsupported VLQ signed bound")
            decoded = number >> 1
            result.append(-decoded if number & 1 else decoded)
            if len(result) > 5:
                raise EvidenceError("unsupported mapping field count")
            number = shift = 0
    if shift or len(result) not in (1, 4, 5):
        raise EvidenceError("incomplete or unsupported mapping segment")
    return result


def coord(value: int) -> int:
    if not 0 <= value <= MAX_COORD:
        raise EvidenceError("accumulated mapping coordinate outside bound")
    return value


@dataclass
class FlatMap:
    root: str | None
    sources: list[str]
    names: list[str]
    contents: list[str | None]
    entries: dict[Position, set[Target]]
    raw_segments: int
    declared_mapping_lines: int

    def fingerprint(self, candidate: Target) -> tuple[Any, ...] | None:
        if candidate is None:
            return None
        source, line, col, name = candidate
        return (
            self.root,
            self.sources[source],
            line,
            col,
            self.names[name] if name is not None else None,
        )


def parse(raw: bytes) -> FlatMap:
    obj = json_input.load(raw)
    if type(obj.get("version")) is not int or obj["version"] != 3 or "sections" in obj:
        raise EvidenceError("only flat source map v3 is supported")
    # New range/scopes semantics can change mapping meaning; abstain rather
    # than treating unsupported extensions as plain mappings.
    if any(
        key in obj
        for key in (
            "rangeMappings",
            "scopes",
            "x_com_bloomberg_sourcesFunctionMappings",
        )
    ):
        raise EvidenceError("unsupported source map extension")
    sources = string_list(obj.get("sources"))
    names = string_list(obj.get("names"))
    if len(set(sources)) != len(sources):
        raise EvidenceError("ambiguous repeated source identity")
    root = obj.get("sourceRoot")
    if root is not None and root != "":
        root = string(root)
    elif root is None or root == "":
        root = None
    content = obj.get("sourcesContent", [None] * len(sources))
    if (
        not isinstance(content, list)
        or len(content) != len(sources)
        or any(item is not None and not isinstance(item, str) for item in content)
    ):
        raise EvidenceError("ambiguous embedded source contents")
    mappings = obj.get("mappings")
    if (
        not isinstance(mappings, str)
        or mappings.count(";") + 1 > MAX_LINES
        or mappings.count(",") + mappings.count(";") + 1 > MAX_ENTRIES + MAX_LINES
    ):
        raise EvidenceError("mapping line or segment work budget")
    entries: dict[Position, set[Target]] = {}
    source = line = column = name = 0
    raw_segments = 0
    lines = mappings.split(";")
    for generated_line, row in enumerate(lines):
        generated_column = 0
        if not row:
            continue
        for segment in row.split(","):
            raw_segments += 1
            if raw_segments > MAX_ENTRIES:
                raise EvidenceError("mapping segment budget")
            values = vlq(segment)
            if values[0] < 0:
                raise EvidenceError("unsorted generated columns unsupported")
            generated_column = coord(generated_column + values[0])
            key = (generated_line, generated_column)
            item: Target = None
            if len(values) > 1:
                source = coord(source + values[1])
                line = coord(line + values[2])
                column = coord(column + values[3])
                if source >= len(sources):
                    raise EvidenceError("source index outside source map")
                name_id = None
                if len(values) == 5:
                    name = coord(name + values[4])
                    if name >= len(names):
                        raise EvidenceError("name index outside source map")
                    name_id = name
                item = (source, line, column, name_id)
            entries.setdefault(key, set()).add(item)
    return FlatMap(root, sources, names, content, entries, raw_segments, len(lines))


def lengths(value: str) -> list[int]:
    value = value.replace("\r\n", "\n")
    if "\r" in value or "\u2028" in value or "\u2029" in value:
        raise EvidenceError("unsupported source text line separator")
    if value.count("\n") + 1 > MAX_LINES:
        raise EvidenceError("source text line limit")
    result = []
    for line in value.split("\n"):
        # JS/CSS source map columns are UTF-16 code units, not UTF-8
        # bytes or Python Unicode code points. Reject invalid surrogates.
        try:
            result.append(len(line.encode("utf-16-le", errors="strict")) // 2)
        except UnicodeError as exc:
            raise EvidenceError("unsupported source text encoding") from exc
    return result


def target_order(item: Target) -> tuple[int, int, int, int]:
    if item is None:
        return -1, -1, -1, -1
    return item[0], item[1], item[2], item[3] if item[3] is not None else -1


def in_bounds(position: Position, widths: list[int]) -> bool:
    line, column = position
    return 0 <= line < len(widths) and 0 <= column <= widths[line]


def query(value: str) -> Position:
    a, sep, b = value.partition(":")
    if (
        not sep
        or not a.isascii()
        or not b.isascii()
        or not a.isdigit()
        or not b.isdigit()
        or max(len(a), len(b)) > 10
    ):
        raise EvidenceError("expected zero-based line:column")
    return coord(int(a)), coord(int(b))


def analyze(
    raw: bytes,
    before_raw: bytes | None,
    generated: Path | None,
    source_inputs: list[tuple[int, Path]],
    queries: list[str],
    same_scope: bool,
) -> dict[str, Any]:
    current = parse(raw)
    before = parse(before_raw) if before_raw is not None else None
    r = Report("source-map")
    if len(source_inputs) > MAX_EXPLICIT_SOURCES or len(queries) > MAX_QUERIES:
        raise EvidenceError("source map selection bound")
    widths = (
        lengths(text(read_selected_bytes(generated, MAX_TEXT_BYTES)))
        if generated is not None
        else None
    )
    selected: dict[int, list[int]] = {}
    embedded: dict[int, list[int]] = {}
    mismatched = set()
    total = 0
    for slot, path in source_inputs:
        if not 1 <= slot <= len(current.sources) or slot - 1 in selected:
            raise EvidenceError("duplicate or unavailable source slot")
        if total >= MAX_SOURCE_BYTES:
            raise EvidenceError("source text aggregate byte limit")
        source_raw = read_selected_bytes(
            path, min(MAX_TEXT_BYTES, MAX_SOURCE_BYTES - total)
        )
        total += len(source_raw)
        value = text(source_raw)
        selected[slot - 1] = lengths(value)
        content = current.contents[slot - 1]
        if content is not None and content != value:
            mismatched.add(slot - 1)
            r.add("selected_original_text_differs_from_embedded_sources_content", slot)
    for index, content in enumerate(current.contents):
        if content is not None and index not in selected:
            embedded[index] = lengths(content)
    referenced_sources = {
        item[0]
        for values in current.entries.values()
        for item in values
        if item is not None
    }
    for source in sorted(referenced_sources):
        if source not in selected and source not in embedded:
            r.add(
                "referenced_original_text_not_available_for_bounds_check",
                source + 1,
                uncertain=True,
            )
    if widths is None:
        r.add(
            "generated_text_not_explicitly_selected_for_bounds_check", 1, uncertain=True
        )
    keys = sorted(current.entries)
    generated_outside = 0
    original_outside = 0
    for slot, key in enumerate(keys, 1):
        outcomes = current.entries[key]
        if len(outcomes) > 1:
            r.add(
                "multiple_distinct_mappings_at_same_generated_position",
                slot,
                uncertain=True,
            )
        if widths is not None and not in_bounds(key, widths):
            generated_outside += 1
            r.add("mapping_generated_coordinate_outside_selected_text", slot)
        # Report each source/coordinate group once per generated position,
        # not independent failing source locations or code lines covered.
        for item in sorted(outcomes, key=target_order):
            if item is None:
                continue
            source, line, column, _ = item
            if source in selected and not in_bounds((line, column), selected[source]):
                original_outside += 1
                r.add(
                    "mapping_original_coordinate_outside_selected_text",
                    slot,
                    source + 1,
                )
            elif source in embedded and not in_bounds((line, column), embedded[source]):
                original_outside += 1
                r.add(
                    "mapping_original_coordinate_outside_embedded_text",
                    slot,
                    source + 1,
                    uncertain=True,
                )
    query_rows = []
    parsed_queries = [query(value) for value in queries]
    if len(set(parsed_queries)) != len(parsed_queries):
        raise EvidenceError("duplicate source map query")
    for slot, q in enumerate(parsed_queries, 1):
        row: dict[str, Any] = {
            "query_slot": slot,
            "generated_line": q[0],
            "generated_column": q[1],
            "coordinate_base": 0,
        }
        if widths is not None and not in_bounds(q, widths):
            row["status"] = "query_outside_selected_generated_text"
            r.add("query_outside_selected_generated_text", slot, uncertain=True)
        else:
            index = bisect_right(keys, q) - 1
            if index < 0:
                row["status"] = "no_preceding_mapping_recorded"
            else:
                position = keys[index]
                row["preceding_generated_line"], row["preceding_generated_column"] = (
                    position
                )
                row["cross_line_predecessor"] = position[0] != q[0]
                outcomes = current.entries[position]
                if len(outcomes) != 1:
                    row["status"] = "ambiguous_preceding_mapping"
                else:
                    item = next(iter(outcomes))
                    if item is None:
                        row["status"] = "explicit_generated_only_segment"
                    else:
                        source, line, column, _ = item
                        row.update(
                            {
                                "source_slot": source + 1,
                                "recorded_original_line": line,
                                "recorded_original_column": column,
                                "status": "recorded_preceding_mapping",
                                "selected_original_text_bounds_checked": source
                                in selected,
                                "embedded_text_only_checked": source in embedded,
                                "selected_embedded_text_conflict": source in mismatched,
                            }
                        )
                        side = selected.get(source, embedded.get(source))
                        if side is not None and not in_bounds((line, column), side):
                            row["status"] = (
                                "recorded_original_coordinate_outside_available_text"
                            )
                        if widths is not None and not in_bounds(position, widths):
                            row["status"] = (
                                "preceding_generated_coordinate_outside_selected_text"
                            )
        query_rows.append(row)
    if before is not None:
        if not same_scope:
            r.add(
                "source_map_coordinate_comparison_scope_unattested",
                1,
                2,
                uncertain=True,
            )
        else:
            common = set(before.entries) & set(current.entries)
            changed = ambig = 0
            for pos in common:
                a = before.entries[pos]
                b = current.entries[pos]
                if len(a) != 1 or len(b) != 1:
                    ambig += 1
                elif before.fingerprint(next(iter(a))) != current.fingerprint(
                    next(iter(b))
                ):
                    changed += 1
            if changed:
                r.add("paired_generated_positions_have_changed_recorded_mapping", 1, 2)
            if ambig:
                r.add(
                    "paired_generated_positions_have_ambiguous_mapping",
                    1,
                    2,
                    uncertain=True,
                )
            if set(before.entries) - set(current.entries):
                r.add(
                    "prior_generated_mapping_positions_not_observed_in_candidate", 1, 2
                )
            if set(current.entries) - set(before.entries):
                r.add("new_generated_mapping_positions_observed_in_candidate", 1, 2)
    else:
        changed = ambig = 0
    return {
        **r.result(),
        "raw_mapping_segments": current.raw_segments,
        "unique_generated_positions": len(current.entries),
        "explicit_generated_only_positions": sum(
            values == {None} for values in current.entries.values()
        ),
        "positions_with_ambiguous_mapping": sum(
            len(vals) > 1 for vals in current.entries.values()
        ),
        "source_records": len(current.sources),
        "selected_original_records": len(selected),
        "embedded_only_bounds_checked_records": len(embedded),
        "generated_coordinate_outside_count": generated_outside
        if widths is not None
        else None,
        "original_coordinate_outside_count": original_outside
        if selected or embedded
        else None,
        "paired_changed_positions": changed
        if before is not None and same_scope
        else None,
        "paired_ambiguous_positions": ambig
        if before is not None and same_scope
        else None,
        "scope_attested_by_caller": same_scope,
        "lookup": query_rows,
        "actual_runtime_stack_or_source_identity_verified": False,
    }
