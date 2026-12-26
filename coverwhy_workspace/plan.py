"""Replay optional inventories against a fresh scan and propose one-to-one matches."""

from collections import Counter, defaultdict
import json
import os
from pathlib import PurePosixPath
import re
import shlex

from .safeio import allowed, directory, validate_root

MAX_MANIFEST = 1024 * 1024


def metadata(label=None, commit=None, tool=None, config_id=None):
    for value in (label, tool, config_id):
        if value is not None and (
            not isinstance(value, str)
            or not re.fullmatch(r"[A-Za-z0-9_.@+ -]{1,80}", value)
        ):
            raise ValueError("invalid metadata")
    if commit is not None and (
        not isinstance(commit, str)
        or not re.fullmatch(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})", commit)
    ):
        raise ValueError("invalid revision")
    return dict(label=label, commit=commit, tool=tool, config_id=config_id)


def _location(path):
    dest = validate_root(path)
    if not allowed(dest.name) or not dest.name.endswith(".cw.json"):
        raise ValueError("expected a .cw.json file")
    return dest


def save(root, path, inventory):
    dest = _location(path)
    root = validate_root(root)
    if inventory["partial"]:
        raise ValueError("incomplete inventory")
    data = (json.dumps(inventory, sort_keys=True, indent=2) + "\n").encode()
    if len(data) > MAX_MANIFEST:
        raise ValueError("inventory too large")
    # Check both the requested destination and the identities of the actual
    # opened ancestors. A path-only check can race a directory rename.
    if os.path.normpath(root) in {str(p) for p in dest.parents}:
        raise ValueError("output within workspace")
    with directory(root) as source:
        with directory(dest.parent, forbidden=os.fstat(source.fd)) as folder:
            folder.create(dest.name, data)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate manifest keys")
    return obj


def verify(path, scan):
    """Never open a path supplied by the manifest or emit its raw metadata."""
    if not path:
        return metadata(), []
    dest = _location(path)
    with directory(dest.parent) as folder:
        raw = folder.read(dest.name, folder.stat(dest.name), MAX_MANIFEST)
    doc = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    keys = set(metadata())
    if (
        not isinstance(doc, dict)
        or doc.get("kind") != "inventory"
        or type(doc.get("schema")) is not int
        or doc["schema"] != 1
        or doc.get("partial") is not False
        or not isinstance(doc.get("run"), dict)
        or set(doc["run"]) != keys
        or not isinstance(doc.get("reports"), list)
    ):
        raise ValueError("invalid inventory")
    meta = metadata(**doc["run"])
    # Strict comparison also catches duplicate/reordered paths, changed mode and size.
    if json.dumps(doc["reports"], sort_keys=True) != json.dumps(
        scan["reports"], sort_keys=True
    ):
        return meta, ["report set, size, format or SHA-256 changed since inventory"]
    return meta, []


def _index(items, key):
    grouped = defaultdict(list)
    for item in items:
        grouped[key(item)].append(item)
    return grouped


def _signature(item):
    return item["format"], item["unit"], item["mode"]


def plan(base, head, scans, manifests):
    with directory(base) as a_dir, directory(head) as b_dir:
        if os.path.samestat(os.fstat(a_dir.fd), os.fstat(b_dir.fd)):
            raise ValueError("select distinct snapshots")
    warnings = []
    runs = []
    for side, scan, path in zip(("base", "head"), scans, manifests):
        meta, issues = verify(path, scan)
        runs.append(meta)
        warnings.extend(f"{side}: {issue}" for issue in issues)
        if scan["partial"]:
            warnings.append(f"{side}: scan limits or read errors")
    for field in ("tool", "config_id"):
        a, b = (run[field] for run in runs)
        if a and b and a != b:
            warnings.append(f"different declared {field}")
    left, right = (scan["reports"] for scan in scans)
    by_path = {r["path"]: r for r in right}
    grouped = [_index(items, _signature) for items in (left, right)]
    copies = [Counter(r["sha256"] for r in items) for items in (left, right)]
    matches = []
    used = set()
    for report in left:
        name = report["path"]
        other = by_path.get(name)
        key = _signature(report)
        status, why = "unmatched", "no candidate of the same format, unit and mode"
        if other is not None:
            if _signature(other) != key:
                status, why = (
                    "incompatible",
                    "same path but different format, unit or mode",
                )
            elif copies[0][report["sha256"]] > 1 or copies[1][other["sha256"]] > 1:
                status, why = "ambiguous", "duplicate bytes within a snapshot"
            else:
                status, why = "exact", "same relative path, format, unit and mode"
        elif grouped[1][key]:
            options = grouped[1][key]
            if (
                len(grouped[0][key]) == len(options) == 1
                and PurePosixPath(name).name == PurePosixPath(options[0]["path"]).name
                and not any(r["path"] == options[0]["path"] for r in left)
            ):
                other = options[0]
                status, why = (
                    "plausible",
                    "unique basename and format, different directories",
                )
            else:
                status, why = "ambiguous", "no unique relative path match"
        dest = other["path"] if other else None
        if dest:
            used.add(dest)
        argv = None
        if status == "exact":
            if warnings:
                status, why = "blocked", "review inventory or scan warnings"
            elif report["sha256"] == other["sha256"]:
                why += ", identical bytes (no distinct run established)"
            else:
                tool = "coverwhy-tests" if key[0] == "junit" else "coverwhy"
                paths = [
                    os.path.join(str(root), *name.split("/")) for root in (base, head)
                ]
                paths = [
                    os.path.join(".", p) if p.startswith("-") else p for p in paths
                ]
                argv = [tool, "--", *paths]
        matches.append(dict(base=name, head=dest, status=status, reason=why, argv=argv))
    for item in right:
        if item["path"] not in used:
            matches.append(
                dict(
                    base=None,
                    head=item["path"],
                    status="unmatched",
                    reason="no baseline selected",
                    argv=None,
                )
            )
    return dict(
        kind="pair",
        schema=1,
        matches=matches,
        warnings=warnings,
        partial=any(s["partial"] for s in scans),
        omitted=[s["omitted"] for s in scans],
        runs=runs,
        guidance="Structural matches only. Verify revisions, test selection, roots, "
        "runner settings and complete shards before comparing.",
    )


def quote(argv):
    if os.name == "nt":
        if any(c in p for p in argv for c in "‘’‚‛"):
            return (
                "Use the JSON argv array. PowerShell treats smart quotes as delimiters."
            )
        return "& " + " ".join("'" + p.replace("'", "''") + "'" for p in argv)
    return shlex.join(argv)
