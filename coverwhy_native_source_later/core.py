"""Shared exact evidence limits and private output for selected receipts."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

MAX_NATIVE = 4 * 1024 * 1024
MAX_SOURCE = 512 * 1024
MAX_ROWS = 40_000
MAX_DETAILS = 150
MAX_SAFE_JSON_INTEGER = (1 << 53) - 1
OID = re.compile(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})")
IDENT = re.compile(rb"[A-Za-z_][A-Za-z0-9_]*")
DOTTED = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")

class InputError(ValueError):
    """Fixed public error without evidence text."""

def need(ok: Any) -> None:
    if not ok:
        raise InputError("Unsupported or malformed selected evidence.")

def number(raw: bytes, maximum: int = 10**12, zero: bool = True) -> int:
    need(re.fullmatch(rb"(?:0|[1-9][0-9]{0,12})",raw) is not None)
    value=int(raw);need(value <= maximum and (zero or value > 0));return value

def lf(data: bytes) -> list[bytes]:
    need(len(data)<=MAX_NATIVE and b"\0" not in data)
    if not data:return []
    need(data.endswith(b"\n"))
    rows=data[:-1].split(b"\n")
    need(len(rows)<=MAX_ROWS and all(len(row)<=32768 for row in rows))
    return rows

def nul(data: bytes) -> list[bytes]:
    need(len(data)<=MAX_NATIVE)
    if not data:return []
    need(data.endswith(b"\0"))
    rows=data[:-1].split(b"\0")
    need(len(rows)<=MAX_ROWS and all(len(row)<=32768 for row in rows))
    return rows

def path_token(p: bytes) -> bytes:
    # Metadata only; never used to locate or open a file.
    need(p and len(p)<=8192 and not p.startswith(b"/") and b"\\" not in p
         and all(x not in (b"",b".",b"..") for x in p.split(b"/")))
    return p

def lossless_json(value: Any) -> Any:
    """Preserve aggregate integers beyond the exactly interoperable JSON range."""
    if type(value) is int and abs(value) > MAX_SAFE_JSON_INTEGER:
        return str(value)
    if isinstance(value, dict):
        return {key: lossless_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [lossless_json(item) for item in value]
    return value

@dataclass
class Report:
    workflow: str
    scope: bool
    limit: str
    counts: dict[str, Any] = field(default_factory=dict)
    details: list[dict[str,Any]] = field(default_factory=list)
    review: int = 0
    unknown: int = 0
    omitted: int = 0
    def add(self, code: str, *, review: bool=False, unknown: bool=False, **facts: Any) -> None:
        self.review += int(review);self.unknown += int(unknown)
        if len(self.details)<MAX_DETAILS:self.details.append({"code":code,**facts})
        else:self.omitted+=1
    def finish(self)->dict[str,Any]:
        return {"schema":"coverwhy-native-source-later-v1","workflow":self.workflow,"scope_attested":self.scope,
                "scope_verified":False,"advisory_only":True,
                "status":"limited_evidence" if self.unknown or not self.scope else "review_observations" if self.review else "observations_only",
                "counts":lossless_json(self.counts),"review_observations":self.review,"uncertainty_observations":self.unknown,
                "details":lossless_json(self.details),"omitted_details":self.omitted,
                "limits":[self.limit,"Only selected local evidence; no target execution, Git operation, compiler invocation, networking, repository discovery, or actual gate.",
                          "Raw identifiers, paths, source, symbols, values and producer messages are withheld; anonymous positions and counts may still be private.",
                          "Caller attestation does not establish actual provenance, scope, compatibility or cause.",
                          "Integers beyond the exactly interoperable JSON integer range are decimal strings."]}
