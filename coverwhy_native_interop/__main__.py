"""Private advisory comparisons of explicitly saved native data/API artifacts."""

from __future__ import annotations

import csv
from decimal import DecimalException
from email.errors import MessageError
import json
from pathlib import Path
import sys
from typing import Any
import xml.etree.ElementTree as ET

from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout
from coverwhy_package_artifacts import ArtifactInputError

from . import (
    cookie_headers,
    csv_literals,
    mime_message,
    openapi_ids,
    sqlite_pages,
    xlsx_evidence,
    openapi_auth,
    image_metadata,
    pdf_forms,
    parquet_metadata,
)
from .common import EvidenceError, read


def analyze(args: Any) -> dict[str, Any]:
    if args.command == "openapi-ids":
        return openapi_ids.analyze(
            read(args.before), read(args.candidate), args.same_scope
        )
    if args.command == "cookie-headers":
        return cookie_headers.analyze(read(args.input))
    if args.command == "csv-literals":
        return csv_literals.analyze(read(args.input), args.literal_column)
    if args.command == "mime-message":
        return mime_message.analyze(read(args.input, mime_message.MAX_MESSAGE))
    if args.command == "xlsx-evidence":
        return xlsx_evidence.analyze(
            read(args.before, xlsx_evidence.MAX_ARCHIVE),
            read(args.candidate, xlsx_evidence.MAX_ARCHIVE),
            args.same_scope,
        )
    if args.command == "sqlite-pages":
        return sqlite_pages.analyze(
            read(args.before), read(args.candidate), args.same_scope
        )
    if args.command == "openapi-auth":
        return openapi_auth.analyze(
            read(args.before), read(args.candidate), args.same_scope
        )
    if args.command == "image-metadata":
        return image_metadata.analyze(
            read(args.before), read(args.candidate), args.same_scope
        )
    if args.command == "pdf-forms":
        return pdf_forms.analyze(
            read(args.before), read(args.candidate), args.same_scope
        )
    if args.command == "parquet-metadata":
        return parquet_metadata.analyze(
            read(args.before),
            read(args.candidate),
            args.same_scope,
            args.range_column,
            args.lower,
            args.upper,
        )
    raise EvidenceError("unknown native route")


def main(argv: list[str] | None = None) -> int:
    parser = EvidenceArgumentParser(
        prog="python -m coverwhy_native_interop", description=__doc__
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        (
            "openapi-ids",
            "Review explicit inline operation IDs and matching path/method drift.",
        ),
        (
            "xlsx-evidence",
            "Inspect selected XLSX formula/cache/visibility/link declarations.",
        ),
        (
            "sqlite-pages",
            "Compare explicit main-database SQLite page allocation receipts.",
        ),
        (
            "openapi-auth",
            "Compare literal declared authentication alternative requirements.",
        ),
        ("image-metadata", "Compare explicit saved image header metadata."),
        ("pdf-forms", "Compare explicit saved PDF AcroForm declaration receipts."),
        ("parquet-metadata", "Compare explicit saved flat Parquet chunk metadata."),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("before", type=Path)
        p.add_argument("candidate", type=Path)
        p.add_argument(
            "--same-scope",
            action="store_true",
            help="Attest comparable exact selected evidence scope",
        )
        if name == "parquet-metadata":
            p.add_argument("--range-column")
            p.add_argument("--lower")
            p.add_argument("--upper")
        p.add_argument("--json", action="store_true")
    for name, help_text in (
        (
            "cookie-headers",
            "Review non-secret synthetic Set-Cookie header declarations.",
        ),
        ("csv-literals", "Review declared literal-text cells in selected CSV exports."),
        (
            "mime-message",
            "Review a saved generated non-secret MIME message, no rendering.",
        ),
    ):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("input", type=Path)
        if name == "csv-literals":
            p.add_argument("--literal-column", action="append", required=True)
        p.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = analyze(args)
    except (
        EvidenceError,
        EvidenceIOError,
        ArtifactInputError,
        OSError,
        ValueError,
        TypeError,
        RecursionError,
        DecimalException,
        MessageError,
        csv.Error,
        ET.ParseError,
    ):
        try:
            sys.stderr.write(
                "Invalid, unsupported or unavailable native interoperability evidence.\n"
            )
            sys.stderr.flush()
        except (OSError, ValueError, UnicodeError):
            pass
        return 2
    if args.json:
        output = json.dumps(report, ensure_ascii=True, sort_keys=True)
    else:
        output = "\n".join(
            [
                "Advisory selected evidence only; no findings is not a pass.",
                *[f"{key}: {val}" for key, val in report["counts"].items()],
                f"Inconclusive records: {report['inconclusive_records']}",
            ]
        )
    return emit_stdout(output)


if __name__ == "__main__":
    raise SystemExit(main())
