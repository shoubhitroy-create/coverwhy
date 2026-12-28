"""Review literal-text CSV export cells for formula-shaped prefixes."""
from __future__ import annotations

import csv
import io
from typing import Any

from .common import EvidenceError, Report, identity, text


def analyze(raw: bytes, columns: list[str]) -> dict[str, Any]:
    if not columns or len(columns) > 256 or len(set(columns)) != len(columns):
        raise EvidenceError("select distinct literal columns")
    for column in columns:
        identity(column)
    data = text(raw)
    if "\0" in data:
        raise EvidenceError("unsupported CSV NUL")
    reader = csv.reader(io.StringIO(data, newline=""), strict=True)
    try:
        headers = next(reader)
    except StopIteration:
        raise EvidenceError("missing header") from None
    if not headers or len(headers) > 256 or len(set(headers)) != len(headers):
        raise EvidenceError("ambiguous CSV header")
    for header in headers:
        identity(header)
    if not set(columns) <= set(headers):
        raise EvidenceError("selected literal column absent")
    indexes = [(headers.index(key), slot) for slot, key in enumerate(columns, 1)]
    r = Report("csv-literals")
    rows = 0
    for row in reader:
        rows += 1
        if rows * len(headers) > 100_000 or len(row) != len(headers) or any(len(cell) > 32768 for cell in row):
            raise EvidenceError("invalid or oversized CSV record")
        for index, slot in indexes:
            value = row[index]
            trimmed = value.lstrip(" \t\r\n")
            # These are only review candidates. Spreadsheet text interpretation
            # depends on producer, importer, locale and explicit cell typing.
            if trimmed.startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
                r.add("literal_export_cell_has_formula_shaped_prefix", rows, slot)
            elif value.startswith(("\t", "\r", "\n")):
                r.add("literal_export_cell_has_leading_control_whitespace", rows, slot, uncertain=True)
    return r.result(data_rows=rows, literal_columns=len(indexes), spreadsheet_execution_verified=False)
