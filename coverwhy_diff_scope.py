"""Deterministic change-scope selection over validated Git patch entries.

No directory scan, path lookup, file opening, or shell glob expansion occurs here.
"""
from __future__ import annotations

from dataclasses import dataclass
import fnmatch
import hashlib
import re
from pathlib import Path
import time
from typing import Any, Optional, Sequence

from coverwhy_git_diff import GitDiffError, GitPatch, RenameGitPatch, MAX_PATCH_BYTES, MAX_SECONDS, _Git
from pydiff import DiffFile, parse_git_diff

MAX_ENTRIES = 20_000
MAX_PATTERN_COUNT = 64
MAX_PATTERN_BYTES = 256
MAX_PATH_BYTES = 4_096
_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")


class DiffScopeError(ValueError):
    """Invalid path scope or malformed patch; never silently select a subset."""


def _canonical(value: str, *, normalize_separators: bool, maximum: int) -> str:
    if not isinstance(value, str) or not value or not value.isprintable():
        raise DiffScopeError("Expected a printable canonical repository-relative path")
    try:
        size = len(value.encode("utf-8"))
    except UnicodeError:
        raise DiffScopeError("Path is not representable as UTF-8") from None
    if size > maximum:
        raise DiffScopeError("Scope path exceeds its byte bound")
    if normalize_separators:
        value = value.replace("\\", "/")
    if ("\\" in value or value.startswith("/") or re.match(r"^[A-Za-z]:", value)
            or any(part in ("", ".", "..") for part in value.split("/"))):
        raise DiffScopeError("Scope paths must be canonical, repository-relative POSIX paths")
    return value


def _patterns(values: Sequence[str]) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or not isinstance(values, (tuple, list)):
        raise DiffScopeError("Supply include/exclude patterns as explicit lists or tuples")
    if len(values) > MAX_PATTERN_COUNT:
        raise DiffScopeError("Too many path selection patterns")
    return tuple(_canonical(value, normalize_separators=False, maximum=MAX_PATTERN_BYTES) for value in values)


@dataclass(frozen=True)
class ScopeCounts:
    entries: int = 0
    candidate_added_lines: int = 0
    opaque_candidate_entries: int = 0
    deleted_entries: int = 0
    candidate_entries_without_additions: int = 0

    def as_dict(self) -> dict[str, int]:
        return dict(entries=self.entries, candidate_added_lines=self.candidate_added_lines,
                    opaque_candidate_entries=self.opaque_candidate_entries,
                    deleted_entries=self.deleted_entries,
                    candidate_entries_without_additions=self.candidate_entries_without_additions)


@dataclass(frozen=True)
class ScopeRow:
    path: str
    decision: str
    entry: DiffFile


def _counts(entries: Sequence[DiffFile]) -> ScopeCounts:
    added = opaque = deleted = no_additions = 0
    for entry in entries:
        # parse_git_diff validates non-overlapping hunk coordinates. Deletions
        # have no candidate lines, including binary deletions.
        amount = sum(len(hunk.added_lines) for hunk in entry.hunks)
        if entry.new_path is None:
            deleted += 1
        else:
            added += amount
            if entry.is_binary or entry.status == "copied":
                opaque += 1
            elif not amount:
                no_additions += 1
    return ScopeCounts(len(entries), added, opaque, deleted, no_additions)


@dataclass(frozen=True)
class DiffSelection:
    entries: tuple[DiffFile, ...]
    rows: tuple[ScopeRow, ...]
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    normalize_separators: bool
    patch_sha256: str

    @property
    def selected(self) -> ScopeCounts:
        return _counts(self.entries)

    @property
    def unfiltered(self) -> ScopeCounts:
        return _counts(tuple(row.entry for row in self.rows))

    def as_dict(self, *, include_paths: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "include": list(self.include), "exclude": list(self.exclude),
            "unfiltered": self.unfiltered.as_dict(), "selected": self.selected.as_dict(),
            "excluded_by_include": _counts(tuple(row.entry for row in self.rows
                                                 if row.decision == "not_included")).as_dict(),
            "excluded_by_exclude": _counts(tuple(row.entry for row in self.rows
                                                 if row.decision == "excluded")).as_dict(),
            "matching": "case-sensitive whole repository-relative path; exclude takes precedence",
            "scope_narrowed": len(self.entries) != len(self.rows),
        }
        if include_paths:
            result["paths"] = [dict(path=row.path, decision=row.decision) for row in self.rows]
        return result


def select_patch(patch_text: str, *, include: Sequence[str] = (), exclude: Sequence[str] = (),
                 normalize_separators: bool = False) -> DiffSelection:
    """Validate the full patch before selecting entries, even those excluded.

    Match destination for candidate paths (including renames/copies) and old
    path for a deletion. Same full-path fnmatchcase semantics as CoverWhy's
    existing exclusion option: '*' matches '/' as well; no basename fallback,
    glob expansion, regex input or implicit case folding.
    """
    if not isinstance(patch_text, str) or len(patch_text) > MAX_PATCH_BYTES:
        raise DiffScopeError("Invalid or oversized patch")
    try:
        raw = patch_text.encode("utf-8")
    except UnicodeError:
        raise DiffScopeError("Patch is not representable as UTF-8") from None
    if len(raw) > MAX_PATCH_BYTES:
        raise DiffScopeError("Patch exceeds its byte bound")
    if type(normalize_separators) is not bool:
        raise DiffScopeError("normalize_separators must be boolean")
    included = _patterns(include)
    excluded = _patterns(exclude)
    include_matchers = tuple(re.compile(fnmatch.translate(p)).match for p in included)
    exclude_matchers = tuple(re.compile(fnmatch.translate(p)).match for p in excluded)
    parsed = parse_git_diff(patch_text)
    if len(parsed) > MAX_ENTRIES:
        raise DiffScopeError("Patch contains too many entries")

    raw_spelling: dict[str, str] = {}
    destinations = set()

    def normalize(path: str) -> str:
        canonical = _canonical(path, normalize_separators=normalize_separators, maximum=MAX_PATH_BYTES)
        prior = raw_spelling.setdefault(canonical, path)
        if prior != path:
            raise DiffScopeError("Ambiguous path normalization collision")
        return canonical

    rows = []
    selected = []
    for entry in parsed:
        old = normalize(entry.old_path) if entry.old_path is not None else None
        new = normalize(entry.new_path) if entry.new_path is not None else None
        if new is not None:
            if new in destinations:
                raise DiffScopeError("Duplicate canonical patch destination")
            destinations.add(new)
        path = new if new is not None else old
        assert path is not None
        canonical_entry = entry._replace(old_path=old, new_path=new)
        if include_matchers and not any(match(path) for match in include_matchers):
            decision = "not_included"
        elif any(match(path) for match in exclude_matchers):
            decision = "excluded"
        else:
            decision = "selected"
            selected.append(canonical_entry)
        rows.append(ScopeRow(path, decision, canonical_entry))
    return DiffSelection(tuple(selected), tuple(rows), included, excluded,
                         normalize_separators, hashlib.sha256(raw).hexdigest())



# Native rename opt-in verifies whole regular text blobs, not just changed
# hunk coordinates. The aggregate cap prevents a large rename inventory from
# multiplying the bounded patch capture into unbounded source/object reads.
_MAX_RENAME_FILES = 256
_MAX_RENAME_BLOB = 8 * 1024 * 1024
_MAX_RENAME_TOTAL = 64 * 1024 * 1024


def verify_native_rename_sources(selection: DiffSelection, *, acquisition: GitPatch,
                                 repo_root: Path, source_root: Path) -> int:
    """Verify each selected native rename against immutable old/new Git blobs.

    The selected destination must be an explicit safely read regular UTF-8
    source file with exactly the pinned candidate blob bytes. An unchanged
    rename has identical object IDs; no missing hunk may conceal a change.
    No report-to-revision provenance is inferred. The patch is generated by
    native Git's explicit rename-only invocation, not a caller-supplied patch.
    """
    from coverwhy_evidence_io import read_selected_bytes
    if (not isinstance(acquisition, RenameGitPatch)
            or acquisition.mode not in ("committed", "merge-base")
            or not isinstance(acquisition.base_commit, str) or not _SHA.fullmatch(acquisition.base_commit)
            or not isinstance(acquisition.head_commit, str) or not _SHA.fullmatch(acquisition.head_commit)):
        raise DiffScopeError("Native rename source proof requires an immutable opt-in acquisition")
    current = select_patch(acquisition.text, include=selection.include, exclude=selection.exclude,
                           normalize_separators=selection.normalize_separators)
    if current != selection or selection.patch_sha256 != acquisition.sha256:
        raise DiffScopeError("Rename source scope does not match its acquired patch")
    renames = [entry for entry in selection.entries
               if entry.old_path is not None and entry.new_path is not None and entry.old_path != entry.new_path]
    if len(renames) > _MAX_RENAME_FILES:
        raise DiffScopeError("Too many selected native renames for bounded source proof")
    if not renames:
        return 0
    raw_entries = set(parse_git_diff(acquisition.text))
    git = _Git(repo_root, time.monotonic() + MAX_SECONDS)
    remaining = _MAX_RENAME_TOTAL

    def object_id(commit: str, path: str) -> Optional[str]:
        # Local literal tree/object lookups, no globs or revision syntax
        # supplied from the patch path.
        _, raw = git.run("ls-tree", "--full-tree", "-z", commit, "--", ":(literal)" + path,
                         reject_stderr=True)
        if not raw:
            return None
        meta, name = raw.split(b"\t", 1)
        mode, kind, oid = meta.split()
        if (name != path.encode("utf-8") + b"\0" or mode not in (b"100644", b"100755")
                or kind != b"blob" or not _SHA.fullmatch(oid.decode("ascii"))):
            raise DiffScopeError("Native rename requires exact regular Git blob identities")
        return oid.decode("ascii")

    def text_blob(oid: str) -> bytes:
        nonlocal remaining
        limit = min(remaining, _MAX_RENAME_BLOB)
        if limit <= 0:
            raise DiffScopeError("Native rename source proof exceeds its aggregate byte bound")
        _, raw = git.run("cat-file", "blob", oid, limit=limit, reject_stderr=True)
        remaining -= len(raw)
        if b"\0" in raw:
            raise DiffScopeError("Native rename source proof requires non-binary UTF-8 blobs")
        text = raw.decode("utf-8-sig")
        if "\r" in text.replace("\r\n", "\n"):
            raise DiffScopeError("Native rename source has unsupported line endings")
        return raw

    try:
        for entry in renames:
            old, new = entry.old_path, entry.new_path
            assert old is not None and new is not None
            if entry.status != "renamed" or entry.is_binary or entry not in raw_entries:
                raise DiffScopeError("Native rename source proof cannot accept binary, copied or normalized-alias paths")
            old_oid = object_id(acquisition.base_commit, old)
            new_oid = object_id(acquisition.head_commit, new)
            if (old_oid is None or new_oid is None or object_id(acquisition.head_commit, old) is not None
                    or object_id(acquisition.base_commit, new) is not None):
                raise DiffScopeError("Native rename must pair an actual removed and introduced regular Git path")
            if not entry.hunks and old_oid != new_oid:
                raise DiffScopeError("Native rename with omitted hunks has differing Git blob identities")
            old_bytes = text_blob(old_oid)
            head_bytes = old_bytes if new_oid == old_oid else text_blob(new_oid)
            # The safe reader checks unlinked regular file identity, lexical
            # path and stable file bytes. A stale checkout cannot verify a
            # rename, even when the selected patch has no changed hunks.
            if read_selected_bytes(source_root.joinpath(*new.split("/")), _MAX_RENAME_BLOB) != head_bytes:
                raise DiffScopeError("Native rename source does not match the exact candidate Git blob")
    except (GitDiffError, ValueError, OSError, UnicodeError) as exc:
        if isinstance(exc, DiffScopeError):
            raise
        raise DiffScopeError("Could not verify exact bounded native rename source") from None
    return len(renames)


def attach_scope_evidence(selection: DiffSelection, report: dict[str, Any]) -> dict[str, Any]:
    """Label an adapter result already evaluated on the selected entries.

    Adapters must consume selection.entries before computing detailed coverage.
    This helper never recomputes or removes ambiguous/missing observations and
    rejects a report evaluated on a different path scope.
    """
    if not isinstance(report, dict) or not isinstance(report.get("files"), list):
        raise DiffScopeError("Expected validated adapter file evidence")
    expected = [entry.new_path or entry.old_path for entry in selection.entries]
    rows = report["files"]
    if (len(rows) != len(expected)
            or any(not isinstance(row, dict) or row.get("path") != path
                   for row, path in zip(rows, expected))):
        raise DiffScopeError("Adapter file scope does not match selected patch entries")
    return {**report, "diff_scope": selection.as_dict()}


@dataclass(frozen=True)
class NoApplicableDecision:
    allowed: bool
    reason: str
    status: str = "inconclusive"


def _zero_integer(value: Any) -> bool:
    return type(value) is int and value == 0


def verified_no_applicable(selection: DiffSelection, *, acquisition: GitPatch,
                           evidence: dict[str, Any], allow: bool = False,
                           rename_sources_verified: Optional[int] = None) -> NoApplicableDecision:
    """Return an opt-in N/A policy outcome, never a passing coverage score.

    Inputs must come directly from the local Git acquisition and validated
    live report adapter in this process, not a serialized claim supplied by a
    caller. The exact patch digest and reconstructed selection are checked.
    No-applicable is deliberately narrower than 'no coverage information':
    only an immutable captured patch whose selected entries have no candidate
    additions/opaque changes (or only regular Python source-bound plain non-code
    additions), and whose candidate report adapter returned a zero-line
    inventory without integrity warnings qualifies.
    """
    if type(allow) is not bool:
        raise DiffScopeError("allow must be boolean")
    if not allow:
        return NoApplicableDecision(False, "no-applicable waiver was not explicitly requested")
    if (not isinstance(acquisition, GitPatch) or acquisition.mode not in ("committed", "merge-base")
            or not isinstance(acquisition.base_commit, str) or not isinstance(acquisition.head_commit, str)
            or not _SHA.fullmatch(acquisition.base_commit) or not _SHA.fullmatch(acquisition.head_commit)
            or acquisition.untracked_paths_omitted):
        return NoApplicableDecision(False, "no immutable local Git patch scope")
    current = select_patch(acquisition.text, include=selection.include, exclude=selection.exclude,
                           normalize_separators=selection.normalize_separators)
    if current != selection or current.patch_sha256 != acquisition.sha256:
        return NoApplicableDecision(False, "patch scope does not match its acquired bytes")
    if selection.rows and not selection.entries:
        return NoApplicableDecision(False, "all patch entries were filtered out")
    counts = selection.selected
    moved = sum(e.old_path is not None and e.new_path is not None and e.old_path != e.new_path
                for e in selection.entries)
    if isinstance(acquisition, RenameGitPatch) and moved and (
            type(rename_sources_verified) is not int or rename_sources_verified != moved):
        return NoApplicableDecision(False, "native rename source proof missing or incomplete")
    if not isinstance(evidence, dict):
        return NoApplicableDecision(False, "invalid report adapter")
    python_count = evidence.get("counts", {}).get("non_code", 0) if isinstance(evidence.get("counts"), dict) else 0
    proved_comments = (counts.candidate_added_lines > 0
                       and evidence.get("format") == "coverage-py"
                       and type(python_count) is int and python_count == counts.candidate_added_lines
                       and evidence.get("immutable_source_non_code_verified") is True
                       and evidence.get("source_verified") is True)
    if (counts.candidate_added_lines and not proved_comments) or counts.opaque_candidate_entries:
        return NoApplicableDecision(False, "selected patch has candidate changes or opaque identity")
    if not isinstance(evidence, dict) or evidence.get("status") != "no_measured_changed_lines":
        return NoApplicableDecision(False, "report adapter could not establish a zero-line inventory")
    actual = evidence.get("counts")
    required = {"covered", "uncovered", "unmeasured", "unknown", "opaque_files"}
    if not isinstance(actual, dict):
        return NoApplicableDecision(False, "invalid changed-line evidence")
    expected = required | ({"non_code"} if evidence.get("format") == "coverage-py" and "non_code" in actual else set())
    if (set(actual) != expected or not all(_zero_integer(actual[k]) for k in required)
            or ("non_code" in actual and (type(python_count) is not int or python_count < 0
                                        or python_count != counts.candidate_added_lines))):
        return NoApplicableDecision(False, "report adapter contains nonzero or invalid changed-line evidence")
    if (not _zero_integer(evidence.get("report_note_count"))
            or not _zero_integer(evidence.get("report_incomplete_count"))
            or evidence.get("coverage_percent", "missing") is not None):
        return NoApplicableDecision(False, "report integrity is incomplete or unverified")
    files = evidence.get("files")
    expected_paths = [entry.new_path or entry.old_path for entry in selection.entries]
    if not isinstance(files, list) or len(files) != len(expected_paths):
        return NoApplicableDecision(False, "report adapter scope differs from selected patch")
    for path, entry, row in zip(expected_paths, selection.entries, files):
        added = sorted(number for hunk in entry.hunks for number, _ in hunk.added_lines)
        if (not isinstance(row, dict) or row.get("path") != path
                or row.get("status") != ("observed" if added else "no_changed_lines")
                or row.get("reason", "missing") is not None
                or any(row.get(key) != [] for key in ("covered", "uncovered", "unmeasured", "unknown"))
                or row.get("non_code", []) != added):
            return NoApplicableDecision(False, "report adapter contains ambiguous or unmatched file evidence")
    reason = ("immutable selected patch contains only source-proved plain Python non-code additions; no coverage score produced"
              if proved_comments else "immutable selected patch contains no candidate additions; no coverage score produced")
    return NoApplicableDecision(True, reason, "not_applicable")
