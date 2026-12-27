"""Review a fixed pack of Python AST observations on explicitly selected snapshot files."""
from __future__ import annotations

from collections import Counter
from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sys
import unicodedata
from typing import Any, Optional, Sequence

from coverwhy_evidence_io import (
    EvidenceArgumentParser, EvidenceIOError, _check_windows_drive, _lexical_path,
    emit_stdout, read_selected_bytes,
)
from coverwhy_source_review import api, maintain, test_source
from coverwhy_source_review.core import MAX_BYTES, InputError, compare, parse_source
from coverwhy_workspace import safeio

SCHEMA = "coverwhy-changed-source-pack-v1"
MAX_PATHS = 16
MAX_PATH_BYTES = 1024
MAX_RECEIPT_BYTES = MAX_PATHS * (MAX_PATH_BYTES + 1)
MAX_DETAILS = 1200
CHECKS = {
    "parameter-contract": api.WORKFLOWS["parameter-contract"],
    "default-drift": api.WORKFLOWS["default-drift"],
    "async-contract": api.WORKFLOWS["async-contract"],
    "duplicate-literal-keys": maintain.WORKFLOWS["duplicate-literal-keys"],
    "test-selection-markers": test_source.WORKFLOWS["test-selection-markers"],
    "test-assertion-sites": test_source.WORKFLOWS["test-assertion-sites"],
}
LIMITS = [
    "Only the explicitly selected same-relative-path Python source bytes are inspected. No scanning, Git execution, imports, source execution or rename inference.",
    "Missing, unsafe, unreadable, unsupported or invalid inputs remain unpaired; no file deletion, compatibility, test execution, safety or merge verdict follows.",
    "Scope confirmation and the private plan token are caller assertions and local byte-consistency evidence, not independent provenance or authorization. Reads are individually anchored; this is not an atomic multi-file snapshot.",
    "File slots follow the supplied path-list order. Check slots and line numbers refer to the selected file pair only. No names, paths, source text or per-file hashes are emitted.",
    "At most 16 selected paths, 512 KiB per Python source, 16 MiB total source bytes, and 1200 retained changed detail rows; omitted rows are counted.",
]


class PackError(ValueError):
    """Fixed public errors; never expose user paths or source text."""


@dataclass(frozen=True)
class Selected:
    path: str
    parts: tuple[str, ...]


@dataclass(frozen=True)
class Read:
    status: str
    data: Optional[bytes] = None


@dataclass(frozen=True)
class Pair:
    before: Read
    after: Read


@dataclass(frozen=True)
class Captured:
    token: str
    pairs: tuple[Pair, ...]


def paths_selection(files: Optional[Sequence[str]], paths0: Optional[str]) -> tuple[str, bytes, tuple[Selected, ...]]:
    if (files is None) == (paths0 is None):
        raise PackError("Choose exactly one explicit path-list source.")
    if paths0 is not None:
        raw = read_selected_bytes(paths0, MAX_RECEIPT_BYTES)
        if not raw or not raw.endswith(b"\x00"):
            raise PackError("Expected a final-NUL path receipt.")
        try:
            values = [part.decode("utf-8", "strict") for part in raw[:-1].split(b"\x00")]
        except UnicodeError:
            raise PackError("Unsupported path encoding.") from None
        mode = "nul"
    else:
        assert files is not None
        values = list(files)
        mode = "explicit"
        raw = b""  # explicit strings are framed individually below
    if not 1 <= len(values) <= MAX_PATHS:
        raise PackError("Path selection is empty or exceeds the bound.")
    selected: list[Selected] = []
    seen: set[str] = set()
    for value in values:
        # Git's NUL path receipt uses forward slashes. Split literally to
        # disallow empty/current/parent components before any filesystem I/O.
        parts = tuple(value.split("/"))
        if (not 1 <= len(value.encode("utf-8", "strict")) <= MAX_PATH_BYTES
                or len(parts) > 64 or any(not safeio.allowed(part) for part in parts)):
            raise PackError("Unsafe selected relative path.")
        alias = unicodedata.normalize("NFC", unicodedata.normalize("NFC", value).casefold())
        if alias in seen:
            raise PackError("Duplicate or case/normalization-ambiguous selected path.")
        seen.add(alias)
        selected.append(Selected(value, parts))
    return mode, raw, tuple(selected)


def _root(value: str) -> Path:
    windows = os.name == "nt"
    # The shared lexical file policy is also useful for explicit roots; a
    # literal '.' is legitimate when the absolute working directory is safe.
    if value != ".":
        _lexical_path(value, windows=windows)
    root = safeio.validate_root(value)
    _lexical_path(root, windows=windows)
    if windows:
        _check_windows_drive(root)
    return root


def _read_selected(folder: Any, selected: Selected) -> Read:
    if not selected.parts[-1].endswith(".py"):
        return Read("unsupported_type")
    try:
        with ExitStack() as stack:
            current = folder
            for name in selected.parts[:-1]:
                current = stack.enter_context(current.child(name, current.stat(name)))
            name = selected.parts[-1]
            data = current.read(name, current.stat(name), MAX_BYTES)
            return Read("readable", data)
    except FileNotFoundError:
        return Read("not_observed")
    except (OSError, ValueError, OverflowError):
        # Same generic state for links, hardlinks, special/oversized files,
        # permissions or changes during read. Never fabricate empty evidence.
        return Read("unavailable")


def capture(before_root: str, after_root: str, files: Optional[Sequence[str]], paths0: Optional[str]) -> Captured:
    mode, receipt, selected = paths_selection(files, paths0)
    roots = (_root(before_root), _root(after_root))
    digest = hashlib.sha256()

    def frame(data: bytes) -> None:
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)

    def value(data: Any) -> None:
        frame(json.dumps(data, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode("ascii"))

    # Domain separation, budget and exact interpreter context. This is a
    # local replay consistency token, not a signed or shareable manifest.
    value([SCHEMA, MAX_PATHS, MAX_BYTES, MAX_DETAILS, list(CHECKS), list(sys.version_info[:3])])
    value(mode)
    frame(receipt)
    pairs = []
    with safeio.directory(roots[0]) as left, safeio.directory(roots[1]) as right:
        ident = [os.fstat(folder.fd) for folder in (left, right)]
        if os.path.samestat(ident[0], ident[1]):
            raise PackError("Choose two distinct selected roots.")
        for root, info in zip(roots, ident):
            value([str(root), info.st_dev, info.st_ino])
        for item in selected:
            value(item.path)
            a = _read_selected(left, item)
            b = _read_selected(right, item)
            for observation in (a, b):
                value(observation.status)
                if observation.data is not None:
                    frame(hashlib.sha256(observation.data).digest())
            pairs.append(Pair(a, b))
    return Captured(digest.hexdigest(), tuple(pairs))


def _pair_view(pair: Pair, slot: int) -> dict[str, Any]:
    a, b = pair.before, pair.after
    readable = a.data is not None and b.data is not None
    state = "readable_pair" if readable else ("unsupported_type" if a.status == b.status == "unsupported_type" else "unpaired")
    return {"file_slot": slot, "before_evidence": a.status, "after_evidence": b.status,
            "byte_equality": a.data == b.data if readable else None, "pair_status": state, "checks": []}


def _report(captured: Captured, run: bool, show_token: bool = False) -> dict[str, Any]:
    rows = [_pair_view(pair, i) for i, pair in enumerate(captured.pairs, 1)]
    counts = Counter({"selected_files": len(rows), "paired_readable_files": 0, "differing_byte_pairs": 0,
                      "unpaired_files": 0, "unsupported_files": 0, "invalid_source_pairs": 0,
                      "limited_review_pairs": 0, "reviewed_pairs": 0, "checks_observed_changes": 0,
                      "checks_limited_evidence": 0, "retained_changed_rows": 0, "omitted_changed_rows": 0})
    remaining = MAX_DETAILS
    for row, pair in zip(rows, captured.pairs):
        a, b = pair.before.data, pair.after.data
        if a is None or b is None:
            counts["unsupported_files" if row["pair_status"] == "unsupported_type" else "unpaired_files"] += 1
            continue
        counts["paired_readable_files"] += 1
        counts["differing_byte_pairs"] += a != b
        if not run:
            continue
        try:
            left, right = parse_source(a), parse_source(b)
        except (InputError, RecursionError, MemoryError, ValueError, OverflowError):
            row["pair_status"] = "invalid_source_pair"
            counts["invalid_source_pairs"] += 1
            continue
        limited = False
        for name, (title, collector, caveat) in CHECKS.items():
            try:
                result = compare(name, title, caveat, collector(left), collector(right), True)
            except (InputError, RecursionError, MemoryError, ValueError, OverflowError):
                row["checks"].append({"workflow": name, "status": "unsupported_evidence", "counts": None, "rows": [],
                                      "omitted_changed_rows": None, "limits": [caveat]})
                limited = True
                counts["checks_limited_evidence"] += 1
                continue
            # Grouped result keeps each existing engine's exact semantics and
            # line references. A shared report cap adds only explicit omissions.
            removed = max(0, len(result["rows"]) - remaining)
            if removed:
                result["rows"] = result["rows"][:remaining]
                result["omitted_changed_rows"] += removed
            remaining -= len(result["rows"])
            counts["retained_changed_rows"] += len(result["rows"])
            counts["omitted_changed_rows"] += result["omitted_changed_rows"]
            if result["status"] == "limited_evidence":
                limited = True
                counts["checks_limited_evidence"] += 1
            if any(result["counts"][field] for field in ("before_only", "after_only", "changed")):
                counts["checks_observed_changes"] += 1
            row["checks"].append(result)
        row["pair_status"] = "limited_evidence" if limited else "reviewed_supported_observations"
        counts["limited_review_pairs" if limited else "reviewed_pairs"] += 1
    incomplete = (counts["unpaired_files"] or counts["unsupported_files"] or not counts["paired_readable_files"]
                  or counts["invalid_source_pairs"] or counts["limited_review_pairs"])
    if not run:
        status = "plan_partial" if incomplete else "plan_readable_pairs"
    else:
        status = "needs_evidence" if incomplete else "changes_observed" if counts["checks_observed_changes"] else "observations_only"
    return {"schema": SCHEMA, "kind": "review" if run else "plan", "advisory_only": True,
            "scope_confirmed_by_caller": run, "scope_verified": False,
            "status": status, "counts": dict(counts), "file_rows": rows,
            "local_plan_sha256": captured.token if show_token and not run else None,
            "limits": LIMITS + ["Use plan --local-view for the local consistency token, then repeat the exact selection with run --confirm-plan SHA256 --confirm-scope. Keep the token private."]}


def plan(captured: Captured, local_view: bool = False) -> dict[str, Any]:
    return _report(captured, False, local_view)


def review(captured: Captured, confirm_plan: str, confirm_scope: bool) -> dict[str, Any]:
    if not confirm_scope:
        raise PackError("Explicit comparable scope confirmation is required.")
    if not re.fullmatch(r"[0-9a-f]{64}", confirm_plan) or not hmac.compare_digest(captured.token, confirm_plan):
        raise PackError("The selected plan does not match the reviewed bytes or scope selection.")
    return _report(captured, True)


def _render(report: dict[str, Any]) -> str:
    lines = ["Changed-source review pack (advisory only)", "Status: " + report["status"]]
    c = report["counts"]
    lines.append(f"Selected {c['selected_files']} file(s): {c['paired_readable_files']} readable pair(s), "
                 f"{c['differing_byte_pairs']} differing byte pair(s), {c['unpaired_files']} unpaired, {c['unsupported_files']} unsupported type(s).")
    if report["local_plan_sha256"] is not None:
        lines.append("Private plan SHA-256: " + report["local_plan_sha256"])
    if report["kind"] == "review":
        lines.append(f"{c['checks_observed_changes']} check(s) with selected changes, "
                     f"{c['checks_limited_evidence']} limited check(s), {c['invalid_source_pairs']} invalid source pair(s).")
    for row in report["file_rows"]:
        lines.append(f"File {row['file_slot']}: {row['pair_status']} (before {row['before_evidence']}, after {row['after_evidence']})")
        for check in row["checks"]:
            if check["counts"] is None:
                lines.append("  " + check["workflow"] + ": unsupported evidence")
                continue
            counts = check["counts"]
            lines.append(f"  {check['workflow']}: {check['status']}; changed {counts['changed']}, "
                         f"before-only {counts['before_only']}, after-only {counts['after_only']}")
            for detail in check["rows"][:3]:
                before = detail["before"]
                after = detail["after"]
                lines.append(f"    Slot {detail['slot']}, {detail['observation']}: before line "
                             f"{before['line'] if before else '-'}, after line {after['line'] if after else '-'}")
    if report["kind"] == "review":
        lines.append(f"Retained {c['retained_changed_rows']} changed detail row(s) in JSON; "
                     f"{c['omitted_changed_rows']} omitted by row limits. Text shows at most three per check.")
    lines.extend(report["limits"])
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = EvidenceArgumentParser(prog="python -m coverwhy_changed_source_pack", description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "run"):
        p = subs.add_parser(name)
        p.add_argument("before_root")
        p.add_argument("after_root")
        selection = p.add_mutually_exclusive_group(required=True)
        selection.add_argument("--file", action="append", help="Explicit relative POSIX path; repeat up to 16 times")
        selection.add_argument("--paths0", help="Saved strict UTF-8 NUL-delimited relative path receipt")
        p.add_argument("--json", action="store_true")
        if name == "plan":
            p.add_argument("--local-view", action="store_true", help="Display the private combined plan digest; no paths or individual hashes")
        else:
            p.add_argument("--confirm-plan", required=True)
            p.add_argument("--confirm-scope", action="store_true", required=True, help="Confirm same logical paths in the two selected comparable snapshots")
    args = parser.parse_args(argv)
    try:
        # Do not read any source if run authorization shape is missing/invalid.
        if args.command == "run" and not re.fullmatch(r"[0-9a-f]{64}", args.confirm_plan):
            raise PackError("Invalid plan token.")
        captured = capture(args.before_root, args.after_root, args.file, args.paths0)
        report = plan(captured, args.local_view) if args.command == "plan" else review(captured, args.confirm_plan, args.confirm_scope)
        result = json.dumps(report, indent=2, ensure_ascii=True, allow_nan=False) if args.json else _render(report)
        return emit_stdout(result)
    except (EvidenceIOError, PackError, OSError, UnicodeError, ValueError, OverflowError, RecursionError, MemoryError):
        return _failure()


def _failure() -> int:
    # No rejected token, path, type-specific parser message or source text.
    try:
        sys.stderr.write("Unable to review the selected source pack. Check local input bounds, path safety, comparable scope and the freshly reviewed plan token.\n")
        sys.stderr.flush()
    except (OSError, UnicodeError, ValueError):
        pass
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
