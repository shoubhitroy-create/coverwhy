"""Review selected non-secret Set-Cookie fixtures against limited attribute rules."""
from __future__ import annotations

import re
from typing import Any

from .common import EvidenceError, Report, text

TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")
VALUE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]*\Z")


def _cookie(line: str) -> tuple[str, dict[str, str | None]]:
    field, sep, body = line.partition(":")
    if not sep or field.lower() != "set-cookie" or len(line) > 16384:
        raise EvidenceError("only explicit Set-Cookie header rows")
    chunks = body.strip().split(";")
    name, equals, value = chunks[0].strip().partition("=")
    if not equals or not TOKEN.fullmatch(name):
        raise EvidenceError("unsupported cookie name")
    if value.startswith('"') and value.endswith('"') and len(value) >= 2:
        value = value[1:-1]
    if not VALUE.fullmatch(value):
        raise EvidenceError("unsupported cookie value syntax")
    attributes: dict[str, str | None] = {}
    for chunk in chunks[1:]:
        name_attr, equals, value_attr = chunk.strip().partition("=")
        key = name_attr.lower()
        if not TOKEN.fullmatch(name_attr) or key in attributes:
            raise EvidenceError("ambiguous cookie attribute")
        if any(not 32 <= ord(c) <= 126 for c in value_attr):
            raise EvidenceError("unsupported cookie attribute syntax")
        if key in ("secure", "httponly") and equals:
            raise EvidenceError("unsupported flag attribute value")
        if key in ("domain", "path", "samesite", "max-age", "expires") and (not equals or not value_attr):
            raise EvidenceError("unsupported empty attribute")
        attributes[key] = value_attr if equals else None
    return name, attributes


def analyze(raw: bytes) -> dict[str, Any]:
    value = text(raw).replace("\r\n", "\n")
    if "\r" in value or not value.endswith("\n") or any(ord(c) < 32 and c != "\n" for c in value):
        raise EvidenceError("unsupported header framing")
    rows = value[:-1].split("\n")
    if not rows or len(rows) > 2000:
        raise EvidenceError("header count")
    r = Report("cookie-headers")
    for slot, line in enumerate(rows, 1):
        name, attrs = _cookie(line)
        lower = name.lower()
        if lower.startswith(("__secure-", "__host-")) and "secure" not in attrs:
            r.add("prefixed_cookie_lacks_declared_secure_flag", slot)
        if lower.startswith("__host-"):
            if attrs.get("path") != "/":
                r.add("host_prefixed_cookie_lacks_explicit_root_path", slot)
            if "domain" in attrs:
                r.add("host_prefixed_cookie_declares_domain", slot)
        same_site = attrs.get("samesite")
        if same_site is not None:
            if same_site.lower() == "none" and "secure" not in attrs:
                r.add("same_site_none_without_declared_secure_flag", slot)
            elif same_site.lower() not in ("none", "lax", "strict"):
                r.add("same_site_attribute_not_in_supported_set", slot, uncertain=True)
        if set(attrs) - {"secure", "httponly", "domain", "path", "samesite", "max-age", "expires"}:
            r.add("additional_cookie_attribute_semantics_unreviewed", slot, uncertain=True)
    return r.result(header_rows=len(rows), browser_acceptance_verified=False,
                    request_origin_and_cookie_value_not_reported=True)
