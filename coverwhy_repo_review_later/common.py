"""Small bounded, private advisory evidence projection."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

MAX_BYTES = 2 * 1024 * 1024
MAX_SOURCE_BYTES = 512 * 1024
MAX_RECORDS = 20_000
MAX_ROWS = 150
OID = re.compile(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})")
ABBREV = re.compile(rb"[0-9a-f]{4,64}")

class InputError(ValueError):
    """Fixed error; never carries input material."""

def need(condition: bool) -> None:
    if not condition:
        raise InputError("Unsupported or malformed selected repository evidence.")

def integer(value: bytes, *, positive: bool = False) -> int:
    need(bool(re.fullmatch(rb"(?:0|[1-9][0-9]{0,11})", value)))
    n = int(value)
    need(not positive or n > 0)
    return n

def lines(data: bytes) -> list[bytes]:
    need(len(data) <= MAX_BYTES and b"\x00" not in data)
    if not data:
        return []
    need(data.endswith(b"\n"))
    rows = data[:-1].split(b"\n")
    need(len(rows) <= MAX_RECORDS and all(len(x) <= 32_768 for x in rows))
    return rows

def nul_records(data: bytes) -> list[bytes]:
    need(len(data) <= MAX_BYTES)
    if not data:
        return []
    need(data.endswith(b"\x00"))
    records = data[:-1].split(b"\x00")
    need(len(records) <= MAX_RECORDS * 3 and all(len(x) <= 32_768 for x in records))
    return records

def path_label(value: bytes) -> bytes:
    # Private repository-relative evidence token only; never a filesystem path.
    need(bool(value) and len(value) <= 8192 and not value.startswith(b"/")
         and b"\x00" not in value and b"\\" not in value
         and all(part not in (b"", b".", b"..") for part in value.split(b"/")))
    return value

def oid_width(values: set[bytes]) -> None:
    need(len({len(x) for x in values}) <= 1)

@dataclass
class Report:
    workflow: str
    scope: bool
    limit: str
    counts: dict[str, int] = field(default_factory=dict)
    rows: list[dict[str, Any]] = field(default_factory=list)
    review: int = 0
    unknown: int = 0
    omitted: int = 0

    def detail(self, kind: str, *, review: bool = False, unknown: bool = False, **facts: Any) -> None:
        self.review += int(review)
        self.unknown += int(unknown)
        if len(self.rows) < MAX_ROWS:
            self.rows.append({"kind": kind, **facts})
        else:
            self.omitted += 1

    def finish(self) -> dict[str, Any]:
        status = ("limited_evidence" if self.unknown or not self.scope
                  else "review_observations" if self.review else "observations_only")
        return {
            "schema": "coverwhy-repo-review-later-v1",
            "workflow": self.workflow,
            "scope_attested_by_user": self.scope,
            "scope_verified": False,
            "advisory_only": True,
            "status": status,
            "counts": self.counts,
            "review_observations": self.review,
            "uncertainty_observations": self.unknown,
            "details": self.rows,
            "omitted_details": self.omitted,
            "limits": [
                self.limit,
                "Only caller-selected evidence was analyzed. The analyzer did not run Git, a project, or a network command.",
                "Names, object IDs, commit messages, paths, source text and raw producer messages are withheld. Anonymous row locations and counts may still be private.",
                "No observation is proof of cause, correctness, security, actual authorization or compatibility. No CI gate is implied.",
            ],
        }
