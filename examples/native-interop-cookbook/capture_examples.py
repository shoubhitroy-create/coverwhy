"""Optional producer-side recipe helpers for already-open, trusted synthetic artifacts.

This is example code, not an installed CoverWhy command. Never call on an
untrusted project, live credentials, personal messages, filled forms, unknown
binary artifacts, or sensitive data. It takes no filesystem paths, opens no
services, connections or files, and does not execute saved commands. The caller
owns the native producer and explicitly selected artifact/scope.
"""

from __future__ import annotations

import sqlite3
from typing import Any


def capture_openapi(app: Any) -> dict[str, Any]:
    """Export from an already-created trusted FastAPI test app; never import one."""
    data = app.openapi()
    if not isinstance(data, dict) or not isinstance(data.get("paths"), dict):
        raise ValueError(
            "Expected an inline OpenAPI JSON object from trusted producer."
        )
    return data


def capture_sqlite_pages(connection: sqlite3.Connection) -> dict[str, Any]:
    """Capture only fixed main-database PRAGMA values in caller's read transaction.

    The caller must use an appropriately trusted, read-only connection for real
    use and establish a consistent read transaction; this does not verify that
    the connection itself is read-only. It never creates/changes/commits a DB.
    """
    if not connection.in_transaction:
        raise ValueError(
            "A caller-established consistent read transaction is required."
        )
    receipt: dict[str, Any] = {
        "schema": "sqlite-page-allocation-v1",
        "database": "main",
        "sqlite_version": sqlite3.sqlite_version,
    }
    # Fixed constants: no interpolation of user/database identifiers or SQL.
    for field, query in (
        ("page_size", "PRAGMA main.page_size"),
        ("page_count", "PRAGMA main.page_count"),
        ("freelist_count", "PRAGMA main.freelist_count"),
        ("auto_vacuum", "PRAGMA main.auto_vacuum"),
    ):
        row = connection.execute(query).fetchone()
        if row is None or len(row) != 1 or type(row[0]) is not int:
            raise ValueError("Native SQLite page observation unavailable.")
        receipt[field] = row[0]
    return receipt


def capture_image_header(image: Any, producer: str) -> dict[str, Any]:
    """Project metadata from an already-open trusted Pillow image.

    Native metadata APIs can perform lazy I/O/parsing on the selected object;
    this function is not a sandbox for hostile decoders or arbitrary inputs.
    """
    if image.format not in {"PNG", "JPEG", "WEBP", "TIFF", "GIF", "BMP"}:
        raise ValueError("A known supported encoded image header is required.")
    size = list(image.size)
    # Conservative example-level cap, no `.load()`, getpixel(), render or save.
    if (
        len(size) != 2
        or any(type(value) is not int or not 1 <= value <= 100_000 for value in size)
        or size[0] * size[1] > 100_000_000
    ):
        raise ValueError("Image dimensions exceed the cookbook's safe fixture scope.")
    frame_count = getattr(image, "n_frames", None)
    if frame_count is None and image.format in {"JPEG", "BMP"}:
        # Known single-frame header class in supported Pillow producer scope.
        # For other formats, don't assume one frame if metadata is unavailable.
        frame_count = 1
    if type(frame_count) is not int or not 1 <= frame_count <= 100_000:
        raise ValueError("Recorded frame count unavailable or outside scope.")
    return {
        "schema": "pillow-image-header-v1",
        "producer": producer,
        "format": image.format,
        "size": size,
        "mode": image.mode,
        "exif_orientation": image.getexif().get(274),
        "alpha_channel_present": any(b.lower() == "a" for b in image.getbands()),
        "transparency_metadata_present": "transparency" in image.info,
        "icc_profile_present": bool(image.info.get("icc_profile")),
        "frame_count": frame_count,
    }


def capture_pdf_fields(reader: Any, producer: str) -> dict[str, Any]:
    """Only verified flat unique leaf AcroForm declarations from a trusted Pypdf reader.

    Do not pass real filled forms or personal documents. Only field identifiers,
    type and declared flags enter the receipt; no values, default values or actions.
    """
    if reader.is_encrypted:
        raise ValueError("Encrypted PDF not supported by this recipe.")
    acro = reader.trailer["/Root"].get("/AcroForm")
    native = []
    if acro is not None:
        obj = acro.get_object()
        if "/XFA" in obj or "/Fields" not in obj:
            raise ValueError("Unsupported XFA or missing native field inventory.")
        native = obj["/Fields"].get_object()
        if not isinstance(native, list) or len(native) > 10_000:
            raise ValueError("Unsupported native field inventory.")
    fields = []
    seen: set[str] = set()
    for ref in native:
        field = ref.get_object()
        if (
            "/Kids" in field
            or "/Parent" in field
            or "/T" not in field
            or "/FT" not in field
        ):
            raise ValueError(
                "Only verified flat leaf form fields; don't flatten unknown hierarchy."
            )
        name = field["/T"]
        kind = field["/FT"]
        if (
            not isinstance(name, str)
            or not name
            or name in seen
            or not isinstance(kind, str)
            or kind not in {"/Btn", "/Tx", "/Ch", "/Sig"}
        ):
            raise ValueError("Unknown or duplicate exact field declaration.")
        flags = field.get("/Ff")
        if flags is not None and (
            not isinstance(flags, int)
            or isinstance(flags, bool)
            or not 0 <= flags <= 4294967295
        ):
            raise ValueError("Unsupported field flags.")
        seen.add(name)
        fields.append(
            {
                "fully_qualified_name": str(name),
                "field_type": str(kind),
                "flags": int(flags) if flags is not None else None,
            }
        )
    # Check producer's field-key map against direct leaves; don't inspect values.
    if set((reader.get_fields() or {}).keys()) != seen:
        raise ValueError("Pypdf field key map does not agree with native flat leaves.")
    return {
        "schema": "pypdf-acroform-fields-v1",
        "producer": producer,
        "complete_flat_field_inventory": True,
        "fields": fields,
    }


def capture_parquet_metadata(
    parquet_file: Any, pyarrow: Any, integer_stats_columns: set[str], producer: str
) -> dict[str, Any]:
    """Only metadata of an already-open trusted PyArrow ParquetFile.

    `integer_stats_columns` expressly opts specific nonsecret signed-integer
    columns into recording min/max and null counts. No rows, file discovery,
    dataset partitions, or queries are read/executed by this function.
    """
    m, arrow = parquet_file.metadata, parquet_file.schema_arrow
    if (
        len(arrow) != m.num_columns
        or not 1 <= m.num_columns <= 512
        or not 0 <= m.num_row_groups <= 2000
        or m.num_columns * m.num_row_groups > 20_000
    ):
        raise ValueError("Unsupported flat Parquet column/row-group scope.")
    if len(set(arrow.names)) != len(arrow.names):
        raise ValueError("Ambiguous duplicate native column names.")
    columns = []
    signed: dict[str, bool] = {}
    for index, field in enumerate(arrow):
        col = m.schema.column(index)
        if col.path != field.name or col.max_repetition_level != 0:
            raise ValueError("Nested/repeated columns not supported by this recipe.")
        signed[field.name] = pyarrow.types.is_signed_integer(
            field.type
        ) and col.physical_type in ("INT32", "INT64")
        columns.append(
            {
                "name": field.name,
                "physical_type": col.physical_type,
                "logical_scope": "signed-integer" if signed[field.name] else "other",
            }
        )
    if len(integer_stats_columns) > 512 or not integer_stats_columns <= {
        name for name, is_signed in signed.items() if is_signed
    }:
        raise ValueError(
            "Select only explicitly supported nonsecret signed integer columns."
        )
    groups = []
    for index in range(m.num_row_groups):
        g = m.row_group(index)
        if g.num_columns != len(columns):
            raise ValueError("Native flat column chunk scope is inconsistent.")
        chunks = []
        for j in range(g.num_columns):
            c = g.column(j)
            if c.path_in_schema != arrow[j].name or c.num_values != g.num_rows:
                raise ValueError("Unexpected chunk name or non-flat value count.")
            stats = None
            if c.path_in_schema in integer_stats_columns and c.statistics is not None:
                s = c.statistics
                if s.has_min_max and (type(s.min) is not int or type(s.max) is not int):
                    raise ValueError(
                        "Native signed integer bounds unavailable as exact integers."
                    )
                stats = {
                    "null_count": s.null_count if s.has_null_count else None,
                    "minimum_signed_integer": s.min if s.has_min_max else None,
                    "maximum_signed_integer": s.max if s.has_min_max else None,
                }
            chunks.append(
                {
                    "column": c.path_in_schema,
                    "num_values": c.num_values,
                    "codec": c.compression,
                    "compressed_bytes": c.total_compressed_size,
                    "uncompressed_bytes": c.total_uncompressed_size,
                    "statistics": stats,
                }
            )
        groups.append({"num_rows": g.num_rows, "chunks": chunks})
    return {
        "schema": "pyarrow-parquet-metadata-v1",
        "producer": producer,
        "flat_nonrepeated_columns": True,
        "num_rows": m.num_rows,
        "num_row_groups": m.num_row_groups,
        "columns": columns,
        "row_groups": groups,
    }
