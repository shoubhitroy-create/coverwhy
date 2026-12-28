"""Small exact-field contracts for the native supply evidence readers."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from coverwhy_evidence_io import read_selected_bytes
from coverwhy_workspace.safeio import printable  # type: ignore[import-untyped]

MAX_TEXT_BYTES = 4 * 1024 * 1024
MAX_ROWS = 20_000
MAX_NAME = 4096
SHA256 = re.compile(r"[0-9a-fA-F]{64}\Z")


class EvidenceError(ValueError):
    """Malformed, ambiguous or unsupported selected evidence."""


def text(data: bytes) -> str:
    if len(data) > MAX_TEXT_BYTES:
        raise EvidenceError("text limit")
    try:
        return data.decode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise EvidenceError("unsupported text encoding") from exc


def read(path: Path) -> bytes:
    return read_selected_bytes(path, MAX_TEXT_BYTES)


def scalar(value: str) -> str:
    if not value or len(value) > MAX_NAME or not printable(value):
        raise EvidenceError("unsupported identity text")
    return value


def relative_name(name: str) -> str:
    # These are opaque logical evidence labels, never paths opened by the analyzer.
    if (
        "\\" in name
        or ":" in name
        or name.startswith("/")
        or name.endswith("/")
        or any(part in ("", ".", "..") for part in name.split("/"))
    ):
        raise EvidenceError("ambiguous logical path")
    return scalar(name)


def bounded_lines(value: str) -> list[str]:
    value = value.replace("\r\n", "\n")
    if "\r" in value:
        raise EvidenceError("unsupported newline")
    lines = value.split("\n")
    if lines and not lines[-1]:
        lines.pop()
    if len(lines) > MAX_ROWS:
        raise EvidenceError("row limit")
    return lines


class Report:
    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.counts: dict[str, int] = {}
        self.findings: list[dict[str, Any]] = []
        self.unknown = 0
        self.omitted = 0

    def add(self, code: str, *slots: int, uncertain: bool = False) -> None:
        self.counts[code] = self.counts.get(code, 0) + 1
        self.unknown += int(uncertain)
        if len(self.findings) < 2000:
            self.findings.append(
                {"code": code, "slots": list(slots), "uncertain": uncertain}
            )
        else:
            self.omitted += 1

    def result(self) -> dict[str, Any]:
        return {
            "schema": "coverwhy-native-supply-evidence-v1",
            "mode": self.mode,
            "counts": dict(sorted(self.counts.items())),
            "findings": self.findings,
            "inconclusive_records": self.unknown,
            "omitted_details": self.omitted,
            "advisory_only": True,
            "scope_proven": False,
            "no_findings_is_not_a_pass": True,
            "no_implicit_paths_or_execution": True,
        }
