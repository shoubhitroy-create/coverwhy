"""Exact bounded PNG pixel and caller-selected layout evidence, offline only."""
from __future__ import annotations

import struct
import zlib
from typing import Any

from .core import Report, InputError, boolean, integer, label, need, obj, seq

PNG = b"\x89PNG\r\n\x1a\n"
MAX_PIXELS = 2_100_000  # includes 1920x1080, bounded decoded allocation
MAX_PNG = 24 * 1024 * 1024
Rect = tuple[int, int, int, int]


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else b if pb <= pc else c


def decode_png(raw: bytes) -> tuple[int, int, int, bytes]:
    """Restricted native PNG: 8-bit RGB/RGBA, noninterlaced; not color-rendering."""
    need(len(raw) <= MAX_PNG and raw.startswith(PNG))
    pos = len(PNG)
    chunks = 0
    width = height = channels = 0
    compressed: list[bytes] = []
    idat_closed = ended = False
    while pos < len(raw):
        need(pos + 12 <= len(raw) and chunks < 20000)
        n = struct.unpack_from(">I", raw, pos)[0]
        end = pos + n + 12
        need(end <= len(raw))
        tag, data = raw[pos + 4:pos + 8], raw[pos + 8:pos + 8 + n]
        need(all(65 <= v <= 90 or 97 <= v <= 122 for v in tag) and 65 <= tag[2] <= 90)
        need(zlib.crc32(tag + data) & 0xffffffff == struct.unpack_from(">I", raw, end - 4)[0])
        if chunks == 0:
            need(tag == b"IHDR" and n == 13)
            width, height, bits, color, comp, filt, interlace = struct.unpack(">IIBBBBB", data)
            need(0 < width <= 4096 and 0 < height <= 4096 and width * height <= MAX_PIXELS
                 and bits == 8 and color in (2, 6) and comp == filt == interlace == 0)
            channels = 3 if color == 2 else 4
        elif tag == b"IDAT":
            need(not idat_closed)
            compressed.append(data)
        elif tag == b"IEND":
            need(n == 0 and bool(compressed) and end == len(raw))
            ended = True
        else:
            # Unknown critical chunks, optional palette and transparent-color
            # metadata and APNG animation are unsupported; ancillary text/profile
            # data never interpreted. A static default frame is not a full animation.
            need(97 <= tag[0] <= 122 and tag not in (b"tRNS", b"acTL", b"fcTL", b"fdAT"))
            if compressed:
                idat_closed = True
        chunks += 1
        pos = end
        if ended:
            break
    need(ended)
    stride = width * channels
    expected = (stride + 1) * height
    try:
        decoder = zlib.decompressobj()
        packed = decoder.decompress(b"".join(compressed), expected + 1)
    except zlib.error:
        raise InputError("Invalid or unsupported selected PNG evidence.") from None
    need(len(packed) == expected and decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail)
    output = bytearray(stride * height)
    for y in range(height):
        base = y * (stride + 1)
        kind = packed[base]
        need(kind <= 4)
        prev = (y - 1) * stride
        row = y * stride
        if kind == 0:
            output[row:row + stride] = packed[base + 1:base + 1 + stride]
            continue
        for x in range(stride):
            a = output[row + x - channels] if x >= channels else 0
            b = output[prev + x] if y else 0
            c = output[prev + x - channels] if y and x >= channels else 0
            predictor = a if kind == 1 else b if kind == 2 else (a + b) // 2 if kind == 3 else _paeth(a, b, c)
            output[row + x] = (packed[base + x + 1] + predictor) & 255
    return width, height, channels, bytes(output)


def screenshot_diff(before: bytes, after: bytes, r: Report) -> None:
    w, h, c, a = decode_png(before)
    w2, h2, c2, b = decode_png(after)
    r.metrics.update(before_dimensions=[w, h], after_dimensions=[w2, h2],
                     changed_pixels=None, total_comparable_pixels=None, maximum_sample_delta=None,
                     changed_bounding_box_xyxy_exclusive=None)
    if (w, h) != (w2, h2):
        r.add("screenshot_dimensions_differ", uncertain=True)
        return
    if not r.comparable:
        return
    count = maximum = 0
    xmin, ymin, xmax, ymax = w, h, -1, -1
    for i in range(w * h):
        ai = i * c
        bi = i * c2
        # RGB implicit opaque alpha, RGBA exact straight sample comparison.
        delta = max(abs(a[ai + j] - b[bi + j]) for j in range(3))
        delta = max(delta, abs((a[ai + 3] if c == 4 else 255) - (b[bi + 3] if c2 == 4 else 255)))
        if delta:
            count += 1
            maximum = max(maximum, delta)
            y, x = divmod(i, w)
            xmin, ymin, xmax, ymax = min(xmin, x), min(ymin, y), max(xmax, x), max(ymax, y)
    r.metrics.update(changed_pixels=count, total_comparable_pixels=w * h, maximum_sample_delta=maximum,
                     changed_bounding_box_xyxy_exclusive=[xmin, ymin, xmax + 1, ymax + 1] if count else None)
    if count:
        r.add("decoded_pixel_samples_changed")


def rect(raw: Any) -> Rect:
    values = seq(raw, 4)
    need(len(values) == 4)
    x = integer(values[0], -10**7, 10**7)
    y = integer(values[1], -10**7, 10**7)
    return x, y, integer(values[2], 0, 10**7), integer(values[3], 0, 10**7)


def _overlap(a: Rect, b: Rect) -> int:
    return max(0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])) * max(0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))


def geometry(data: dict[str, Any], r: Report) -> None:
    d = obj(data, "boxes", "inside_constraints", "nonoverlap_constraints")
    boxes: dict[str, Rect] = {}
    for raw in seq(d["boxes"]):
        p = obj(raw, "id", "rect")
        key = label(p["id"])
        need(key not in boxes)
        boxes[key] = rect(p["rect"])
    r.metrics["recorded_rectangles"] = len(boxes)
    for name, is_inside in (("inside_constraints", True), ("nonoverlap_constraints", False)):
        seen = set()
        constraints = seq(d[name])
        r.metrics[name] = len(constraints)
        for slot, raw in enumerate(constraints, 1):
            keys = seq(raw, 2)
            need(len(keys) == 2)
            a, b = (label(v) for v in keys)
            pair = (a, b) if is_inside else tuple(sorted((a, b)))
            need(a != b and pair not in seen)
            seen.add(pair)
            if a not in boxes or b not in boxes or not r.same_scope:
                r.add("geometry_constraint_identity_unverified", slot, uncertain=True)
                continue
            x, y = boxes[a], boxes[b]
            if is_inside:
                # A zero-size rect still has a position; use coordinate bounds.
                contained = y[0] <= x[0] and y[1] <= x[1] and x[0] + x[2] <= y[0] + y[2] and x[1] + x[3] <= y[1] + y[3]
                if not contained:
                    r.add("recorded_box_outside_declared_container", slot)
            elif _overlap(x, y):
                r.add("declared_nonoverlap_boxes_intersect", slot)


def layout_shift(data: dict[str, Any], r: Report) -> None:
    d = obj(data, "entries")
    rows = seq(d["entries"])
    sources: dict[str, list[int]] = {}
    score_sum = recent = without_source = 0
    previous_t = -1
    for slot, raw in enumerate(rows, 1):
        p = obj(raw, "start_ms", "value_millionths", "had_recent_input", "sources")
        t = integer(p["start_ms"])
        need(t >= previous_t)
        previous_t = t
        score = integer(p["value_millionths"], 0, 10**6)
        excluded = boolean(p["had_recent_input"])
        seen: set[str] = set()
        changes = []
        for source in seq(p["sources"], 128):
            s = obj(source, "id", "previous_rect", "current_rect")
            key = label(s["id"])
            need(key not in seen)
            seen.add(key)
            changes.append((key, rect(s["previous_rect"]) != rect(s["current_rect"])))
        if excluded:
            recent += 1
            continue
        score_sum += score
        if not changes and score:
            without_source += 1
            r.add("recorded_shift_without_source_detail", slot, uncertain=True)
        if not r.same_scope:
            continue
        for key, moved in changes:
            totals = sources.setdefault(key, [0, 0, 0])
            totals[0] += 1
            totals[1] += int(moved)
            totals[2] += score
    r.metrics.update(listed_entries=len(rows), recent_input_entries_excluded=recent,
                     non_recent_input_listed_shift_value_sum_millionths=score_sum,
                     non_recent_input_shift_entries_without_sources=without_source,
                     source_slots=[{"slot": i, "listed_mentions": v[0], "changed_rect_mentions": v[1],
                                    "associated_entry_value_sum_millionths": v[2]}
                                   for i, (_, v) in enumerate(sorted(sources.items()), 1)][:1000]
                     if r.same_scope else None,
                     omitted_source_slots=max(0, len(sources) - 1000) if r.same_scope else None)
    if score_sum:
        r.add("non_recent_input_layout_shift_values_observed")
