"""HTTP client interoperability for normalized saved contracts and receipts."""
from __future__ import annotations

import re
from typing import Any
from .core import Review, boolean, digest, index, label, labels, need, num, obj, seq


def route_matches(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "routes", "requests")

    def segments(raw: Any, template: bool) -> tuple[str | None, ...]:
        vals = seq(raw, 32)
        out: list[str | None] = []
        for val in vals:
            if val is None:
                need(template)
                out.append(None)
            else:
                s = label(val)
                need(s not in (".", "..") and not any(k in s for k in ("/", "%", "?", "#", "{", "}")))
                out.append(s)
        return tuple(out)
    def route(raw: Any) -> tuple[str, tuple[str, tuple[str | None, ...]]]:
        p = obj(raw, "id", "method", "segments")
        return label(p["id"]), (_method(p["method"]), segments(p["segments"], True))
    routes = index(e["routes"], route)
    requests = seq(e["requests"])
    need(len(routes) * len(requests) <= 200000)
    r.metrics.update(route_declarations=len(routes), requests=len(requests))
    for slot, raw in enumerate(requests, 1):
        p = obj(raw, "method", "segments")
        meth, actual = _method(p["method"]), segments(p["segments"], False)
        matches = sum(meth == m and len(template) == len(actual) and
                      all(w is None or w == a for w, a in zip(template, actual))
                      for m, template in routes.values())
        if matches == 0:
            r.add("requested_path_no_matching_declared_route", slot, absent=True)
        elif matches > 1:
            r.add("requested_path_matches_multiple_route_declarations", slot)


def _method(value: Any) -> str:
    val = label(value, limit=32)
    need(bool(re.fullmatch(r"[A-Z][A-Z0-9_-]{0,31}", val)))
    return val


def _media(value: Any, allow_wild: bool) -> tuple[str, str]:
    val = label(value).lower()
    parts = val.split("/")
    need(len(parts) == 2 and all(re.fullmatch(r"[a-z0-9!#$&^_.+-]+|\*", p) for p in parts))
    a, b = parts
    need(("*" not in parts or allow_wild) and (a != "*" or b == "*"))
    return a, b


def media_accept(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "receipts")
    receipts = seq(e["receipts"])
    r.metrics["selected_representation_receipts"] = len(receipts)
    for slot, raw in enumerate(receipts, 1):
        p = obj(raw, "selected", "accept")
        selected = _media(p["selected"], False)
        def accepted(raw: Any) -> tuple[tuple[str, str], int]:
            row = obj(raw, "range", "quality_milli")
            return _media(row["range"], True), num(row["quality_milli"], 0, 1000)
        acceptable = index(p["accept"], accepted, 128)
        if not acceptable:
            continue  # no preference explicitly recorded
        matches = [(int(a != "*") + int(b != "*"), q) for (a, b), q in acceptable.items()
                   if a in ("*", selected[0]) and b in ("*", selected[1])]
        if not matches or max(matches)[1] == 0:
            r.add("selected_representation_not_accepted_by_recorded_preference", slot)


def _header(value: Any) -> str:
    n = label(value).lower()
    need(bool(re.fullmatch(r"[a-z0-9!#$%&'*+.^_\x60|~-]+", n)))
    return n


def cors_preflight(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "receipts")
    reports = seq(e["receipts"])
    r.metrics["preflight_contract_receipts"] = len(reports)
    for slot, raw in enumerate(reports, 1):
        p = obj(raw, "requested_origin", "allowed_origin", "credentials", "allow_credentials",
                "method", "allowed_methods", "requested_headers", "allowed_headers", "status")
        origin = label(p["requested_origin"])
        # '*' is the response allow-origin sentinel, not a browser Origin.
        need(origin != "*")
        allow = label(p["allowed_origin"])
        credentials = boolean(p["credentials"])
        allow_creds = boolean(p["allow_credentials"])
        methods = labels(p["allowed_methods"])
        need(all(m == "*" or _method(m) for m in methods))
        method = _method(p["method"])
        requested = {_header(x) for x in seq(p["requested_headers"], 256)}
        allowed = {_header(x) for x in seq(p["allowed_headers"], 256)}
        status = num(p["status"], 100, 599)
        if not 200 <= status < 300:
            r.add("preflight_status_not_successful", slot)
        if allow != origin and (allow != "*" or credentials):
            r.add("recorded_origin_not_allowed_for_credentials_mode", slot)
        if credentials and not allow_creds:
            r.add("credentials_mode_without_explicit_allow_credentials", slot)
        # A safelisted method need not be in the response. Header requests
        # are explicitly normalized preflight non-safelisted names.
        if method not in ("GET", "HEAD", "POST") and method not in methods and not ("*" in methods and not credentials):
            r.add("non_safelisted_method_not_listed", slot)
        if requested - allowed and ("*" not in allowed or credentials or "authorization" in requested - allowed):
            r.add("requested_non_safelisted_header_not_listed", slot)


def page_chain(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "pages")
    pages = seq(e["pages"])
    r.metrics["captured_pages"] = len(pages)
    previous: str | None = None
    seen: set[str] = set()
    snapshots: set[str] = set()
    for slot, raw in enumerate(pages, 1):
        p = obj(raw, "input_cursor", "next_cursor", "snapshot")
        cur = label(p["input_cursor"]) if p["input_cursor"] is not None else None
        nxt = label(p["next_cursor"]) if p["next_cursor"] is not None else None
        if p["snapshot"] is not None:
            snapshots.add(label(p["snapshot"]))
        else:
            r.add("page_snapshot_identity_unrecorded", slot, uncertain=True)
        if slot == 1 and cur is not None:
            r.add("initial_page_not_recorded", slot, absent=True)
        elif slot > 1 and (previous is None or cur != previous):
            r.add("recorded_pages_not_contiguous", slot)
        if cur is not None and cur in seen:
            r.add("continuation_cursor_repeated", slot)
        if cur is not None:
            seen.add(cur)
        if nxt is not None and nxt in seen:
            r.add("next_cursor_points_to_previously_observed_page", slot)
        previous = nxt
    if pages and previous is not None:
        r.add("unfollowed_continuation_cursor", len(pages), absent=True)
    if len(snapshots) > 1:
        r.add("reported_snapshot_identity_changed_during_pagination")


def coordinate_axis_contract(e: dict[str, Any], r: Review) -> None:
    # Explicit coordinate-system identity/order only. No GIS/geocoding,
    # projection, datum translation, real location or CRS authority lookup.
    from .batch3 import _dec
    e = obj(e, "producer", "consumer", "coordinate_pairs")
    def system(raw: Any):
        p = obj(raw, "coordinate_system_alias", "axes")
        axes = []
        for item in seq(p["axes"], 2):
            row = obj(item, "name", "minimum", "maximum")
            a, _, _ = _dec(row["minimum"])
            b, _, _ = _dec(row["maximum"])
            need(a <= b)
            axes.append((label(row["name"]), a, b))
        need(len(axes) == 2 and axes[0][0] != axes[1][0])
        return label(p["coordinate_system_alias"]), axes
    src, old_axes = system(e["producer"])
    dst, new_axes = system(e["consumer"])
    comparable = src == dst and {a[0] for a in old_axes} == {a[0] for a in new_axes}
    if not comparable:
        r.add("coordinate_system_or_axis_identity_differs_projection_unverified", uncertain=True)
    pairs = seq(e["coordinate_pairs"])
    r.metrics["coordinate_pair_receipts"] = len(pairs)
    for slot, raw in enumerate(pairs, 1):
        p = obj(raw, "source_values", "consumer_values")
        values = []
        for key, axes in (("source_values", old_axes), ("consumer_values", new_axes)):
            records = seq(p[key], 2)
            need(len(records) == 2)
            mapped = {}
            for (name, lower, upper), value in zip(axes, records):
                number, _, _ = _dec(value)
                if not lower <= number <= upper:
                    r.add("coordinate_component_outside_declared_axis_bounds", slot)
                mapped[name] = number
            values.append(mapped)
        if comparable and values[0] != values[1]:
            r.add("same_coordinate_system_axis_reordering_does_not_preserve_recorded_components", slot)


def retry_window(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "attempts")
    rows = seq(e["attempts"])
    r.metrics["retry_schedule_receipts"] = len(rows)
    for slot, raw in enumerate(rows, 1):
        p = obj(raw, "response_epoch_seconds", "retry_not_before_epoch_seconds", "planned_retry_epoch_seconds")
        response = num(p["response_epoch_seconds"])
        earliest = num(p["retry_not_before_epoch_seconds"]) if p["retry_not_before_epoch_seconds"] is not None else None
        planned = num(p["planned_retry_epoch_seconds"]) if p["planned_retry_epoch_seconds"] is not None else None
        if earliest is None or planned is None:
            r.add("retry_schedule_or_policy_unrecorded", slot, uncertain=True)
        elif planned < response:
            r.add("planned_retry_before_recorded_response", slot)
        elif planned < max(response, earliest):
            r.add("planned_retry_before_declared_retry_window", slot)


def cache_validator(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "receipts")
    rows = seq(e["receipts"])
    r.metrics["conditional_get_receipts"] = len(rows)
    for slot, raw in enumerate(rows, 1):
        p = obj(raw, "if_none_match_tags", "response_tag", "status")
        # Caller supplies opaque tag identity without W/ or quotation syntax;
        # weak If-None-Match comparison is exact opaque identity. No wildcard.
        tags = labels(p["if_none_match_tags"], 128)
        need(bool(tags) and "*" not in tags)
        tag = label(p["response_tag"]) if p["response_tag"] is not None else None
        status = num(p["status"], 100, 599)
        if status == 304:
            if tag is None:
                r.add("not_modified_response_tag_unrecorded", slot, uncertain=True)
            elif tag not in tags:
                r.add("not_modified_tag_not_in_recorded_if_none_match", slot)
        elif status == 200 and tag in tags:
            r.add("full_response_despite_recorded_matching_validator_review", slot)


def cursor_lifetime(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "issued", "uses")

    def issuance(raw: Any) -> tuple[str, tuple[int, int]]:
        p = obj(raw, "cursor", "issued_at", "expires_at")
        start, end = num(p["issued_at"]), num(p["expires_at"])
        need(start < end)
        return label(p["cursor"]), (start, end)
    issued = index(e["issued"], issuance)
    uses = seq(e["uses"])
    r.metrics.update(issued_cursor_records=len(issued), recorded_uses=len(uses))
    for slot, raw in enumerate(uses, 1):
        p = obj(raw, "cursor", "used_at")
        key, now = label(p["cursor"]), num(p["used_at"])
        if key not in issued:
            r.add("cursor_issue_record_unavailable", slot, absent=True)
            continue
        start, end = issued[key]
        if now < start:
            r.add("cursor_use_precedes_recorded_issue", slot)
        elif now >= end:
            r.add("cursor_use_at_or_after_declared_expiry", slot)


def api_version_window(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "versions", "planned_calls")

    def version(raw: Any) -> tuple[str, tuple[int, int | None]]:
        p = obj(raw, "version", "available_from", "sunset_at")
        start = num(p["available_from"])
        sunset = num(p["sunset_at"]) if p["sunset_at"] is not None else None
        need(sunset is None or start < sunset)
        return label(p["version"]), (start, sunset)
    versions = index(e["versions"], version)
    calls = seq(e["planned_calls"])
    r.metrics.update(declared_version_windows=len(versions), planned_calls=len(calls))
    for slot, raw in enumerate(calls, 1):
        p = obj(raw, "version", "planned_at")
        value, when = label(p["version"]), num(p["planned_at"])
        if value not in versions:
            r.add("client_version_unlisted_in_declared_version_windows", slot, absent=True)
            continue
        start, sunset = versions[value]
        if when < start:
            r.add("call_before_declared_version_availability", slot)
        elif sunset is not None and when >= sunset:
            r.add("call_at_or_after_declared_version_sunset", slot)


def range_assembly(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "expected_total_bytes", "segments")
    target = num(e["expected_total_bytes"], 1)
    spans = []
    for slot, raw in enumerate(seq(e["segments"]), 1):
        p = obj(raw, "start", "end_exclusive", "body_bytes", "representation")
        lo, hi = num(p["start"]), num(p["end_exclusive"])
        need(lo < hi)
        identity = digest(p["representation"]) if p["representation"] is not None else None
        if hi > target:
            r.add("segment_extends_beyond_expected_representation_size", slot)
        if num(p["body_bytes"]) != hi - lo:
            r.add("saved_segment_body_size_differs_from_range", slot)
        if identity is None:
            r.add("segment_representation_identity_unrecorded", slot, uncertain=True)
        spans.append((lo, hi, slot, identity))
    identities = {v for _, _, _, v in spans if v is not None}
    if len(identities) > 1:
        r.add("segments_reference_different_recorded_representations")
    end = covered = 0
    for lo, hi, slot, _ in sorted(spans, key=lambda v:(v[0],v[1],v[2])):
        if lo < end:
            r.add("recorded_ranges_overlap", slot)
        start, stop = max(lo, end), min(hi, target)
        covered += max(0, stop - start)
        end = max(end, hi)
    if covered < target:
        r.add("expected_representation_range_not_fully_observed", absent=True)
    r.metrics.update(segments=len(spans), expected_bytes=target, distinct_observed_bytes=covered)


WORKFLOWS = {
    "route-matches": route_matches, "media-accept": media_accept, "cors-preflight": cors_preflight,
    "page-chain": page_chain, "coordinate-axis-contract": coordinate_axis_contract, "retry-window": retry_window,
    "cache-validator": cache_validator, "cursor-lifetime": cursor_lifetime, "api-version-window": api_version_window,
    "range-assembly": range_assembly,
}
