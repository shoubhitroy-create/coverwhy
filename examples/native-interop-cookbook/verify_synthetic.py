"""Replay ten cookbook recipes on locally generated synthetic artifacts only.

Optional producer libraries must already be installed; no downloads. No CLI
argument selects a user path, module, DB, spreadsheet, mail or service. The
script creates a fresh disposable local directory and fixed fixtures, runs
CoverWhy's actual source CLI and removes the synthetic inputs on exit.
"""

from __future__ import annotations

import csv
from email.message import EmailMessage
from http.cookies import SimpleCookie
import importlib.metadata
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any


from capture_examples import (
    capture_openapi,
    capture_sqlite_pages,
    capture_image_header,
    capture_pdf_fields,
    capture_parquet_metadata,
)

ROOT = Path(__file__).absolute().parents[2]


def main() -> int:
    if not __debug__:
        raise SystemExit(
            "Run verifier without -O/PYTHONOPTIMIZE; checks require assertions."
        )
    try:
        from fastapi import FastAPI, Security
        from fastapi.security import OAuth2PasswordBearer
        from openpyxl import Workbook
        from PIL import Image, ImageCms
        from pypdf import PdfReader
        from reportlab.pdfgen import canvas
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError:
        raise SystemExit(
            "Optional native producer libraries unavailable. Use a trusted prepared producer environment; nothing was installed."
        ) from None

    with tempfile.TemporaryDirectory(prefix="coverwhy-capture-cookbook-") as directory:
        root = Path(directory).resolve()
        tested = 0

        def save(name: str, data: Any) -> str:
            p = root / name
            p.write_bytes(
                data
                if isinstance(data, bytes)
                else (
                    json.dumps(data, ensure_ascii=True, sort_keys=True) + "\n"
                ).encode()
            )
            return str(p)

        def review(args: list[str], expected: dict[str, int]) -> None:
            nonlocal tested
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "coverwhy_native_interop",
                    *args,
                    "--json",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
            report = json.loads(result.stdout)
            assert (
                report["advisory_only"]
                and report["no_findings_is_not_a_pass"]
                and not report["scope_proven"]
            )
            for code, count in expected.items():
                assert report["counts"].get(code) == count, (args[0], report["counts"])
            assert str(root) not in result.stdout + result.stderr
            tested += 1
            print(args[0] + ": expected synthetic advisory evidence verified")

        # Known local app objects only; never import arbitrary project modules or start a server.
        docs = []
        for after in (False, True):
            app = FastAPI(title="Synthetic cookbook", version="1")
            oauth = OAuth2PasswordBearer(
                tokenUrl="/synthetic",
                scheme_name="Fixture",
                scopes={"read": "fixture", "write": "fixture"},
            )

            def fixture(
                _: str = Security(
                    oauth, scopes=["read", "write"] if after else ["read"]
                ),
            ) -> dict[str, bool]:
                return {"fixture": True}

            app.add_api_route(
                "/fixture",
                fixture,
                methods=["GET"],
                operation_id="new_fixture" if after else "old_fixture",
            )
            docs.append(
                save(
                    "api-after.json" if after else "api-before.json",
                    capture_openapi(app),
                )
            )
        review(
            ["openapi-ids", *docs, "--same-scope"],
            {"matched_operation_exact_operation_id_changed": 1},
        )
        review(
            ["openapi-auth", *docs, "--same-scope"],
            {"declared_auth_alternatives_narrowed_in_literal_presence_model": 1},
        )

        # Test-only cookie with a deliberately invalid modern prefix combination.
        header = SimpleCookie()
        header["__Host-fixture"] = "synthetic"
        header["__Host-fixture"]["path"] = "/sub"
        header["__Host-fixture"]["samesite"] = "None"
        header_path = save("headers.txt", (header.output() + "\r\n").encode("ascii"))
        review(
            ["cookie-headers", header_path],
            {
                "prefixed_cookie_lacks_declared_secure_flag": 1,
                "host_prefixed_cookie_lacks_explicit_root_path": 1,
                "same_site_none_without_declared_secure_flag": 1,
            },
        )

        text = io.StringIO(newline="")
        csv.writer(text).writerows([["note", "amount"], ["=1+1", -4]])
        report_path = save("export.csv", text.getvalue().encode("utf-8"))
        review(
            ["csv-literals", report_path, "--literal-column", "note"],
            {"literal_export_cell_has_formula_shaped_prefix": 1},
        )

        # Synthetic message is never sent; direct alternative CID scope is unknown.
        msg = EmailMessage()
        msg.set_content("Plain fixture")
        msg.add_alternative('<img src="cid:missing@fixture.invalid">', subtype="html")
        review(
            ["mime-message", save("fixture.eml", msg.as_bytes())],
            {"inline_reference_without_supported_related_scope": 1},
        )

        # Native workbook serialization only, never spreadsheet calculation.
        books = []
        for after in (False, True):
            book = Workbook()
            sheet = book.active
            sheet.title = "Fixture"
            sheet["A1"] = 2 if after else "=1+1"
            book.create_sheet("Second Fixture")
            if after:
                book["Second Fixture"].sheet_state = "hidden"
            buffer = io.BytesIO()
            book.save(buffer)
            books.append(
                save(
                    "workbook-after.xlsx" if after else "workbook-before.xlsx",
                    buffer.getvalue(),
                )
            )
        review(
            ["xlsx-evidence", *books, "--same-scope"],
            {
                "prior_scalar_formula_not_declared_at_matching_cell": 1,
                "workbook_declares_hidden_sheet": 1,
            },
        )

        # Synthetic in-memory DB only. Producer capture uses caller-controlled read transaction.
        with sqlite3.connect(":memory:") as db:
            db.execute("PRAGMA auto_vacuum=NONE")
            db.execute("CREATE TABLE fixture (payload BLOB)")
            db.executemany("INSERT INTO fixture VALUES (?)", [(b"x" * 4096,)] * 40)
            db.commit()
            receipts = []
            for after in (False, True):
                if after:
                    db.execute("DELETE FROM fixture WHERE rowid<35")
                    db.commit()
                db.execute("BEGIN")
                receipts.append(
                    save(
                        "db-after.json" if after else "db-before.json",
                        capture_sqlite_pages(db),
                    )
                )
                db.rollback()
            assert not db.in_transaction
        review(
            ["sqlite-pages", *receipts, "--same-scope"],
            {"allocated_page_bytes_did_not_shrink_while_nonfreelist_bytes_fell": 1},
        )

        # Native Pillow header of owned small encoded images (not image pixels in analyzer).
        images = []
        for after in (False, True):
            image = Image.new(
                "RGB" if after else "RGBA",
                (32, 16),
                (10, 20, 30) if after else (10, 20, 30, 128),
            )
            exif = Image.Exif()
            exif[274] = 6 if after else 1
            opts: dict[str, Any] = {"exif": exif}
            if not after:
                opts["icc_profile"] = ImageCms.ImageCmsProfile(
                    ImageCms.createProfile("sRGB")
                ).tobytes()
            output = io.BytesIO()
            image.save(output, format="JPEG" if after else "PNG", **opts)
            output.seek(0)
            with Image.open(output, formats=["PNG", "JPEG"]) as selected:
                receipt = capture_image_header(
                    selected, "Pillow " + importlib.metadata.version("Pillow")
                )
                images.append(
                    save("image-after.json" if after else "image-before.json", receipt)
                )
        review(
            ["image-metadata", *images, "--same-scope"],
            {
                "orientation_adjusted_dimension_order_differs_in_declared_metadata": 1,
                "recorded_alpha_or_transparency_declaration_changed": 1,
            },
        )

        # Native flat synthetic forms. Pypdf does not activate fields or render documents.
        forms = []
        for after in (False, True):
            buffer = io.BytesIO()
            doc = canvas.Canvas(buffer, pagesize=(300, 300), invariant=True)
            doc.acroForm.textfield(
                name="FixtureText",
                tooltip="Synthetic",
                x=20,
                y=230,
                width=100,
                height=25,
                fieldFlags="required" if after else "",
            )
            doc.showPage()
            doc.save()
            buffer.seek(0)
            receipt = capture_pdf_fields(
                PdfReader(buffer, strict=True),
                "Pypdf " + importlib.metadata.version("pypdf"),
            )
            forms.append(
                save("form-after.json" if after else "form-before.json", receipt)
            )
        review(
            ["pdf-forms", *forms, "--same-scope"],
            {"matched_form_field_required_declaration_changed": 1},
        )

        # Capture actual footer-derived metadata from our own Parquet bytes.
        receipts = []
        table = pa.table(
            {
                "metric": pa.array(list(range(12)), type=pa.int64()),
                "label": ["synthetic"] * 12,
            }
        )
        for after in (False, True):
            output = pa.BufferOutputStream()
            pq.write_table(
                table,
                output,
                row_group_size=3 if after else 4,
                compression="zstd" if after else "NONE",
                write_statistics=True,
            )
            pf = pq.ParquetFile(pa.BufferReader(output.getvalue()))
            try:
                receipt = capture_parquet_metadata(
                    pf, pa, {"metric"}, "PyArrow " + pa.__version__
                )
            finally:
                pf.close()
            receipts.append(
                save("parquet-after.json" if after else "parquet-before.json", receipt)
            )
        review(
            [
                "parquet-metadata",
                *receipts,
                "--same-scope",
                "--range-column",
                "metric",
                "--lower",
                "5",
                "--upper",
                "6",
            ],
            {
                "recorded_row_group_integer_statistics_outside_nonnull_range": 2,
                "recorded_column_chunk_codec_set_changed": 2,
            },
        )

        # Explicit unsupported capture cases, not invented metadata.
        with sqlite3.connect(":memory:") as db:
            try:
                capture_sqlite_pages(db)
            except ValueError:
                pass
            else:
                raise AssertionError("unattested connection transaction accepted")
        try:
            capture_image_header(Image.new("RGB", (4, 4)), "Pillow fixture")
        except ValueError:
            pass
        else:
            raise AssertionError("unencoded image header accepted")
        output = pa.BufferOutputStream()
        pq.write_table(pa.table({"nested": pa.array([[1, 2]])}), output)
        pf = pq.ParquetFile(pa.BufferReader(output.getvalue()))
        try:
            try:
                capture_parquet_metadata(pf, pa, set(), "PyArrow fixture")
            except ValueError:
                pass
            else:
                raise AssertionError("unsupported nested schema accepted")
        finally:
            pf.close()
        print(
            f"Verified {tested} actual source routes and 3 unsupported capture controls; synthetic fixtures only."
        )
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("This verifier accepts no user artifact paths or arguments.")
    raise SystemExit(main())
