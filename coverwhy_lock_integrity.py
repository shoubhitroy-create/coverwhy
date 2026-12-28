"""Offline lockfile semantic drift and recorded manifest/graph consistency checks.

No package manager invocation, dependency fetching, scripts, or resolver. Raw
identities, names, specs, source URLs, checksums, paths and marker expressions
stay private. Reports use one-based package positions and bounded categories.
"""
from __future__ import annotations

import argparse
from collections import Counter
import datetime
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
import importlib
import json
import os
import re
import stat
import sys
from typing import Any, NoReturn, Optional, Sequence

MAX_BYTES = 8 * 1024 * 1024
MAX_NODES = 350_000
MAX_DEPTH = 64
MAX_PACKAGES = 20_000
MAX_EDGES = 100_000
MAX_VALUE = 8192
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_PY_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_.-]{0,212}[A-Za-z0-9])?\Z", re.ASCII)
_CARGO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,213}\Z", re.ASCII)
_NPM_NAME = re.compile(r"(?:@[A-Za-z0-9][A-Za-z0-9_.~-]*/)?[A-Za-z0-9][A-Za-z0-9_.~-]*\Z", re.ASCII)
_CARGO_VERSION = re.compile(r"(?:0|[1-9][0-9]{0,15})\.(?:0|[1-9][0-9]{0,15})\.(?:0|[1-9][0-9]{0,15})"
                            r"(?:-[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?"
                            r"(?:\+[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)?\Z", re.ASCII)
_CARGO_EDGE = re.compile(r"([A-Za-z0-9][A-Za-z0-9_-]*)(?: ([^\s()]+)(?: \(([^\r\n]+)\))?)?\Z", re.ASCII)
_DECIMAL_VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){0,7}\Z", re.ASCII)
_MISSING = ("missing",)
_DECLARATIONS = (("dependencies", "runtime"), ("devDependencies", "development"),
                 ("optionalDependencies", "optional"), ("peerDependencies", "peer"))
_UV_EDGES = {"dependencies", "optional-dependencies", "dev-dependencies"}
_UV_SOURCES = {"registry", "git", "url", "path", "directory", "editable", "virtual"}
_UV_MARKER_LISTS = {"resolution-markers", "supported-markers", "required-markers"}
_LIMITS = [
    "Recorded input metadata only. No package resolution, registry, checksums or artifact contents were independently verified.",
    "Versions are recorded identities, not asserted upgrades, vulnerability findings or deployment approvals.",
    "Dependency reachability is relative to recorded roots and edges; no marker, feature or target evaluation.",
    "Package positions are one-based in each saved package list. Names, sources, declarations, raw markers and hashes are withheld.",
]

Frozen = tuple[Any, ...]
Identity = tuple[str, str, Frozen]


class IntegrityInputError(ValueError):
    """Curated message without sensitive paths, source fields or dependency specs."""


@dataclass(frozen=True)
class Edge:
    name: str = field(repr=False)
    version: Optional[str] = field(repr=False)
    source: Optional[Frozen] = field(repr=False)
    scope: str
    detail: Frozen = field(repr=False)
    conditional: bool


@dataclass(frozen=True)
class Package:
    record: int
    identity: Identity = field(repr=False)
    source_kind: str
    root_marker: bool
    edges: tuple[Edge, ...] = field(repr=False)
    artifacts: Frozen = field(repr=False)
    other: Frozen = field(repr=False)


@dataclass(frozen=True)
class ResolvedEdge:
    edge: Edge = field(repr=False)
    target: Optional[Identity] = field(repr=False)
    status: str


@dataclass(frozen=True)
class Lock:
    format: str
    version: int
    revision: Optional[int]
    packages: dict[Identity, Package] = field(repr=False)
    edges: dict[Identity, tuple[ResolvedEdge, ...]] = field(repr=False)
    options: Frozen = field(repr=False)
    other: Frozen = field(repr=False)


def _read(path: str) -> str:
    if not path or _URL.match(path) or path.replace("\\", "/").startswith(("//", "/??/")):
        raise IntegrityInputError("select a local regular saved lock/manifest file")
    try:
        before = os.lstat(path)
        if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise IntegrityInputError("select a regular file, not a link or device")
        if before.st_size > MAX_BYTES:
            raise IntegrityInputError("input exceeds the 8 MiB limit")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise IntegrityInputError("input changed while opening")
            raw = stream.read(MAX_BYTES + 1)
            end = os.fstat(stream.fileno())
            if (opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns) != (end.st_size, end.st_mtime_ns, end.st_ctime_ns):
                raise IntegrityInputError("input changed while reading")
    except IntegrityInputError:
        raise
    except (OSError, ValueError):
        raise IntegrityInputError("cannot read local input; check path and permissions") from None
    if len(raw) > MAX_BYTES:
        raise IntegrityInputError("input exceeds the 8 MiB limit")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise IntegrityInputError("input must be UTF-8 text") from None
    if "\0" in text:
        raise IntegrityInputError("input contains NUL")
    return text


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise IntegrityInputError("JSON input has duplicate object keys")
        obj[key] = value
    return obj


def _constant(_: str) -> None:
    raise IntegrityInputError("non-finite numeric fields are unsupported")


def _bounded_integer_text(value: int) -> str:
    # TOML accepts hexadecimal, octal and binary integers too. Python's
    # decimal conversion limit does not protect these during TOML parsing;
    # reject them by magnitude before calling str(), including on 3.11+.
    # 426 bits spans at most 129 decimal digits, so this conversion is bounded.
    if value.bit_length() > 426:
        raise IntegrityInputError("numeric field exceeds its length limit")
    text = str(value)
    if len(text) > 128:
        raise IntegrityInputError("numeric field exceeds its length limit")
    return text


def _integer(value: str) -> int:
    if len(value) > 128:
        raise IntegrityInputError("numeric field exceeds its length limit")
    return int(value)


def _decimal(value: str) -> Decimal:
    if len(value) > 128:
        raise IntegrityInputError("numeric field exceeds its length limit")
    try:
        result = Decimal(value)
    except InvalidOperation:
        raise IntegrityInputError("invalid numeric field") from None
    if not result.is_finite() or abs(result.adjusted()) > 1_000:
        raise IntegrityInputError("non-finite or oversized numeric field")
    return result


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise IntegrityInputError("input contains a malformed object field")
    return value


def _array(value: Any, max_count: int) -> list[Any]:
    if not isinstance(value, list) or len(value) > max_count:
        raise IntegrityInputError("input collection is malformed or exceeds the record limit")
    return value


def _bounded(value: Any) -> None:
    pending = [(value, 0)]
    seen = 0
    while pending:
        current, depth = pending.pop()
        seen += 1
        if seen > MAX_NODES or depth > MAX_DEPTH:
            raise IntegrityInputError("input exceeds the structural size/depth limit")
        if type(current) is int:
            _bounded_integer_text(current)
        if isinstance(current, (list, dict)):
            if len(current) + seen + len(pending) > MAX_NODES:
                raise IntegrityInputError("input exceeds the structural size/depth limit")
            children = current.values() if isinstance(current, dict) else current
            pending.extend((child, depth + 1) for child in children)


def _json_preflight(text: str) -> None:
    depth = markers = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
            continue
        if char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            markers += 1
        elif char in "]}":
            depth -= 1
        elif char in ",:":
            markers += 1
        if depth < 0 or depth > MAX_DEPTH or markers > MAX_NODES * 2:
            raise IntegrityInputError("JSON exceeds structural limits or is malformed")


def _size(text: str) -> None:
    try:
        if len(text) > MAX_BYTES or len(text.encode("utf-8")) > MAX_BYTES:
            raise IntegrityInputError("input exceeds the 8 MiB limit")
    except UnicodeEncodeError:
        raise IntegrityInputError("input must be UTF-8 text") from None


def _json(text: str) -> dict[str, Any]:
    _size(text)
    _json_preflight(text)
    try:
        result = _object(json.loads(text, object_pairs_hook=_unique, parse_constant=_constant,
                                    parse_int=_integer, parse_float=_decimal))
    except IntegrityInputError:
        raise
    except (ValueError, RecursionError, OverflowError):
        raise IntegrityInputError("invalid JSON document") from None
    _bounded(result)
    return result


def _toml(text: str) -> dict[str, Any]:
    _size(text)
    if sys.version_info < (3, 11):
        raise IntegrityInputError("TOML lock analysis requires Python 3.11+ (stdlib tomllib); JSON checks work on Python 3.9+")
    try:
        tomllib = importlib.import_module("tomllib")
        result = _object(tomllib.loads(text, parse_float=_decimal))
    except ImportError:
        raise IntegrityInputError("TOML lock analysis requires stdlib tomllib in Python 3.11+") from None
    except IntegrityInputError:
        raise
    except (ValueError, RecursionError, OverflowError):
        raise IntegrityInputError("invalid TOML lockfile") from None
    _bounded(result)
    return result


def _string(value: Any, max_len: int = MAX_VALUE) -> str:
    if not isinstance(value, str) or not value or len(value) > max_len or any(
        ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff for c in value
    ):
        raise IntegrityInputError("input has an invalid or oversized recorded string field")
    return value


def _name(value: Any, ecosystem: str) -> str:
    name = _string(value, 214)
    pattern = {"uv": _PY_NAME, "cargo": _CARGO_NAME, "npm": _NPM_NAME}[ecosystem]
    if not pattern.fullmatch(name):
        raise IntegrityInputError("input has an unsupported package name")
    return re.sub(r"[-_.]+", "-", name).lower() if ecosystem == "uv" else name


def _version(value: Any, ecosystem: str) -> str:
    version = _string(value, 256)
    if ecosystem == "cargo":
        if not _CARGO_VERSION.fullmatch(version):
            raise IntegrityInputError("Cargo record has an unsupported version")
    elif not re.fullmatch(r"[0-9vV][0-9A-Za-z.!+_-]{0,255}", version, re.ASCII):
        raise IntegrityInputError("uv record has an unsupported recorded version")
    return version


def _freeze(value: Any) -> Frozen:
    # Type-tagged tuples compare with stable ordering and never print input.
    # Only explicitly known record collections get order-insensitive treatment.
    if value is None:
        return ("null",)
    if type(value) is bool:
        return ("boolean", "true" if value else "false")
    if type(value) is int:
        return ("integer", _bounded_integer_text(value))
    if isinstance(value, Decimal):
        return ("decimal", value)
    if isinstance(value, str):
        return ("string", value)
    if isinstance(value, dict):
        return ("map", tuple((k, _freeze(v)) for k, v in sorted(value.items())))
    if isinstance(value, list):
        return ("list", tuple(_freeze(v) for v in value))
    if isinstance(value, (datetime.date, datetime.time, datetime.datetime)):
        return ("datetime", type(value).__name__, value.isoformat())
    raise IntegrityInputError("unsupported TOML metadata value")


def _unordered(items: Any, limit: int = MAX_NODES) -> Frozen:
    return ("collection", tuple(sorted(_freeze(item) for item in _array(items, limit))))


def _uv_source(value: Any) -> tuple[Frozen, str, bool]:
    obj = _object(value)
    primary = _UV_SOURCES & obj.keys()
    if len(primary) != 1:
        raise IntegrityInputError("uv record has an unsupported source descriptor")
    kind = next(iter(primary))
    path_or_source = _string(obj[kind])
    # A root indicator is explicit only for the same lockfile's current project.
    return _freeze(obj), kind, kind in {"editable", "virtual", "path", "directory"} and path_or_source == "."


def _cargo_source(value: Any) -> tuple[Frozen, str]:
    if value is None:
        return _MISSING, "path_or_workspace_unresolved"
    source = _string(value)
    if source.startswith("registry+") or source.startswith("sparse+"):
        kind = "registry"
    elif source.startswith("git+"):
        kind = "git"
    else:
        kind = "other_source"
    return _freeze(source), kind


def _uv_edge(item: Any, scope: str, label: str = "") -> Edge:
    obj = _object(item)
    name = _name(obj.get("name"), "uv")
    version = _version(obj["version"], "uv") if "version" in obj else None
    source = _uv_source(obj["source"])[0] if "source" in obj else None
    marker = obj.get("marker")
    if marker is not None:
        _string(marker)
    detail = {}
    for k, v in obj.items():
        if k not in ("name", "version", "source"):
            # Extras are declared selections, not an ordered execution list.
            detail[k] = _unordered(v) if k in ("extra", "extras") and isinstance(v, list) else _freeze(v)
    return Edge(name, version, source, scope, ("uv_edge", label, tuple(sorted(detail.items()))), marker is not None)


def _uv_package(obj: dict[str, Any], number: int) -> Package:
    name, version = _name(obj.get("name"), "uv"), _version(obj.get("version"), "uv")
    source, source_kind, root = _uv_source(obj.get("source"))
    edges = [_uv_edge(item, "default") for item in _array(obj.get("dependencies", []), MAX_EDGES)]
    for key, scope in (("optional-dependencies", "optional"), ("dev-dependencies", "development")):
        for label, values in _object(obj.get(key, {})).items():
            _string(label)
            edges.extend(_uv_edge(item, scope, label) for item in _array(values, MAX_EDGES))
            if len(edges) > MAX_EDGES:
                raise IntegrityInputError("uv record exceeds the dependency edge limit")
    # Stable unordered collections only where semantics describe alternatives,
    # records or dependency sets. Preserve unknown list fields in original order.
    artifacts = tuple((key, _unordered(obj[key]) if key == "wheels" else _freeze(obj[key]))
                      for key in ("sdist", "wheels") if key in obj)
    other = {}
    for key, value in obj.items():
        if key in {"name", "version", "source", "sdist", "wheels"} | _UV_EDGES:
            continue
        if key in _UV_MARKER_LISTS:
            other[key] = _unordered(value)
        elif key == "metadata":
            meta = _object(value)
            fields = {}
            for k, v in meta.items():
                if k == "requires-dist":
                    fields[k] = _unordered(v)
                elif k in ("requires-dev", "dependency-groups"):
                    fields[k] = ("map", tuple((group, _unordered(group_items))
                                             for group, group_items in sorted(_object(v).items())))
                else:
                    fields[k] = _freeze(v)
            other[key] = ("metadata", tuple(sorted(fields.items())))
        else:
            other[key] = _freeze(value)
    return Package(number, (name, version, source), source_kind, root, tuple(edges),
                   ("artifacts", artifacts), ("other", tuple(sorted(other.items()))))


def _cargo_edge(value: Any) -> Edge:
    match = _CARGO_EDGE.fullmatch(_string(value))
    if match is None:
        raise IntegrityInputError("Cargo recorded dependency edge is malformed or unsupported")
    name = _name(match[1], "cargo")
    version = _version(match[2], "cargo") if match[2] is not None else None
    source = _cargo_source(match[3])[0] if match[3] is not None else None
    return Edge(name, version, source, "recorded", (), False)


def _cargo_package(obj: dict[str, Any], number: int) -> Package:
    name, version = _name(obj.get("name"), "cargo"), _version(obj.get("version"), "cargo")
    source, source_kind = _cargo_source(obj.get("source"))
    edges = tuple(_cargo_edge(edge) for edge in _array(obj.get("dependencies", []), MAX_EDGES))
    # Checksum is a recorded opaque field, never computed, trusted or printed.
    checksum = _freeze(_string(obj["checksum"])) if "checksum" in obj else _MISSING
    other = _freeze({k: v for k, v in obj.items() if k not in ("name", "version", "source", "dependencies", "checksum")})
    return Package(number, (name, version, source), source_kind, False, edges, checksum, other)


def _resolve(packages: dict[Identity, Package]) -> dict[Identity, tuple[ResolvedEdge, ...]]:
    by_name: dict[str, list[Identity]] = {}
    by_name_version: dict[tuple[str, str], list[Identity]] = {}
    by_name_source: dict[tuple[str, Frozen], list[Identity]] = {}
    # Cargo omits the locked #commit from git sources in dependency edges.
    by_git_source: dict[tuple[str, str, Frozen], list[Identity]] = {}
    for key in packages:
        name, version, source = key
        by_name.setdefault(name, []).append(key)
        by_name_version.setdefault((name, version), []).append(key)
        by_name_source.setdefault((name, source), []).append(key)
        if packages[key].source_kind == "git" and source[0] == "string":
            by_git_source.setdefault((name, version, ("string", source[1].partition("#")[0])), []).append(key)
    resolved = {}
    for key, package in packages.items():
        edges = []
        for edge in package.edges:
            if edge.version is not None and edge.source is not None:
                ident = (edge.name, edge.version, edge.source)
                candidates = [ident] if ident in packages else by_git_source.get(ident, [])
            elif edge.version is not None:
                candidates = by_name_version.get((edge.name, edge.version), [])
            elif edge.source is not None:
                candidates = by_name_source.get((edge.name, edge.source), [])
            else:
                candidates = by_name.get(edge.name, [])
            status = "resolved" if len(candidates) == 1 else ("ambiguous" if candidates else "missing")
            edges.append(ResolvedEdge(edge, candidates[0] if len(candidates) == 1 else None, status))
        resolved[key] = tuple(edges)
    return resolved


def parse_lock(text: str, format: str) -> Lock:
    obj = _toml(text)
    version, revision = obj.get("version"), obj.get("revision")
    if format == "uv":
        if type(version) is not int or version != 1 or (revision is not None and
                                                        (type(revision) is not int or not 0 <= revision <= 5)):
            raise IntegrityInputError("unsupported uv.lock version/revision")
        package_parser = _uv_package
    elif format == "cargo":
        if type(version) is not int or version not in (3, 4) or revision is not None:
            raise IntegrityInputError("Cargo.lock version 3 or 4 required")
        package_parser = _cargo_package
    else:
        raise IntegrityInputError("choose uv or Cargo lock format")
    packages = {}
    edge_count = 0
    for number, raw in enumerate(_array(obj.get("package"), MAX_PACKAGES), 1):
        package = package_parser(_object(raw), number)
        if package.identity in packages:
            raise IntegrityInputError("lock has duplicate or ambiguous package/version/source records")
        packages[package.identity] = package
        edge_count += len(package.edges)
        if edge_count > MAX_EDGES:
            raise IntegrityInputError("lock exceeds the total dependency edge limit")
    other = {}
    for key, value in obj.items():
        if key in {"version", "revision", "package", "options"}:
            continue
        if format == "uv" and key in _UV_MARKER_LISTS:
            other[key] = _unordered(value)
        elif format == "uv" and key == "manifest":
            manifest = _object(value)
            other[key] = ("manifest", tuple((k, _unordered(v) if k == "members" else _freeze(v))
                                           for k, v in sorted(manifest.items())))
        else:
            other[key] = _freeze(value)
    options = _freeze(_object(obj["options"])) if "options" in obj else _MISSING
    return Lock(format, version, revision, packages, _resolve(packages), options, ("global", tuple(sorted(other.items()))))


def read_lock(path: str, format: str) -> Lock:
    return parse_lock(_read(path), format)


def _edge_signature(edge: ResolvedEdge, *, semantic: bool) -> tuple[Any, ...]:
    e = edge.edge
    if semantic and edge.target is not None:
        # Shortened and fully qualified selectors for the same resolved target
        # have identical target evidence; keep encoding differences separately.
        return ("resolved", edge.target, e.scope, e.detail, e.conditional)
    return (e.name, e.version, e.source, e.scope, e.detail, e.conditional, edge.status if semantic else "")


def _edge_counter(edges: tuple[ResolvedEdge, ...], *, semantic: bool) -> Counter[Any]:
    return Counter(_edge_signature(edge, semantic=semantic) for edge in edges)


def _lock_stats(lock: Lock) -> dict[str, Any]:
    counts = dict.fromkeys(("resolved", "missing", "ambiguous"), 0)
    conditional = 0
    source_kinds: dict[str, int] = {}
    for package in lock.packages.values():
        source_kinds[package.source_kind] = source_kinds.get(package.source_kind, 0) + 1
    for edges in lock.edges.values():
        for e in edges:
            counts[e.status] += 1
            conditional += int(e.edge.conditional)
    return {"lock_version": lock.version, "lock_revision": lock.revision,
            "package_records": len(lock.packages), "recorded_edge_counts": counts,
            "conditionally_marked_edges": conditional, "source_kind_counts": source_kinds}


def _pkg(package: Optional[Package]) -> Optional[dict[str, Any]]:
    if package is None:
        return None
    version = package.identity[1]
    # Only plain numerical versions are displayed. Build tags, prereleases,
    # names and source descriptors are withheld as arbitrary private strings.
    return {"record": package.record, "source_kind": package.source_kind,
            "numeric_version": version if _DECIMAL_VERSION.fullmatch(version) and len(version) <= 64 else None}


def _pair_changes(base: Lock, candidate: Lock, a: Package, b: Package) -> dict[str, Any]:
    old_edges, new_edges = base.edges[a.identity], candidate.edges[b.identity]
    old, new = _edge_counter(old_edges, semantic=True), _edge_counter(new_edges, semantic=True)
    return {"version_changed": a.identity[1] != b.identity[1], "source_changed": a.identity[2] != b.identity[2],
            "recorded_artifacts_or_checksum_changed": a.artifacts != b.artifacts,
            "recorded_other_package_metadata_changed": a.other != b.other,
            "recorded_edge_selector_metadata_changed": (
                _edge_counter(old_edges, semantic=False) != _edge_counter(new_edges, semantic=False)
            ),
            "removed_recorded_edges": sum((old - new).values()), "added_recorded_edges": sum((new - old).values())}


def compare_locks(base: Lock, candidate: Lock) -> dict[str, Any]:
    if base.format != candidate.format:
        raise IntegrityInputError("compare locks from the same ecosystem")
    left_by_name: dict[str, list[Package]] = {}
    right_by_name: dict[str, list[Package]] = {}
    for source, index in ((base, left_by_name), (candidate, right_by_name)):
        for package in source.packages.values():
            index.setdefault(package.identity[0], []).append(package)
    counts = dict.fromkeys(("exact_identity_unchanged", "exact_identity_metadata_changed",
                            "unique_name_identity_changed", "added", "removed", "ambiguous_base_only",
                            "ambiguous_candidate_only"), 0)
    rows: list[dict[str, Any]] = []
    pairs: list[tuple[Package, Package, bool]] = []
    for key, left in base.packages.items():
        if key in candidate.packages:
            pairs.append((left, candidate.packages[key], True))
    for name in left_by_name.keys() & right_by_name.keys():
        old_group, new_group = left_by_name[name], right_by_name[name]
        if len(old_group) == len(new_group) == 1 and old_group[0].identity != new_group[0].identity:
            pairs.append((old_group[0], new_group[0], False))
    paired_base = {a.identity for a, _, _ in pairs}
    paired_head = {b.identity for _, b, _ in pairs}
    # Names that still have an unmatched record; only those leave the pairing uncertain.
    open_base = {key[0] for key in base.packages if key not in paired_base}
    open_head = {key[0] for key in candidate.packages if key not in paired_head}
    for a, b, exact in pairs:
        changes = _pair_changes(base, candidate, a, b)
        status = ("exact_identity_metadata_changed" if any(changes.values()) else "exact_identity_unchanged") if exact else "unique_name_identity_changed"
        counts[status] += 1
        if status != "exact_identity_unchanged":
            rows.append({"status": status, "base": _pkg(a), "candidate": _pkg(b), "changes": changes})
    for lock, paired, open_names, is_base in (
        (base, paired_base, open_head, True),
        (candidate, paired_head, open_base, False),
    ):
        for key, p in lock.packages.items():
            if key in paired:
                continue
            ambiguous = p.identity[0] in open_names
            status = ("ambiguous_base_only" if is_base else "ambiguous_candidate_only") if ambiguous else ("removed" if is_base else "added")
            counts[status] += 1
            rows.append({"status": status, "base": _pkg(p) if is_base else None,
                         "candidate": None if is_base else _pkg(p), "changes": None})
    rows.sort(key=lambda r: (r["base"] is None, (r["base"] or r["candidate"])["record"]))
    a_stats, b_stats = _lock_stats(base), _lock_stats(candidate)
    uncertain = any(stats["recorded_edge_counts"][k] for stats in (a_stats, b_stats) for k in ("missing", "ambiguous"))
    changed_options = base.options != candidate.options
    other = base.other != candidate.other
    revision_changed = (base.version, base.revision) != (candidate.version, candidate.revision)
    meaningful = bool(rows or changed_options or other or revision_changed)
    return {"schema_version": 1, "advisory_only": True, "mode": "lock_compare", "ecosystem": base.format,
            "status": "observed_with_unresolved_edges" if uncertain else "observed",
            "recorded_difference": meaningful, "options_changed": changed_options,
            "other_global_metadata_changed": other, "format_or_revision_changed": revision_changed,
            "base": a_stats, "candidate": b_stats, "counts": counts, "changes": rows,
            "limits": _LIMITS + ["Table/key ordering and named record-set ordering are ignored; unknown list ordering is retained. "
                                 "No exact resolver equivalence is claimed. Unique-name pairing is only recorded identity drift."]}


def _declarations(obj: dict[str, Any]) -> dict[tuple[str, str], str]:
    declarations = {}
    for key, scope in _DECLARATIONS:
        for name, spec in _object(obj.get(key, {})).items():
            declarations[(_name(name, "npm"), scope)] = _string(spec)
            if len(declarations) > MAX_PACKAGES:
                raise IntegrityInputError("npm declarations exceed the record limit")
    return declarations


def check_npm(manifest: dict[str, Any], lock: dict[str, Any]) -> dict[str, Any]:
    version = lock.get("lockfileVersion")
    if type(version) is not int or version not in (2, 3):
        raise IntegrityInputError("npm package-lock version 2 or 3 required")
    packages = _object(lock.get("packages"))
    if "" not in packages or len(packages) - 1 > MAX_PACKAGES:
        raise IntegrityInputError("npm lock root packages entry missing or package count exceeds limit")
    root = _object(packages[""])
    if any(not isinstance(obj, dict) for obj in packages.values()):
        raise IntegrityInputError("npm lock packages map contains malformed entries")
    a, b = _declarations(manifest), _declarations(root)
    counts = dict.fromkeys(("same_recorded_spec", "manifest_only_declaration", "lock_only_declaration",
                            "spec_spelling_changed"), 0)
    rows = []
    # Ordinals for declaration sets defined by input section order. No raw name/spec.
    a_ord = {key: n for n, key in enumerate(a, 1)}
    b_ord = {key: n for n, key in enumerate(b, 1)}
    missing_root_installs = []
    for key in list(a) + [key for key in b if key not in a]:
        status = ("manifest_only_declaration" if key not in b else
                  "lock_only_declaration" if key not in a else
                  "same_recorded_spec" if a[key] == b[key] else "spec_spelling_changed")
        counts[status] += 1
        if status != "same_recorded_spec":
            rows.append({"scope": key[1], "status": status,
                         "manifest_declaration_record": a_ord.get(key), "lock_declaration_record": b_ord.get(key)})
        if key in a and "node_modules/" + key[0] not in packages:
            missing_root_installs.append({"scope": key[1], "manifest_declaration_record": a_ord[key]})
    metadata = {}
    for meta_key in ("name", "version"):
        l = _string(manifest[meta_key]) if meta_key in manifest else None
        r = _string(root[meta_key]) if meta_key in root else None
        metadata[meta_key] = "unreported" if l is None or r is None else ("same" if l == r else "different")
    discrepancy = bool(rows) or "different" in metadata.values()
    return {"schema_version": 1, "advisory_only": True, "mode": "npm_check", "status": "observed",
            "lockfile_version": version, "recorded_declaration_discrepancy": discrepancy,
            "root_metadata": metadata, "counts": counts, "changed_declarations": rows,
            "declarations_without_root_install_record": missing_root_installs,
            "limits": _LIMITS + ["Exact declaration text only; equivalent semver specs, npm normalization, optional/peer/platform "
                                 "dependencies, workspace configuration and overrides are not resolved. Missing install records "
                                 "are a separate observation, not proof of lock staleness."]}


def check_npm_files(manifest: str, lock: str) -> dict[str, Any]:
    if os.path.normcase(os.path.dirname(os.path.abspath(manifest))) != os.path.normcase(os.path.dirname(os.path.abspath(lock))):
        raise IntegrityInputError("npm manifest and lock must be explicitly saved in the same local directory")
    return check_npm(_json(_read(manifest)), _json(_read(lock)))


def _reach(roots: set[Any], adjacency: dict[Any, set[Any]]) -> tuple[set[Any], set[Any], set[Any]]:
    direct = set()
    for root in roots:
        direct.update(adjacency.get(root, set()))
    direct -= roots
    seen = set(roots)
    pending = list(roots)
    while pending:
        key = pending.pop()
        for target in adjacency.get(key, set()):
            if target not in seen:
                seen.add(target)
                pending.append(target)
    return direct, seen - direct - roots, seen


def uv_graph(lock: Lock, root_name: Optional[str] = None) -> dict[str, Any]:
    if lock.format != "uv":
        raise IntegrityInputError("uv graph requires a uv.lock")
    selected_name = _name(root_name, "uv") if root_name is not None else None
    roots = {key for key, p in lock.packages.items() if p.root_marker} if selected_name is None else {
        key for key in lock.packages if key[0] == selected_name}
    result: dict[str, Any] = {"schema_version": 1, "mode": "uv_graph", "advisory_only": True,
                              "summary": _lock_stats(lock), "limits": _LIMITS + [
                                  "Only default dependency edges are traversed. Optional/development groups and conditions "
                                  "are not evaluated; conditional edges represent possible recorded reachability."]}
    if len(roots) != 1:
        result.update(status="inconclusive", graph=None, issue="select_one_unambiguous_recorded_root")
        return result
    adjacency: dict[Any, set[Any]] = {}
    for key, edges in lock.edges.items():
        adjacency[key] = {e.target for e in edges if e.edge.scope == "default" and e.target is not None}
    direct, transitive, seen = _reach(roots, adjacency)
    unresolved = sum(e.status != "resolved" for ident in seen for e in lock.edges[ident] if e.edge.scope == "default")
    conditional = sum(e.edge.conditional for ident in seen for e in lock.edges[ident] if e.edge.scope == "default")
    excluded = sum(e.edge.scope != "default" for ident in seen for e in lock.edges[ident])
    result.update(status="observed_lower_bound" if unresolved else "observed",
                  graph={"root_records": sorted(lock.packages[key].record for key in roots),
                         "observed_direct_records": sorted(lock.packages[key].record for key in direct),
                         "observed_transitive_only_records": sorted(lock.packages[key].record for key in transitive),
                         "unresolved_reachable_edges": unresolved, "conditional_reachable_edges": conditional,
                         "reachable_optional_or_dev_edges_not_traversed": excluded})
    return result


def cargo_graph(metadata: dict[str, Any], lock: Optional[Lock] = None) -> dict[str, Any]:
    if type(metadata.get("version")) is not int or metadata["version"] != 1:
        raise IntegrityInputError("saved Cargo metadata format version 1 required")
    packages: dict[str, tuple[int, Identity]] = {}
    by_identity: dict[Identity, list[str]] = {}
    for n, raw in enumerate(_array(metadata.get("packages"), MAX_PACKAGES), 1):
        item = _object(raw)
        ident = _string(item.get("id"))
        key = (_name(item.get("name"), "cargo"), _version(item.get("version"), "cargo"),
               _cargo_source(item.get("source"))[0])
        if ident in packages:
            raise IntegrityInputError("Cargo metadata contains duplicate package IDs")
        packages[ident] = (n, key)
        by_identity.setdefault(key, []).append(ident)
    members = {_string(value) for value in _array(metadata.get("workspace_members"), MAX_PACKAGES)}
    if not members <= packages.keys():
        raise IntegrityInputError("Cargo metadata has missing workspace member records")
    result: dict[str, Any] = {"schema_version": 1, "mode": "cargo_graph", "advisory_only": True,
                              "package_records": len(packages), "limits": _LIMITS + [
                                  "Saved Cargo metadata can be narrower than Cargo.lock (features, targets, workspace). "
                                  "Record differences are not proof a manifest is stale. Workspace roots are explicitly recorded."]}
    resolve = metadata.get("resolve")
    if resolve is None:
        result.update(status="inconclusive", graph=None, issue="resolved_graph_not_reported", lock_check=None)
        return result
    graph = _object(resolve)
    root = graph.get("root")
    roots = {_string(root)} if root is not None else members
    if not roots or not roots <= packages.keys():
        raise IntegrityInputError("Cargo metadata lacks unambiguous graph roots")
    adjacency: dict[Any, set[Any]] = {}
    conditional = unknown_context = total_edges = 0
    for raw in _array(graph.get("nodes"), MAX_PACKAGES):
        node = _object(raw)
        ident = _string(node.get("id"))
        if ident in adjacency or ident not in packages:
            raise IntegrityInputError("Cargo metadata node identity is duplicate or unknown")
        deps = {_string(value) for value in _array(node.get("dependencies"), MAX_EDGES)}
        total_edges += len(deps)
        if total_edges > MAX_EDGES or not deps <= packages.keys():
            raise IntegrityInputError("Cargo metadata graph exceeds its limit or refers to absent packages")
        if "deps" in node:
            from_deps = set()
            for raw_dep in _array(node["deps"], MAX_EDGES):
                dep = _object(raw_dep)
                from_deps.add(_string(dep.get("pkg")))
                for raw_kind in _array(dep.get("dep_kinds", []), MAX_EDGES):
                    kind = _object(raw_kind)
                    if kind.get("kind") not in (None, "normal", "dev", "build") or (
                        kind.get("target") is not None and not isinstance(kind.get("target"), str)
                    ):
                        raise IntegrityInputError("Cargo metadata has unsupported dependency context")
                    conditional += int(kind.get("target") is not None)
                if not dep.get("dep_kinds"):
                    unknown_context += 1
            if from_deps != deps:
                raise IntegrityInputError("Cargo metadata dependency edge representations disagree")
        else:
            unknown_context += len(deps)
        adjacency[ident] = deps
    if not roots <= adjacency.keys() or any(not deps <= adjacency.keys() for deps in adjacency.values()):
        raise IntegrityInputError("Cargo metadata contains unresolved graph nodes")
    direct, transitive, _ = _reach(roots, adjacency)
    result.update(status="observed", graph={
        "root_records": sorted(packages[key][0] for key in roots),
        "observed_direct_records": sorted(packages[key][0] for key in direct),
        "observed_transitive_only_records": sorted(packages[key][0] for key in transitive),
        "recorded_target_condition_entries": conditional, "missing_context_entries": unknown_context,
    }, lock_check=None)
    if lock is not None:
        if lock.format != "cargo":
            raise IntegrityInputError("Cargo metadata check requires Cargo.lock")
        ambiguous = {key for key, ids in by_identity.items() if len(ids) > 1}
        only_metadata = set(by_identity) - lock.packages.keys()
        only_lock = lock.packages.keys() - by_identity.keys()
        exact = (lock.packages.keys() & by_identity.keys()) - ambiguous
        disagreements = missing_context = 0
        for ident, targets in adjacency.items():
            key = packages[ident][1]
            if key not in exact:
                missing_context += len(targets)
                continue
            observed = lock.edges[key]
            known_targets = {edge.target for edge in observed if edge.target is not None}
            unknown = any(edge.status != "resolved" for edge in observed)
            for target in targets:
                target_key = packages[target][1]
                if target_key not in exact or unknown and target_key not in known_targets:
                    missing_context += 1
                elif target_key not in known_targets:
                    disagreements += 1
        result["lock_check"] = {
            "exact_identity_records": len(exact), "ambiguous_metadata_identities": len(ambiguous),
            "metadata_only_package_records": sorted(packages[ident][0] for key in only_metadata for ident in by_identity[key]),
            "lock_only_package_records": sorted(lock.packages[key].record for key in only_lock),
            "metadata_edges_not_recorded_in_lock": disagreements, "edge_checks_inconclusive": missing_context,
        }
    return result


def _text(result: dict[str, Any]) -> str:
    mode = result["mode"]
    lines = [mode.replace("_", " ").capitalize() + ": " + result["status"] + "."]
    if mode == "lock_compare":
        lines.extend([
            f"Recorded packages: {result['base']['package_records']} -> {result['candidate']['package_records']}.",
            ", ".join(f"{count} {name}" for name, count in result["counts"].items()) + ".",
            f"Recorded options changed: {result['options_changed']}; other global metadata changed: {result['other_global_metadata_changed']}.",
        ])
        if not result["recorded_difference"]:
            lines.append("No difference in the canonicalized recorded subset; not proof of resolver equivalence.")
        for row in result["changes"][:20]:
            a, b = row["base"], row["candidate"]
            lines.append(f"- Base #{a['record'] if a else '-'} -> candidate #{b['record'] if b else '-'}: {row['status']}.")
            if row["changes"]:
                lines.append(f"  Recorded dependency edges removed/added: {row['changes']['removed_recorded_edges']}/"
                             f"{row['changes']['added_recorded_edges']}; recorded source changed: {row['changes']['source_changed']}.")
    elif mode == "npm_check":
        lines.append(f"Recorded root-declaration discrepancy: {result['recorded_declaration_discrepancy']}.")
        lines.append(", ".join(f"{count} {name}" for name, count in result["counts"].items()) + ".")
        lines.append(f"Declarations without root install record: {len(result['declarations_without_root_install_record'])}.")
        for row in result["changed_declarations"][:20]:
            lines.append(f"- Manifest #{row['manifest_declaration_record']} -> lock #{row['lock_declaration_record']}: "
                         f"{row['scope']}, {row['status']}.")
    else:
        graph = result.get("graph")
        if graph is None:
            lines.append("No unambiguous recorded graph; inspect the JSON issue.")
        else:
            lines.append(f"Recorded roots: {len(graph['root_records'])}; direct records: "
                         f"{len(graph['observed_direct_records'])}; transitive-only records: {len(graph['observed_transitive_only_records'])}.")
        if result.get("lock_check"):
            check = result["lock_check"]
            lines.append(f"Cargo metadata-only packages: {len(check['metadata_only_package_records'])}; "
                         f"lock-only packages: {len(check['lock_only_package_records'])}; "
                         f"metadata edges not recorded in lock: {check['metadata_edges_not_recorded_in_lock']}.")
    lines.extend(result["limits"])
    return "\n".join(lines)


class _PrivateArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse's usual error interpolates user-supplied arguments, which
        # may include private local paths or dependency selectors.
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-lock-integrity: invalid arguments; use --help for usage\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _PrivateArgumentParser(description=__doc__, prog="coverwhy-lock-integrity")
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("uv-compare", "cargo-compare"):
        p = sub.add_parser(command)
        p.add_argument("base")
        p.add_argument("candidate")
        p.add_argument("--json", action="store_true")
    npm = sub.add_parser("npm-check")
    npm.add_argument("manifest")
    npm.add_argument("lock")
    npm.add_argument("--json", action="store_true")
    uv = sub.add_parser("uv-graph")
    uv.add_argument("lock")
    uv.add_argument("--root")
    uv.add_argument("--json", action="store_true")
    cargo = sub.add_parser("cargo-graph")
    cargo.add_argument("metadata")
    cargo.add_argument("--lock")
    cargo.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command in ("uv-compare", "cargo-compare"):
            format = args.command.split("-")[0]
            result = compare_locks(read_lock(args.base, format), read_lock(args.candidate, format))
        elif args.command == "npm-check":
            result = check_npm_files(args.manifest, args.lock)
        elif args.command == "uv-graph":
            result = uv_graph(read_lock(args.lock, "uv"), args.root)
        else:
            result = cargo_graph(_json(_read(args.metadata)), read_lock(args.lock, "cargo") if args.lock else None)
    except IntegrityInputError as exc:
        if args.json:
            print(json.dumps({"schema_version": 1, "advisory_only": True, "status": "inconclusive", "error": str(exc)}))
        else:
            print(f"coverwhy-lock-integrity: INCONCLUSIVE: {exc}", file=sys.stderr)
        return 2
    try:
        print(json.dumps(result, ensure_ascii=True, indent=2) if args.json else _text(result))
        sys.stdout.flush()
    except BrokenPipeError:
        with open(os.devnull, "w") as stream:
            os.dup2(stream.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
