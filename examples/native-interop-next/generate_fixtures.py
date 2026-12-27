"""Development-only generation of small controlled native producer receipts.

No services, external references, packages, actual secrets, real user forms or
working database files. Native libraries are used only for these local fixtures.
"""

from __future__ import annotations

import importlib.metadata
import json
from pathlib import Path
import tempfile
from typing import Any

from fastapi import FastAPI, Security
from fastapi.security import OAuth2PasswordBearer
from PIL import Image, ImageCms
from pypdf import PdfReader
from reportlab.pdfgen import canvas
import pyarrow as pa
import pyarrow.parquet as pq

HERE = Path(__file__).parent


def save(name: str, data: Any) -> None:
    (HERE / name).write_text(
        json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )


def api(candidate: bool) -> dict[str, Any]:
    app = FastAPI(title="Synthetic contract", version="1")
    oauth = OAuth2PasswordBearer(
        tokenUrl="/synthetic-token",
        scheme_name="FixtureOAuth",
        scopes={"read": "Read fixture", "write": "Write fixture"},
    )

    def read_value(
        _: str = Security(oauth, scopes=["read", "write"] if candidate else ["read"]),
    ) -> dict[str, bool]:
        return {"fixture": True}

    app.add_api_route(
        "/fixture", read_value, methods=["GET"], operation_id="fixture_read"
    )
    return app.openapi()


save("api-policy-before.json", api(False))
save("api-policy-after.json", api(True))

with tempfile.TemporaryDirectory(prefix="cw-native-export-fixtures-") as tmp:
    root = Path(tmp)
    for name, after in (("form-before.json", False), ("form-after.json", True)):
        pdf = root / "fixture.pdf"
        c = canvas.Canvas(str(pdf), pagesize=(300, 300), invariant=True)
        c.acroForm.textfield(
            name="FixtureText",
            tooltip="Synthetic",
            x=20,
            y=230,
            width=100,
            height=25,
            fieldFlags="required" if after else "",
        )
        if after:
            c.acroForm.checkbox(
                name="FixtureType",
                tooltip="Synthetic",
                x=20,
                y=190,
                buttonStyle="check",
            )
            c.acroForm.textfield(
                name="FixtureNew",
                tooltip="Synthetic",
                x=20,
                y=140,
                width=100,
                height=25,
            )
        else:
            c.acroForm.textfield(
                name="FixtureType",
                tooltip="Synthetic",
                x=20,
                y=190,
                width=100,
                height=25,
            )
            c.acroForm.textfield(
                name="FixtureRemoved",
                tooltip="Synthetic",
                x=20,
                y=140,
                width=100,
                height=25,
            )
        c.showPage()
        c.save()
        reader = PdfReader(str(pdf))
        fields = reader.get_fields() or {}
        native = reader.trailer["/Root"]["/AcroForm"]["/Fields"]
        # This exact generated fixture only: genuine flat leaf records, exact
        # field map cardinality, no default values/field values/widget actions.
        if len(native) != len(fields) or any(
            entry.get_object().get("/Kids") for entry in native
        ):
            raise RuntimeError("unexpected form fixture shape")
        rows = [
            {
                "fully_qualified_name": str(key),
                "field_type": str(field["/FT"]),
                "flags": int(field["/Ff"]) if "/Ff" in field else None,
            }
            for key, field in fields.items()
        ]
        save(
            name,
            {
                "schema": "pypdf-acroform-fields-v1",
                "producer": "pypdf " + importlib.metadata.version("pypdf"),
                "complete_flat_field_inventory": True,
                "fields": rows,
            },
        )

    for name, after in (("image-before.json", False), ("image-after.json", True)):
        path = root / ("fixture.jpg" if after else "fixture.png")
        pic = Image.new(
            "RGB" if after else "RGBA",
            (32, 16),
            (10, 20, 30) if after else (10, 20, 30, 128),
        )
        exif = Image.Exif()
        exif[274] = 6 if after else 1
        options: dict[str, Any] = {"exif": exif}
        if not after:
            options["icc_profile"] = ImageCms.ImageCmsProfile(
                ImageCms.createProfile("sRGB")
            ).tobytes()
        pic.save(path, **options)
        with Image.open(path) as selected:
            bands = selected.getbands()
            save(
                name,
                {
                    "schema": "pillow-image-header-v1",
                    "producer": "Pillow " + importlib.metadata.version("Pillow"),
                    "format": selected.format,
                    "size": list(selected.size),
                    "mode": selected.mode,
                    "exif_orientation": selected.getexif().get(274),
                    "alpha_channel_present": any(b.lower() == "a" for b in bands),
                    "transparency_metadata_present": "transparency" in selected.info,
                    "icc_profile_present": bool(selected.info.get("icc_profile")),
                    "frame_count": getattr(selected, "n_frames", 1),
                },
            )

    # Ordinary generated PNG with no EXIF orientation: absence is not evidence
    # of an attested orientation-adjusted geometry.
    path = root / "fixture-no-orientation.png"
    Image.new("RGB", (32, 16), (10, 20, 30)).save(path)
    with Image.open(path) as selected:
        save(
            "image-no-orientation.json",
            {
                "schema": "pillow-image-header-v1",
                "producer": "Pillow " + importlib.metadata.version("Pillow"),
                "format": selected.format,
                "size": list(selected.size),
                "mode": selected.mode,
                "exif_orientation": selected.getexif().get(274),
                "alpha_channel_present": any(
                    b.lower() == "a" for b in selected.getbands()
                ),
                "transparency_metadata_present": "transparency" in selected.info,
                "icc_profile_present": bool(selected.info.get("icc_profile")),
                "frame_count": getattr(selected, "n_frames", 1),
            },
        )

    table = pa.table(
        {
            "metric": pa.array(list(range(12)), type=pa.int64()),
            "label": ["synthetic"] * 12,
        }
    )
    for name, codec, group_size, with_stats in (
        ("parquet-before.json", "NONE", 4, True),
        ("parquet-after.json", "zstd", 3, True),
        ("parquet-no-stats.json", "zstd", 3, False),
    ):
        path = root / "fixture.parquet"
        pq.write_table(
            table,
            path,
            row_group_size=group_size,
            compression=codec,
            write_statistics=with_stats,
        )
        pf = pq.ParquetFile(path)
        m = pf.metadata
        arrow = pf.schema_arrow
        if len(arrow) != m.num_columns:
            raise RuntimeError("unexpected flat schema fixture")
        columns = []
        signed = {}
        for index, field in enumerate(arrow):
            column = m.schema.column(index)
            if column.path != field.name or column.max_repetition_level != 0:
                raise RuntimeError("unsupported nested fixture")
            signed[field.name] = pa.types.is_signed_integer(
                field.type
            ) and column.physical_type in ("INT32", "INT64")
            columns.append(
                {
                    "name": field.name,
                    "physical_type": column.physical_type,
                    "logical_scope": "signed-integer"
                    if signed[field.name]
                    else "other",
                }
            )
        groups = []
        for i in range(m.num_row_groups):
            group = m.row_group(i)
            chunks = []
            for j in range(group.num_columns):
                chunk = group.column(j)
                name_col = chunk.path_in_schema
                statistics = chunk.statistics
                stats = None
                if statistics is not None:
                    exact_bounds = signed[name_col] and statistics.has_min_max
                    stats = {
                        "null_count": statistics.null_count
                        if statistics.has_null_count
                        else None,
                        "minimum_signed_integer": int(statistics.min)
                        if exact_bounds
                        else None,
                        "maximum_signed_integer": int(statistics.max)
                        if exact_bounds
                        else None,
                    }
                chunks.append(
                    {
                        "column": name_col,
                        "num_values": chunk.num_values,
                        "codec": chunk.compression,
                        "compressed_bytes": chunk.total_compressed_size,
                        "uncompressed_bytes": chunk.total_uncompressed_size,
                        "statistics": stats,
                    }
                )
            groups.append({"num_rows": group.num_rows, "chunks": chunks})
        save(
            name,
            {
                "schema": "pyarrow-parquet-metadata-v1",
                "producer": "PyArrow " + pa.__version__,
                "flat_nonrepeated_columns": True,
                "num_rows": m.num_rows,
                "num_row_groups": m.num_row_groups,
                "columns": columns,
                "row_groups": groups,
            },
        )
        pf.close()

save(
    "producers.json",
    {
        p: importlib.metadata.version(p)
        for p in ("fastapi", "Pillow", "pypdf", "reportlab", "pyarrow")
    },
)
