"""Inspect regular-file-only uncompressed OCI tar changesets without extraction."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path
from typing import Any

from coverwhy_evidence_io import read_selected_bytes

from .common import EvidenceError, Report, relative_name

MAX_LAYER_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_LAYERS = 16
MAX_MEMBERS = 5000
MAX_WORK = 250_000


def _path(name: str, directory: bool = False) -> str:
    if name.startswith("/"):
        raise EvidenceError("absolute layer path")
    name = name.removeprefix("./")
    if directory:
        name = name.rstrip("/")
    if name in ("", ".") and directory:
        return ""
    normalized = relative_name(name)
    if len(normalized.split("/")) > 64:
        raise EvidenceError("layer path depth")
    return normalized


def parse(raw: bytes) -> tuple[dict[str, bool], list[tuple[str, bool]]]:
    if (
        len(raw) > MAX_LAYER_BYTES
        or len(raw) % 512
        or len(raw) < 1024
        or raw[-1024:] != b"\0" * 1024
    ):
        raise EvidenceError("incomplete uncompressed tar")
    entries: dict[str, bool] = {}
    markers: list[tuple[str, bool]] = []
    seen: set[str] = set()
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
            for member in archive:
                if (
                    len(seen) >= MAX_MEMBERS
                    or member.pax_headers
                    or member.sparse is not None
                    or member.offset_data - member.offset != 512
                ):
                    raise EvidenceError("unsupported layer tar extension/member bound")
                if member.type not in (
                    tarfile.REGTYPE,
                    tarfile.AREGTYPE,
                    tarfile.DIRTYPE,
                ):
                    raise EvidenceError("unsupported nonregular tar entry")
                if (
                    member.size < 0
                    or (member.isdir() and member.size != 0)
                    or member.offset_data + member.size > len(raw) - 1024
                ):
                    raise EvidenceError("invalid member extent")
                # tarfile removes trailing slash from directory names; a
                # raw absolute root "/" can otherwise become an empty name.
                if raw[member.offset + 257 : member.offset + 265] != b"ustar\0" + b"00":
                    raise EvidenceError("unsupported tar header dialect")
                header_name = raw[member.offset : member.offset + 100].split(b"\0", 1)[
                    0
                ]
                header_prefix = raw[member.offset + 345 : member.offset + 500].split(
                    b"\0", 1
                )[0]
                if (
                    not header_name
                    or header_name.startswith(b"/")
                    or header_prefix.startswith(b"/")
                ):
                    raise EvidenceError("invalid raw tar path")
                path = _path(member.name, member.isdir())
                if path in seen:
                    raise EvidenceError("duplicate layer path")
                seen.add(path)
                if not path:
                    continue
                base = path.rsplit("/", 1)[-1]
                parents = path.rsplit("/", 1)[0] if "/" in path else ""
                if any(part.startswith(".wh.") for part in path.split("/")[:-1]):
                    raise EvidenceError("whiteout segment in parent path")
                if base.startswith(".wh."):
                    if not member.isreg() or member.size != 0:
                        raise EvidenceError("invalid whiteout marker")
                    if base == ".wh..wh..opq":
                        markers.append((parents, True))
                    else:
                        target = base[4:]
                        if not target or target.startswith(".wh."):
                            raise EvidenceError("invalid whiteout basename")
                        target = _path((parents + "/" if parents else "") + target)
                        markers.append((target, False))
                else:
                    entries[path] = member.isdir()
            # The parsed end offset must be followed by actual two-block
            # terminator and only padding, not a hidden second tar stream.
            if len(raw) - archive.offset < 1024 or any(raw[archive.offset :]):
                raise EvidenceError("unexpected appended or truncated tar data")
    except (tarfile.TarError, OSError, OverflowError) as exc:
        raise EvidenceError("unsupported tar layer") from exc
    return entries, markers


def _ancestors(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def stack(paths: list[Path], r: Report, side: int) -> tuple[set[str], set[str]]:
    if not paths or len(paths) > MAX_LAYERS:
        raise EvidenceError("select bounded ordered layer stack")
    state: dict[str, bool] = {}
    masked: set[str] = set()
    work = total = 0
    for slot, path in enumerate(paths, 1):
        if total >= MAX_TOTAL_BYTES:
            raise EvidenceError("aggregate layer byte limit")
        raw = read_selected_bytes(path, min(MAX_LAYER_BYTES, MAX_TOTAL_BYTES - total))
        total += len(raw)
        entries, markers = parse(raw)
        work += len(state) * len(markers) + len(entries)
        if work > MAX_WORK:
            raise EvidenceError("layer overlay work limit")
        # A whiteout itself is stored inside a directory. Do not treat
        # malformed layers with a regular-file ancestor as real deletions.
        for target, opaque in markers:
            containing = (
                target if opaque else target.rsplit("/", 1)[0] if "/" in target else ""
            )
            if containing:
                for parent in [*_ancestors(containing), containing]:
                    if (parent in state and not state[parent]) or (
                        parent in entries and not entries[parent]
                    ):
                        raise EvidenceError("whiteout parent is not a directory")
        masked_now: set[str] = set()
        for target, opaque in markers:
            removed = [
                key
                for key in state
                if (not opaque and key == target)
                or (not target or key.startswith(target + "/"))
            ]
            masked_now.update(removed)
            if removed:
                r.add("whiteout_masks_observed_lower_layer_paths", side, slot)
            else:
                r.add(
                    "whiteout_target_not_present_in_supplied_lower_layers",
                    side,
                    slot,
                    uncertain=True,
                )
        for key in masked_now:
            if not state[key]:
                masked.add(key)
            del state[key]
        # Apply after all whiteouts so same-layer additions remain visible.
        for key, is_dir in sorted(
            entries.items(), key=lambda item: (item[0].count("/"), item[0])
        ):
            if key in state and state[key] != is_dir:
                raise EvidenceError(
                    "unsupported path-type replacement without whiteout"
                )
            for parent in _ancestors(key):
                if parent in state and not state[parent]:
                    raise EvidenceError("file used as directory parent")
                state.setdefault(parent, True)
            state[key] = is_dir
            if len(state) > MAX_MEMBERS or len(masked) > MAX_MEMBERS * MAX_LAYERS:
                raise EvidenceError("overlay path bound")
    return {key for key, is_dir in state.items() if not is_dir}, masked


def analyze(
    current: list[Path], before: list[Path], required: list[str], same_scope: bool
) -> dict[str, Any]:
    r = Report("oci-overlay")
    new, masked = stack(current, r, 2)
    old = None
    if before:
        old, _ = stack(before, r, 1)
    names = [relative_name(value) for value in required]
    if len(names) > MAX_MEMBERS or len(set(names)) != len(names):
        raise EvidenceError("ambiguous required file queries")
    for slot, name in enumerate(names, 1):
        if name not in new:
            r.add(
                "required_file_not_visible_in_selected_layer_stack",
                slot,
                uncertain=not same_scope,
            )
            if name in masked:
                r.add("required_file_masked_by_recorded_selected_whiteout", slot)
    if old is not None:
        if not same_scope:
            r.add("layer_stack_comparison_scope_unattested", 1, 2, uncertain=True)
        else:
            if old - new:
                r.add(
                    "prior_visible_regular_file_paths_not_present_in_candidate_stack",
                    1,
                    2,
                )
            if new - old:
                r.add("candidate_stack_visible_regular_file_paths_newly_observed", 1, 2)
    return {
        **r.result(),
        "candidate_visible_regular_files": len(new),
        "before_visible_regular_files": len(old) if old is not None else None,
        "candidate_observed_masked_regular_files": len(masked),
        "scope_attested_by_caller": same_scope,
        "tar_extracted_or_container_executed": False,
    }
