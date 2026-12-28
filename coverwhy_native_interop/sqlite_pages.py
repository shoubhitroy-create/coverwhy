"""Compare native SQLite PRAGMA page-allocation measurements saved by the user."""
from __future__ import annotations

from typing import Any

from .common import EvidenceError, Report, identity, json_object


def parse(raw: bytes) -> tuple[int, int, int, int]:
    obj = json_object(raw)
    if set(obj) != {"schema", "database", "sqlite_version", "page_size", "page_count", "freelist_count", "auto_vacuum"}:
        raise EvidenceError("unsupported page evidence shape")
    if obj["schema"] != "sqlite-page-allocation-v1" or obj["database"] != "main":
        raise EvidenceError("only explicit main database receipts")
    identity(obj["sqlite_version"], 64)
    size, count, free, auto = (obj[k] for k in ("page_size", "page_count", "freelist_count", "auto_vacuum"))
    if any(type(v) is not int for v in (size, count, free, auto)):
        raise EvidenceError("invalid page counts")
    if size not in (512, 1024, 2048, 4096, 8192, 16384, 32768, 65536) or not 0 <= free <= count <= 4294967294 or auto not in (0, 1, 2):
        raise EvidenceError("unsupported page geometry")
    return size, count, free, auto


def analyze(old_raw: bytes, new_raw: bytes, same: bool) -> dict[str, Any]:
    old, new = parse(old_raw), parse(new_raw)
    a, b = old[0] * old[1], new[0] * new[1]
    fa, fb = old[0] * old[2], new[0] * new[2]
    r = Report("sqlite-pages")
    if not same:
        r.add("database_page_comparison_scope_unattested", 1, 2, uncertain=True)
    else:
        if a != b:
            r.add("recorded_database_allocated_page_bytes_changed", 1, 2)
        if fa != fb:
            r.add("recorded_freelist_page_bytes_changed", 1, 2)
        if b >= a and fb > fa and b - fb < a - fa:
            r.add("allocated_page_bytes_did_not_shrink_while_nonfreelist_bytes_fell", 1, 2)
        if old[0] != new[0] or old[3] != new[3]:
            r.add("database_page_size_or_auto_vacuum_declaration_changed", 1, 2)
    return r.result(page_size=[old[0], new[0]], page_count=[old[1], new[1]],
                    freelist_count=[old[2], new[2]], allocated_page_bytes=[a, b],
                    freelist_page_bytes=[fa, fb], scope_attested_by_caller=same,
                    delta_allocated_page_bytes=b-a if same else None,
                    delta_freelist_page_bytes=fb-fa if same else None,
                    filesystem_size_or_reclamation_verified=False)
