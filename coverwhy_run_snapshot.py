"""Preserve an explicitly selected local report set, not a run-provenance claim."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Iterable
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from coverwhy_evidence_io import EvidenceArgumentParser, _lexical_path, emit_stdout
from coverwhy_workspace import formats, safeio
from coverwhy_workspace.scan import candidate

MAX_REPORTS = 32
MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 64 * 1024 * 1024
MAX_MANIFEST = 512 * 1024
MAX_PATH_BYTES = 4096
MAX_TREE_ENTRIES = 2048
SCHEMA = "coverwhy-report-snapshot-v1"
MARKER = "coverwhy-report-snapshot-marker-v1"
SCOPE = "explicit-selected-reports"
PRIVACY = "Private local copy: original reports and relative paths can contain secrets."
LIMIT = "Selected bytes only; complete run, matching scope and producer provenance are unverified."
ERROR = "Unable to preserve or verify the selected snapshot. Check local paths, selections, confirmation and limits. No automatic cleanup."
HEX = re.compile(r"[0-9a-f]{64}\Z")
SIGNATURES = {
    ("go", "statements", "set"), ("go", "statements", "count"),
    ("go", "statements", "atomic"), ("coverage-py", "lines", ""),
    ("lcov", "lines", ""), ("cobertura", "lines", ""), ("junit", "tests", ""),
}


class SnapshotError(ValueError):
    """Public fixed diagnostics do not echo filenames or report text."""


class PlatformError(SnapshotError):
    """The native write boundary is not established on this platform."""


def _platform() -> None:
    # No fallback to string-path mkdir/open on unverified Windows semantics.
    if (os.name != "posix" or not hasattr(os, "O_NOFOLLOW")
            or not hasattr(os, "O_DIRECTORY")
            or os.mkdir not in os.supports_dir_fd
            or os.open not in os.supports_dir_fd
            or os.scandir not in os.supports_fd):
        raise PlatformError("preview requires POSIX anchored directory operations")


def _absolute(path: str | Path) -> Path:
    _lexical_path(path, windows=False)
    result = safeio.validate_root(path)
    _lexical_path(result, windows=False)
    if len(os.fsencode(result)) > MAX_PATH_BYTES:
        raise SnapshotError("path limit")
    return result


def _relative(value: str) -> tuple[str, ...]:
    if not isinstance(value, str) or len(value.encode("utf-8")) > MAX_PATH_BYTES:
        raise SnapshotError("path limit")
    return tuple(safeio.relative(value))


def _selection(paths: Iterable[str]) -> tuple[str, ...]:
    if isinstance(paths, str):
        raise SnapshotError("explicit selections required")
    selected = tuple(paths)
    if not 1 <= len(selected) <= MAX_REPORTS:
        raise SnapshotError("selection limit")
    seen: dict[str, str] = {}
    unique: set[str] = set()
    for path in selected:
        parts = _relative(path)
        if path in unique or not candidate(parts[-1], True, path):
            raise SnapshotError("duplicate or unsupported selection")
        unique.add(path)
        for index in range(1, len(parts) + 1):
            prefix = "/".join(parts[:index])
            fold = unicodedata.normalize("NFC", prefix).casefold()
            old = seen.setdefault(fold, prefix)
            if old != prefix:
                raise SnapshotError("ambiguous selection spelling")
    for path in unique:
        parts = _relative(path)
        if any("/".join(parts[:i]) in unique for i in range(1, len(parts))):
            raise SnapshotError("report path also used as directory")
    return tuple(sorted(unique))


def _canonical(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=True, sort_keys=True,
                       separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _stat_identity(info: os.stat_result) -> tuple[int, int]:
    return info.st_dev, info.st_ino


def _identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return (*_stat_identity(info), info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _open_parent(root: Any, parts: tuple[str, ...], stack: ExitStack) -> Any:
    current = root
    for name in parts:
        current = stack.enter_context(current.child(name, current.stat(name)))
    return current


def _same_dir(first: os.stat_result, second: os.stat_result) -> None:
    if not stat.S_ISDIR(second.st_mode) or safeio.linked(second) or not os.path.samestat(first, second):
        raise SnapshotError("directory changed")


def _check_root(path: Path, held: Any, forbidden: os.stat_result | None = None) -> None:
    with safeio.directory(path, forbidden=forbidden) as fresh:
        _same_dir(os.fstat(held.fd), os.fstat(fresh.fd))


def _private_entry(info: os.stat_result) -> None:
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise SnapshotError("snapshot entry is not private")


def _private_parent(parent: Any) -> None:
    info = os.fstat(parent.fd)
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise SnapshotError("choose a trusted destination parent owned by you, not group/other writable")


def _absent(parent: Any, name: str) -> None:
    try:
        parent.stat(name)
    except FileNotFoundError:
        return
    raise SnapshotError("destination already exists")


@dataclass(frozen=True)
class Selected:
    path: str
    info: os.stat_result
    data: bytes
    signature: tuple[str, str, str]

    def row(self, slot: int) -> dict[str, Any]:
        fmt, unit, mode = self.signature
        return {"slot": slot, "path": self.path, "format": fmt,
                "unit": unit, "mode": mode, "bytes": len(self.data),
                "sha256": _sha(self.data)}


def _read_selection(root: Any, paths: tuple[str, ...]) -> list[Selected]:
    out: list[Selected] = []
    remaining = MAX_TOTAL
    physical: set[tuple[int, int]] = set()
    for path in paths:
        parts = _relative(path)
        with ExitStack() as stack:
            parent = _open_parent(root, parts[:-1], stack)
            info = parent.stat(parts[-1])
            safeio.check_regular(info, min(MAX_FILE, remaining))
            if not 0 < info.st_size or _stat_identity(info) in physical:
                raise SnapshotError("empty or aliased report")
            data = parent.read(parts[-1], info, min(MAX_FILE, remaining))
            signature = formats.identify(data)
            if signature not in SIGNATURES:
                raise SnapshotError("unsupported report signature")
            physical.add(_stat_identity(info))
            out.append(Selected(path, info, data, signature))
            remaining -= len(data)
    return out


def _recheck_selection(root: Any, selected: list[Selected]) -> None:
    # Reopen through the same held root, including all ancestors. Re-read the
    # selected bytes, so a metadata-only check cannot substitute report data.
    for item in selected:
        parts = _relative(item.path)
        with ExitStack() as stack:
            parent = _open_parent(root, parts[:-1], stack)
            info = parent.stat(parts[-1])
            if _identity(info) != _identity(item.info):
                raise SnapshotError("selected report changed")
            if parent.read(parts[-1], info, len(item.data)) != item.data:
                raise SnapshotError("selected report changed")


def _manifest(selected: list[Selected]) -> dict[str, Any]:
    return {"schema": SCHEMA, "scope": SCOPE, "run_completeness": "unverified",
            "reports": [item.row(i) for i, item in enumerate(selected, 1)],
            "total_bytes": sum(len(item.data) for item in selected)}


def _confirmation(root_path: Path, dest_path: Path, root: Any, parent: Any,
                  selected: list[Selected], manifest: dict[str, Any]) -> str:
    # Local, deterministic acknowledgement of the exact selection/destination.
    # It is not a signature or proof of the producer's identity.
    return _sha(_canonical({
        "schema": "coverwhy-report-snapshot-plan-v1",
        "root": str(root_path), "destination": str(dest_path),
        "root_identity": _stat_identity(os.fstat(root.fd)),
        "parent_identity": _stat_identity(os.fstat(parent.fd)),
        "selected_identities": [_identity(item.info) for item in selected],
        "manifest": manifest,
    }))


def _summary(manifest: dict[str, Any], state: str, *, confirmation: str | None = None) -> dict[str, Any]:
    out = {"schema": SCHEMA, "status": state, "scope": SCOPE,
           "run_completeness": "unverified", "report_count": len(manifest["reports"]),
           "total_bytes": manifest["total_bytes"], "reports": [
               {key: row[key] for key in ("slot", "format", "unit", "mode", "bytes")}
               for row in manifest["reports"]],
           "privacy": PRIVACY, "limitations": LIMIT}
    if confirmation is not None:
        out["confirmation"] = confirmation
    return out


def _mkdir(parent: Any, name: str, stack: ExitStack) -> Any:
    """Exclusive mkdir, followed by identity checks in a trusted namespace.

    POSIX mkdir does not return an opened directory descriptor. An adversary
    with the caller's permissions could substitute an empty private directory
    before the first stat; this boundary cannot establish the original inode
    in that interval. Never rely on it against concurrent hostile writers.
    """
    os.mkdir(name, 0o700, dir_fd=parent.fd)
    before = parent.stat(name)
    _private_entry(before)
    if safeio.linked(before) or not stat.S_ISDIR(before.st_mode):
        raise SnapshotError("new directory not private")
    child = stack.enter_context(parent.child(name, before))
    # A replacement directory with unexpected entries is not ours to modify.
    with os.scandir(child.fd) as entries:
        if next(entries, None) is not None:
            raise SnapshotError("new directory not empty")
    _same_dir(before, parent.stat(name))
    return child


def _write(parent: Any, name: str, data: bytes) -> None:
    # No replace, rename, truncate or cleanup; even partial files remain new.
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o600, dir_fd=parent.fd)
    try:
        before = os.fstat(fd)
        safeio.check_regular(before, len(data))
        _private_entry(before)
        view = memoryview(data)
        offset = 0
        while offset < len(view):
            written = os.write(fd, view[offset:])
            if written <= 0:
                raise SnapshotError("short write")
            offset += written
        final = os.fstat(fd)
        if final.st_size != len(data) or not os.path.samestat(before, final):
            raise SnapshotError("output changed")
        # Flush only this new file, not a broad filesystem or existing data.
        os.fsync(fd)
        safeio._stable(final, parent.stat(name))
    finally:
        os.close(fd)


def _new_report_tree(pack: Any, selected: list[Selected], stack: ExitStack) -> None:
    reports = _mkdir(pack, "reports", stack)
    directories: dict[tuple[str, ...], Any] = {(): reports}
    for item in selected:
        parts = _relative(item.path)
        for index in range(1, len(parts)):
            prefix = parts[:index]
            if prefix not in directories:
                directories[prefix] = _mkdir(directories[prefix[:-1]], prefix[-1], stack)
        _write(directories[parts[:-1]], parts[-1], item.data)


def _read_named(folder: Any, name: str, limit: int) -> bytes:
    info = folder.stat(name)
    _private_entry(info)
    return folder.read(name, info, limit)


def _strict_doc(raw: bytes) -> Any:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        out = dict(pairs)
        if len(out) != len(pairs):
            raise SnapshotError("duplicate manifest keys")
        return out
    value = json.loads(raw.decode("ascii"), object_pairs_hook=unique)
    if _canonical(value) != raw:
        raise SnapshotError("noncanonical manifest")
    return value


def _manifest_rows(manifest: Any) -> list[dict[str, Any]]:
    if (not isinstance(manifest, dict) or set(manifest) != {
            "schema", "scope", "run_completeness", "reports", "total_bytes"}
            or manifest["schema"] != SCHEMA or manifest["scope"] != SCOPE
            or manifest["run_completeness"] != "unverified"
            or not isinstance(manifest["reports"], list)):
        raise SnapshotError("manifest shape")
    rows = manifest["reports"]
    paths: list[str] = []
    count = 0
    for slot, row in enumerate(rows, 1):
        if (not isinstance(row, dict) or set(row) != {
                "slot", "path", "format", "unit", "mode", "bytes", "sha256"}
                or type(row["slot"]) is not int or row["slot"] != slot
                or not isinstance(row["path"], str)
                or not all(isinstance(row[key], str) for key in ("format", "unit", "mode"))
                or (row["format"], row["unit"], row["mode"]) not in SIGNATURES
                or type(row["bytes"]) is not int or not 0 < row["bytes"] <= MAX_FILE
                or not isinstance(row["sha256"], str) or not HEX.fullmatch(row["sha256"])):
            raise SnapshotError("invalid report manifest row")
        count += row["bytes"]
        paths.append(row["path"])
    if (tuple(paths) != _selection(paths) or type(manifest["total_bytes"]) is not int
            or count != manifest["total_bytes"] or count > MAX_TOTAL):
        raise SnapshotError("manifest totals")
    return rows


def _entries(folder: Any, remaining: list[int]) -> set[str]:
    result: set[str] = set()
    with os.scandir(folder.fd) as entries:
        for entry in entries:
            remaining[0] -= 1
            if remaining[0] < 0:
                raise SnapshotError("snapshot entry limit")
            result.add(entry.name)
    return result


def _verify_report_tree(folder: Any, expected: dict[tuple[str, ...], dict[str, Any]],
                        prefix: tuple[str, ...], remaining: list[int],
                        observed: dict[tuple[str, ...], os.stat_result]) -> None:
    _private_entry(os.fstat(folder.fd))
    before = os.fstat(folder.fd)
    observed[prefix] = before
    children = {path[len(prefix)] for path in expected if
                path[:len(prefix)] == prefix and len(path) > len(prefix)}
    if _entries(folder, remaining) != children:
        raise SnapshotError("unexpected or missing snapshot entry")
    for name in sorted(children):
        path = (*prefix, name)
        info = folder.stat(name)
        _private_entry(info)
        row = expected.get(path)
        if row is None:
            with folder.child(name, info) as child:
                _verify_report_tree(child, expected, path, remaining, observed)
        else:
            data = folder.read(name, info, row["bytes"])
            if (len(data) != row["bytes"] or _sha(data) != row["sha256"]
                    or formats.identify(data) != (row["format"], row["unit"], row["mode"])):
                raise SnapshotError("preserved report mismatch")
            safeio._stable(info, folder.stat(name))
            observed[path] = info
    after = os.fstat(folder.fd)
    if _identity(before) != _identity(after):
        raise SnapshotError("snapshot directory changed")


def _recheck_report_tree(reports: Any, observed: dict[tuple[str, ...], os.stat_result]) -> None:
    # Catch changes to earlier files while a later file was being inspected;
    # a single directory enumeration does not detect changed file content.
    for parts, before in observed.items():
        with ExitStack() as stack:
            if stat.S_ISDIR(before.st_mode):
                folder = _open_parent(reports, parts, stack)
                now = os.fstat(folder.fd)
                _same_dir(before, now)
                _private_entry(now)
                if _identity(before) != _identity(now):
                    raise SnapshotError("preserved directory changed")
            else:
                parent = _open_parent(reports, parts[:-1], stack)
                now = parent.stat(parts[-1])
                _private_entry(now)
                safeio._stable(before, now)


def _verify_pack(pack: Any, *, completed: bool) -> dict[str, Any]:
    _private_entry(os.fstat(pack.fd))
    remaining = [MAX_TREE_ENTRIES]
    expected_names = {"manifest.json", "reports"}
    if completed:
        expected_names.add("complete.json")
    if _entries(pack, remaining) != expected_names:
        raise SnapshotError("incomplete or unexpected pack entry")
    raw = _read_named(pack, "manifest.json", MAX_MANIFEST)
    manifest = _strict_doc(raw)
    rows = _manifest_rows(manifest)
    if completed:
        mark = _read_named(pack, "complete.json", 1024)
        if mark != _canonical({"schema": MARKER, "manifest_sha256": _sha(raw)}):
            raise SnapshotError("missing or mismatched completion marker")
    observed: dict[tuple[str, ...], os.stat_result] = {}
    report_info = pack.stat("reports")
    with pack.child("reports", report_info) as reports:
        _verify_report_tree(reports, {_relative(row["path"]): row for row in rows}, (), remaining, observed)
        _recheck_report_tree(reports, observed)
        _same_dir(report_info, pack.stat("reports"))
    # Check manifest and marker bytes remain unchanged after reading reports.
    if _read_named(pack, "manifest.json", MAX_MANIFEST) != raw:
        raise SnapshotError("manifest changed")
    if completed and _read_named(pack, "complete.json", 1024) != mark:
        raise SnapshotError("marker changed")
    if _entries(pack, [MAX_TREE_ENTRIES]) != expected_names:
        raise SnapshotError("pack changed")
    return manifest


def preserve(root_value: str | Path, dest_value: str | Path,
             paths: Iterable[str], confirm: str | None = None) -> dict[str, Any]:
    _platform()
    root_path, dest_path = _absolute(root_value), _absolute(dest_value)
    if root_path == dest_path or root_path in dest_path.parents:
        raise SnapshotError("destination inside source")
    if confirm is not None and not HEX.fullmatch(confirm):
        raise SnapshotError("invalid plan acknowledgement")
    requested = _selection(paths)
    with ExitStack() as stack:
        root = stack.enter_context(safeio.directory(root_path))
        origin = os.fstat(root.fd)
        parent = stack.enter_context(safeio.directory(dest_path.parent, forbidden=origin))
        _private_parent(parent)
        _absent(parent, dest_path.name)
        selected = _read_selection(root, requested)
        manifest = _manifest(selected)
        raw = _canonical(manifest)
        if len(raw) > MAX_MANIFEST:
            raise SnapshotError("manifest limit")
        # Verify pack tree limit BEFORE any output.
        prefixes = {tuple(_relative(path)[:i]) for path in requested
                    for i in range(1, len(_relative(path)) + 1)}
        if len(prefixes) + 3 > MAX_TREE_ENTRIES:
            raise SnapshotError("snapshot entry limit")
        _recheck_selection(root, selected)
        _check_root(root_path, root)
        _check_root(dest_path.parent, parent, origin)
        _private_parent(parent)
        token = _confirmation(root_path, dest_path, root, parent, selected, manifest)
        if confirm is None:
            _absent(parent, dest_path.name)
            return _summary(manifest, "plan", confirmation=token)
        if confirm != token:
            raise SnapshotError("plan changed; prepare a new plan")
        pack = _mkdir(parent, dest_path.name, stack)
        _new_report_tree(pack, selected, stack)
        _write(pack, "manifest.json", raw)
        if _verify_pack(pack, completed=False) != manifest:
            raise SnapshotError("prepared pack changed")
        _recheck_selection(root, selected)
        _check_root(root_path, root)
        _check_root(dest_path.parent, parent, origin)
        _same_dir(os.fstat(pack.fd), parent.stat(dest_path.name))
        _private_parent(parent)
        _write(pack, "complete.json", _canonical({"schema": MARKER, "manifest_sha256": _sha(raw)}))
        # The marker is not a substitute for verification. Verify the exact
        # new pack and current path once more before reporting completion.
        if _verify_pack(pack, completed=True) != manifest:
            raise SnapshotError("completed pack changed")
        _same_dir(os.fstat(pack.fd), parent.stat(dest_path.name))
        _check_root(dest_path.parent, parent, origin)
        return _summary(manifest, "preserved")


def verify(path: str | Path) -> dict[str, Any]:
    _platform()
    target = _absolute(path)
    with safeio.directory(target) as pack:
        manifest = _verify_pack(pack, completed=True)
        _check_root(target, pack)
        return _summary(manifest, "verified")


def _parser() -> EvidenceArgumentParser:
    p = EvidenceArgumentParser(prog="python -m coverwhy_run_snapshot",
        description="POSIX preview: preserve chosen report bytes privately before the next run.")
    commands = p.add_subparsers(dest="action", required=True)
    for name in ("plan", "create"):
        sub = commands.add_parser(name, help="Review selection" if name == "plan" else "Create an acknowledged new copy")
        sub.add_argument("root", help="Chosen local source directory")
        sub.add_argument("destination", help="New directory outside root, in a trusted existing parent")
        sub.add_argument("--report", action="append", required=True, help="Exact relative report path; repeat")
        if name == "create":
            sub.add_argument("--confirm", required=True, help="Confirmation digest printed by the exact plan")
        sub.add_argument("--json", action="store_true")
    sub = commands.add_parser("verify", help="Verify a complete saved snapshot and its exact report bytes")
    sub.add_argument("snapshot")
    sub.add_argument("--json", action="store_true")
    return p


def _human(report: dict[str, Any]) -> str:
    title = {"plan": "Snapshot plan (no files created)",
             "preserved": "Selected reports preserved and verified",
             "verified": "Saved selected reports verified"}[report["status"]]
    lines = [title, f"{report['report_count']} reports, {report['total_bytes']} bytes.",
             report["privacy"], report["limitations"]]
    lines.extend(f"  Report {r['slot']}: {r['format']} ({r['unit']}), {r['bytes']} bytes"
                 for r in report["reports"])
    if report["status"] == "plan":
        lines.append("Repeat the same selection with create --confirm " + report["confirmation"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.action == "verify":
            report = verify(args.snapshot)
        else:
            report = preserve(args.root, args.destination, args.report, getattr(args, "confirm", None))
    except (OSError, ValueError, TypeError, OverflowError, RecursionError, UnicodeError, MemoryError) as error:
        message = ("This preview requires POSIX anchored directory operations; no files created."
                   if isinstance(error, PlatformError) else ERROR)
        try:
            sys.stderr.write(message + "\n")
            sys.stderr.flush()
        except (OSError, ValueError, UnicodeError):
            pass
        return 2
    return emit_stdout(_canonical(report).decode("ascii").rstrip("\n") if args.json else _human(report))


if __name__ == "__main__":
    raise SystemExit(main())
