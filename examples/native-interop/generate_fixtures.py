"""Regenerate the deliberately synthetic saved examples using local producers.

Development-only script; the analyzers never run this or import these packages.
It creates no network listener, real session, mail delivery, or database file.
"""
from __future__ import annotations

import csv
from email.message import EmailMessage
from email.policy import SMTP
from http.cookies import SimpleCookie
import importlib.metadata
import io
import json
from pathlib import Path
import sqlite3
import sys
import warnings

from fastapi import FastAPI
from openpyxl import Workbook
from openpyxl.packaging.relationship import Relationship
from openpyxl.workbook.external_link.external import ExternalBook, ExternalLink, ExternalSheetNames
from PIL import Image
import xlsxwriter

DIR = Path(__file__).parent


def save_json(name: str, data: object) -> None:
    (DIR / name).write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def openapi(candidate: bool) -> dict:
    app = FastAPI(title="Synthetic API", version="1")

    def a() -> dict[str, int]:
        return {"value": 1}

    def b() -> dict[str, int]:
        return {"value": 2}

    app.add_api_route("/fixture/a", a, methods=["GET"], operation_id="read_b" if candidate else "read_a")
    app.add_api_route("/fixture/b", b, methods=["GET"], operation_id="read_b")
    # Deliberate duplicate in the adverse fixture; no server is started.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        return app.openapi()


save_json("openapi-before.json", openapi(False))
save_json("openapi-after.json", openapi(True))

good = SimpleCookie()
good["__Host-fixture"] = "synthetic"
good["__Host-fixture"]["secure"] = True
good["__Host-fixture"]["path"] = "/"
good["__Host-fixture"]["samesite"] = "None"
bad = SimpleCookie()
bad["__Host-bad-fixture"] = "synthetic"
bad["__Host-bad-fixture"]["path"] = "/sub"
bad["__Host-bad-fixture"]["domain"] = "fixture.invalid"
bad["__Host-bad-fixture"]["samesite"] = "None"
(DIR / "headers-good.txt").write_bytes((good.output() + "\r\n").encode("ascii"))
(DIR / "headers-review.txt").write_bytes((bad.output() + "\r\n").encode("ascii"))

for name, bad_value in (("literal-good.csv", "ordinary note"), ("literal-review.csv", "=1+1")):
    with (DIR / name).open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["note", "amount"])
        writer.writerow([bad_value, "-4"])
        writer.writerow(["another note", "8"])

png = io.BytesIO()
Image.new("RGB", (2, 2), (20, 40, 60)).save(png, format="PNG")
for name, good_message in (("message-good.eml", True), ("message-review.eml", False)):
    message = EmailMessage(policy=SMTP)
    message["From"] = "fixture-sender@example.invalid"
    message["To"] = "fixture-recipient@example.invalid"
    message["Subject"] = "Synthetic fixture"
    html = '<html><body><img src="cid:fixture-image@example.invalid"></body></html>'
    if good_message:
        message.set_content("Text alternative")
        message.add_alternative(html, subtype="html")
        root = message.get_payload()[-1]
    else:
        message.set_content(html, subtype="html")
        root = message
    root.add_related(png.getvalue(), maintype="image", subtype="png",
                     cid="<fixture-image@example.invalid>" if good_message else "<different-fixture@example.invalid>")
    (DIR / name).write_bytes(message.as_bytes())

for name, after in (("workbook-before.xlsx", False), ("workbook-after.xlsx", True)):
    book = Workbook()
    sheet = book.active
    sheet.title = "Fixture"
    sheet["A1"] = 2 if after else "=1+1"
    sheet["A2"] = "=2*3" if after else "=2+3"
    sheet["B1"] = "=1+4"
    second = book.create_sheet("Fixture Secondary")
    second["A1"] = "Synthetic export data"
    if after:
        second.sheet_state = "hidden"
        # Native openpyxl relationship serializer; the target is a nonexisting
        # synthetic external reference. Nothing resolves or opens that target.
        external_book = ExternalBook(sheetNames=ExternalSheetNames(sheetName=["Fixture External"]), id="rId1")
        link = ExternalLink(externalBook=external_book)
        link.file_link = Relationship(type="externalLinkPath", Target="file:///not-present-fixture.xlsx", TargetMode="External", Id="rId1")
        book._external_links.append(link)
    book.save(DIR / name)

# Native XlsxWriter generates explicit cached results; no spreadsheet calculation.
for name, cached_error in (("workbook-cache-good.xlsx", False), ("workbook-cache.xlsx", True)):
    with xlsxwriter.Workbook(str(DIR / name)) as wb:
        sheet2 = wb.add_worksheet("Fixture")
        sheet2.write_formula("A1", "=1+1", None, 2)
        sheet2.write_formula("A2", "=1/0" if cached_error else "=1+2", None, "#DIV/0!" if cached_error else 3)
        second2 = wb.add_worksheet("Fixture Secondary")
        second2.write_string("A1", "Synthetic export data")

# Native array formula follower ambiguity: preserve an unrelated ordinary
# sheet comparison while declining individual scalar loss inside array scope.
for name, array in (("workbook-array-before.xlsx", False), ("workbook-array-after.xlsx", True)):
    with xlsxwriter.Workbook(str(DIR / name)) as wb:
        ws = wb.add_worksheet("Fixture")
        if array:
            ws.write_array_formula("A1:A3", "{=ROW(A1:A3)}", None, 1)
        else:
            for row in range(3):
                ws.write_formula(row, 0, "=ROW()", None, row+1)
        ordinary = wb.add_worksheet("Separate Fixture")
        if array:
            ordinary.write_number("A1", 1)
        else:
            ordinary.write_formula("A1", "=1", None, 1)

with sqlite3.connect(":memory:") as db:
    db.execute("PRAGMA auto_vacuum=NONE")
    db.execute("CREATE TABLE fixture (row_id INTEGER PRIMARY KEY, payload BLOB)")
    db.executemany("INSERT INTO fixture VALUES (?, ?)", [(i, b"x" * 4096) for i in range(80)])
    db.commit()

    def pages(name: str) -> None:
        result = {"schema": "sqlite-page-allocation-v1", "database": "main", "sqlite_version": sqlite3.sqlite_version}
        for field in ("page_size", "page_count", "freelist_count", "auto_vacuum"):
            result[field] = db.execute("PRAGMA main." + field).fetchone()[0]
        save_json(name, result)

    pages("sqlite-before.json")
    db.execute("DELETE FROM fixture WHERE row_id < 70")
    db.commit()
    pages("sqlite-after.json")

save_json("producers.json", {"python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version,
                             **{p: importlib.metadata.version(p) for p in ("fastapi", "openpyxl", "XlsxWriter", "Pillow")}})
