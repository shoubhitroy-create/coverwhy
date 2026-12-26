"""Offline diagnostic for two explicitly saved HAR 1.2 HTTP(S) captures.

No request execution, replay, DNS, browser launch, extraction or repository scan.
Private URLs, queries, headers, cookies, body contents, page IDs, hosts and IPs
are never rendered. Matching is conservative and advisory.
"""
from __future__ import annotations

import argparse
from collections import Counter
import contextlib
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
import errno
import json
import os
import re
import stat
import sys
from typing import Any, NoReturn, Optional
from urllib.parse import urlsplit

MAX_BYTES = 16 * 1024 * 1024
MAX_ENTRIES = 20_000
MAX_URL = 8192
MAX_SAFE = (1 << 53) - 1
MAX_TIME_MS = Decimal("31622400000")
TOP = 30
PHASES = ("blocked", "dns", "connect", "send", "wait", "receive", "ssl")
ADDITIVE_PHASES = PHASES[:-1]
BYTE_FIELDS = ("request_headers", "request_body", "response_headers", "response_body",
               "response_content", "response_transfer_extension")
_METHOD = re.compile(r"[!#$%&'*+.^_|`~0-9A-Za-z-]{1,32}\Z")
_STAMP = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})"
                    r"(?:\.[0-9]{1,9})?(Z|[+-][0-9]{2}:[0-9]{2})\Z")
_REDIRECTS = {301, 302, 303, 307, 308}
_CACHE_FLAGS = ("_fromDiskCache", "_fromMemoryCache", "_fromServiceWorker")
_BASIS = (
    "Only recorded HAR entries are assessed; captures can omit requests and may differ by browser, page, "
    "authentication, cache, service worker, redirects, workload or timing. Exact endpoint matching is not "
    "proof of equal request semantics, payload or causation. Methods, normalized origins and exact URL "
    "paths/queries are compared privately; duplicate requests and changed query variants are not guessed. "
    "Per-request timing phases describe saved elapsed intervals; SSL is inside connect and is not added "
    "again. Requests may overlap: summed timings are not page-load or active CPU time. "
    "HAR body, content and producer transfer-size extension fields are distinct recorded measures, "
    "not inferred wire bytes. Cache markers do not establish a cache hit or network intent. "
    "Origin counts are exact scheme/host/port identities, not registrable-domain or third-party classification. "
    "Scope attestation is the caller's declaration, not independently verified. Budgets are advisory only."
)

Origin = tuple[str, str, int]
Endpoint = tuple[str, Origin, str]


class InputError(ValueError):
    """Static safe diagnostic: never includes raw HAR data."""


@dataclass
class Entry:
    slot: int
    endpoint: Endpoint
    query: str
    status: int
    total: Optional[Decimal]
    phases: dict[str, Optional[Decimal]]
    sizes: dict[str, Optional[int]]
    compression: Optional[int]
    cache: tuple[Optional[bool], ...]
    before_cache_meta: bool
    after_cache_meta: bool
    redirect_target_recorded: bool
    request_body_present: Optional[bool]


@dataclass
class Capture:
    entries: list[Entry]
    page_count: Optional[int]
    referenced_pages: int
    orphan_page_refs: int
    issues: dict[str, int]


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, val in pairs:
        if key in result:
            raise InputError("Duplicate JSON object key.")
        result[key] = val
    return result


def _integer(value: str) -> int:
    if len(value) > 20:
        raise InputError("JSON integer exceeds supported length.")
    return int(value)


def _decimal(value: str) -> Decimal:
    if len(value) > 64:
        raise InputError("JSON numeric literal exceeds supported length.")
    try:
        n = Decimal(value)
    except InvalidOperation:
        raise InputError("Invalid JSON number.") from None
    if not n.is_finite() or abs(n.adjusted()) > 50:
        raise InputError("JSON numeric literal exceeds supported range.")
    return n


def _bad_constant(_value: str) -> NoReturn:
    raise InputError("Non-finite JSON number.")


def parse_json(raw: bytes) -> Any:
    if len(raw) > MAX_BYTES:
        raise InputError("HAR input exceeds 16 MiB.")
    # Guard nesting before CPython's parser; bound memory independent of runtime.
    quoted = escaped = False
    depth = tokens = 0
    for byte in raw:
        if quoted:
            if escaped:
                escaped = False
            elif byte == 92:
                escaped = True
            elif byte == 34:
                quoted = False
        elif byte == 34:
            quoted = True
        elif byte in (91, 123):
            depth += 1
            tokens += 1
            if depth > 64:
                raise InputError("HAR JSON exceeds 64 nesting levels.")
        elif byte in (93, 125):
            depth -= 1
            tokens += 1
            if depth < 0:
                raise InputError("Invalid JSON structure.")
        elif byte in (44, 58):
            tokens += 1
        if tokens > 2_000_000:
            raise InputError("HAR JSON exceeds two million structural elements.")
    try:
        return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_pairs, parse_int=_integer,
                          parse_float=_decimal, parse_constant=_bad_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError, OverflowError):
        raise InputError("Expected valid bounded UTF-8 HAR JSON.") from None


def read_saved(path: str) -> Any:
    try:
        if path == "-":
            raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        else:
            if not path or "://" in path or path.replace("\\", "/").startswith(("//", "/??/")):
                raise InputError("Select a local regular HAR file or '-'.")
            old = os.lstat(path)
            if not stat.S_ISREG(old.st_mode) or getattr(old, "st_file_attributes", 0) & getattr(
                stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
            ):
                raise InputError("Select a regular file, not a link or device.")
            if old.st_size > MAX_BYTES:
                raise InputError("HAR input exceeds 16 MiB.")
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            flags |= getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(path, flags), "rb") as handle:
                opened = os.fstat(handle.fileno())
                if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(old, opened):
                    raise InputError("HAR input changed while opening.")
                raw = handle.read(MAX_BYTES + 1)
                end = os.fstat(handle.fileno())
                if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (
                    end.st_size, end.st_mtime_ns, end.st_ctime_ns
                ):
                    raise InputError("HAR input changed while reading.")
    except (OSError, ValueError) as exc:
        if isinstance(exc, InputError):
            raise
        raise InputError("Cannot read selected HAR input.") from None
    return parse_json(raw)


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise InputError("Expected HAR object structure.")
    return value


def _bounded_text(value: Any, cap: int = 4096, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > cap or (not allow_empty and not value):
        raise InputError("Invalid or excessive HAR text field.")
    return value


def _timestamp(value: Any) -> None:
    m = _STAMP.fullmatch(_bounded_text(value, 40))
    if m is None:
        raise InputError("HAR timestamp must include a valid date and known UTC offset.")
    try:
        y, mo, d, h, minute, sec = (int(m[i]) for i in range(1, 7))
        date(y, mo, d)
        if h > 23 or minute > 59 or sec > 59:
            raise ValueError
        z = m[7]
        if z != "Z" and (int(z[1:3]) > 23 or int(z[4:6]) > 59 or z == "-00:00"):
            raise ValueError
    except ValueError:
        raise InputError("Invalid HAR date, time or UTC offset.") from None


def _url(value: Any) -> tuple[Origin, str, str]:
    url = _bounded_text(value, MAX_URL)
    # urllib silently strips certain controls: reject them before parsing.
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 or "\ud800" <= ch <= "\udfff" for ch in url):
        raise InputError("Invalid HTTP(S) URL representation.")
    try:
        result = urlsplit(url)
        host = result.hostname
        port = result.port
        if (result.scheme not in ("http", "https") or not host or not host.isascii()
                or result.username is not None or result.password is not None
                or "\\" in result.netloc or not re.fullmatch(r"[A-Za-z0-9._:%-]+",host)):
            raise ValueError
        if port is None:
            port = 443 if result.scheme == "https" else 80
        if not 1 <= port <= 65535:
            raise ValueError
        query_identity = "?" + result.query if "?" in url.split("#", 1)[0] else ""
        return (result.scheme, host.lower(), port), result.path or "/", query_identity
    except ValueError:
        raise InputError("Expected HTTP(S) URL with ASCII host and no embedded credentials.") from None


def parse_origin(value: str) -> Origin:
    origin, path, query = _url(value)
    if path != "/" or query or "?" in value or "#" in value:
        raise InputError("Declared first-party scope must contain only an HTTP(S) origin.")
    return origin


def _ms(value: Any) -> Optional[Decimal]:
    if value is None:
        return None
    if type(value) is int:
        if abs(value) > 10**30:
            raise InputError("HAR timing outside supported range.")
        n = Decimal(value)
    elif isinstance(value, Decimal):
        n = value
    elif type(value) is float:
        n = Decimal(str(value))
    else:
        raise InputError("Expected numeric HAR timing.")
    if not n.is_finite() or len(n.as_tuple().digits) > 40 or abs(n.adjusted()) > 50:
        raise InputError("HAR timing outside supported range.")
    if n == -1:
        return None
    if n < 0 or n > MAX_TIME_MS or (n and n < Decimal("1e-18")):
        raise InputError("HAR timing outside supported range; only -1 means unknown.")
    return n if n else Decimal(0)


def _bytes(value: Any) -> Optional[int]:
    if value is None or type(value) is int and value == -1:
        return None
    if type(value) is not int or not 0 <= value <= MAX_SAFE:
        raise InputError("HAR byte measurement must be nonnegative integer or -1 unknown.")
    return value


def _sum_bytes(values: list[int]) -> int:
    result = sum(values)
    if result > MAX_SAFE:
        raise InputError("Aggregate HAR bytes exceed supported exact JSON range.")
    return result


def _status(value: Any) -> int:
    if type(value) is not int or not (value == 0 or 100 <= value <= 599):
        raise InputError("HAR status must be HTTP 100–599 or recorded 0 for no HTTP response.")
    return value


def parse_har(obj: Any) -> Capture:
    log = _object(_object(obj).get("log"))
    if log.get("version") != "1.2":
        raise InputError("Expected HAR 1.2 log version.")
    creator = _object(log.get("creator"))
    _bounded_text(creator.get("name"), 256)
    _bounded_text(creator.get("version"), 256)
    rows = log.get("entries")
    if not isinstance(rows, list) or len(rows) > MAX_ENTRIES:
        raise InputError("HAR entries must be a bounded array of at most 20,000 requests.")
    listed_pages = log.get("pages")
    page_ids: set[str] = set()
    if listed_pages is not None:
        if not isinstance(listed_pages, list) or len(listed_pages) > MAX_ENTRIES:
            raise InputError("Invalid or oversized HAR pages array.")
        for raw_page in listed_pages:
            page = _object(raw_page)
            name = _bounded_text(page.get("id"))
            if name in page_ids:
                raise InputError("Duplicate HAR page identity.")
            page_ids.add(name)
    referenced_pages: set[str] = set()
    orphan_refs = 0
    issues: Counter[str] = Counter()
    entries = []
    for slot, raw in enumerate(rows, 1):
        row = _object(raw)
        _timestamp(row.get("startedDateTime"))
        req, res = _object(row.get("request")), _object(row.get("response"))
        timings = _object(row.get("timings"))
        cache = _object(row.get("cache"))
        content = _object(res.get("content"))
        # Shape-check optional private collections without interpreting or
        # retaining names, values, cookies, body text or queryString entries.
        for obj, keys in ((req, ("headers", "cookies", "queryString")), (res, ("headers", "cookies"))):
            for key in keys:
                if key in obj:
                    private = obj[key]
                    if not isinstance(private, list) or len(private) > 4096 or any(not isinstance(x,dict) for x in private):
                        raise InputError("Malformed or oversized private HAR metadata collection.")
        if req.get("postData") is not None and not isinstance(req["postData"],dict):
            raise InputError("Malformed HAR postData metadata.")
        method = _bounded_text(req.get("method"), 32)
        if not _METHOD.fullmatch(method):
            raise InputError("Invalid HAR HTTP method.")
        origin, path, query = _url(req.get("url"))
        status = _status(res.get("status"))
        total = _ms(row.get("time"))
        phases = {name: _ms(timings.get(name)) for name in PHASES}
        if total is None:
            issues["total_duration_unavailable"] += 1
        if any(phases[name] is None for name in ADDITIVE_PHASES):
            issues["one_or_more_additive_phases_unavailable"] += 1
        elif total is not None:
            with localcontext() as ctx:
                ctx.prec = 100
                summed = sum((v for name in ADDITIVE_PHASES if (v := phases[name]) is not None), Decimal(0))
                if abs(summed-total) > Decimal("0.1"):
                    issues["recorded_total_phase_sum_differs"] += 1
        if phases["ssl"] is not None and phases["connect"] is not None and phases["ssl"] > phases["connect"]:
            issues["ssl_phase_exceeds_recorded_connect"] += 1
        sizes = {
            "request_headers": _bytes(req.get("headersSize")), "request_body": _bytes(req.get("bodySize")),
            "response_headers": _bytes(res.get("headersSize")), "response_body": _bytes(res.get("bodySize")),
            "response_content": _bytes(content.get("size")), "response_transfer_extension": _bytes(res.get("_transferSize")),
        }
        compression = content.get("compression")
        if compression is not None and (type(compression) is not int or not -MAX_SAFE <= compression <= MAX_SAFE):
            raise InputError("HAR compression field must be a bounded integer when supplied.")
        if compression is not None and sizes["response_body"] is not None and sizes["response_content"] is not None:
            if sizes["response_content"] - sizes["response_body"] != compression:
                issues["recorded_compression_disagrees_with_sizes"] += 1
        cache_flags = []
        for field in _CACHE_FLAGS:
            value = res.get(field)
            if value is not None and type(value) is not bool:
                raise InputError("Invalid explicit HAR cache/source flag.")
            cache_flags.append(value)
        for key in ("beforeRequest", "afterRequest"):
            if cache.get(key) is not None and not isinstance(cache[key], dict):
                raise InputError("Invalid HAR cache metadata.")
        redirect = res.get("redirectURL", "")
        _bounded_text(redirect, MAX_URL, allow_empty=True)
        page_ref = row.get("pageref")
        if page_ref is not None:
            ref = _bounded_text(page_ref)
            referenced_pages.add(ref)
            if listed_pages is not None and ref not in page_ids:
                orphan_refs += 1
        # Never inspect request postData contents. Its reported presence/size
        # merely makes equivalence uncertain if evidence changes.
        if req.get("postData") is not None:
            body_present: Optional[bool] = True
        elif sizes["request_body"] is not None:
            body_present = sizes["request_body"] > 0
        else:
            body_present = None
        entries.append(Entry(slot, (method, origin, path), query, status, total, phases, sizes,
                             compression, tuple(cache_flags), cache.get("beforeRequest") is not None,
                             cache.get("afterRequest") is not None, bool(redirect), body_present))
    # Enforce exact aggregate bounds for every independent byte measurement.
    for key in BYTE_FIELDS:
        _sum_bytes([byte_value for e in entries if (byte_value := e.sizes[key]) is not None])
    if orphan_refs:
        issues["unresolved_page_refs"] = orphan_refs
    return Capture(entries, len(page_ids) if listed_pages is not None else None,
                   len(referenced_pages), orphan_refs, dict(issues))


def _dt(value: Optional[Decimal]) -> Optional[str]:
    if value is None:
        return None
    if not value:
        return "0"
    with localcontext() as ctx:
        ctx.prec = 100
        return str(value.normalize())


def _diff(a: Optional[Decimal], b: Optional[Decimal]) -> Optional[Decimal]:
    if a is None or b is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 100
        return b - a


def _is_error(status: int) -> bool:
    return 400 <= status <= 599


def _status_category(status: int) -> str:
    return "no_http_response" if status == 0 else f"http_{status // 100}xx"


def _sizes(capture: Capture) -> dict[str, Any]:
    output = {}
    for field in BYTE_FIELDS:
        values = [v for entry in capture.entries if (v := entry.sizes[field]) is not None]
        known = _sum_bytes(values)
        output[field] = {"measured_requests": len(values), "unknown_requests": len(capture.entries)-len(values),
                         "measured_subtotal_bytes": known if values else None,
                         "all_listed_requests_bytes": known if len(values)==len(capture.entries) else None}
    return output


def _origin_ids(before: Capture, after: Optional[Capture] = None) -> dict[Origin, int]:
    output: dict[Origin, int] = {}
    for capture in (before, after):
        if capture is None:
            continue
        for entry in capture.entries:
            origin = entry.endpoint[1]
            if origin not in output:
                output[origin] = len(output)+1
    return output


def _cache_counts(entries: list[Entry]) -> dict[str, Any]:
    flags = {}
    for index, label in enumerate(("disk_cache_marker", "memory_cache_marker", "service_worker_marker")):
        counter = Counter(e.cache[index] for e in entries)
        flags[label] = {"recorded_true": counter[True], "recorded_false": counter[False], "unreported": counter[None]}
    return {**flags, "before_request_metadata_recorded": sum(e.before_cache_meta for e in entries),
            "after_request_metadata_recorded": sum(e.after_cache_meta for e in entries),
            "http_304_responses": sum(e.status == 304 for e in entries)}


def summarize(capture: Capture, first_party: Optional[set[Origin]] = None,
              origin_ids: Optional[dict[Origin, int]] = None) -> dict[str, Any]:
    first_party = first_party or set()
    ids = origin_ids if origin_ids is not None else _origin_ids(capture)
    by_origin: Counter[Origin] = Counter(e.endpoint[1] for e in capture.entries)
    known_times = sum(e.total is not None for e in capture.entries)
    counts = Counter(_status_category(e.status) for e in capture.entries)
    origin_rows: list[dict[str, Any]] = [{"origin_id": ids[o], "listed_requests": count,
                    "scope": ("caller_declared_origin" if o in first_party else "other_recorded_origin")
                    if first_party else "not_classified"} for o,count in by_origin.items()]
    origin_rows.sort(key=lambda x: (-x["listed_requests"], x["origin_id"]))
    return {
        "basis": _BASIS, "listed_requests": len(capture.entries), "reported_page_count": capture.page_count,
        "referenced_page_count": capture.referenced_pages, "unresolved_page_refs": capture.orphan_page_refs,
        "issues": capture.issues, "status_classes": dict(counts),
        "http_error_count": sum(_is_error(e.status) for e in capture.entries),
        "no_http_response_count": sum(e.status == 0 for e in capture.entries),
        "redirect_status_count": sum(e.status in _REDIRECTS for e in capture.entries),
        "redirect_target_metadata_count": sum(e.redirect_target_recorded for e in capture.entries),
        "total_duration_measured_requests": known_times,
        "phases_measured_requests": {phase: sum(e.phases[phase] is not None for e in capture.entries) for phase in PHASES},
        "bytes": _sizes(capture),
        "compression_field_measured_requests": sum(e.compression is not None for e in capture.entries),
        "cache_markers": _cache_counts(capture.entries),
        "distinct_recorded_origins": len(by_origin), "caller_declared_origin_count": len(first_party),
        "other_recorded_origin_count": sum(o not in first_party for o in by_origin) if first_party else None,
        "other_recorded_request_count": sum(n for o,n in by_origin.items() if o not in first_party) if first_party else None,
        "origins": {"rows": origin_rows[:TOP], "omitted": max(0,len(origin_rows)-TOP)},
        "privacy": "Raw URLs, queries, method strings, headers, cookies, bodies, IPs and origin values omitted.",
    }


def _pair(a: Entry, b: Entry, origin_id: int) -> dict[str, Any]:
    body_change = (a.request_body_present is not None and b.request_body_present is not None
                   and a.request_body_present != b.request_body_present)
    old_body, new_body = a.sizes["request_body"], b.sizes["request_body"]
    body_change |= old_body is not None and new_body is not None and old_body != new_body
    timing_usable = not body_change and a.total is not None and b.total is not None
    total_delta = _diff(a.total, b.total)
    phase_rows = {}
    increases = []
    for phase in PHASES:
        delta = _diff(a.phases[phase], b.phases[phase])
        phase_rows[phase] = {"before_ms": _dt(a.phases[phase]), "after_ms": _dt(b.phases[phase]),
                             "observed_change_ms": _dt(delta)}
        if delta is not None and delta > 0 and phase in ADDITIVE_PHASES:
            increases.append((delta, phase))
    increases.sort(key=lambda x: (x[0].copy_negate(), x[1]))
    measured_deltas = {}
    for key in BYTE_FIELDS:
        before, after = a.sizes[key], b.sizes[key]
        measured_deltas[key] = after-before if after is not None and before is not None else None
    cache = [name for index,name in enumerate(("disk_cache_marker","memory_cache_marker","service_worker_marker"))
             if a.cache[index] != b.cache[index]]
    return {"before_slot": a.slot, "after_slot": b.slot, "origin_id": origin_id,
            "before_status": a.status, "after_status": b.status,
            "status_changed": a.status != b.status,
            "http_error_appeared": not _is_error(a.status) and _is_error(b.status),
            "http_error_disappeared": _is_error(a.status) and not _is_error(b.status),
            "no_http_response_appeared": a.status != 0 and b.status == 0,
            "no_http_response_disappeared": a.status == 0 and b.status != 0,
            "request_body_size_or_presence_changed": body_change,
            "latency_status": ("recorded_payload_scope_changed" if body_change else
                               "comparable_recorded_intervals" if timing_usable else "total_duration_unavailable"),
            "before_total_ms": _dt(a.total), "after_total_ms": _dt(b.total),
            "observed_total_change_ms": _dt(total_delta),
            "phase_changes": phase_rows,
            "largest_observed_additive_phase_increase": {"phase": increases[0][1], "change_ms": _dt(increases[0][0])}
            if increases and timing_usable else None,
            "byte_changes": measured_deltas, "cache_flag_recording_changed": cache,
            "redirect_status_changed": (a.status in _REDIRECTS) != (b.status in _REDIRECTS),
            "redirect_target_presence_changed": a.redirect_target_recorded != b.redirect_target_recorded}


def _scope(before: Capture, after: Capture, attested: bool) -> dict[str, Any]:
    problems = []
    if before.page_count is not None and after.page_count is not None and before.page_count != after.page_count:
        problems.append("recorded_page_count_changed")
    if before.referenced_pages != after.referenced_pages:
        problems.append("referenced_page_count_changed")
    if before.orphan_page_refs or after.orphan_page_refs:
        problems.append("unresolved_page_references")
    return {"status": "recorded_scope_drift" if problems else "caller_attested_comparable" if attested else "unverified",
            "caller_attested": attested, "scope_independently_verified": False, "observed_scope_issues": problems}


def _budget(value: Any, limit: Any, scope: dict[str, Any], complete: bool = True,
            measured: bool = True) -> Optional[dict[str, Any]]:
    if limit is None:
        return None
    if scope["status"] != "caller_attested_comparable":
        status = "unverified_scope"
    elif value is None or not measured:
        status = "inconclusive_measurement"
    elif value > limit:
        status = "observed_exceedance"
    elif not complete:
        status = "incomplete_matching_scope"
    else:
        status = "within_attested_listed_scope"
    return {"status": status, "observed_growth": _dt(value) if isinstance(value,Decimal) else value,
            "maximum_growth": _dt(limit) if isinstance(limit,Decimal) else limit,
            "complete_matching_scope": complete, "advisory_only": True}


def compare(before: Capture, after: Capture, *, first_party: Optional[set[Origin]] = None,
            confirm_comparable: bool = False, max_request_growth: Optional[int] = None,
            max_transfer_growth: Optional[int] = None, max_http_error_growth: Optional[int] = None,
            max_latency_growth_ms: Optional[Decimal] = None, max_external_origin_growth: Optional[int] = None
            ) -> dict[str, Any]:
    if type(confirm_comparable) is not bool:
        raise InputError("Scope attestation must be a boolean.")
    for value in (max_request_growth,max_transfer_growth,max_http_error_growth,max_external_origin_growth):
        if value is not None and (type(value) is not int or not 0 <= value <= MAX_SAFE):
            raise InputError("Budget must be a bounded nonnegative integer.")
    if max_latency_growth_ms is not None:
        max_latency_growth_ms = _ms(max_latency_growth_ms)
        if max_latency_growth_ms is None:
            raise InputError("Latency budget must be a known nonnegative duration.")
    origins = _origin_ids(before, after)
    pre,post = summarize(before,first_party,origins),summarize(after,first_party,origins)
    scope = _scope(before,after,confirm_comparable)
    left: dict[Endpoint,dict[str,list[Entry]]] = {}
    right: dict[Endpoint,dict[str,list[Entry]]] = {}
    # insertion order references the original entry arrays, not private text.
    for capture, index in ((before,left),(after,right)):
        for e in capture.entries:
            index.setdefault(e.endpoint,{}).setdefault(e.query,[]).append(e)
    endpoint_order = list(left)
    endpoint_order.extend(key for key in right if key not in left)
    pairs: list[dict[str, Any]] = []
    duplicate_groups: list[dict[str, Any]] = []
    changed_query_groups: list[dict[str, Any]] = []
    before_only: list[dict[str, Any]] = []
    after_only: list[dict[str, Any]] = []
    for endpoint in endpoint_order:
        a,b = left.get(endpoint,{}),right.get(endpoint,{})
        query_order = list(a)
        query_order.extend(key for key in b if key not in a)
        unmatched_a = []
        unmatched_b = []
        for query in query_order:
            old,new = a.get(query,[]),b.get(query,[])
            if len(old)>1 or len(new)>1:
                duplicate_groups.append({"origin_id":origins[endpoint[1]],"before_slots":[e.slot for e in old],
                                         "after_slots":[e.slot for e in new],"reason":"duplicate_exact_request_identity"})
            elif old and new:
                pairs.append(_pair(old[0],new[0],origins[endpoint[1]]))
            elif old:
                unmatched_a.append(old[0])
            else:
                unmatched_b.append(new[0])
        if unmatched_a and unmatched_b:
            changed_query_groups.append({"origin_id":origins[endpoint[1]],"before_slots":[e.slot for e in unmatched_a],
                                         "after_slots":[e.slot for e in unmatched_b],"reason":"unmatched_query_variants"})
        else:
            before_only.extend({"slot":e.slot,"origin_id":origins[e.endpoint[1]],"status":e.status} for e in unmatched_a)
            after_only.extend({"slot":e.slot,"origin_id":origins[e.endpoint[1]],"status":e.status} for e in unmatched_b)
    # Every listed request is accounted for, without pairing a duplicate.
    assert len(pairs)+sum(len(g["before_slots"]) for g in duplicate_groups+changed_query_groups)+len(before_only)==len(before.entries)
    assert len(pairs)+sum(len(g["after_slots"]) for g in duplicate_groups+changed_query_groups)+len(after_only)==len(after.entries)

    status_counts = {field: sum(row[field] for row in pairs) for field in (
        "status_changed","http_error_appeared","http_error_disappeared","no_http_response_appeared","no_http_response_disappeared")}
    latency = [r for r in pairs if r["latency_status"]=="comparable_recorded_intervals"]
    known_deltas = [Decimal(r["observed_total_change_ms"]) for r in latency]
    max_delta = max(known_deltas) if known_deltas else None
    slow = sorted((r for r in latency if Decimal(r["observed_total_change_ms"])>0),
                  key=lambda r:(Decimal(r["observed_total_change_ms"]).copy_negate(),r["before_slot"]))
    fast = sorted((r for r in latency if Decimal(r["observed_total_change_ms"])<0),
                  key=lambda r:(Decimal(r["observed_total_change_ms"]),r["before_slot"]))
    byte_drivers = {}
    for field in ("response_body","response_content","response_transfer_extension"):
        comparable = [r for r in pairs if not r["request_body_size_or_presence_changed"]
                      and r["byte_changes"][field] is not None]
        increases = sorted((r for r in comparable if r["byte_changes"][field]>0),
                           key=lambda r:(-r["byte_changes"][field],r["before_slot"]))
        decreases = sorted((r for r in comparable if r["byte_changes"][field]<0),
                           key=lambda r:(r["byte_changes"][field],r["before_slot"]))
        def compact(row: dict[str,Any], metric: str) -> dict[str,Any]:
            return {"before_slot":row["before_slot"],"after_slot":row["after_slot"],"origin_id":row["origin_id"],
                    "observed_change_bytes":row["byte_changes"][metric]}
        byte_drivers[field] = {"comparable_pairs":len(comparable),"increase_count":len(increases),
                               "decrease_count":len(decreases),"largest_increases":[compact(r, field) for r in increases[:TOP]],
                               "largest_decreases":[compact(r, field) for r in decreases[:TOP]]}
    byte_deltas = {}
    for field in BYTE_FIELDS:
        x=pre["bytes"][field]["all_listed_requests_bytes"]
        y=post["bytes"][field]["all_listed_requests_bytes"]
        byte_deltas[field] = None if x is None or y is None else y-x
    before_origin = Counter(e.endpoint[1] for e in before.entries)
    after_origin = Counter(e.endpoint[1] for e in after.entries)
    only_origins_a = [{"origin_id":origins[o],"requests":before_origin[o]} for o in before_origin if o not in after_origin]
    only_origins_b = [{"origin_id":origins[o],"requests":after_origin[o]} for o in after_origin if o not in before_origin]
    external_delta = (post["other_recorded_origin_count"]-pre["other_recorded_origin_count"]
                      if first_party else None)
    request_delta = len(after.entries)-len(before.entries)
    error_delta = post["http_error_count"]-pre["http_error_count"]
    full_latency = len(latency)==len(pairs)==len(before.entries)==len(after.entries)
    # Prioritize status changes then usable large timing deltas; detailed JSON
    # is capped while counts/accounting remain exact.
    pairs.sort(key=lambda r:(not r["status_changed"],
                             Decimal(r["observed_total_change_ms"]).copy_abs().copy_negate() if r["observed_total_change_ms"] is not None else Decimal(0),
                             r["before_slot"]))
    return {
        "basis": _BASIS, "before":pre, "after":post, "scope":scope,
        "request_count_delta":request_delta,"http_error_count_delta":error_delta,
        "no_http_response_count_delta":post["no_http_response_count"]-pre["no_http_response_count"],
        "redirect_status_count_delta":post["redirect_status_count"]-pre["redirect_status_count"],
        "matched_requests":len(pairs),"matched_status_transitions":status_counts,
        "matched_pairs":{"rows":pairs[:TOP],"omitted":max(0,len(pairs)-TOP)},
        "duplicates":{"groups":len(duplicate_groups),"rows":duplicate_groups[:TOP]},
        "changed_query_variants":{"groups":len(changed_query_groups),"rows":changed_query_groups[:TOP]},
        "only_before":{"count":len(before_only),"rows":before_only[:TOP]},
        "only_after":{"count":len(after_only),"rows":after_only[:TOP]},
        "latency":{"comparable_pairs":len(latency),"incomparable_or_unknown_pairs":len(pairs)-len(latency),
                   "largest_increases":{"count":len(slow),"rows":slow[:TOP]},
                   "largest_decreases":{"count":len(fast),"rows":fast[:TOP]},
                   "basis":"Per-request total changes with separate recorded phase deltas. A longer phase is an observation, not a causal attribution."},
        "listed_byte_deltas":byte_deltas,"matched_byte_drivers":byte_drivers,
        "origin_changes":{"only_before_count":len(only_origins_a),"only_after_count":len(only_origins_b),
                          "only_before":only_origins_a[:TOP],"only_after":only_origins_b[:TOP],
                          "other_recorded_origin_count_delta":external_delta},
        "budgets":{"request_count_growth":_budget(request_delta,max_request_growth,scope),
                   "http_error_count_growth":_budget(error_delta,max_http_error_growth,scope),
                   "recorded_transfer_extension_growth_bytes":_budget(byte_deltas["response_transfer_extension"],max_transfer_growth,scope),
                   "largest_matched_latency_growth_ms":_budget(max_delta,max_latency_growth_ms,scope,full_latency),
                   "other_recorded_origin_growth":_budget(external_delta,max_external_origin_growth,scope)},
    }


def _show(value: Any, unit: str = "") -> str:
    return "unavailable" if value is None else f"{value}{unit}"


def _render_one(report: dict[str,Any]) -> str:
    lines = [f"{report['listed_requests']} listed requests; {report['distinct_recorded_origins']} distinct origins.",
             f"Recorded HTTP errors: {report['http_error_count']}; no HTTP response: {report['no_http_response_count']}; "
             f"redirect statuses: {report['redirect_status_count']}.",
             f"Caller-declared scope: {report['caller_declared_origin_count']} origins; other recorded origins: "
             f"{_show(report['other_recorded_origin_count'])}."]
    for key in ("response_body","response_content","response_transfer_extension"):
        row = report["bytes"][key]
        lines.append(f"{key.replace('_',' ')}: {_show(row['all_listed_requests_bytes'],' B')} "
                     f"({row['measured_requests']}/{report['listed_requests']} measured).")
    if report["issues"]:
        lines.append("Evidence limitations: "+", ".join(f"{k.replace('_',' ')}={v}" for k,v in sorted(report["issues"].items())))
    lines.append(report["basis"])
    return "\n".join(lines)


def _render_comparison(report: dict[str,Any]) -> str:
    a,b=report["before"],report["after"]
    lines=[f"Requests: {a['listed_requests']} -> {b['listed_requests']} ({report['request_count_delta']:+d}); "
           f"HTTP errors {a['http_error_count']} -> {b['http_error_count']}; no HTTP response "
           f"{a['no_http_response_count']} -> {b['no_http_response_count']}.",
           f"Scope: {report['scope']['status'].replace('_',' ')}.",
           f"Matched requests: {report['matched_requests']}; duplicate groups: {report['duplicates']['groups']}; "
           f"changed query groups: {report['changed_query_variants']['groups']}; "
           f"only before/after: {report['only_before']['count']}/{report['only_after']['count']}.",
           "Matched status transitions: "+", ".join(f"{k.replace('_',' ')}={v}" for k,v in report["matched_status_transitions"].items())+"."]
    if report["scope"]["observed_scope_issues"]:
        lines.append("Scope evidence: " + ", ".join(x.replace("_"," ") for x in report["scope"]["observed_scope_issues"]))
    changed=[r for r in report["matched_pairs"]["rows"] if r["status_changed"]]
    for row in changed[:5]:
        lines.append(f"  Request {row['before_slot']} -> {row['after_slot']}, origin {row['origin_id']}: "
                     f"status {row['before_status'] or 'no HTTP response'} -> {row['after_status'] or 'no HTTP response'}.")
    lines.append(f"Comparable recorded total durations: {report['latency']['comparable_pairs']}.")
    for row in report["latency"]["largest_increases"]["rows"][:5]:
        hint=row["largest_observed_additive_phase_increase"]
        extra=f"; largest observed phase increase {hint['phase']} {hint['change_ms']} ms" if hint else ""
        lines.append(f"  Request {row['before_slot']} -> {row['after_slot']}: {row['before_total_ms']} -> "
                     f"{row['after_total_ms']} ms ({row['observed_total_change_ms']} ms observed change{extra}).")
    for row in report["latency"]["largest_decreases"]["rows"][:3]:
        lines.append(f"  Shorter request {row['before_slot']} -> {row['after_slot']}: {row['before_total_ms']} -> "
                     f"{row['after_total_ms']} ms ({row['observed_total_change_ms']} ms observed change).")
    for key in ("response_body","response_content","response_transfer_extension"):
        lines.append(f"Listed {key.replace('_',' ')} delta: {_show(report['listed_byte_deltas'][key],' B')}.")
        for row in report["matched_byte_drivers"][key]["largest_increases"][:2]:
            lines.append(f"  Request {row['before_slot']} -> {row['after_slot']}: +{row['observed_change_bytes']} recorded B.")
    lines.append(f"Origins only before/after: {report['origin_changes']['only_before_count']}/"
                 f"{report['origin_changes']['only_after_count']}; other recorded origin delta "
                 f"{_show(report['origin_changes']['other_recorded_origin_count_delta'])}.")
    lines.append(f"Redirect statuses {a['redirect_status_count']} -> {b['redirect_status_count']}; "
                 f"HTTP 304 {a['cache_markers']['http_304_responses']} -> {b['cache_markers']['http_304_responses']}.")
    for marker in ("disk_cache_marker","memory_cache_marker","service_worker_marker"):
        lines.append(f"{marker.replace('_',' ')} explicitly true: {a['cache_markers'][marker]['recorded_true']} -> "
                     f"{b['cache_markers'][marker]['recorded_true']}; unreported "
                     f"{a['cache_markers'][marker]['unreported']} -> {b['cache_markers'][marker]['unreported']}.")
    for key,row in report["budgets"].items():
        if row is not None:
            lines.append(f"{key.replace('_',' ')} budget {row['maximum_growth']}: {row['status'].replace('_',' ')}; "
                         f"observed {_show(row['observed_growth'])}.")
    lines.append(report["basis"])
    return "\n".join(lines)


def _stdout_is_pipe() -> bool:
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def _broken_stdout_error(error: OSError, pipe: bool) -> bool:
    # Windows CRT writes to an anonymous pipe whose reader closed can raise
    # EINVAL rather than BrokenPipeError. Restrict that mapping to pipe
    # handles so real file/device output errors are not reported as success.
    return (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE
            or os.name == "nt" and pipe and (
                error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233)))


def _discard_failed_stdout() -> None:
    """Quarantine a failed buffered stream before interpreter shutdown.

    Merely dup2'ing fd 1 may leave a Windows TextIOWrapper/BufferedWriter
    with an unwritten buffer or an unusable handle. Drain/close the original
    if possible, and replace the interpreter's stdout reference with a live
    null stream so the shutdown flush cannot turn the intended exit into 120.
    """
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with contextlib.suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with contextlib.suppress(OSError, ValueError):
        old.flush()
    # Keep sink alive through interpreter finalization, even when close or
    # flush of the old wrapper fails. Do not let its destructor retry via
    # sys.stdout/sys.__stdout__.
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]  # intentionally replace broken original stream
    with contextlib.suppress(OSError, ValueError):
        old.close()


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-http-changes: invalid arguments; see --help.\n")


def _budget_int(value: str) -> int:
    if not re.fullmatch(r"[0-9]{1,16}",value) or int(value)>MAX_SAFE:
        raise InputError("Budget must be a bounded nonnegative integer.")
    return int(value)


def _budget_ms(value: str) -> Decimal:
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,9})?",value):
        raise InputError("Timing budget must be a bounded decimal millisecond amount.")
    result = _ms(Decimal(value))
    if result is None:
        raise InputError("Timing budget must be a known duration.")
    return result


def main(argv: Optional[list[str]] = None) -> int:
    parser = _Parser(description=__doc__.split("\n\n",1)[0])
    parser.add_argument("files",nargs="+",metavar="HAR")
    parser.add_argument("--first-party-origin",action="append",default=[],metavar="ORIGIN")
    parser.add_argument("--confirm-comparable",action="store_true")
    parser.add_argument("--max-request-growth")
    parser.add_argument("--max-transfer-growth")
    parser.add_argument("--max-http-error-growth")
    parser.add_argument("--max-latency-growth-ms")
    parser.add_argument("--max-external-origin-growth")
    parser.add_argument("--json",action="store_true")
    args=parser.parse_args(argv)
    budget_args=(args.max_request_growth,args.max_transfer_growth,args.max_http_error_growth,
                 args.max_latency_growth_ms,args.max_external_origin_growth)
    if not 1<=len(args.files)<=2 or args.files.count("-")>1 or len(args.first_party_origin)>256:
        parser.error("select one/two HAR files; at most one stdin; bounded explicit origin scope")
    if len(args.files)==1 and (args.confirm_comparable or any(v is not None for v in budget_args)):
        parser.error("comparison budgets require two captures")
    try:
        first_party={parse_origin(value) for value in args.first_party_origin}
        captures=[parse_har(read_saved(path)) for path in args.files]
        if len(captures)==1:
            report=summarize(captures[0],first_party)
            renderer=_render_one
        else:
            report=compare(captures[0],captures[1],first_party=first_party,confirm_comparable=args.confirm_comparable,
                           max_request_growth=_budget_int(args.max_request_growth) if args.max_request_growth is not None else None,
                           max_transfer_growth=_budget_int(args.max_transfer_growth) if args.max_transfer_growth is not None else None,
                           max_http_error_growth=_budget_int(args.max_http_error_growth) if args.max_http_error_growth is not None else None,
                           max_latency_growth_ms=_budget_ms(args.max_latency_growth_ms) if args.max_latency_growth_ms is not None else None,
                           max_external_origin_growth=_budget_int(args.max_external_origin_growth)
                           if args.max_external_origin_growth is not None else None)
            renderer=_render_comparison
        output=json.dumps(report,indent=2,ensure_ascii=True,allow_nan=False) if args.json else renderer(report)
        pipe=_stdout_is_pipe()
        try:
            print(output,flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc,pipe):
                print("HAR evidence: Cannot write report output.",file=sys.stderr)
                return 2
        return 0
    except InputError as exc:
        print(f"HAR evidence: {exc}",file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
