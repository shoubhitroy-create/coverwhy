"""Offline size evidence from saved GNU size/nm exports and OCI manifests."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
import heapq
import os
import re
import stat
import sys
from typing import Any, NoReturn, Optional, Sequence
import unicodedata

MAX_BYTES = 8 * 1024 * 1024
MAX_LINES = 100_000
MAX_LINE_BYTES = 65_536
MAX_ARTIFACTS = 4096
MAX_SYMBOLS = 50_000
MAX_DESCRIPTORS = 4096
MAX_JSON_DEPTH = 64
MAX_JSON_STRUCTURAL_TOKENS = 250_000
MAX_DETAILS = 200
_SAFE = (1 << 53) - 1
_ADDR_MAX = (1 << 64) - 1
_DECIMAL = re.compile(r"[0-9]{1,20}", re.ASCII)
_HEX = re.compile(r"[0-9a-fA-F]{1,16}", re.ASCII)
_SECTION = re.compile(r"[ \t]*([0-9]{1,20})[ \t]+([0-9]{1,20})[ \t]+([0-9]{1,20})[ \t]+([0-9]{1,20})[ \t]+([0-9a-fA-F]{1,16})\t(.+)")
_NM = re.compile(r"([^ \t]+)[ \t]+([A-Za-z?])(?:[ \t]+([0-9]{1,20})(?:[ \t]+(-?[0-9]{1,20}))?)?[ \t]*")
_DIGEST = re.compile(r"(?:sha256:[0-9a-f]{64}|sha512:[0-9a-f]{128})", re.ASCII)
_OCI = "application/vnd.oci.image.manifest.v1+json"
_DOCKER = "application/vnd.docker.distribution.manifest.v2+json"
_CONFIG_TYPES = {"application/vnd.oci.image.config.v1+json", "application/vnd.docker.container.image.v1+json"}
_LAYER_TYPES = {
    "application/vnd.oci.image.layer.v1.tar": "uncompressed",
    "application/vnd.oci.image.layer.v1.tar+gzip": "gzip",
    "application/vnd.oci.image.layer.v1.tar+zstd": "zstd",
    "application/vnd.oci.image.layer.nondistributable.v1.tar": "uncompressed",
    "application/vnd.oci.image.layer.nondistributable.v1.tar+gzip": "gzip",
    "application/vnd.oci.image.layer.nondistributable.v1.tar+zstd": "zstd",
    "application/vnd.docker.image.rootfs.diff.tar.gzip": "gzip",
    "application/vnd.docker.image.rootfs.foreign.diff.tar.gzip": "gzip",
}
_PRIVACY = ("Original identifiers are omitted by default; slots are local to each comparison. "
            "Even counts, sizes and status information can be sensitive. Review reports before sharing.")
_SECTION_NOTE = ("GNU size Berkeley columns are reported aggregate section bytes, not an on-disk file size. "
                 "BSS is reported separately because it records uninitialized storage; text+data is not a complete file size. "
                 "These are not measurements of running-process memory or file transfer.")
_SYMBOL_NOTE = ("Per-symbol values are producer-reported sizes, not unique file bytes. Symbols can alias or overlap, "
                "and offsets in relocatable objects can overlap across sections. Negative displayed sizes are unavailable evidence. Do not sum the symbol size deltas "
                "to infer section growth or attribute a cause. Missing or undefined sizes are not zero.")
_OCI_NOTE = ("Compares recorded unique layer digests and descriptor sizes, not image pulls, extracted size, local disk usage, "
             "runtime memory or network transfer. Layer order and repeated occurrences are distinct from unique digest bytes. "
             "Only gzip/zstd media types represent recognized compressed layer descriptors; config bytes are separate.")
_SCOPE = ("No artifacts, executable contents, tool options, platform, registry, architecture, build flags or revision identity "
          "were verified. Compare snapshots from the same intended build and measurement scope. "
          "Differences describe supplied data only; absent records may reflect different export scope.")


class InputError(ValueError):
    """Safe fixed error messages, never raw untrusted identifiers."""


@dataclass(frozen=True)
class SectionSize:
    name: str
    text: int
    data: int
    bss: int

    @property
    def text_data(self) -> int:
        return self.text + self.data


@dataclass(frozen=True)
class Symbol:
    name: str
    kind: str
    address: Optional[int]
    size: Optional[int]
    negative_reported_size: bool = False

    @property
    def identity(self) -> tuple[str, str]:
        return self.name, self.kind

    @property
    def weak(self) -> bool:
        return self.kind in "WwVv"

    @property
    def undefined(self) -> bool:
        return self.kind == "U" or (self.weak and self.address is None)


@dataclass(frozen=True)
class Descriptor:
    digest: str
    media_type: str
    size: int


@dataclass(frozen=True)
class Manifest:
    media_type: str
    config: Descriptor
    layers: tuple[Descriptor, ...]


def _fail(line: int, text: str) -> NoReturn:
    raise InputError(f"Input line {line}: {text}")


def _name(name: str, line: int) -> str:
    if (not name or len(name.encode("utf-8")) > 4096 or
            any(unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in name)):
        _fail(line, "unsupported identifier length or control characters")
    return name


def _num(s: str, line: int, maximum: int = _SAFE) -> int:
    if not _DECIMAL.fullmatch(s) or int(s) > maximum:
        _fail(line, "invalid or excessive numeric value")
    return int(s)


def _text_lines(raw: bytes) -> list[str]:
    if len(raw) > MAX_BYTES:
        raise InputError("Saved input exceeds 8 MiB")
    if raw and not raw.endswith(b"\n"):
        raise InputError("Saved text report has an incomplete final record; export the complete report")
    records = raw.split(b"\n")
    if records and not records[-1]:
        records.pop()
    if len(records) > MAX_LINES:
        raise InputError("Saved input exceeds line limit")
    result = []
    for n, data in enumerate(records, 1):
        if len(data) > MAX_LINE_BYTES or b"\0" in data:
            _fail(n, "oversized or non-text record")
        try:
            result.append(data.removesuffix(b"\r").decode("utf-8"))
        except UnicodeDecodeError:
            _fail(n, "expected UTF-8 text")
    return result


def read_saved(path: str) -> bytes:
    if path == "-":
        if sys.stdin.isatty():
            raise InputError("Pipe a saved report into stdin")
        data = sys.stdin.buffer.read(MAX_BYTES + 1)
    else:
        if not path or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", path) or path.replace("\\", "/").startswith(("//", "/??/")):
            raise InputError("Select a local regular file or one piped report")
        before = os.lstat(path)
        if (not stat.S_ISREG(before.st_mode) or
                getattr(before, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise InputError("Select a regular report, not a link, directory or device")
        if before.st_size > MAX_BYTES:
            raise InputError("Saved input exceeds 8 MiB")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise InputError("Report changed while opening")
            data = stream.read(MAX_BYTES + 1)
            end = os.fstat(stream.fileno())
            if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (end.st_size, end.st_mtime_ns, end.st_ctime_ns):
                raise InputError("Report changed during reading")
    if len(data) > MAX_BYTES:
        raise InputError("Saved input exceeds 8 MiB")
    return data


def parse_sections(raw: bytes) -> list[SectionSize]:
    """Accept GNU size --format=berkeley --radix=10 text only."""
    lines = _text_lines(raw)
    if not lines or lines[0].split() != ["text", "data", "bss", "dec", "hex", "filename"]:
        raise InputError("Expected GNU size Berkeley header (text data bss dec hex filename)")
    rows = []
    seen = set()
    for n, line in enumerate(lines[1:], 2):
        if not line.strip():
            continue
        m = _SECTION.fullmatch(line)
        if m is None or not _HEX.fullmatch(m[5]):
            _fail(n, "expected a complete Berkeley decimal size row")
        text, data, bss, total = (_num(m[j], n) for j in (1, 2, 3, 4))
        if text + data + bss != total or int(m[5], 16) != total:
            _fail(n, "decimal and hexadecimal totals disagree with sections")
        name = _name(m[6], n)
        if name in seen:
            _fail(n, "duplicate artifact identifier")
        if " (ex " in name or name in {"(TOTALS)", "TOTALS"}:
            _fail(n, "archive member or total rows are outside the supported single-artifact-record contract")
        seen.add(name)
        rows.append(SectionSize(name, text, data, bss))
        if len(rows) > MAX_ARTIFACTS:
            _fail(n, "too many artifacts")
    if not rows:
        raise InputError("No Berkeley artifact rows")
    return rows


def parse_symbols(raw: bytes) -> list[Symbol]:
    """Accept one binary's GNU nm --format=posix --print-size --radix=d output."""
    rows = []
    for n, line in enumerate(_text_lines(raw), 1):
        if not line.strip():
            continue
        match = _NM.fullmatch(line)
        if match is None:
            _fail(n, "expected single-binary, non-demangled GNU nm POSIX decimal row")
        name = _name(match[1], n)
        kind = match[2]
        address = _num(match[3], n, _ADDR_MAX) if match[3] else None
        displayed_size = match[4]
        negative_size = bool(displayed_size and displayed_size.startswith("-"))
        if negative_size:
            # GNU nm 2.46 --size-sort can print a negative computed
            # boundary-symbol size (e.g. __TMC_END__ D 16408 -4).
            # Negative bytes have no usable size meaning: retain the
            # discrepancy as unavailable evidence, never as zero/growth.
            assert displayed_size is not None
            if _num(displayed_size[1:], n, 1 << 63) == 0:
                _fail(n, "invalid signed symbol size")
            size = None
        else:
            size = _num(displayed_size, n) if displayed_size else None
        if kind == "U" and (address is not None or displayed_size is not None):
            _fail(n, "undefined symbol unexpectedly has numeric fields")
        if address is None and kind not in "Uwv?":
            _fail(n, "defined symbol is missing its address")
        if address is not None and size is not None and address + size > _ADDR_MAX + 1:
            _fail(n, "symbol interval exceeds supported address range")
        rows.append(Symbol(name, kind, address, size, negative_size))
        if len(rows) > MAX_SYMBOLS:
            _fail(n, "too many symbol records")
    if not rows:
        raise InputError("No symbol records; export the non-filtered POSIX listing")
    return rows


def _duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputError("Duplicate JSON object field")
        result[key] = value
    return result


def _int(s: str) -> int:
    if len(s) > 17:
        raise InputError("JSON numeric value exceeds supported limits")
    value = int(s)
    if abs(value) > _SAFE:
        raise InputError("JSON numeric value exceeds supported limits")
    return value


def _noninteger(_: str) -> NoReturn:
    raise InputError("OCI manifest must contain bounded integer numeric values")


def _descriptor(value: Any) -> Descriptor:
    if not isinstance(value, dict):
        raise InputError("Manifest descriptor must be an object")
    digest, media, size = value.get("digest"), value.get("mediaType"), value.get("size")
    if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        raise InputError("Descriptor must contain a supported sha256 or sha512 digest")
    if (not isinstance(media, str) or len(media) > 180 or
            not re.fullmatch(r"[A-Za-z0-9.+_/-]+", media)):
        raise InputError("Descriptor media type is missing or malformed")
    if type(size) is not int or not 0 <= size <= _SAFE:
        raise InputError("Descriptor size must be a bounded nonnegative integer")
    return Descriptor(digest, media, size)


def _unique(layers: Sequence[Descriptor]) -> dict[str, Descriptor]:
    by_id: dict[str, Descriptor] = {}
    for layer in layers:
        if layer.digest in by_id and by_id[layer.digest] != layer:
            raise InputError("Repeated digest disagrees in descriptor size or media type")
        by_id[layer.digest] = layer
    if sum(layer.size for layer in by_id.values()) > _SAFE:
        raise InputError("Unique descriptor byte total exceeds report limits")
    return by_id


def _bound_json(raw: bytes) -> None:
    """Count structural ASCII bytes outside quoted strings before allocation.

    This is a resource guard, not a JSON grammar validator. The standard
    decoder still validates the full UTF-8 document and all escapes.
    """
    depth = tokens = 0
    in_string = escaped = False
    for value in raw:
        if in_string:
            if escaped:
                escaped = False
            elif value == 92:  # backslash
                escaped = True
            elif value == 34:  # quote
                in_string = False
            continue
        if value == 34:
            in_string = True
        elif value in (123, 91):  # { [
            depth += 1
            tokens += 1
            if depth > MAX_JSON_DEPTH:
                raise InputError("Manifest JSON nesting exceeds the supported depth")
        elif value in (125, 93):  # } ]
            depth -= 1
            tokens += 1
            if depth < 0:
                raise InputError("Malformed manifest JSON structure")
        elif value in (44, 58):  # , :
            tokens += 1
        if tokens > MAX_JSON_STRUCTURAL_TOKENS:
            raise InputError("Manifest JSON structural token limit exceeded")
    if depth or in_string:
        raise InputError("Incomplete manifest JSON structure")


def parse_oci(raw: bytes) -> Manifest:
    """One saved OCI image manifest or Docker schema-2 image manifest."""
    if len(raw) > MAX_BYTES:
        raise InputError("Saved manifest exceeds 8 MiB")
    _bound_json(raw)
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=_duplicate_keys,
                         parse_int=_int, parse_float=_noninteger, parse_constant=_noninteger)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise InputError("Manifest must be bounded, valid UTF-8 JSON") from None
    if not isinstance(obj, dict) or type(obj.get("schemaVersion")) is not int or obj["schemaVersion"] != 2:
        raise InputError("Expected an image manifest with schemaVersion 2")
    media = obj.get("mediaType")
    if media not in (_OCI, _DOCKER):
        raise InputError("Select one explicit OCI or Docker schema-2 image manifest, not an index or artifact manifest")
    if "artifactType" in obj or "manifests" in obj or "subject" in obj:
        raise InputError("Artifact or multi-image index is not a supported image manifest")
    config = _descriptor(obj.get("config"))
    if config.media_type not in _CONFIG_TYPES:
        raise InputError("Expected an image configuration descriptor")
    objects = obj.get("layers")
    if not isinstance(objects, list) or not 1 <= len(objects) <= MAX_DESCRIPTORS:
        raise InputError("Expected a bounded layer descriptor list")
    layers = tuple(_descriptor(item) for item in objects)
    unique = _unique(layers)
    if config.digest in unique:
        raise InputError("Config digest overlaps a layer descriptor")
    return Manifest(media, config, layers)


def _budget(values: Sequence[int], maximum: Optional[int], confirmed: bool, complete: bool) -> Optional[dict[str, Any]]:
    if maximum is None:
        return None
    if type(maximum) is not int or not 0 <= maximum <= _SAFE:
        raise InputError("Budget must be a bounded nonnegative number of bytes")
    exceeded = sum(value > maximum for value in values)
    status = ("unverified" if not confirmed or not values else "observed_exceedance" if exceeded else
              "within_reported_scope" if complete else "incomplete_scope")
    return {"limit_bytes": maximum, "status": status, "evaluated_values": len(values),
            "observed_exceedances": exceeded, "complete_comparison_scope": complete,
            "largest_observed_growth_bytes": max(values) if values else None, "advisory_only": True}


def _header(mode: str, confirmed: bool, show: bool, note: str) -> dict[str, Any]:
    return {"schema_version": 1, "mode": mode, "advisory_only": True,
            "scope_comparability_attested_by_user": confirmed, "scope_independently_verified": False,
            "identifiers_included": show, "unit": "bytes", "interpretation": note,
            "scope_note": _SCOPE, "privacy": _PRIVACY}


def _section_view(row: Optional[SectionSize]) -> Optional[dict[str, int]]:
    return None if row is None else {"text": row.text, "data": row.data, "bss": row.bss,
                                    "text_plus_data": row.text_data, "reported_total": row.text_data + row.bss}


def compare_sections(base: list[SectionSize], candidate: list[SectionSize], *, confirmed: bool = False,
                     show: bool = False, max_text_data_growth: Optional[int] = None,
                     max_bss_growth: Optional[int] = None) -> dict[str, Any]:
    left, right = {row.name: row for row in base}, {row.name: row for row in candidate}
    if len(left) != len(base) or len(right) != len(candidate):
        raise InputError("Duplicate artifact identifiers")
    rows: list[dict[str, Any]] = []
    growth = []
    bss_growth = []
    counts: Counter[str] = Counter()
    for slot, name in enumerate(sorted(left.keys() | right.keys()), 1):
        a, b = _section_view(left.get(name)), _section_view(right.get(name))
        presence = "both_supplied" if a is not None and b is not None else "only_in_base" if a is not None else "only_in_candidate"
        delta = {k: b[k] - a[k] for k in a} if a is not None and b is not None else None
        if delta is not None:
            growth.append(delta["text_plus_data"])
            bss_growth.append(delta["bss"])
        counts[presence] += 1
        item: dict[str, Any] = {"slot": slot, "presence": presence, "base": a, "candidate": b, "delta": delta}
        if show:
            item["artifact"] = name
        rows.append(item)
    rows.sort(key=lambda item: (-(max(abs(n) for n in item["delta"].values()) if item["delta"] is not None else 1),
                                item["slot"]))
    complete = left.keys() == right.keys()
    return dict(_header("sections", confirmed, show, _SECTION_NOTE), artifacts=rows[:MAX_DETAILS],
                presence_counts=dict(counts), omitted_artifact_details=max(0, len(rows) - MAX_DETAILS),
                budgets={"text_plus_data_growth_per_matched_artifact": _budget(growth, max_text_data_growth, confirmed, complete),
                         "bss_growth_per_matched_artifact": _budget(bss_growth, max_bss_growth, confirmed, complete)})


def _symbol_summary(rows: list[Symbol]) -> dict[str, int]:
    identities = Counter(r.identity for r in rows)
    intervals = sorted((r.address, r.address + r.size) for r in rows
                       if r.address is not None and r.size is not None and r.size > 0 and not r.undefined)
    # Count records whose observed numeric interval intersects some earlier
    # interval. This is only a warning; relocatable offsets may not share an address space.
    overlap = 0
    end = -1
    start_pairs = Counter(intervals)
    for start, next_end in intervals:
        if start < end:
            overlap += 1
        end = max(end, next_end)
    return {"records": len(rows), "unique_name_type_pairs": len(identities),
            "ambiguous_name_type_pairs": sum(n > 1 for n in identities.values()),
            "weak_records": sum(r.weak for r in rows), "undefined_records": sum(r.undefined for r in rows),
            "zero_size_records": sum(r.size == 0 and not r.undefined for r in rows),
            "unknown_size_records": sum(r.size is None and not r.undefined for r in rows),
            "negative_reported_size_records": sum(r.negative_reported_size for r in rows),
            "observed_overlapping_interval_records": overlap,
            "repeated_identical_interval_groups": sum(n > 1 for n in start_pairs.values())}


def compare_symbols(base: list[Symbol], candidate: list[Symbol], *, confirmed: bool = False,
                    show: bool = False, max_symbol_growth: Optional[int] = None) -> dict[str, Any]:
    _budget([], max_symbol_growth, confirmed, False)  # Reject an invalid limit before it is compared below.
    left: dict[tuple[str, str], list[Symbol]] = {}
    right: dict[tuple[str, str], list[Symbol]] = {}
    for row in base:
        left.setdefault(row.identity, []).append(row)
    for row in candidate:
        right.setdefault(row.identity, []).append(row)
    retained: list[tuple[tuple[int, int, int], dict[str, Any]]] = []
    deltas = []
    counts: Counter[str] = Counter()
    for slot, ident in enumerate(sorted(left.keys() | right.keys()), 1):
        a, b = left.get(ident, []), right.get(ident, [])
        old = a[0] if len(a) == 1 else None
        new = b[0] if len(b) == 1 else None
        delta: Optional[int] = None
        if len(a) > 1 or len(b) > 1:
            state = "ambiguous_duplicate"
        elif old is None:
            state = "only_in_candidate"
        elif new is None:
            state = "only_in_base"
        elif old.undefined or new.undefined or old.size is None or new.size is None or old.kind == "?" or new.kind == "?":
            state = "size_unavailable"
        else:
            delta = new.size - old.size
            deltas.append(delta)
            state = "size_changed" if delta else "same_reported_size"
        counts[state] += 1
        item: dict[str, Any] = {
            "slot": slot, "state": state, "type": ident[1],
            "base_records": len(a), "candidate_records": len(b),
            "base_size_bytes": old.size if old is not None and not old.undefined else None,
            "candidate_size_bytes": new.size if new is not None and not new.undefined else None,
            "base_undefined": old.undefined if old is not None else None,
            "candidate_undefined": new.undefined if new is not None else None,
            "base_negative_reported_size": old.negative_reported_size if old is not None else None,
            "candidate_negative_reported_size": new.negative_reported_size if new is not None else None,
            "weak_type": ident[1] in "WwVv", "size_delta_bytes": delta,
        }
        if show:
            item["symbol"] = ident[0]
        # A one-sided symbol weighs its whole reported size; unknown sizes weigh nothing.
        magnitude = (max(item["base_size_bytes"] or 0, item["candidate_size_bytes"] or 0)
                     if state in ("only_in_base", "only_in_candidate") else abs(delta or 0))
        # Rows over the budget are kept first, so a large one-sided symbol cannot displace them.
        over = delta is not None and max_symbol_growth is not None and delta > max_symbol_growth
        rank = (2 if over else int(state != "same_reported_size"), magnitude, -slot)
        record = (rank, item)
        if len(retained) < MAX_DETAILS:
            heapq.heappush(retained, record)
        elif rank > retained[0][0]:
            heapq.heapreplace(retained, record)
    # List by size magnitude, matched or one-sided, then by slot, without
    # retaining an output dictionary per input symbol.
    candidates = [row for _, row in sorted(retained, key=lambda pair: (min(pair[0][0], 1), *pair[0][1:]), reverse=True)]
    complete = ("ambiguous_duplicate" not in counts and "size_unavailable" not in counts and
                "only_in_base" not in counts and "only_in_candidate" not in counts)
    budget = _budget(deltas, max_symbol_growth, confirmed, complete)
    listed_over = sum(rank[0] == 2 for rank, _ in retained)
    return dict(_header("symbols", confirmed, show, _SYMBOL_NOTE),
                base=_symbol_summary(base), candidate=_symbol_summary(candidate), match_counts=dict(counts),
                symbols=candidates, omitted_symbol_details=sum(counts.values()) - len(candidates),
                budget=budget, omitted_budget_exceedances=budget["observed_exceedances"] - listed_over if budget else 0,
                identity_note="Exact symbol name and type; duplicate records remain ambiguous. No demangling or address matching across exports.")


def _layer_totals(layers: dict[str, Descriptor]) -> dict[str, int]:
    compressed = sum(x.size for x in layers.values() if _LAYER_TYPES.get(x.media_type) in {"gzip", "zstd"})
    uncompressed = sum(x.size for x in layers.values() if _LAYER_TYPES.get(x.media_type) == "uncompressed")
    total = sum(x.size for x in layers.values())
    return {"unique_descriptor_bytes": total, "recognized_compressed_descriptor_bytes": compressed,
            "recognized_uncompressed_descriptor_bytes": uncompressed, "unclassified_descriptor_bytes": total-compressed-uncompressed}


def compare_oci(base: Manifest, candidate: Manifest, *, confirmed: bool = False,
                show: bool = False, max_new_layer_bytes: Optional[int] = None,
                max_layer_growth: Optional[int] = None) -> dict[str, Any]:
    left, right = _unique(base.layers), _unique(candidate.layers)
    all_before = dict(left)
    all_before[base.config.digest] = base.config
    all_after = dict(right)
    all_after[candidate.config.digest] = candidate.config
    for digest in all_before.keys() & all_after.keys():
        if all_before[digest] != all_after[digest]:
            raise InputError("Matching digest disagrees in size or media type")
    lc, rc = Counter(x.digest for x in base.layers), Counter(x.digest for x in candidate.layers)
    ids = sorted(left.keys() | right.keys())
    rows: list[dict[str, Any]] = []
    groups: dict[str, dict[str, Descriptor]] = {"added": {}, "removed": {}, "reused": {}}
    for slot, ident in enumerate(ids, 1):
        status = "reused" if ident in left and ident in right else "added" if ident in right else "removed"
        descriptor = right[ident] if ident in right else left[ident]
        groups[status][ident] = descriptor
        record = {"slot": slot, "status": status, "descriptor_bytes": descriptor.size,
                  "compression": _LAYER_TYPES.get(descriptor.media_type, "unknown"),
                  "base_occurrences": lc[ident], "candidate_occurrences": rc[ident]}
        if show:
            record["digest"] = ident
        rows.append(record)
    rows.sort(key=lambda record: (record["status"] == "reused", -record["descriptor_bytes"], record["slot"]))
    totals = {key: dict(_layer_totals(group), unique_layers=len(group)) for key, group in groups.items()}
    b, c = _layer_totals(left), _layer_totals(right)
    growth = c["unique_descriptor_bytes"] - b["unique_descriptor_bytes"]
    same_type = base.media_type == candidate.media_type
    config: dict[str, Any] = {"same_digest": base.config.digest == candidate.config.digest,
                              "base_descriptor_bytes": base.config.size, "candidate_descriptor_bytes": candidate.config.size,
                              "delta_bytes": candidate.config.size - base.config.size}
    if show:
        config.update(base_digest=base.config.digest, candidate_digest=candidate.config.digest)
    return dict(_header("oci", confirmed, show, _OCI_NOTE), manifest_media_types_match=same_type,
                base=base_view(base, b), candidate=base_view(candidate, c),
                layer_changes=totals, unique_layer_descriptor_growth_bytes=growth,
                same_layer_digest_sequence=[x.digest for x in base.layers] == [x.digest for x in candidate.layers],
                same_layer_digest_multiset=lc == rc, layers=rows[:MAX_DETAILS], omitted_layer_details=max(0, len(ids)-MAX_DETAILS),
                config=config, budgets={
                    "added_unique_layer_descriptor_bytes": _budget([totals["added"]["unique_descriptor_bytes"]], max_new_layer_bytes, confirmed and same_type, same_type),
                    "net_unique_layer_descriptor_growth_bytes": _budget([growth], max_layer_growth, confirmed and same_type, same_type)})


def base_view(manifest: Manifest, totals: dict[str, int]) -> dict[str, int]:
    return dict(totals, layer_occurrences=len(manifest.layers), unique_layers=len({x.digest for x in manifest.layers}))


def format_report(report: dict[str, Any]) -> str:
    mode = report["mode"]
    lines = [f"Saved {mode} size observations (bytes; advisory only)."]
    if mode == "sections":
        for state, count in sorted(report["presence_counts"].items()):
            lines.append(f"- {state}: {count} artifacts")
        for item in report["artifacts"][:20]:
            label = f"artifact {item['slot']}"
            if report["identifiers_included"]:
                label += " " + json.dumps(item["artifact"], ensure_ascii=True)
            before, after = item["base"], item["candidate"]
            if before is not None and after is not None:
                delta = item["delta"]
                lines.append(f"- {label}: text {before['text']} -> {after['text']} ({delta['text']:+d}); "
                             f"data {before['data']} -> {after['data']} ({delta['data']:+d}); "
                             f"BSS {before['bss']} -> {after['bss']} ({delta['bss']:+d}).")
            else:
                size = before or after
                lines.append(f"- {label}: {item['presence']}; reported text/data/BSS "
                             f"{size['text']}/{size['data']}/{size['bss']}; delta unavailable.")
        budgets = report["budgets"]
    elif mode == "symbols":
        for side in ("base", "candidate"):
            group = report[side]
            lines.append(f"- {side}: {group['records']} records; {group['weak_records']} weak, "
                         f"{group['undefined_records']} undefined, {group['unknown_size_records']} unknown-size, "
                         f"including {group['negative_reported_size_records']} negative reported-size records, "
                         f"{group['zero_size_records']} explicit-zero; {group['ambiguous_name_type_pairs']} ambiguous pairs; "
                         f"{group['observed_overlapping_interval_records']} numeric intervals overlap earlier records.")
        lines.extend(f"- {key}: {value}" for key, value in sorted(report["match_counts"].items()))
        # Show up to ten rows over the budget even when larger rows come first.
        limit = report["budget"]["limit_bytes"] if report["budget"] else None
        over = [x for x in report["symbols"] if limit is not None and (x["size_delta_bytes"] or 0) > limit][:10]
        slots = {x["slot"] for x in over}
        others = [x for x in report["symbols"] if x["slot"] not in slots][:20 - len(over)]
        slots |= {x["slot"] for x in others}
        for item in (x for x in report["symbols"] if x["slot"] in slots):
            label = f"symbol {item['slot']}"
            if report["identifiers_included"]:
                label += " " + json.dumps(item["symbol"], ensure_ascii=True)
            delta = item["size_delta_bytes"]
            if delta is None:
                size = item["base_size_bytes"] if item["state"] == "only_in_base" else item["candidate_size_bytes"]
                known = f"reported size {size}; " if item["state"].startswith("only_in_") and size is not None else ""
                lines.append(f"- {label} ({item['type']}): {item['state']}; {known}size delta unavailable.")
            else:
                lines.append(f"- {label} ({item['type']}): {item['base_size_bytes']} -> {item['candidate_size_bytes']} ({delta:+d}).")
        if report["omitted_budget_exceedances"]:
            lines.append(f"{report['omitted_budget_exceedances']} symbols over the budget are not listed in this report.")
        budgets = {"per_matched_symbol_growth": report["budget"]}
    else:
        for group in ("base", "candidate"):
            data = report[group]
            lines.append(f"- {group}: {data['unique_layers']} unique layers, {data['layer_occurrences']} occurrences, "
                         f"{data['unique_descriptor_bytes']} descriptor bytes; "
                         f"{data['recognized_compressed_descriptor_bytes']} recognized compressed, "
                         f"{data['recognized_uncompressed_descriptor_bytes']} uncompressed, "
                         f"{data['unclassified_descriptor_bytes']} unclassified.")
        for key, value in report["layer_changes"].items():
            lines.append(f"- {key}: {value['unique_layers']} unique layers, {value['unique_descriptor_bytes']} descriptor bytes.")
        cfg = report["config"]
        lines.append(f"- config: {cfg['base_descriptor_bytes']} -> {cfg['candidate_descriptor_bytes']} descriptor bytes, separately.")
        lines.append("Layer sequence identical." if report["same_layer_digest_sequence"] else
                     "Layer sequence differs; order and repeated occurrences matter.")
        for item in report["layers"][:20]:
            label = f"layer {item['slot']}"
            if report["identifiers_included"]:
                label += " " + json.dumps(item["digest"], ensure_ascii=True)
            lines.append(f"- {label}: {item['status']}, {item['descriptor_bytes']} bytes ({item['compression']}).")
        budgets = report["budgets"]
    if any(report.get(k, 0) > 0 for k in ("omitted_artifact_details", "omitted_symbol_details", "omitted_layer_details")) or any(
            len(report.get(k, [])) > 20 for k in ("artifacts", "symbols", "layers")):
        lines.append("Additional detail in bounded JSON; omitted records are counted.")
    for name, item in budgets.items():
        if item is not None:
            lines.append(f"Budget {name}: {item['status']}, limit {item['limit_bytes']} bytes; "
                         f"{item['observed_exceedances']} observed exceedances across {item['evaluated_values']} values.")
    lines.extend((report["interpretation"], report["scope_note"], report["privacy"]))
    return "\n".join(lines)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid arguments; run the intended subcommand with --help")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(description=__doc__)
    subs = parser.add_subparsers(dest="source", required=True)
    sections = subs.add_parser("sections", help="two saved GNU size Berkeley reports")
    sections.add_argument("--max-text-data-growth", type=int, metavar="BYTES")
    sections.add_argument("--max-bss-growth", type=int, metavar="BYTES")
    symbols = subs.add_parser("symbols", help="two saved GNU nm POSIX decimal reports")
    symbols.add_argument("--max-symbol-growth", type=int, metavar="BYTES")
    oci = subs.add_parser("oci", help="two saved OCI or Docker image manifest JSON files")
    oci.add_argument("--max-new-layer-bytes", type=int, metavar="BYTES")
    oci.add_argument("--max-layer-growth", type=int, metavar="BYTES")
    for cmd in (sections, symbols, oci):
        cmd.add_argument("base")
        cmd.add_argument("candidate")
        cmd.add_argument("--json", action="store_true")
        cmd.add_argument("--confirm-comparable", action="store_true", help="attest matching build/export scope for advisory budgets")
        cmd.add_argument("--show-identifiers", action="store_true", help="include artifact/symbol/digest identifiers in private output")
    args = parser.parse_args(argv)
    try:
        if args.base == args.candidate == "-":
            raise InputError("At most one saved report may use stdin")
        left, right = read_saved(args.base), read_saved(args.candidate)
        if args.source == "sections":
            result = compare_sections(parse_sections(left), parse_sections(right), confirmed=args.confirm_comparable,
                                      show=args.show_identifiers, max_text_data_growth=args.max_text_data_growth,
                                      max_bss_growth=args.max_bss_growth)
        elif args.source == "symbols":
            result = compare_symbols(parse_symbols(left), parse_symbols(right), confirmed=args.confirm_comparable,
                                     show=args.show_identifiers, max_symbol_growth=args.max_symbol_growth)
        else:
            result = compare_oci(parse_oci(left), parse_oci(right), confirmed=args.confirm_comparable,
                                 show=args.show_identifiers, max_new_layer_bytes=args.max_new_layer_bytes,
                                 max_layer_growth=args.max_layer_growth)
    except InputError as exc:
        print("coverwhy-binary-sizes: " + str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError):
        print("coverwhy-binary-sizes: cannot read selected report", file=sys.stderr)
        return 2
    try:
        print(json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False) if args.json else format_report(result))
        sys.stdout.flush()
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
