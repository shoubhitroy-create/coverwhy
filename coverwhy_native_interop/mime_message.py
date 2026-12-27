"""Read a selected generated non-secret MIME message without rendering or sending it."""
from __future__ import annotations

from email import policy
from email.message import Message
from email.parser import BytesParser
from html.parser import HTMLParser
import re
from typing import Any, cast
from urllib.parse import unquote

from .common import EvidenceError, Report, identity

MAX_MESSAGE = 2 * 1024 * 1024
MAX_PARTS = 512
MAX_DEPTH = 20
CID = re.compile(r"<([^<>\s]+)>\Z")


def _header(part: Message, key: str) -> str | None:
    values = part.get_all(key, [])
    if len(values) > 1:
        raise EvidenceError("duplicate MIME structural header")
    if values and getattr(values[0], "defects", []):
        raise EvidenceError("malformed MIME structural header")
    return str(values[0]) if values else None


def _cid(value: str) -> str:
    match = CID.fullmatch(value)
    if match is None:
        raise EvidenceError("unsupported Content-ID")
    return identity(match[1])


def _children(part: Message) -> list[Message]:
    payload = part.get_payload()
    if not part.is_multipart() or not isinstance(payload, list) or not payload or any(not isinstance(p, Message) for p in payload):
        raise EvidenceError("invalid multipart structure")
    return cast(list[Message], payload)


def _kind(part: Message) -> str:
    return part.get_content_type()


def _attached(part: Message) -> bool:
    return part.get_content_disposition() == "attachment"


def _body_text(part: Message) -> str | None:
    if part.is_multipart() or _kind(part) not in ("text/plain", "text/html") or _attached(part):
        return None
    # Do not decode arbitrary attachment content or unsupported transfer encodings.
    encoding = (_header(part, "Content-Transfer-Encoding") or "7bit").lower().strip()
    if encoding not in ("7bit", "8bit", "base64", "quoted-printable"):
        return None
    charset = (part.get_content_charset() or "us-ascii").lower()
    if charset not in ("utf-8", "us-ascii", "ascii", "utf8"):
        return None
    raw = part.get_payload(decode=True)
    if not isinstance(raw, bytes) or len(raw) > MAX_MESSAGE or part.defects:
        raise EvidenceError("malformed MIME transfer encoding")
    # Python email may preserve non-ASCII wire bytes; explicit ASCII contract
    # and strict text decode prevent guessing the sender's charset.
    if encoding == "7bit" and any(c > 127 for c in raw):
        raise EvidenceError("invalid seven-bit body")
    return raw.decode(charset, errors="strict")


class _InlineImages(HTMLParser):
    """Observe literal img src=cid: attributes only, never evaluate HTML."""
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.references: list[str] = []
        self.unknown = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "img":
            return
        srcs = [v for k, v in attrs if k == "src"]
        if len(srcs) > 1:
            self.unknown += 1
            return
        if not srcs or srcs[0] is None or not srcs[0].lower().startswith("cid:"):
            return
        value = srcs[0][4:]
        if re.search(r"%(?![0-9a-fA-F]{2})", value):
            self.unknown += 1
            return
        try:
            value = identity(unquote(value, encoding="utf-8", errors="strict"))
        except (ValueError, UnicodeError):
            self.unknown += 1
            return
        self.references.append(value)
        if len(self.references) > 4096:
            raise EvidenceError("inline reference limit")


def _related_root(part: Message, children: list[Message]) -> Message | None:
    start = part.get_param("start", header="content-type")
    declared = part.get_param("type", header="content-type")
    if start is None:
        root = children[0]
        return root if declared is None or declared == _kind(root) else None
    if not isinstance(start, str):
        return None
    wanted = _cid(start)
    roots = [p for p in children if _header(p, "Content-ID") is not None and _cid(_header(p, "Content-ID") or "") == wanted]
    return roots[0] if len(roots) == 1 and (declared is None or declared == _kind(roots[0])) else None


def analyze(raw: bytes) -> dict[str, Any]:
    if not raw or len(raw) > MAX_MESSAGE:
        raise EvidenceError("message size")
    # BytesParser parses the bounded selected message; no MIME part is ever
    # saved, opened, rendered, or fetched. Recursion failures are curated.
    message = BytesParser(policy=policy.default).parsebytes(raw)
    if _header(message, "MIME-Version") != "1.0" or _header(message, "Content-Type") is None:
        raise EvidenceError("explicit MIME-Version and Content-Type required")
    # Preorder ordinal references are stable for the selected MIME tree.
    tree_stack: list[tuple[Message, int]] = [(message, 0)]
    parts: list[Message] = []
    pos: dict[int, int] = {}
    while tree_stack:
        part, depth = tree_stack.pop()
        if len(parts) >= MAX_PARTS or depth > MAX_DEPTH or part.defects:
            raise EvidenceError("malformed or oversized MIME tree")
        for key in ("Content-Type", "Content-ID", "Content-Disposition", "Content-Transfer-Encoding", "MIME-Version"):
            _header(part, key)
        parts.append(part)
        pos[id(part)] = len(parts)
        if part.is_multipart():
            tree_stack.extend((p, depth+1) for p in reversed(_children(part)))
    r = Report("mime-message")
    # Only inspect display alternatives in ordinary mixed/alternative/related
    # trees. A forwarded message or attachment is not the original rendered email.
    display_stack: list[tuple[Message, bool]] = [(message, False)]
    alternatives = 0
    related = 0
    visited = 0
    while display_stack:
        part, inside_alternative = display_stack.pop()
        visited += 1
        if visited > MAX_PARTS:
            raise EvidenceError("MIME traversal limit")
        slot = pos[id(part)]
        if _attached(part):
            continue
        kind = _kind(part)
        if kind == "multipart/mixed":
            # In this supported generator convention, the first child is the
            # display body; the other inline body shapes remain outside scope.
            children = _children(part)
            if any(not _attached(p) for p in children[1:]):
                r.add("mixed_nonfirst_display_scope_unknown", slot, uncertain=True)
            display_stack.append((children[0], inside_alternative))
        elif kind == "multipart/alternative":
            alternatives += 1
            children = _children(part)
            plain = False
            html = False
            unknown = False
            for child in children:
                option = child
                if _kind(child) == "multipart/related" and not _attached(child):
                    root = _related_root(child, _children(child))
                    if root is None:
                        unknown = True
                        continue
                    option = root
                if _attached(option) or _kind(option) not in ("text/plain", "text/html"):
                    unknown = True
                    continue
                body = _body_text(option)
                if body is None:
                    unknown = True
                elif _kind(option) == "text/plain":
                    plain = plain or bool(body.strip())
                else:
                    html = html or bool(body.strip())
            if html and not plain:
                r.add("html_alternative_has_no_established_nonempty_plaintext", slot, uncertain=unknown)
            if unknown:
                r.add("unsupported_alternative_body_shape_or_encoding", slot, uncertain=True)
            display_stack.extend((p, True) for p in reversed(children))
        elif kind == "multipart/related":
            related += 1
            children = _children(part)
            root = _related_root(part, children)
            if root is None or _attached(root) or _kind(root) != "text/html":
                r.add("unsupported_related_root_or_ambiguous_start", slot, uncertain=True)
                continue
            body = _body_text(root)
            if body is None:
                r.add("related_html_body_encoding_unreviewed", slot, uncertain=True)
                continue
            candidates: dict[str, list[Message]] = {}
            scope_unknown = False
            for child in children:
                raw_cid = _header(child, "Content-ID")
                if raw_cid is not None:
                    candidates.setdefault(_cid(raw_cid), []).append(child)
                if child.is_multipart():
                    scope_unknown = True
            parser = _InlineImages()
            parser.feed(body)
            parser.close()
            if parser.unknown or scope_unknown:
                r.add("inline_image_reference_scope_incomplete_or_ambiguous", slot, uncertain=True)
            for i, ref in enumerate(parser.references, 1):
                matches = candidates.get(ref, [])
                if not matches:
                    r.add("observed_inline_image_cid_not_in_related_parts", slot, i, uncertain=scope_unknown)
                elif len(matches) > 1:
                    r.add("observed_inline_image_cid_ambiguous", slot, i)
                elif not _kind(matches[0]).startswith("image/"):
                    r.add("observed_inline_image_cid_targets_nonimage_part", slot, i)
            if not inside_alternative and body.strip():
                r.add("html_display_body_without_plaintext_alternative", slot)
        elif kind == "text/html":
            body = _body_text(part)
            if body is None:
                r.add("html_body_encoding_unreviewed", slot, uncertain=True)
            elif not inside_alternative and body.strip():
                r.add("html_display_body_without_plaintext_alternative", slot)
            # Even a direct HTML alternative can contain a cid reference;
            # its existence does not establish a related resource scope.
            # Outside multipart/related, do not guess the related resource scope.
            if body is not None:
                parser = _InlineImages()
                parser.feed(body)
                parser.close()
                if parser.references or parser.unknown:
                    r.add("inline_reference_without_supported_related_scope", slot, uncertain=True)
        elif kind.startswith(("multipart/", "message/")) or kind not in ("text/plain", "text/html"):
            r.add("display_body_type_unreviewed", slot, uncertain=True)
    return r.result(mime_part_count=len(parts), alternative_groups_reviewed=alternatives,
                    related_groups_reviewed=related, rendering_or_delivery_verified=False)
