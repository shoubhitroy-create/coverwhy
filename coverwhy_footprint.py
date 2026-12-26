"""Explain changes in saved esbuild metafiles and artifact byte manifests.

No builds, directory scans, extraction, downloads or compression estimates.
Output bytes and attributed input bytes refer to the reported build outputs,
not runtime network transfer. Default output withholds all paths and names.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
from collections import Counter
from dataclasses import dataclass
import json
import os
import posixpath
import re
import stat
import sys
import unicodedata
from typing import Any, NoReturn, Optional

MAX_BYTES = 16 * 1024 * 1024
MAX_FILES = 20_000
MAX_MODULES = 50_000
MAX_EDGES = 200_000
MAX_PATH = 2048
MAX_TOTAL = (1 << 53) - 1
TOP = 20
_SCHEMA = "coverwhy-footprint-manifest-v1"
_BASIS = (
    "Raw totals are sums of distinct listed output/file byte counts. They are not network transfer, "
    "archive size, source size or runtime load. Per-input attribution is producer-reported bytes in outputs; "
    "a shared module emitted in several chunks contributes in each emitted file. Attribution plus unassigned "
    "output bytes reconciles to the raw output total. Residual bytes are not necessarily only overhead. "
    "Exact paths are compared; hashed chunk names, moves, changed build settings or scope can explain differences. "
    "No cause of growth or rename is inferred. Budgets are advisory, not gates."
)


class InputError(ValueError):
    """Safe static diagnostic with no raw file/path values."""


@dataclass
class Output:
    path: str
    slot: int
    raw: int
    category: str
    inputs: Optional[dict[str, int]]
    entry: Optional[str]
    gzip: Optional[int]


@dataclass
class Module:
    path: str
    slot: int
    source: int
    emitted: int
    outputs: int
    category: str


@dataclass
class Snapshot:
    kind: str
    files: dict[str, Output]
    modules: Optional[dict[str, Module]]
    raw_total: int
    attribution: Optional[int]
    residual: Optional[int]
    scope: Optional[str]
    complete: Optional[bool]
    compression_profile: Optional[str]
    gzip_total: Optional[int]
    gzip_known: int
    gzip_files: int


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for key, value in pairs:
        if key in output:
            raise InputError("Duplicate JSON object key.")
        output[key] = value
    return output


def _parse_int(value: str) -> int:
    if len(value) > 20:
        raise InputError("JSON integer exceeds supported length.")
    return int(value)


def _parse_float(value: str) -> float:
    if len(value) > 64:
        raise InputError("JSON number exceeds supported length.")
    result = float(value)
    if not -1e100 <= result <= 1e100:
        raise InputError("JSON number exceeds supported range.")
    return result


def _bad_constant(_value: str) -> Any:
    raise InputError("Non-finite JSON number.")


def _guard_structure(raw: bytes) -> None:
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
                raise InputError("JSON exceeds 64 nesting levels.")
        elif byte in (93, 125):
            depth -= 1
            tokens += 1
            if depth < 0:
                raise InputError("Invalid JSON structure.")
        elif byte in (44, 58):
            tokens += 1
        if tokens > 2_000_000:
            raise InputError("JSON exceeds two million structural elements.")


def parse_json(raw: bytes) -> Any:
    if len(raw) > MAX_BYTES:
        raise InputError("Input exceeds 16 MiB.")
    _guard_structure(raw)
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_int=_parse_int,
                          parse_float=_parse_float, parse_constant=_bad_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError, OverflowError):
        raise InputError("Expected valid UTF-8 JSON within supported limits.") from None


def read_saved(path: str) -> Any:
    """Bounded read of explicit local regular file or stdin only."""
    try:
        if path == "-":
            raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        else:
            if not path or path.startswith(("//", "\\\\")) or "://" in path:
                raise InputError("Select an explicit local JSON file or '-'.")
            before = os.lstat(path)
            if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
                stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
            ):
                raise InputError("Select a local regular file, not a link or device.")
            if before.st_size > MAX_BYTES:
                raise InputError("Input exceeds 16 MiB.")
            flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
            flags |= getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(path, flags), "rb") as handle:
                opened = os.fstat(handle.fileno())
                if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                    raise InputError("Input changed while opening.")
                raw = handle.read(MAX_BYTES + 1)
                final = os.fstat(handle.fileno())
                if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (
                    final.st_size, final.st_mtime_ns, final.st_ctime_ns
                ):
                    raise InputError("Input changed while being read.")
    except (OSError, ValueError) as exc:
        if isinstance(exc, InputError):
            raise
        raise InputError("Cannot read the selected JSON file.") from None
    return parse_json(raw)


def _size(value: Any) -> int:
    if type(value) is not int or not 0 <= value <= MAX_TOTAL:
        raise InputError("Byte counts must be nonnegative integers within the supported exact range.")
    return value


def _add(a: int, b: int) -> int:
    result = a + b
    if result > MAX_TOTAL:
        raise InputError("Aggregate byte count exceeds the supported exact range.")
    return result


def _path(value: Any, portable: bool = False) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_PATH:
        raise InputError("Missing or invalid bounded artifact/module identity.")
    if any(unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in value):
        raise InputError("Artifact/module identity contains unsafe control characters.")
    if portable:
        # Manifest identity is a logical POSIX-style relative path, never a
        # filesystem location. Reject obvious alias/traversal forms; do not
        # casefold or guess Unicode normalization.
        if "\\" in value or ":" in value or value.startswith("/"):
            raise InputError("Manifest paths must be relative POSIX-style identities.")
        if any(part in ("", ".", "..") or part.endswith((" ", ".")) for part in value.split("/")):
            raise InputError("Manifest path has an empty, traversal or ambiguous component.")
    return value


def _descriptor(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise InputError("Missing or invalid scope/compression descriptor.")
    if any(unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in value):
        raise InputError("Scope/compression descriptor contains unsafe controls.")
    return value


def _category(path: str) -> str:
    """Extension classification only, not a claim about MIME or runtime usage."""
    suffix = path.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].rsplit(".", 1)
    ext = suffix[-1].lower() if len(suffix) == 2 else ""
    if ext in {"js", "mjs", "cjs", "jsx", "ts", "tsx", "mts", "cts"}:
        return "script"
    if ext in {"css", "scss", "sass", "less"}:
        return "stylesheet"
    if ext == "map":
        return "source_map"
    if ext in {"png", "jpg", "jpeg", "gif", "svg", "webp", "avif", "ico", "bmp"}:
        return "image"
    if ext in {"woff", "woff2", "ttf", "otf", "eot"}:
        return "font"
    if ext in {"html", "htm"}:
        return "html"
    if ext in {"json", "jsonl", "csv", "xml", "yaml", "yml"}:
        return "data"
    if ext == "wasm":
        return "wasm"
    if ext in {"gz", "zip", "br", "tar", "tgz", "7z"}:
        return "archive"
    return "other"


def _module_category(path: str) -> str:
    # Lexical convention only; no package ownership or ecosystem lookup.
    segments = path.replace("\\", "/").split("/")
    return "node_modules_path" if "node_modules" in segments else "other_input_path"


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise InputError("Expected a JSON object in footprint evidence.")
    return value


def _esbuild(obj: Any) -> Snapshot:
    root = _object(obj)
    inputs = _object(root.get("inputs"))
    outputs = _object(root.get("outputs"))
    if len(inputs) > MAX_MODULES or len(outputs) > MAX_FILES:
        raise InputError("Metafile exceeds supported input/output limits.")
    files: dict[str, Output] = {}
    modules: dict[str, Module] = {}
    raw_total = attributed = residual = edges = 0
    for slot, (key, data) in enumerate(inputs.items(), 1):
        path = _path(key)
        size = _size(_object(data).get("bytes"))
        modules[path] = Module(path, slot, size, 0, 0, _module_category(path))
    output_aliases: set[str] = set()
    for slot, (key, data) in enumerate(outputs.items(), 1):
        path = _path(key)
        alias = posixpath.normpath(path.replace("\\", "/"))
        if alias in output_aliases:
            raise InputError("Metafile contains lexically aliased output paths.")
        output_aliases.add(alias)
        data = _object(data)
        size = _size(data.get("bytes"))
        contribution = _object(data.get("inputs"))
        edges += len(contribution)
        if edges > MAX_EDGES:
            raise InputError("Metafile exceeds 200,000 input/output attribution edges.")
        by_input = {}
        sub_total = 0
        for module_path, details in contribution.items():
            source = _path(module_path)
            if source not in modules:
                raise InputError("Output attribution references an undeclared input.")
            n = _size(_object(details).get("bytesInOutput"))
            sub_total = _add(sub_total, n)
            by_input[source] = n
            item = modules[source]
            item.emitted = _add(item.emitted, n)
            if n:
                item.outputs += 1
        if sub_total > size:
            raise InputError("Input attribution exceeds the reported output byte count.")
        entry = None if data.get("entryPoint") is None else _path(data["entryPoint"])
        if entry is not None and entry not in modules:
            raise InputError("Output entry point references an undeclared input.")
        files[path] = Output(path, slot, size, _category(path), by_input, entry, None)
        raw_total = _add(raw_total, size)
        attributed = _add(attributed, sub_total)
        residual = _add(residual, size - sub_total)
    assert attributed + residual == raw_total
    return Snapshot("esbuild", files, modules, raw_total, attributed, residual, None, None, None, None, 0, 0)


def _manifest(obj: Any) -> Snapshot:
    root = _object(obj)
    if root.get("schema") != _SCHEMA:
        raise InputError("Unknown artifact manifest schema.")
    scope = _descriptor(root.get("scope"))
    complete = root.get("complete")
    if type(complete) is not bool:
        raise InputError("Artifact manifest must explicitly declare complete true or false.")
    rows = root.get("files")
    if not isinstance(rows, list) or len(rows) > MAX_FILES:
        raise InputError("Manifest files must be a list of at most 20,000 entries.")
    descriptor = root.get("gzip")
    profile = None
    if descriptor is not None:
        descriptor = _object(descriptor)
        if descriptor.get("algorithm") != "gzip" or descriptor.get("measured") is not True:
            raise InputError("Gzip metadata requires algorithm gzip and measured true.")
        # A comparable profile explicitly identifies the producer's
        # per-file measurement settings. Its claim is not independently verified.
        if descriptor.get("mode") != "per-file":
            raise InputError("Only individually measured per-file gzip sizes are supported.")
        profile = _descriptor(descriptor.get("profile"))
    raw_total = gzip_known = count_gzip = 0
    files: dict[str, Output] = {}
    for slot, raw in enumerate(rows, 1):
        row = _object(raw)
        path = _path(row.get("path"), True)
        if path in files:
            raise InputError("Duplicate artifact path in saved manifest.")
        size = _size(row.get("bytes"))
        gz = row.get("gzip_bytes")
        if gz is not None:
            if profile is None:
                raise InputError("Measured gzip bytes require explicit gzip profile metadata.")
            gz = _size(gz)
            # A complete gzip member is at least 20 bytes (10 header + 2
            # empty deflate block + 8 trailer); do not accept invented zero.
            if gz < 20:
                raise InputError("A measured gzip member must contain at least 20 bytes.")
            count_gzip += 1
            gzip_known = _add(gzip_known, gz)
        raw_total = _add(raw_total, size)
        files[path] = Output(path, slot, size, _category(path), None, None, gz)
    gzip_total = gzip_known if profile is not None and count_gzip == len(files) else None
    return Snapshot("manifest", files, None, raw_total, None, None, scope, complete,
                    profile, gzip_total, gzip_known, count_gzip)


def parse_snapshot(obj: Any, kind: str) -> Snapshot:
    if kind == "esbuild":
        return _esbuild(obj)
    if kind == "manifest":
        return _manifest(obj)
    raise InputError("Choose an explicit supported footprint format.")


def attach_measurements(bundle: Snapshot, measured: Snapshot) -> None:
    """Attach explicitly measured gzip counts to an already parsed esbuild list.

    Require exactly the same set of output names and exact raw byte counts,
    not a fuzzy basename association. Equality of names/sizes cannot establish
    content identity; the caller must supply measurements from the same build.
    No filesystem inspection is performed.
    """
    if bundle.kind != "esbuild" or measured.kind != "manifest" or not measured.complete:
        raise InputError("An esbuild measurement companion must be a complete artifact manifest.")
    if measured.compression_profile is None:
        raise InputError("Measurement companion needs explicit per-file gzip metadata.")
    if set(bundle.files) != set(measured.files):
        raise InputError("Measurement companion paths do not exactly match esbuild outputs.")
    for path, item in bundle.files.items():
        if item.raw != measured.files[path].raw:
            raise InputError("Measurement companion raw bytes do not match esbuild outputs.")
    for path, item in bundle.files.items():
        item.gzip = measured.files[path].gzip
    bundle.scope = measured.scope
    bundle.complete = measured.complete
    bundle.compression_profile = measured.compression_profile
    bundle.gzip_total = measured.gzip_total
    bundle.gzip_known = measured.gzip_known
    bundle.gzip_files = measured.gzip_files


def _output_row(item: Output, names: bool) -> dict[str, Any]:
    assigned = sum(item.inputs.values()) if item.inputs is not None else None
    row: dict[str, Any] = {
        "slot": item.slot, "category": item.category, "raw_bytes": item.raw, "gzip_bytes": item.gzip,
        "attributed_bytes": assigned, "unassigned_bytes": item.raw - assigned if assigned is not None else None,
        "entry_point_present": item.entry is not None,
    }
    if names:
        row["private_path"] = item.path
        if item.entry is not None:
            row["private_entry_point"] = item.entry
    return row


def _module_row(item: Module, names: bool) -> dict[str, Any]:
    row: dict[str, Any] = {
        "slot": item.slot, "category": item.category, "source_bytes": item.source,
        "emitted_bytes": item.emitted, "outputs_with_nonzero_attribution": item.outputs,
    }
    if names:
        row["private_path"] = item.path
    return row


def _gzip_status(snap: Snapshot) -> str:
    if snap.compression_profile is None:
        return "unavailable"
    return "all_listed_files_measured" if snap.gzip_total is not None else "partial_measurement"


def _budget(snap: Snapshot, amount: Optional[int], gzip: bool = False) -> Optional[dict[str, Any]]:
    if amount is None:
        return None
    amount = _size(amount)
    count = snap.gzip_total if gzip else snap.raw_total
    if count is None:
        status = "unavailable_measurement"
    elif count > amount:
        status = "listed_over_budget"
    elif snap.complete is False:
        status = "inconclusive_partial_scope"
    else:
        status = "listed_within_budget"
    return {"budget_bytes": amount, "observed_bytes": count, "status": status,
            "margin_bytes": amount - count if count is not None else None,
            "measure": "sum_of_individually_measured_gzip_members" if gzip else "raw_listed_file_bytes",
            "scope_complete_declared": snap.complete, "advisory_only": True}


def summary(snap: Snapshot, show_paths: bool = False, raw_budget: Optional[int] = None,
            gzip_budget: Optional[int] = None) -> dict[str, Any]:
    categories: Counter[str] = Counter()
    counts: Counter[str] = Counter()
    for item in snap.files.values():
        categories[item.category] += item.raw
        counts[item.category] += 1
    largest = sorted(snap.files.values(), key=lambda x: (-x.raw, x.slot))
    module_data = None
    if snap.modules is not None:
        by_module_category: Counter[str] = Counter()
        for module in snap.modules.values():
            by_module_category[module.category] += module.emitted
        top = sorted(snap.modules.values(), key=lambda x: (-x.emitted, x.slot))
        module_data = {"listed_inputs": len(snap.modules),
                       "inputs_with_emitted_bytes": sum(x.emitted > 0 for x in snap.modules.values()),
                       "emitted_by_input_category": dict(by_module_category),
                       "largest_emitted_inputs": [_module_row(x, show_paths) for x in top[:TOP]]}
    return {
        "format": snap.kind, "basis": _BASIS,
        "listed_files": len(snap.files), "raw_bytes": snap.raw_total,
        "scope_complete_declared": snap.complete,
        "raw_categories": [{"category": c, "file_count": counts[c], "raw_bytes": categories[c]}
                           for c in sorted(categories)],
        "attribution": {"status": "available" if snap.attribution is not None else "unavailable",
                        "input_bytes_in_outputs": snap.attribution, "unassigned_output_bytes": snap.residual},
        "largest_outputs": [_output_row(item, show_paths) for item in largest[:TOP]],
        "modules": module_data,
        "gzip": {"status": _gzip_status(snap), "measured_files": snap.gzip_files,
                 "listed_files": len(snap.files), "measured_subtotal_bytes": snap.gzip_known
                 if snap.compression_profile is not None else None, "all_listed_files_bytes": snap.gzip_total,
                 "basis": "Sum of individually measured gzip members, not a single archive or actual network transfer."},
        "raw_budget": _budget(snap, raw_budget), "gzip_budget": _budget(snap, gzip_budget, True),
        "privacy": "includes private paths" if show_paths else "paths, entry point names and scope/profile values withheld",
    }


def _changes(rows: list[dict[str, Any]], field: str) -> dict[str, Any]:
    positive = [r for r in rows if r[field] > 0]
    negative = [r for r in rows if r[field] < 0]
    positive.sort(key=lambda r: (-r[field], r.get("before_slot") or MAX_FILES + MAX_MODULES, r.get("after_slot") or 0))
    negative.sort(key=lambda r: (r[field], r.get("before_slot") or MAX_FILES + MAX_MODULES, r.get("after_slot") or 0))
    return {"growth_count": len(positive), "shrink_count": len(negative), "zero_delta_count": len(rows)-len(positive)-len(negative),
            "largest_growth": positive[:TOP], "largest_shrink": negative[:TOP]}


def _presence(first: Any, second: Any) -> str:
    return "both" if first is not None and second is not None else ("only_before" if first is not None else "only_after")


def _category_totals(snap: Snapshot) -> Counter[str]:
    totals: Counter[str] = Counter()
    for item in snap.files.values():
        totals[item.category] += item.raw
    return totals


def compare(before: Snapshot, after: Snapshot, show_paths: bool = False,
            raw_budget: Optional[int] = None, gzip_budget: Optional[int] = None) -> dict[str, Any]:
    if before.kind != after.kind:
        raise InputError("Compare saved reports of the same format.")
    pre = summary(before, show_paths)
    post = summary(after, show_paths, raw_budget, gzip_budget)
    base: dict[str, Any] = {"format": before.kind, "basis": _BASIS, "before": pre, "after": post}
    if before.scope is not None and after.scope is not None and before.scope != after.scope:
        return {**base, "status": "incompatible_declared_scopes", "comparison": None,
                "scope_note": "Different declared scopes; do not interpret the totals as a like-for-like change."}
    scope_note = ("same declared scope" if before.scope is not None and before.scope == after.scope
                  else "scope agreement is not independently established")
    if before.complete is False or after.complete is False:
        scope_note += "; at least one file list declares partial coverage"
    gzip_comparable = (before.compression_profile is not None and
                       before.compression_profile == after.compression_profile and
                       before.gzip_total is not None and after.gzip_total is not None)
    file_rows: list[dict[str, Any]] = []
    presence: Counter[str] = Counter()
    presence_delta: Counter[str] = Counter()
    by_entry_before: dict[tuple[str, str], list[int]] = {}
    by_entry_after: dict[tuple[str, str], list[int]] = {}
    for key in sorted(set(before.files) | set(after.files)):
        a, b = before.files.get(key), after.files.get(key)
        state = _presence(a, b)
        presence[state] += 1
        delta = (b.raw if b is not None else 0) - (a.raw if a is not None else 0)
        presence_delta[state] += delta
        item = a if a is not None else b
        assert item is not None
        row: dict[str, Any] = {
            "before_slot": a.slot if a is not None else None, "after_slot": b.slot if b is not None else None,
            "presence": state, "category": item.category,
            "before_raw_bytes": a.raw if a is not None else None, "after_raw_bytes": b.raw if b is not None else None,
            "raw_delta_bytes": delta, "gzip_delta_bytes": None,
        }
        if gzip_comparable:
            old_gzip = a.gzip if a is not None else 0
            new_gzip = b.gzip if b is not None else 0
            assert old_gzip is not None and new_gzip is not None
            row["gzip_delta_bytes"] = new_gzip - old_gzip
        if show_paths:
            row["private_path"] = key
        file_rows.append(row)
        if state == "only_before" and a is not None and a.entry is not None:
            by_entry_before.setdefault((a.entry, a.category), []).append(a.slot)
        elif state == "only_after" and b is not None and b.entry is not None:
            by_entry_after.setdefault((b.entry, b.category), []).append(b.slot)

    raw_delta = after.raw_total - before.raw_total
    assert sum(r["raw_delta_bytes"] for r in file_rows) == raw_delta
    assert sum(presence_delta.values()) == raw_delta
    old_categories, new_categories = _category_totals(before), _category_totals(after)
    category_changes: list[dict[str, Any]] = []
    for category in sorted(set(old_categories) | set(new_categories)):
        category_changes.append({"category": category, "before_raw_bytes": old_categories[category],
                                 "after_raw_bytes": new_categories[category],
                                 "raw_delta_bytes": new_categories[category]-old_categories[category]})
    assert sum(row["raw_delta_bytes"] for row in category_changes) == raw_delta
    candidates = []
    for key2 in sorted(set(by_entry_before) & set(by_entry_after)):
        old_slots, new_slots = by_entry_before[key2], by_entry_after[key2]
        candidates.append({"before_slots": old_slots, "after_slots": new_slots, "category": key2[1],
                           "status": "unique_entry_point_candidate" if len(old_slots) == len(new_slots) == 1
                           else "ambiguous_entry_point_candidates"})
    module_changes = None
    accounting = None
    if before.modules is not None and after.modules is not None:
        rows = []
        cat_before: Counter[str] = Counter()
        cat_after: Counter[str] = Counter()
        for key in sorted(set(before.modules) | set(after.modules)):
            old, new = before.modules.get(key), after.modules.get(key)
            item2 = old if old is not None else new
            assert item2 is not None
            old_emitted, new_emitted = old.emitted if old else 0, new.emitted if new else 0
            cat_before[item2.category] += old_emitted
            cat_after[item2.category] += new_emitted
            row = {"before_slot": old.slot if old else None, "after_slot": new.slot if new else None,
                   "presence": _presence(old, new), "category": item2.category,
                   "before_emitted_bytes": old.emitted if old else None,
                   "after_emitted_bytes": new.emitted if new else None,
                   "emitted_delta_bytes": new_emitted-old_emitted,
                   "before_source_bytes": old.source if old else None,
                   "after_source_bytes": new.source if new else None,
                   "before_emitted_output_count": old.outputs if old else None,
                   "after_emitted_output_count": new.outputs if new else None}
            if show_paths:
                row["private_path"] = key
            rows.append(row)
        assert before.attribution is not None and after.attribution is not None
        assert before.residual is not None and after.residual is not None
        input_delta = after.attribution - before.attribution
        residual_delta = after.residual - before.residual
        assert sum(r["emitted_delta_bytes"] for r in rows) == input_delta
        assert input_delta + residual_delta == raw_delta
        accounting = {"input_attributed_delta_bytes": input_delta, "unassigned_output_delta_bytes": residual_delta,
                      "raw_delta_bytes": raw_delta}
        module_changes = {"inputs_observed": len(rows), **_changes(rows, "emitted_delta_bytes"),
                          "emitted_category_changes": [{"category": cat, "before_emitted_bytes": cat_before[cat],
                                                        "after_emitted_bytes": cat_after[cat],
                                                        "emitted_delta_bytes": cat_after[cat]-cat_before[cat]}
                                                       for cat in sorted(set(cat_before) | set(cat_after))]}
    gzip_delta = None
    gzip_changes = None
    if gzip_comparable:
        assert before.gzip_total is not None and after.gzip_total is not None
        gzip_delta = after.gzip_total - before.gzip_total
        assert sum(row["gzip_delta_bytes"] for row in file_rows) == gzip_delta
        gzip_changes = _changes(file_rows, "gzip_delta_bytes")
    matched_rows = [row for row in file_rows if row["presence"] == "both"]
    matched_growth = sum(row["raw_delta_bytes"] for row in matched_rows if row["raw_delta_bytes"] > 0)
    matched_shrink = sum(row["raw_delta_bytes"] for row in matched_rows if row["raw_delta_bytes"] < 0)
    return {**base, "status": "observed_list_comparison", "scope_note": scope_note,
            "comparison": {
                "raw_delta_bytes": raw_delta,
                "raw_file_presence": {key: {"count": presence[key], "net_delta_bytes": presence_delta[key]}
                                      for key in ("both", "only_before", "only_after")},
                "raw_file_changes": _changes(file_rows, "raw_delta_bytes"),
                "matched_raw_resize": {"count": sum(row["raw_delta_bytes"] != 0 for row in matched_rows),
                                       "growth_bytes": matched_growth, "shrink_bytes": matched_shrink,
                                       "net_delta_bytes": matched_growth+matched_shrink,
                                       **_changes(matched_rows, "raw_delta_bytes")},
                "raw_category_changes": category_changes,
                "entry_point_rename_candidates": {"count": len(candidates), "rows": candidates[:TOP],
                                                  "note": "Shared explicit entry point and category suggest candidates only. These outputs remain unmatched."},
                "module_changes": module_changes, "raw_attribution_accounting": accounting,
                "gzip": {"status": "comparable_measured_lists" if gzip_comparable else "unavailable_or_incompatible",
                         "delta_bytes": gzip_delta, "file_changes": gzip_changes,
                         "basis": "Only full listed-file gzip measurements with the same declared per-file profile are compared."},
            }}


def _safe_path(row: dict[str, Any]) -> str:
    if "private_path" not in row:
        return ""
    return " " + json.dumps(row["private_path"], ensure_ascii=True)


def _number(value: Optional[int], signed: bool = False) -> str:
    if value is None:
        return "unavailable"
    return f"{value:+,} B" if signed else f"{value:,} B"


def _render_budget(row: Optional[dict[str, Any]], label: str) -> list[str]:
    if row is None:
        return []
    return [f"{label} budget {_number(row['budget_bytes'])}: {row['status'].replace('_', ' ')} "
            f"(observed {_number(row['observed_bytes'])}, margin {_number(row['margin_bytes'], True)})."]


def render_single(report: dict[str, Any]) -> str:
    lines = [f"{report['format']} footprint: {_number(report['raw_bytes'])} across {report['listed_files']} listed files.",
             "By output extension: " + (", ".join(f"{r['category']} {_number(r['raw_bytes'])}" for r in report["raw_categories"]) or "none")]
    scope = report["scope_complete_declared"]
    lines.append("Scope: " + ("declared complete for the saved list" if scope is True else
                              "declared partial" if scope is False else
                              "producer-listed outputs only; deployment completeness unknown") + ".")
    assigned = report["attribution"]
    if assigned["status"] == "available":
        lines.append(f"Attributed input bytes: {_number(assigned['input_bytes_in_outputs'])}; "
                     f"unassigned output bytes: {_number(assigned['unassigned_output_bytes'])}.")
    lines.append(f"Gzip: {report['gzip']['status'].replace('_', ' ')} "
                 f"({report['gzip']['measured_files']}/{report['gzip']['listed_files']} measured); "
                 f"all listed files {_number(report['gzip']['all_listed_files_bytes'])}.")
    lines.append("Largest listed outputs:")
    for row in report["largest_outputs"][:5]:
        lines.append(f"  Output slot {row['slot']}{_safe_path(row)}: {_number(row['raw_bytes'])}, {row['category']}.")
    if report["modules"] is not None:
        lines.append("Largest producer-attributed inputs across listed outputs:")
        for row in report["modules"]["largest_emitted_inputs"][:5]:
            lines.append(f"  Input slot {row['slot']}{_safe_path(row)}: {_number(row['emitted_bytes'])}.")
    lines.extend(_render_budget(report["raw_budget"], "Raw"))
    lines.extend(_render_budget(report["gzip_budget"], "Measured gzip"))
    lines.append(report["basis"])
    if report["privacy"] == "includes private paths":
        lines.append("This output includes private paths; review before sharing.")
    return "\n".join(lines)


def _rank_text(rows: dict[str, Any], field: str, label: str) -> list[str]:
    result = []
    for key, title in (("largest_growth", "growth"), ("largest_shrink", "shrinkage")):
        result.append(f"Largest {label} {title}:")
        if not rows[key]:
            result.append("  None in listed comparison.")
        for row in rows[key][:5]:
            first = row["before_slot"] if row["before_slot"] is not None else "not listed"
            second = row["after_slot"] if row["after_slot"] is not None else "not listed"
            result.append(f"  Slot {first} -> {second}{_safe_path(row)}: "
                          f"{_number(row[field], True)} ({row['presence']}, {row['category']}).")
    return result


def render_compare(report: dict[str, Any]) -> str:
    lines = [f"{report['format']} footprint comparison: {report['status'].replace('_', ' ')}.",
             report["scope_note"] + "."]
    comp = report["comparison"]
    if comp is not None:
        lines.append(f"Raw: {_number(report['before']['raw_bytes'])} -> {_number(report['after']['raw_bytes'])} "
                     f"({_number(comp['raw_delta_bytes'], True)}).")
        lines.append("File presence: " + ", ".join(f"{key.replace('_', ' ')} {value['count']} "
                                                  f"({_number(value['net_delta_bytes'], True)})"
                                                  for key,value in comp["raw_file_presence"].items()))
        resize = comp["matched_raw_resize"]
        lines.append(f"Exact-path resized files: {resize['count']}; growth {_number(resize['growth_bytes'], True)}, "
                     f"shrinkage {_number(resize['shrink_bytes'], True)}.")
        lines.append("Raw change by extension: " + (", ".join(f"{r['category']} {_number(r['raw_delta_bytes'], True)}"
                                                              for r in comp["raw_category_changes"]) or "none"))
        accounting = comp["raw_attribution_accounting"]
        if accounting is not None:
            lines.append(f"Attributed input change {_number(accounting['input_attributed_delta_bytes'], True)} + "
                         f"unassigned output change {_number(accounting['unassigned_output_delta_bytes'], True)} "
                         f"= {_number(accounting['raw_delta_bytes'], True)}.")
        lines.extend(_rank_text(comp["raw_file_changes"], "raw_delta_bytes", "output"))
        if comp["module_changes"] is not None:
            lines.extend(_rank_text(comp["module_changes"], "emitted_delta_bytes", "input attribution"))
        if comp["entry_point_rename_candidates"]["count"]:
            lines.append(f"Possible entry-point-related output identity changes: {comp['entry_point_rename_candidates']['count']} "
                         "candidate group(s), not confirmed renames.")
        if comp["gzip"]["delta_bytes"] is not None:
            lines.append(f"Measured per-file gzip: {_number(report['before']['gzip']['all_listed_files_bytes'])} -> "
                         f"{_number(report['after']['gzip']['all_listed_files_bytes'])} "
                         f"({_number(comp['gzip']['delta_bytes'], True)}).")
        else:
            lines.append("Gzip delta: unavailable or incompatible measurement profiles.")
    else:
        lines.append(f"Listed raw bytes separately: {_number(report['before']['raw_bytes'])} and {_number(report['after']['raw_bytes'])}.")
    lines.extend(_render_budget(report["after"]["raw_budget"], "Current raw"))
    lines.extend(_render_budget(report["after"]["gzip_budget"], "Current measured gzip"))
    lines.append(report["basis"])
    if report["after"]["privacy"] == "includes private paths":
        lines.append("This output includes private paths; review before sharing.")
    return "\n".join(lines)


def _budget_arg(value: str) -> int:
    if not re.fullmatch(r"[0-9]{1,16}", value):
        raise InputError("Budget must be an integer byte count.")
    return _size(int(value))


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse's default message can include a private input path or value.
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-footprint: invalid arguments; see --help.\n")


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


def main(argv: Optional[list[str]] = None) -> int:
    p = _Parser(description=__doc__.split("\n\n", 1)[0])
    p.add_argument("--format", choices=["esbuild", "manifest"], required=True)
    p.add_argument("--raw-budget", metavar="BYTES")
    p.add_argument("--gzip-budget", metavar="BYTES")
    p.add_argument("--measured-before", metavar="MANIFEST", help="optional explicit gzip measurements for first esbuild input")
    p.add_argument("--measured-after", metavar="MANIFEST", help="optional explicit gzip measurements for second esbuild input")
    p.add_argument("--show-paths", action="store_true", help="include private paths for local review")
    p.add_argument("--json", action="store_true")
    p.add_argument("files", nargs="+", metavar="FILE", help="one saved report, or BEFORE AFTER, '-' for stdin")
    args = p.parse_args(argv)
    companions = [x for x in (args.measured_before, args.measured_after) if x is not None]
    if (not 1 <= len(args.files) <= 2 or (args.files+companions).count("-") > 1
            or args.measured_after is not None and len(args.files) != 2
            or companions and args.format != "esbuild"):
        p.error("select one or two files; measurement companions are esbuild-only; stdin at most once")
    try:
        raw_budget = _budget_arg(args.raw_budget) if args.raw_budget is not None else None
        gzip_budget = _budget_arg(args.gzip_budget) if args.gzip_budget is not None else None
        snaps = [parse_snapshot(read_saved(path), args.format) for path in args.files]
        for index, path in enumerate((args.measured_before, args.measured_after)):
            if path is not None:
                attach_measurements(snaps[index], parse_snapshot(read_saved(path), "manifest"))
        if len(snaps) == 1:
            report = summary(snaps[0], args.show_paths, raw_budget, gzip_budget)
            renderer = render_single
        else:
            report = compare(snaps[0], snaps[1], args.show_paths, raw_budget, gzip_budget)
            renderer = render_compare
        output = json.dumps(report, indent=2, ensure_ascii=True, allow_nan=False) if args.json else renderer(report)
        pipe = _stdout_is_pipe()
        try:
            print(output, flush=True)
        except OSError as exc:
            _discard_failed_stdout()
            if not _broken_stdout_error(exc, pipe):
                print("Footprint evidence: Cannot write report output.", file=sys.stderr)
                return 2
        return 0  # diagnostics, never a budget gate
    except InputError as exc:
        print(f"Footprint evidence: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
