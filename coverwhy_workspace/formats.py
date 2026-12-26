"""Recognize report bytes without opening report paths or guessing from suffixes."""

from __future__ import annotations

import io
import re
from xml.parsers import expat

import cobertura
import coverwhy
import lcov
import testhealth


def _xml(data: bytes) -> tuple[str, str, str]:
    # The coverage parser checks the root before accepting any records. This
    # also handles producers that write the bare external Cobertura DOCTYPE.
    try:
        profile = cobertura.parse_cobertura(data)
    except ValueError:
        pass
    else:
        if profile.incomplete:
            raise ValueError("incomplete line records")
        return "cobertura", "lines", ""

    # v0.7.1 exposes the public JUnit API only for paths. Use the strict
    # reader behind coverwhy-tests directly to avoid reopening a checked file.
    reader = testhealth._Reader(file_root=None, strict_totals=True)
    try:
        reader.parser.XmlDeclHandler = _check_encoding
        for start in range(0, len(data), 65536):
            end = min(len(data), start + 65536)
            reader.parser.Parse(data[start:end], end == len(data))
            if end - reader.parser.CurrentByteIndex > 256 * 1024:
                raise ValueError("oversized XML token")
        if not reader.cases:
            raise ValueError("no test records")
    finally:
        # Break the callback cycle even on a truncated or rejected document.
        del reader.parser
    return "junit", "tests", ""


def _check_encoding(_version, encoding, _standalone):
    if encoding and encoding.lower() not in (
        "utf-8",
        "utf-16",
        "utf-16le",
        "utf-16be",
        "us-ascii",
        "iso-8859-1",
        "windows-1252",
    ):
        raise ValueError("unsupported XML encoding")


def _identify(data: bytes) -> tuple[str, str, str]:
    if not data or len(data) > coverwhy.MAX_REPORT_BYTES:
        raise ValueError("invalid size")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")) or data.lstrip(
        b"\xef\xbb\xbf \r\n\t"
    ).startswith(b"<"):
        return _xml(data)

    text = data.decode("utf-8-sig")
    if text.lstrip().startswith("{"):
        # Bound allocations and decimal conversions even on earlier Python
        # versions. This conservative budget includes punctuation in strings.
        if text.count(",") + text.count("{") + text.count("[") > 500_000 or re.search(
            r"\d{256}", text
        ):
            raise ValueError("JSON discovery budget exceeded")
        coverwhy.parse_coverage_py_json(text)
        return "coverage-py", "lines", ""

    # Universal newlines mirror the existing CLI. A header alone is not
    # enough to classify a report, so validate the body before returning.
    stream = io.StringIO(text, newline=None)
    header = stream.readline().strip()
    if header in ("mode: count", "mode: set", "mode: atomic"):
        if re.search(r"[0-9]{256}", text):
            raise ValueError("oversized number")
        stream.seek(0)
        coverwhy.parse_go(stream)
        return "go", "statements", header.split()[-1]

    stream.seek(0)
    first = next(
        (line for line in stream if line.strip() and not line.startswith("#")), ""
    )
    if not first.startswith(("TN:", "SF:")):
        raise ValueError("unknown report")
    if lcov.parse_lcov(stream.getvalue()).incomplete:
        raise ValueError("incomplete line records")
    return "lcov", "lines", ""


def identify(data: bytes) -> tuple[str, str, str]:
    """Return (format, unit, Go mode or empty string), never report contents.

    No paths or parser diagnostics are returned. A recognized report is not
    proof of a complete run, stable file identities, or comparable scope.
    """
    try:
        return _identify(data)
    except (ValueError, LookupError, OverflowError, RecursionError, expat.ExpatError):
        # Parser exceptions can contain embedded paths, test names or secrets.
        raise ValueError("unsupported, incomplete or invalid report") from None
