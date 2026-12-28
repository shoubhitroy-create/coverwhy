"""Review saved flat Parquet row-group/chunk metadata from trusted local capture."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from .common import EvidenceError, Report, identity, json_object, obj

MAX_GROUPS = 2000
MAX_COLUMNS = 512
MAX_CHUNKS = 20_000
MAX_BYTES = 2**53 - 1
CODECS = {"UNCOMPRESSED", "SNAPPY", "GZIP", "LZO", "BROTLI", "LZ4", "ZSTD", "LZ4_RAW"}
PHYSICAL = {
    "BOOLEAN",
    "INT32",
    "INT64",
    "INT96",
    "FLOAT",
    "DOUBLE",
    "BYTE_ARRAY",
    "FIXED_LEN_BYTE_ARRAY",
}


def _number(value: Any, maximum: int = MAX_BYTES) -> int:
    if type(value) is not int or not 0 <= value <= maximum:
        raise EvidenceError("unsupported nonnegative integer metadata")
    return value


@dataclass(frozen=True)
class Stats:
    nulls: int | None
    minimum: int | None
    maximum: int | None


@dataclass(frozen=True)
class Chunk:
    compressed: int
    uncompressed: int
    codec: str
    stats: Stats | None


@dataclass(frozen=True)
class Group:
    rows: int
    chunks: dict[str, Chunk]


@dataclass(frozen=True)
class Metadata:
    columns: dict[str, tuple[int, str, str]]
    groups: list[Group]
    rows: int


def _stats(raw: Any, rows: int, signed: bool, physical: str) -> Stats | None:
    if raw is None:
        return None
    d = obj(raw)
    if set(d) != {"null_count", "minimum_signed_integer", "maximum_signed_integer"}:
        raise EvidenceError("unsupported stats record")
    nulls = None if d["null_count"] is None else _number(d["null_count"], rows)
    lo, hi = d["minimum_signed_integer"], d["maximum_signed_integer"]
    if (lo is None) != (hi is None):
        raise EvidenceError("partial integer min/max pair")
    if lo is not None:
        if not signed or type(lo) is not int or type(hi) is not int:
            raise EvidenceError("unsupported integer stats semantics")
        bits = 32 if physical == "INT32" else 64
        if (
            not -(1 << (bits - 1)) <= lo <= hi < 1 << (bits - 1)
            or nulls == rows
            or rows == 0
        ):
            raise EvidenceError("inconsistent integer min/max metadata")
    return Stats(nulls, lo, hi)


def parse(raw: bytes) -> Metadata:
    d = json_object(raw)
    if (
        set(d)
        != {
            "schema",
            "producer",
            "flat_nonrepeated_columns",
            "num_rows",
            "num_row_groups",
            "columns",
            "row_groups",
        }
        or d["schema"] != "pyarrow-parquet-metadata-v1"
    ):
        raise EvidenceError("unsupported Parquet receipt")
    identity(d["producer"], 128)
    if d["flat_nonrepeated_columns"] is not True:
        raise EvidenceError("only explicitly supported flat nonrepeated schema")
    rows = _number(d["num_rows"])
    group_count = _number(d["num_row_groups"], MAX_GROUPS)
    declared = d["columns"]
    if (
        not isinstance(declared, list)
        or not 1 <= len(declared) <= MAX_COLUMNS
        or len(declared) * group_count > MAX_CHUNKS
    ):
        raise EvidenceError("column/chunk bound")
    columns: dict[str, tuple[int, str, str]] = {}
    for slot, item in enumerate(declared, 1):
        column = obj(item)
        if set(column) != {"name", "physical_type", "logical_scope"}:
            raise EvidenceError("unsupported column descriptor")
        name = identity(column["name"])
        physical = identity(column["physical_type"], 64)
        logical = identity(column["logical_scope"], 64)
        if (
            name in columns
            or physical not in PHYSICAL
            or logical not in ("signed-integer", "other")
            or (logical == "signed-integer" and physical not in ("INT32", "INT64"))
        ):
            raise EvidenceError("ambiguous or unsupported column metadata")
        columns[name] = slot, physical, logical
    group_rows = d["row_groups"]
    if not isinstance(group_rows, list) or len(group_rows) != group_count:
        raise EvidenceError("row-group scope inconsistency")
    groups = []
    total_bytes = 0
    for item in group_rows:
        group = obj(item)
        if (
            set(group) != {"num_rows", "chunks"}
            or not isinstance(group["chunks"], list)
            or len(group["chunks"]) != len(columns)
        ):
            raise EvidenceError("column chunk scope inconsistency")
        n = _number(group["num_rows"])
        chunks: dict[str, Chunk] = {}
        for raw_chunk in group["chunks"]:
            chunk = obj(raw_chunk)
            if set(chunk) != {
                "column",
                "num_values",
                "codec",
                "compressed_bytes",
                "uncompressed_bytes",
                "statistics",
            }:
                raise EvidenceError("unsupported chunk record")
            name = identity(chunk["column"])
            if (
                name not in columns
                or name in chunks
                or _number(chunk["num_values"]) != n
            ):
                raise EvidenceError("unknown/duplicate/repeated column scope")
            codec = identity(chunk["codec"], 64)
            if codec not in CODECS:
                raise EvidenceError("unsupported codec label")
            compressed, uncompressed = (
                _number(chunk["compressed_bytes"]),
                _number(chunk["uncompressed_bytes"]),
            )
            total_bytes += compressed + uncompressed
            if total_bytes > MAX_BYTES:
                raise EvidenceError("aggregate chunk bytes bound")
            _, physical, logical = columns[name]
            stats = _stats(
                chunk["statistics"], n, logical == "signed-integer", physical
            )
            chunks[name] = Chunk(compressed, uncompressed, codec, stats)
        groups.append(Group(n, chunks))
    if sum(group.rows for group in groups) != rows:
        raise EvidenceError("aggregate row-group counts disagree")
    return Metadata(columns, groups, rows)


def _totals(data: Metadata, name: str) -> tuple[int, int, frozenset[str]]:
    chunks = [g.chunks[name] for g in data.groups]
    return (
        sum(c.compressed for c in chunks),
        sum(c.uncompressed for c in chunks),
        frozenset(c.codec for c in chunks),
    )


def _endpoint(raw: str) -> int:
    if not re.fullmatch(r"-?(?:0|[1-9][0-9]{0,18})", raw):
        raise EvidenceError("unsupported signed integer predicate bound")
    value = int(raw)
    if not -(1 << 63) <= value < 1 << 63:
        raise EvidenceError("integer predicate bound")
    return value


def analyze(
    old_raw: bytes,
    new_raw: bytes,
    same: bool,
    column: str | None,
    lower: str | None,
    upper: str | None,
) -> dict[str, Any]:
    old, new = parse(old_raw), parse(new_raw)
    r = Report("parquet-metadata")
    if not same:
        r.add("parquet_comparison_scope_unattested", 1, 2, uncertain=True)
    else:
        if old.rows != new.rows or len(old.groups) != len(new.groups):
            r.add("recorded_row_or_row_group_count_changed", 1, 2)
        for name, (oi, physical, logical) in old.columns.items():
            if name not in new.columns:
                r.add("prior_flat_column_not_in_candidate_receipt", oi, uncertain=True)
                continue
            ni, p, q = new.columns[name]
            if (physical, logical) != (p, q):
                r.add(
                    "paired_parquet_column_encoding_scope_differs",
                    oi,
                    ni,
                    uncertain=True,
                )
                continue
            a, b = _totals(old, name), _totals(new, name)
            if a[:2] != b[:2]:
                r.add("recorded_column_chunk_byte_totals_changed", oi, ni)
            if a[2] != b[2]:
                r.add("recorded_column_chunk_codec_set_changed", oi, ni)
        for name, (ni, _, _) in new.columns.items():
            if name not in old.columns:
                r.add("candidate_flat_column_not_in_prior_receipt", ni, uncertain=True)
    pruning: dict[str, Any] | None = None
    if any(v is not None for v in (column, lower, upper)):
        if column is None or lower is None or upper is None:
            raise EvidenceError("complete explicit integer range query required")
        name = identity(column)
        lo, hi = _endpoint(lower), _endpoint(upper)
        if lo > hi:
            raise EvidenceError("reversed range predicate")
        if name not in new.columns or new.columns[name][2] != "signed-integer":
            r.add(
                "selected_range_column_absent_or_not_supported_integer",
                1,
                uncertain=True,
            )
        else:
            col_slot = new.columns[name][0]
            outside = outside_rows = unknown = unknown_rows = overlap = 0
            for group_slot, g in enumerate(new.groups, 1):
                st = g.chunks[name].stats
                # Observations about reported min/max under non-null inclusive
                # signed integer predicate; no actual query planner or rows read.
                if (
                    g.rows == 0
                    or st is not None
                    and (
                        st.nulls == g.rows
                        or st.minimum is not None
                        and st.maximum is not None
                        and (st.maximum < lo or st.minimum > hi)
                    )
                ):
                    outside += 1
                    outside_rows += g.rows
                    r.add(
                        "recorded_row_group_integer_statistics_outside_nonnull_range",
                        col_slot,
                        group_slot,
                    )
                elif st is None or st.minimum is None or st.maximum is None:
                    unknown += 1
                    unknown_rows += g.rows
                    r.add(
                        "row_group_integer_range_evidence_unavailable",
                        col_slot,
                        group_slot,
                        uncertain=True,
                    )
                else:
                    overlap += 1
            pruning = {
                "recorded_outside_range_groups": outside,
                "recorded_outside_range_rows": outside_rows,
                "unknown_range_groups": unknown,
                "unknown_range_rows": unknown_rows,
                "overlapping_bound_groups": overlap,
            }
    return r.result(
        row_counts=[old.rows, new.rows],
        row_group_counts=[len(old.groups), len(new.groups)],
        compressed_chunk_bytes=[
            sum(_totals(m, name)[0] for name in m.columns) for m in (old, new)
        ],
        uncompressed_chunk_bytes=[
            sum(_totals(m, name)[1] for name in m.columns) for m in (old, new)
        ],
        range_metadata_observations=pruning,
        scope_attested_by_caller=same,
        actual_row_matches_query_execution_or_filesystem_size_verified=False,
    )
