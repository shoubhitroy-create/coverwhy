"""Compare two explicitly saved dependency snapshots, offline and without installing anything."""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import unicodedata
from dataclasses import dataclass, field
from typing import Any, NoReturn, Optional, Sequence

MAX_BYTES = 8 * 1024 * 1024
MAX_ENTRIES = 20_000
MAX_LINE = 16_384
MAX_VALUE = 8_192
MAX_PATH = 2_048
MAX_LOOKUPS = 1_000_000
_NAME = re.compile(r"(?:@[a-zA-Z0-9][a-zA-Z0-9_.~-]*/)?[a-zA-Z0-9][a-zA-Z0-9_.~-]*\Z", re.ASCII)
_PY_PIN = re.compile(r"([a-zA-Z0-9](?:[a-zA-Z0-9._-]*[a-zA-Z0-9])?)[ \t]*==[ \t]*([^\s#]+)(?:[ \t]+#.*)?\Z", re.ASCII)
_PY_NAME = re.compile(r"[-_.]+")
_NUM = r"(?:0|[1-9][0-9]{0,8})"
_SEM = re.compile(
    r"(" + _NUM + r")\.(" + _NUM + r")\.(" + _NUM + r")"
    r"(?:-([0-9A-Za-z-]{1,40}(?:\.[0-9A-Za-z-]{1,40}){0,15}))?"
    r"(?:\+([0-9A-Za-z-]{1,40}(?:\.[0-9A-Za-z-]{1,40}){0,15}))?\Z", re.ASCII,
)
_PEP = re.compile(
    r"(?i)([0-9]{1,9}(?:\.[0-9]{1,9}){0,15})"
    r"(?:(a|b|rc)([0-9]{1,9}))?"
    r"(?:\.post([0-9]{1,9}))?(?:\.dev([0-9]{1,9}))?\Z", re.ASCII,
)
_PEP_SYNTAX = re.compile(
    r"(?i)v?(?:[0-9]+!)?[0-9]+(?:\.[0-9]+)*"
    r"(?:[-_.]?(?:alpha|beta|preview|pre|rc|a|b|c)(?:[-_.]?[0-9]+)?)?"
    r"(?:(?:-[0-9]+)|(?:[-_.]?(?:post|rev|r)(?:[-_.]?[0-9]+)?))?"
    r"(?:[-_.]?dev(?:[-_.]?[0-9]+)?)?"
    r"(?:\+[0-9a-z]+(?:[-_.][0-9a-z]+)*)?\Z", re.ASCII,
)
_RECORDED_FLAGS = ("dev", "optional", "devOptional", "peer", "inBundle")
_SEP = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_DECLARATIONS = (
    ("dependencies", "runtime"), ("devDependencies", "development"),
    ("optionalDependencies", "optional"), ("peerDependencies", "peer"),
)
_POLICY_FIELDS = {"max_added", "deny_downgrades", "deny_source_changes"}
_STATUSES = ("added", "removed", "upgraded", "downgraded", "changed", "uncomparable", "unchanged")


class DependencyInputError(ValueError):
    """A curated error without file paths, opaque versions or sources."""


@dataclass(frozen=True)
class Dependency:
    name: str
    actual_name: str
    version: Optional[str]
    location: str
    directness: str
    scopes: tuple[str, ...]
    resolved: Optional[str]
    integrity: Optional[str]
    linked: bool
    declared: tuple[tuple[str, str], ...]
    flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Snapshot:
    format: str
    entries: dict[str, Dependency]
    lockfile_version: Optional[int]
    root_declarations: dict[str, tuple[tuple[str, str], ...]]
    # npm only: recorded dependency names per packages-map location ("" is the root).
    requirements: dict[str, frozenset[str]] = field(default_factory=dict)


def _read(path: str) -> str:
    if not path or _SEP.match(path) or path.replace("\\", "/").startswith(("//", "/??/")):
        raise DependencyInputError("select a local dependency snapshot file")
    try:
        a = os.lstat(path)
        if not stat.S_ISREG(a.st_mode) or getattr(a, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
        ):
            raise DependencyInputError("select a regular snapshot file, not a link or device")
        if a.st_size > MAX_BYTES:
            raise DependencyInputError("snapshot exceeds the 8 MiB input limit")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            b = os.fstat(stream.fileno())
            if not stat.S_ISREG(b.st_mode) or not os.path.samestat(a, b):
                raise DependencyInputError("snapshot changed while opening")
            raw = stream.read(MAX_BYTES + 1)
            c = os.fstat(stream.fileno())
            if b.st_size != c.st_size or b.st_mtime_ns != c.st_mtime_ns or b.st_ctime_ns != c.st_ctime_ns:
                raise DependencyInputError("snapshot changed while reading")
    except DependencyInputError:
        raise
    except (OSError, ValueError):
        raise DependencyInputError("cannot read snapshot; check local path and read permission") from None
    if len(raw) > MAX_BYTES:
        raise DependencyInputError("snapshot exceeds the 8 MiB input limit")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DependencyInputError("snapshot must be UTF-8 text") from None
    if "\0" in text:
        raise DependencyInputError("snapshot contains NUL bytes")
    return text


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for k, v in pairs:
        if k in result:
            raise DependencyInputError("npm lockfile contains duplicate JSON keys")
        result[k] = v
    return result


def _constant(_: str) -> None:
    raise DependencyInputError("npm lockfile contains an invalid JSON number")


def _obj(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DependencyInputError("npm lockfile has an invalid object field")
    return value


def _name(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 214 or not _NAME.fullmatch(value):
        raise DependencyInputError("npm lockfile contains an unsupported package name")
    return value


def _value(obj: dict[str, Any], key: str) -> Optional[str]:
    if key not in obj:
        return None
    value = obj[key]
    if (
        not isinstance(value, str) or not value or len(value) > MAX_VALUE
        or any(ord(c) < 32 or 0x7f <= ord(c) < 0xa0 or 0xd800 <= ord(c) <= 0xdfff for c in value)
    ):
        raise DependencyInputError("npm lockfile contains an unsupported dependency field")
    return value


def _declarations(root: dict[str, Any]) -> dict[str, tuple[tuple[str, str], ...]]:
    collected: dict[str, list[tuple[str, str]]] = {}
    for key, scope in _DECLARATIONS:
        group = _obj(root.get(key, {}))
        for raw_name in group:
            name = _name(raw_name)
            value = _value(group, raw_name)
            if value is None:
                raise DependencyInputError("npm lockfile has an invalid declaration")
            collected.setdefault(name, []).append((scope, value))
            if len(collected) > MAX_ENTRIES:
                raise DependencyInputError("npm declarations exceed their limit")
    return {key: tuple(sorted(value)) for key, value in collected.items()}


def _requirement_names(obj: dict[str, Any], *, development: bool) -> frozenset[str]:
    # Malformed groups add no edge; a copy without edges is then judged conservatively.
    groups = ["dependencies", "optionalDependencies", "peerDependencies"]
    if development:
        groups.append("devDependencies")
    return frozenset(name for key in groups if isinstance(obj.get(key), dict) for name in obj[key])


def _location(path: str, obj: dict[str, Any], linked_names: Optional[set[str]] = None) -> tuple[str, str, bool]:
    # npm packages-map paths are POSIX-relative install locations. They are
    # opaque identities for matching and never opened, followed or emitted.
    if len(path) > MAX_PATH or "\\" in path or any(ord(c) < 32 for c in path):
        raise DependencyInputError("npm lockfile contains an unsupported installation location")
    parts = path.split("/")
    if any(not p or p in {".", ".."} or ":" in p or p.endswith((".", " ")) for p in parts):
        raise DependencyInputError("npm lockfile contains an unsupported installation location")
    if "node_modules" not in parts:
        if "name" in obj:
            name = _name(obj["name"])
        elif linked_names and len(linked_names) == 1:
            # npm omits a workspace name when the linked installation provides
            # it. Use the explicit lockfile link relationship, not the path.
            name = next(iter(linked_names))
        else:
            raise DependencyInputError("npm workspace entry lacks an unambiguous recorded package name")
        return name, "workspace_entry", False
    first = parts.index("node_modules")
    i = first
    installed: Optional[str] = None
    depth = 0
    while i < len(parts):
        if parts[i] != "node_modules" or i + 1 >= len(parts):
            raise DependencyInputError("npm lockfile contains an unsupported installation location")
        i += 1
        if parts[i].startswith("@"):
            if i + 1 >= len(parts):
                raise DependencyInputError("npm lockfile has an incomplete scoped package location")
            installed = _name(parts[i] + "/" + parts[i + 1])
            i += 2
        else:
            installed = _name(parts[i])
            i += 1
        depth += 1
    assert installed is not None
    location = "workspace_install" if first else ("root_install" if depth == 1 else "nested_install")
    return installed, location, location == "root_install"


def _npm(text: str) -> Snapshot:
    try:
        doc = _obj(json.loads(text, object_pairs_hook=_unique, parse_constant=_constant))
    except DependencyInputError:
        raise
    except (ValueError, RecursionError, OverflowError):
        raise DependencyInputError("invalid npm package-lock JSON") from None
    version = doc.get("lockfileVersion")
    if type(version) is not int or version not in (2, 3):
        raise DependencyInputError("npm package-lock version must be 2 or 3")
    packages = _obj(doc.get("packages"))
    if "" not in packages:
        raise DependencyInputError("npm package-lock packages map is missing its root record")
    if len(packages) - 1 > MAX_ENTRIES:
        raise DependencyInputError("npm package count exceeds the 20,000 entry limit")
    root = _obj(packages[""])
    declarations = _declarations(root)
    entries: dict[str, Dependency] = {}
    requirements = {"": _requirement_names(root, development=True)}
    linked_names: dict[str, set[str]] = {}
    locations_seen = set()
    # Only metadata from the same packages map is consulted. Links are never
    # dereferenced on disk and external file: targets are not followed.
    for path, item in packages.items():
        if path == "":
            continue
        obj = _obj(item)
        key = unicodedata.normalize("NFC", path).casefold()
        if key in locations_seen:
            raise DependencyInputError("npm lockfile contains ambiguous installation locations")
        locations_seen.add(key)
        if obj.get("link") is True and "node_modules" in path.split("/"):
            linked_name, _, _ = _location(path, obj)
            target = _value(obj, "resolved")
            if target in packages and target not in (None, ""):
                linked_names.setdefault(target, set()).add(linked_name)
    for path, item in packages.items():
        if path == "":
            continue
        obj = _obj(item)
        name, location, root_install = _location(path, obj, linked_names.get(path))
        actual = _name(obj.get("name", name))
        linked = obj.get("link", False)
        if type(linked) is not bool:
            raise DependencyInputError("npm link marker must be a boolean")
        recorded_version = _value(obj, "version")
        if recorded_version is None and not linked:
            # Ordinary package locations must report a version. Missing versions
            # can be legitimate only for links, not registry installations.
            raise DependencyInputError("npm package entry is missing its version")
        resolved = _value(obj, "resolved")
        if linked and resolved is None:
            raise DependencyInputError("npm link entry is missing its recorded target")
        if linked and resolved in packages and resolved not in (None, ""):
            target_obj = _obj(packages[resolved])
            if not target_obj.get("link", False):
                # Exact same-map target only; retain source metadata separately.
                target_name, _, _ = _location(resolved, target_obj, linked_names.get(resolved))
                actual = _name(target_obj.get("name", target_name))
                target_version = _value(target_obj, "version")
                if recorded_version is not None and target_version is not None and recorded_version != target_version:
                    raise DependencyInputError("npm linked version disagrees with its recorded target")
                recorded_version = recorded_version or target_version
        if any(type(obj[k]) is not bool for k in _RECORDED_FLAGS if k in obj):
            raise DependencyInputError("npm package scope marker must be a boolean")
        flags = tuple(k for k in _RECORDED_FLAGS if obj.get(k) is True)
        declared = declarations.get(name, ()) if root_install else ()
        directness = (
            "root_declared" if declared else
            "not_root_declared" if root_install else "nonroot_location"
        )
        requirements[path] = _requirement_names(obj, development=location == "workspace_entry")
        entries[path] = Dependency(name, actual, recorded_version, location, directness,
                                   tuple(scope for scope, _ in declared), resolved,
                                   _value(obj, "integrity"), linked, declared, flags)
    return Snapshot("npm", entries, version, declarations, requirements)


def _python(text: str) -> Snapshot:
    # Parsing the whole explicit list is essential: never skip a requirement
    # directive or install an editable/file/URL reference to fill in information.
    if text.count("\n") > MAX_ENTRIES * 2:
        raise DependencyInputError("Python snapshot contains too many text records")
    entries: dict[str, Dependency] = {}
    for number, physical in enumerate(text.split("\n"), 1):
        if len(physical) > MAX_LINE:
            raise DependencyInputError(f"Python snapshot line {number} is too long")
        physical = physical.removesuffix("\r").strip(" \t")
        if not physical or physical.startswith("#"):
            continue
        match = _PY_PIN.fullmatch(physical)
        if not match:
            raise DependencyInputError(f"Python snapshot line {number} is not an explicit name==version pin")
        name = _PY_NAME.sub("-", match[1]).lower()
        value = match[2]
        # Keep potentially unfamiliar version strings opaque, but reject URL,
        # marker, option, path, wildcard, arbitrary equality and credential syntax.
        if len(name) > 214 or len(value) > 256 or not _PEP_SYNTAX.fullmatch(value):
            raise DependencyInputError(f"Python snapshot line {number} is not a supported exact version pin")
        if name in entries:
            raise DependencyInputError("Python snapshot contains duplicate normalized package names")
        entries[name] = Dependency(name, name, value, "pinned_distribution",
                                   "unknown", (), None, None, False, ())
        if len(entries) > MAX_ENTRIES:
            raise DependencyInputError("Python snapshot exceeds the 20,000 entry limit")
    return Snapshot("python", entries, None, {})


def read_snapshot(path: str, *, format: str = "auto") -> Snapshot:
    text = _read(path)
    selected = ("npm" if text.lstrip().startswith("{") else "python") if format == "auto" else format
    if selected not in ("npm", "python"):
        raise DependencyInputError("choose npm or python snapshot format")
    try:
        return _npm(text) if selected == "npm" else _python(text)
    except DependencyInputError:
        # Keep the existing parsers (and valid snapshots with unusual names)
        # unchanged. Only correct a misleading error on a likely NuGet input.
        from coverwhy import _nuget_input_kind, _nuget_package_guidance
        kind = _nuget_input_kind(path, text)
        if kind is None:
            raise
        raise DependencyInputError(f"This looks like {kind}. NuGet package inputs are not supported by this "
                                   "dependency comparison. " + _nuget_package_guidance(kind)) from None


def _version_key(value: Optional[str], format: str) -> Optional[tuple[Any, ...]]:
    if value is None:
        return None
    if format == "npm":
        match = _SEM.fullmatch(value)
        if match is None:
            return None
        pre = match[4]
        pre_parts: list[tuple[int, Any]] = []
        if pre:
            for ident in pre.split("."):
                if ident.isascii() and ident.isdigit():
                    if len(ident) > 9 or len(ident) > 1 and ident.startswith("0"):
                        return None
                    pre_parts.append((0, int(ident)))
                else:
                    pre_parts.append((1, ident))
        return (int(match[1]), int(match[2]), int(match[3]), not pre, tuple(pre_parts))
    match = _PEP.fullmatch(value)
    if match is None:
        return None
    release = tuple(int(part) for part in match[1].split("."))
    release = release + (0,) * (16 - len(release))
    # PEP 440 subset: dev-only precedes alpha, then beta, rc, final;
    # post-releases follow their public release, .dev precedes the matching post/pre.
    pre, post, dev = match[2], match[4], match[5]
    phase = {"a": 0, "b": 1, "rc": 2}[pre.lower()] if pre else (-1 if dev and not post else 3)
    return (release, phase, int(match[3] or 0), int(post) if post else -1, int(dev) if dev else 10**9)


def _safe_version(dep: Optional[Dependency], format: str) -> Optional[str]:
    if dep is None or _version_key(dep.version, format) is None:
        return None
    return dep.version


def _change(a: Optional[str], b: Optional[str], format: str) -> tuple[str, str]:
    if a is None or b is None:
        return "uncomparable", "version_not_recorded"
    if a == b:
        return "unchanged", "same_recorded_version"
    left, right = _version_key(a, format), _version_key(b, format)
    if left is None or right is None:
        return "uncomparable", "unsupported_version_order"
    if left == right:
        return "changed", "equal_precedence_different_spelling_or_metadata"
    return ("upgraded", "higher_version_precedence") if left < right else ("downgraded", "lower_version_precedence")


def _record_change(before: Optional[str], after: Optional[str]) -> str:
    if before == after:
        return "not_recorded" if before is None else "same"
    return "became_recorded" if before is None else ("no_longer_recorded" if after is None else "different")


def _group_versions(entries: dict[str, Dependency], format: str) -> dict[str, dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for item in entries.values():
        if item.location == "workspace_entry":
            # A workspace package declaration and its symlink location are not
            # two independently installed copies.
            continue
        group = groups.setdefault(item.actual_name, {"locations": 0, "versions": set(), "opaque_versions": set(),
                                                     "unrecorded": 0, "all_versions": set(), "scope_counts": {}, "flag_counts": {}})
        group["locations"] += 1
        group["all_versions"].add(item.version)
        role = item.directness + (":" + ",".join(item.scopes) if item.scopes else "")
        group["scope_counts"][role] = group["scope_counts"].get(role, 0) + 1
        for flag in item.flags:
            group["flag_counts"][flag] = group["flag_counts"].get(flag, 0) + 1
        safe = _safe_version(item, format)
        if safe is not None:
            group["versions"].add(safe)
        elif item.version is not None:
            group["opaque_versions"].add(item.version)
        else:
            group["unrecorded"] += 1
    return groups


def _group_view(g: Optional[dict[str, Any]]) -> dict[str, Any]:
    if g is None:
        return {"locations": 0, "versions": [], "opaque_version_count": 0, "unrecorded_locations": 0, "scope_counts": {}, "flag_counts": {}}
    return {"locations": g["locations"], "versions": sorted(g["versions"]),
            "opaque_version_count": len(g["opaque_versions"]), "unrecorded_locations": g["unrecorded"],
            "scope_counts": g["scope_counts"], "flag_counts": g["flag_counts"]}


class _LookupBudget(Exception):
    pass


class _Loader:
    """Node's upward node_modules lookup over the recorded locations of one npm snapshot."""

    def __init__(self, snapshot: Snapshot, budget: int) -> None:
        self.snapshot, self.budget = snapshot, budget

    def copies(self, dependent: str, names: frozenset[str]) -> dict[str, str]:
        found: dict[str, str] = {}
        parts = dependent.split("/") if dependent else []
        self.budget -= len(names) * (len(parts) + 1)
        if self.budget < 0:
            raise _LookupBudget
        for n in range(len(parts), -1, -1):
            if n and parts[n - 1] == "node_modules":
                continue
            prefix = "/".join(parts[:n]) + "/node_modules/" if n else "node_modules/"
            for name in names - found.keys():
                if prefix + name in self.snapshot.entries:
                    found[name] = prefix + name
        return found

    def target(self, path: str) -> str:
        dep = self.snapshot.entries.get(path)
        return dep.resolved if dep and dep.linked and dep.resolved in self.snapshot.entries else path


def _not_newer(old: Dependency, new: Dependency) -> bool:
    return (old.actual_name != new.actual_name
            or _change(old.version, new.version, "npm")[0] in ("downgraded", "uncomparable"))


def _lowered(old: list[Any], new: list[Any]) -> bool:
    """Whether renamed copies of one package can include a decrease; None is an unorderable version."""
    if not old or not new:
        return False
    if None in old or None in new:
        return True
    if len(old) == len(new):  # Several majors side by side: compare them in version order.
        return any(b < a for a, b in zip(sorted(old), sorted(new)))
    return min(new) < max(old)


def _dependents_with_older_copy(base: _Loader, candidate: _Loader, names: frozenset[str]) -> int:
    """Count recorded dependencies whose loaded copy moved to an older or unorderable one.

    Starts from dependents recorded at the same location on both sides and follows only the pairs of
    copies that such a dependent loads, so an unrelated added or removed package is not a decrease.
    """
    left, right = base.snapshot.requirements, candidate.snapshot.requirements
    pending: list[tuple[str, str, Optional[frozenset[str]]]] = [
        (path, path, names) for path in left.keys() & right.keys()]
    pending += [(base.target(p), candidate.target(p), None) for p in left.keys() & right.keys()
                if base.target(p) != candidate.target(p)]
    seen: set[tuple[str, str]] = set()
    count = 0
    while pending:
        old_path, new_path, only = pending.pop()
        old_names, new_names = left.get(old_path, frozenset()), right.get(new_path, frozenset())
        dropped, gained = old_names - new_names, new_names - old_names
        if dropped and gained and (only is None or (dropped | gained) & only):
            # An npm alias can rename a dependency; the recorded package identity still pairs it.
            renamed: dict[str, tuple[list[Any], list[Any]]] = {}
            for index, (side, path, own) in enumerate(((base, old_path, dropped), (candidate, new_path, gained))):
                for copy in side.copies(path, own).values():
                    dep = side.snapshot.entries[copy]
                    renamed.setdefault(dep.actual_name, ([], []))[index].append(_version_key(dep.version, "npm"))
            count += sum(_lowered(old, new) for old, new in renamed.values())
        wanted = old_names & new_names
        if only is not None:
            wanted &= only
        if not wanted:
            continue
        before, after = base.copies(old_path, wanted), candidate.copies(new_path, wanted)
        for name in before.keys() & after.keys():
            pair = before[name], after[name]
            if pair[0] == pair[1]:
                continue  # Already compared as one location.
            count += _not_newer(base.snapshot.entries[pair[0]], candidate.snapshot.entries[pair[1]])
            if pair not in seen:
                seen.add(pair)
                pending.append((base.target(pair[0]), candidate.target(pair[1]), None))
    return count


def _hidden_decreases(base: Snapshot, candidate: Snapshot) -> tuple[int, int]:
    """Possible decreases that location matching cannot see, caused by an added or removed npm copy.

    Returns the recorded dependencies that now load an older or unorderable copy, and the unmatched copies
    that no recorded dependent loads although the other snapshot has an older or unorderable copy. If the
    lookup budget runs out, every unmatched copy counts.
    """
    sides = ((base, candidate), (candidate, base))
    unmatched = [{path for path, dep in own.entries.items()
                  if path not in other.entries and dep.location != "workspace_entry"} for own, other in sides]
    names = frozenset(own.entries[path].name for (own, _), paths in zip(sides, unmatched) for path in paths)
    loaders = _Loader(base, MAX_LOOKUPS), _Loader(candidate, MAX_LOOKUPS)
    try:
        dependents = _dependents_with_older_copy(loaders[0], loaders[1], names)
        used = [{path for dependent, required in loader.snapshot.requirements.items() if required & names
                 for path in loader.copies(dependent, required & names).values()} for loader in loaders]
    except _LookupBudget:
        return 0, sum(map(len, unmatched))  # Not evaluated, so nothing excludes a hidden decrease.
    unexplained = 0
    for index, (own, other) in enumerate(sides):
        ranges: dict[str, list[Any]] = {}  # name -> [oldest key, newest key, any unorderable version]
        for dep in other.entries.values():
            if dep.location == "workspace_entry":
                continue
            key = _version_key(dep.version, "npm")
            known = ranges.setdefault(dep.actual_name, [key, key, False])
            if key is None or known[2]:
                known[2] = True
            else:
                known[0], known[1] = min(known[0], key), max(known[1], key)
        for path in unmatched[index] - used[index]:
            key, known = _version_key(own.entries[path].version, "npm"), ranges.get(own.entries[path].actual_name, [])
            if known:
                unexplained += bool(key is None or known[2] or (known[0] < key if index == 0 else known[1] > key))
    return dependents, unexplained


def _policy(rows: list[dict[str, Any]], counts: dict[str, int], format: str,
            policy: Optional[dict[str, Any]], possible_move_groups: int,
            hidden: tuple[int, int] = (0, 0),
            source_possible_move_groups: int = 0) -> Optional[dict[str, Any]]:
    if policy is None:
        return None
    if not isinstance(policy, dict) or set(policy) - _POLICY_FIELDS:
        raise DependencyInputError("unsupported declared package-change policy")
    max_added = policy.get("max_added")
    if max_added is not None and (type(max_added) is not int or not 0 <= max_added <= MAX_ENTRIES):
        raise DependencyInputError("max-added policy must be between 0 and 20000")
    checks = []
    if max_added is not None:
        checks.append({"rule": "max_added", "limit": max_added, "observed": counts["added"],
                       "status": "violated" if counts["added"] > max_added else "satisfied"})
    for rule in ("deny_downgrades", "deny_source_changes"):
        if rule in policy and type(policy[rule]) is not bool:
            raise DependencyInputError("deny policy switches must be booleans")
        if not policy.get(rule):
            continue
        if rule == "deny_downgrades":
            status = ("violated" if counts["downgraded"] else
                      "inconclusive" if counts["uncomparable"] or possible_move_groups or any(hidden) else "satisfied")
        elif format == "python":
            status = "inconclusive"
        else:
            paired = [r for r in rows if r["status"] not in ("added", "removed")]
            different = {"different", "became_recorded", "no_longer_recorded"}
            status = (
                "violated" if any(r["source_change"] in different or r["integrity_change"] in different
                                 or r["link_changed"] for r in paired)
                else "inconclusive" if not paired or source_possible_move_groups
                else "inconclusive" if any(r["source_change"] == "not_recorded"
                                          or r["integrity_change"] == "not_recorded" for r in paired)
                else "satisfied"
            )
        check: dict[str, Any] = {"rule": rule, "status": status}
        if rule == "deny_downgrades":
            check["possible_location_move_groups"] = possible_move_groups
            if format == "npm":
                check["dependencies_loading_older_or_unordered_copy"], check["unexplained_unmatched_copies"] = hidden
        checks.append(check)
    states = {c["status"] for c in checks}
    status = "violated" if "violated" in states else ("inconclusive" if "inconclusive" in states else "satisfied")
    return {"status": status, "checks": checks, "advisory_only": True}


def compare_snapshots(base: Snapshot, candidate: Snapshot, *, policy: Optional[dict[str, Any]] = None,
                      show_identifiers: bool = False) -> dict[str, Any]:
    if type(show_identifiers) is not bool:
        raise DependencyInputError("identifier display must be explicitly boolean")
    if base.format != candidate.format:
        raise DependencyInputError("compare snapshots from the same dependency ecosystem")
    format = base.format
    rows = []
    # Report-local identifiers, consistently reused across location, duplicate
    # and declaration rows. No persistent hash or raw name in the default view.
    names = set(base.root_declarations) | set(candidate.root_declarations)
    for snap in (base, candidate):
        for entry in snap.entries.values():
            names.update((entry.name, entry.actual_name))
    aliases = {name: f"package-{n}" for n, name in enumerate(sorted(names), 1)}
    removed_by_name: dict[str, int] = {}
    added_by_name: dict[str, int] = {}
    # Source integrity applies to all recorded locations, including workspace definitions.
    removed_source_names: set[str] = set()
    added_source_names: set[str] = set()
    counts = dict.fromkeys(_STATUSES, 0)
    location_counts = {"installed_or_pinned": dict.fromkeys(_STATUSES, 0),
                       "workspace_definitions": dict.fromkeys(_STATUSES, 0)}
    for ordinal, identity in enumerate(sorted(base.entries.keys() | candidate.entries.keys()), 1):
        left, right = base.entries.get(identity), candidate.entries.get(identity)
        current = right or left
        assert current is not None
        if left is None:
            status, basis = "added", "new_recorded_location"
        elif right is None:
            status, basis = "removed", "missing_recorded_location"
        elif left.actual_name != right.actual_name:
            status, basis = "uncomparable", "recorded_package_identity_changed"
        else:
            status, basis = _change(left.version, right.version, format)
        counts[status] += 1
        # Do not match relocated installs. A same actual package with unmatched
        # locations on both sides can conceal an ordering decrease. A pure
        # addition/removal of different identities is not such an ambiguity.
        if status == "removed" and left is not None:
            removed_source_names.add(left.actual_name)
            if left.location != "workspace_entry":
                removed_by_name[left.actual_name] = removed_by_name.get(left.actual_name, 0) + 1
        if status == "added" and right is not None:
            added_source_names.add(right.actual_name)
            if right.location != "workspace_entry":
                added_by_name[right.actual_name] = added_by_name.get(right.actual_name, 0) + 1
        bucket = "workspace_definitions" if current.location == "workspace_entry" else "installed_or_pinned"
        location_counts[bucket][status] += 1
        paired = left is not None and right is not None
        row = {
            "record_id": ordinal, "package_id": aliases[current.name],
            "actual_package_before_id": aliases[left.actual_name] if left else None,
            "actual_package_after_id": aliases[right.actual_name] if right else None,
            "location_kind": current.location, "status": status, "version_basis": basis,
            "version_before_recorded": left is not None and left.version is not None,
            "version_after_recorded": right is not None and right.version is not None,
            "version_before_orderable": _safe_version(left, format) is not None,
            "version_after_orderable": _safe_version(right, format) is not None,
            "directness_before": left.directness if left else None,
            "directness_after": right.directness if right else None,
            "scope_before": list(left.scopes) if left else [], "scope_after": list(right.scopes) if right else [],
            "recorded_flags_before": list(left.flags) if left else [], "recorded_flags_after": list(right.flags) if right else [],
            "declaration_changed": left.declared != right.declared if left and right else None,
            "source_change": _record_change(left.resolved, right.resolved) if left and right else "not_compared",
            "integrity_change": _record_change(left.integrity, right.integrity) if left and right else "not_compared",
            "link_changed": left.linked != right.linked if left and right else None,
            "recorded_name_changed": left.actual_name != right.actual_name if left and right else None,
        }
        if show_identifiers:
            row.update(name=current.name, actual_name_before=left.actual_name if left else None,
                       actual_name_after=right.actual_name if right else None,
                       version_before=_safe_version(left, format), version_after=_safe_version(right, format))
        # An unchanged version may still have changed recorded provenance or
        # directness. Keep such records and distinguish from ordering claims.
        if paired:
            row["metadata_changed"] = (
                row["scope_before"] != row["scope_after"]
                or row["recorded_flags_before"] != row["recorded_flags_after"]
                or row["directness_before"] != row["directness_after"]
                or row["source_change"] not in ("same", "not_recorded")
                or row["integrity_change"] not in ("same", "not_recorded")
                or bool(row["link_changed"] or row["recorded_name_changed"] or row["declaration_changed"])
            )
        else:
            row["metadata_changed"] = False
        rows.append(row)
    bg, cg = _group_versions(base.entries, format), _group_versions(candidate.entries, format)
    duplicates = []
    for name in sorted(bg.keys() | cg.keys()):
        before, after = _group_view(bg.get(name)), _group_view(cg.get(name))
        if before["locations"] > 1 or after["locations"] > 1:
            changed = (before != after or (bg.get(name) or {}).get("all_versions", set()) !=
                       (cg.get(name) or {}).get("all_versions", set()))
            for view in (before, after):
                view["recognized_version_count"] = len(view["versions"])
                if not show_identifiers:
                    del view["versions"]
            duplicate = {"package_id": aliases[name], "before": before, "after": after,
                         "recorded_set_or_count_changed": changed}
            if show_identifiers:
                duplicate["name"] = name
            duplicates.append(duplicate)
    declarations = []
    for name in sorted(base.root_declarations.keys() | candidate.root_declarations.keys()):
        old, new = base.root_declarations.get(name, ()), candidate.root_declarations.get(name, ())
        if old != new:
            declaration = {"package_id": aliases[name], "scope_before": [k for k, _ in old],
                           "scope_after": [k for k, _ in new], "declaration_changed": True}
            if show_identifiers:
                declaration["name"] = name
            declarations.append(declaration)
    possible_moves = []
    for name in sorted(removed_by_name.keys() & added_by_name.keys()):
        move = {"package_id": aliases[name], "removed_locations": removed_by_name[name],
                "added_locations": added_by_name[name]}
        if show_identifiers:
            move["name"] = name
        possible_moves.append(move)
    hidden = (_hidden_decreases(base, candidate)
              if format == "npm" and isinstance(policy, dict) and policy.get("deny_downgrades") is True else (0, 0))
    return {
        "schema_version": 1, "ecosystem": format, "advisory_only": True,
        "identifiers_included": show_identifiers,
        "base_lockfile_version": base.lockfile_version, "candidate_lockfile_version": candidate.lockfile_version,
        "base_records": len(base.entries), "candidate_records": len(candidate.entries),
        "counts": counts, "counts_by_location": location_counts, "metadata_changed_records": sum(r["metadata_changed"] for r in rows),
        "changes": [r for r in rows if r["status"] != "unchanged" or r["metadata_changed"]],
        "duplicate_installations": duplicates, "root_declaration_changes": declarations,
        "possible_location_move_groups": possible_moves,
        "policy": _policy(rows, counts, format, policy, len(possible_moves), hidden,
                          len(removed_source_names & added_source_names)),
        "limits": [
            "Recorded locations and workspace definitions, not verified installed packages. A moved location may be added and removed.",
            "Ordering uses a numeric version subset; uncomparable changes are not upgrades or downgrades.",
            "Root declarations do not establish the transitive dependency graph; Python pins have unknown directness.",
            "Source checks need paired records and cannot certify possible moves of recorded package identities, including workspace definitions.",
            "Source and integrity changes describe recorded fields, not trust, vulnerabilities or exploitability.",
            "Same actual package names at unmatched install locations can conceal downgrades; no move is inferred.",
            "Opt-in package names and supported version strings may be private; review before sharing."
            if show_identifiers else "Package names and version text are withheld; identifiers are report-local.",
        ],
    }


def _text(result: dict[str, Any]) -> str:
    counts = result["counts"]
    out = [f"Dependency snapshots: {result['ecosystem']}",
           f"Recorded locations/definitions: {result['base_records']} -> {result['candidate_records']}",
           "All records: " + ", ".join(f"{counts[status]} {status}" for status in _STATUSES),
           f"{result['metadata_changed_records']} paired records also changed metadata."]
    workspaces = result["counts_by_location"]["workspace_definitions"]
    if sum(workspaces.values()):
        out.append("Workspace definitions (already counted above): " +
                   ", ".join(f"{workspaces[status]} {status}" for status in _STATUSES if workspaces[status]))
    for row in result["changes"][:20]:
        evidence = (f"{row.get('version_before') or '?'} -> {row.get('version_after') or '?'}"
                    if result["identifiers_included"] else row["version_basis"])
        suffix = "; metadata changed" if row["metadata_changed"] else ""
        out.append(f"- #{row['record_id']} {row.get('name', row['package_id'])} ({row['location_kind']}): "
                   f"{row['status']} ({evidence}{suffix})")
    if len(result["changes"]) > 20:
        out.append("Showing first 20 changed records; use --json for the full bounded report.")
    out.append(f"Packages with multiple recorded locations: {len(result['duplicate_installations'])}.")
    out.append(f"Changed root dependency declarations: {len(result['root_declaration_changes'])}.")
    if result["possible_location_move_groups"]:
        out.append(f"Same-package unmatched location groups: {len(result['possible_location_move_groups'])}; "
                   "no move or downgrade correspondence inferred.")
    if result["policy"] is not None:
        out.append("Declared policy (advisory): " + result["policy"]["status"] + ".")
        for check in result["policy"]["checks"]:
            out.append("  " + check["rule"] + ": " + check["status"])
            if check.get("dependencies_loading_older_or_unordered_copy"):
                out.append(f"    {check['dependencies_loading_older_or_unordered_copy']} recorded dependencies now load an "
                           "older or unorderable copy because a copy was added or removed.")
            if check.get("unexplained_unmatched_copies"):
                out.append(f"    {check['unexplained_unmatched_copies']} added or removed copies could not be tied to a "
                           "recorded dependent and could hide a decrease.")
    out.extend(result["limits"])
    return "\n".join(out)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-dependencies: invalid arguments; see --help\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    compare = sub.add_parser("compare", help="compare two local dependency snapshots")
    compare.add_argument("base")
    compare.add_argument("candidate")
    compare.add_argument("--format", choices=("auto", "npm", "python"), default="auto")
    compare.add_argument("--json", action="store_true")
    compare.add_argument("--show-identifiers", action="store_true",
                         help="include private package names and supported version strings")
    compare.add_argument("--max-added", type=int)
    compare.add_argument("--deny-downgrades", action="store_true")
    compare.add_argument("--deny-source-changes", action="store_true")
    args = parser.parse_args(argv)
    policy = None
    if args.max_added is not None or args.deny_downgrades or args.deny_source_changes:
        policy = dict(max_added=args.max_added, deny_downgrades=args.deny_downgrades,
                      deny_source_changes=args.deny_source_changes)
    try:
        left = read_snapshot(args.base, format=args.format)
        right = read_snapshot(args.candidate, format=args.format)
        result = compare_snapshots(left, right, policy=policy, show_identifiers=args.show_identifiers)
    except DependencyInputError as exc:
        print(f"coverwhy-dependencies: {exc}", file=sys.stderr)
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
