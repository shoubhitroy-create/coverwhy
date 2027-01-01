"""Advisory changed-line evidence for LCOV and Cobertura candidate reports.

Only the line identities actually present in a saved report can be classified.
This module neither runs tests nor infers which other lines are executable.
"""
from __future__ import annotations

import ast
from bisect import bisect_left, bisect_right
import io
from pathlib import Path
import re
import tokenize
import warnings
from typing import Any, Callable, Optional, TypeVar

from coverwhy import MAX_REPORT_BYTES, Profile
from coverwhy_evidence_io import EvidenceIOError, read_selected_bytes
from lcov import parse_lcov_lines
from cobertura import parse_cobertura_lines
from pydiff import DiffFile, parse_git_diff

_MAX_SOURCE_BYTES = 8 * 1024 * 1024
_LineValue = TypeVar("_LineValue")


def _path(value: str, separators: bool, *, allow_root: bool = False) -> str:
    if not isinstance(value, str) or not value or not value.isprintable():
        raise ValueError("invalid report/diff path")
    if separators:
        value = value.replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    if allow_root:
        value = value.rstrip("/") or "/"
    parts = value[1:].split("/") if value.startswith("/") else value.split("/")
    if value == "/" and allow_root:
        return value
    if not value or any(part in ("", ".", "..") for part in parts):
        raise ValueError("noncanonical report/diff path")
    return value


def _absolute(value: str) -> bool:
    return value.startswith("/") or (len(value) >= 2 and value[0].isalpha() and value[1] == ":")


def _relative(value: str) -> str:
    if _absolute(value) or ("\\" in value):
        raise ValueError("diff target must be a canonical relative path; explicitly normalize separators if needed")
    return value


def _report_paths(lines: dict[str, dict[int, _LineValue]], uncertain: frozenset[str],
                  report_root: Optional[str], separators: bool) -> tuple[dict[str, dict[int, _LineValue]], set[str]]:
    root = _path(report_root, separators, allow_root=True) if report_root is not None else None
    result: dict[str, dict[int, _LineValue]] = {}
    ambiguous = set()
    for raw, items in lines.items():
        key = _path(raw, separators)
        if root is not None:
            prefix = root if root == "/" else root + "/"
            if not key.startswith(prefix):
                continue  # Outside the explicitly mapped report root; never infer an alias.
            key = key[len(prefix):]
        if not key or _absolute(key) or "\\" in key:
            continue  # Absolute paths require an explicit root mapping.
        if key in result:
            raise ValueError("report path normalization collision")
        result[key] = items
        if raw in uncertain:
            ambiguous.add(key)
    return result, ambiguous


def _checked_source_bytes(root: Path, path: str, entry: DiffFile,
                          known: dict[int, bool]) -> Optional[tuple[bytes, str]]:
    """Validate literal Git hunk coordinates against a bounded local source file."""
    # Keep the explicit source root lexical. The shared anchored reader
    # rejects linked roots/parents, hardlinks, reparse points, private paths
    # and unstable file identity before accepting any source bytes.
    target = root.joinpath(*path.split("/"))
    try:
        raw = read_selected_bytes(target, _MAX_SOURCE_BYTES)
        if b"\x00" in raw:
            return None
        # Git preserves a first-line BOM. Compare it literally before
        # stripping it for Python tokenization and source display.
        text = raw.decode("utf-8").replace("\r\n", "\n")
    except (EvidenceIOError, UnicodeError):
        return None
    if "\r" in text:
        return None  # Git and producer line numbering can disagree for bare CR.
    source = text.split("\n")
    if source[-1] == "":
        source.pop()
    for hunk in entry.hunks:
        for number, content in list(hunk.added_lines) + [(new, content) for _, new, content in hunk.context_lines]:
            if number > len(source) or source[number - 1] != content:
                raise ValueError("source does not match candidate Git hunk coordinates")
    if known and max(known) > len(source):
        raise ValueError("reported line numbers exceed supplied candidate source")
    return raw, text.removeprefix("\ufeff")


def _checked_source(root: Path, path: str, entry: DiffFile, known: dict[int, bool]) -> bool:
    return _checked_source_bytes(root, path, entry, known) is not None


def _plain_python_non_code(raw: bytes, text: str, added: list[int]) -> set[int]:
    """Prove only plain physical comment/blank lines outside logical statements.

    Tokenization rejects literals and continuation context; the AST must parse
    the whole file, not just the hunk. Non-UTF8 declarations, encoding cookies
    and a first-line shebang conservatively stay outside the proof.
    """
    # AST materialization can be disproportionately expensive on very large
    # inputs. Leave those files unresolved instead of increasing gate risk.
    if len(raw) > 512 * 1024:
        return set()
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
        if encoding not in ("utf-8", "utf-8-sig"):
            return set()
        tree = ast.parse(text)
        # Validate compile-time constraints (e.g. return outside a function)
        # without executing source or emitting source-dependent warnings.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            compile(tree, "<coverwhy-source>", "exec", dont_inherit=True)
        physical = text.split("\n")
        candidates = {number for number in added
                      if number <= len(physical) and
                      (not physical[number - 1].strip() or physical[number - 1].lstrip(" \t").startswith("#"))}
        candidates.difference_update(number for number in (1, 2) if number <= len(physical)
                                     and re.search(r"coding[:=]", physical[number - 1]))
        if physical and physical[0].startswith("#!"):
            candidates.discard(1)
        # Logical lines include intervening comments/whitespace inside a
        # parenthesized expression, multiline string, or escaped continuation.
        # Avoid materializing arbitrary token spans; intersect only additions.
        relevant = sorted(candidates)
        if not relevant:
            return set()
        start: Optional[int] = None
        ignored = {tokenize.ENCODING, tokenize.NL, tokenize.INDENT,
                   tokenize.DEDENT, tokenize.COMMENT, tokenize.ENDMARKER}
        for item in tokenize.generate_tokens(io.StringIO(text).readline):
            if item.type == tokenize.ERRORTOKEN:
                return set()
            if item.type == tokenize.NEWLINE:
                if start is not None:
                    candidates.difference_update(relevant[bisect_left(relevant, start):bisect_right(relevant, item.end[0])])
                start = None
            elif item.type not in ignored and start is None:
                start = item.start[0]
        if start is not None:
            return set()  # incomplete logical line
        return candidates
    except (SyntaxError, ValueError, UnicodeError, tokenize.TokenError, RecursionError, MemoryError):
        return set()


def compare_changed_lines(data: str | bytes, fmt: str, diff_text: str, *,
                          source_root: Optional[Path] = None,
                          report_root: Optional[str] = None,
                          normalize_separators: bool = False,
                          diff_include: Optional[tuple[str, ...]] = None,
                          diff_exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    """Classify candidate added/modified hunk lines; return the measured subset.

    A status of complete only means every changed textual line had an explicit
    measurement and the supplied candidate source matched. It is not proof of
    report provenance, branch coverage, or test completeness.
    """
    if type(normalize_separators) is not bool:
        raise ValueError("normalize_separators must be boolean")
    if fmt == "lcov":
        if isinstance(data, bytes):
            data = data.decode("utf-8-sig")
        profile, raw_lines, ambiguous = parse_lcov_lines(data)
    elif fmt == "cobertura":
        if isinstance(data, str):
            data = data.encode("utf-8")
        profile, raw_lines, ambiguous = parse_cobertura_lines(data)
    else:
        raise ValueError("changed-line evidence supports only LCOV and Cobertura line metrics")
    return _compare_profile(profile, raw_lines, ambiguous, fmt, diff_text, source_root=source_root,
                            report_root=report_root, normalize_separators=normalize_separators,
                            diff_include=diff_include, diff_exclude=diff_exclude)


def _compare_profile(profile: Profile, raw_lines: dict[str, dict[int, bool]],
                     ambiguous: frozenset[str], fmt: str, diff_text: str, *,
                     source_root: Optional[Path], report_root: Optional[str],
                     normalize_separators: bool, diff_include: Optional[tuple[str, ...]] = None,
                     diff_exclude: tuple[str, ...] = (),
                     python_excluded: Optional[dict[str, dict[int, bool]]] = None,
                     immutable_source_check: Optional[Callable[[str, bytes], bool]] = None) -> dict[str, Any]:
    """Shared validated adapter contract; no format-specific metric inference."""
    if not isinstance(diff_text, str) or len(diff_text) > MAX_REPORT_BYTES or len(diff_text.encode("utf-8")) > MAX_REPORT_BYTES:
        raise ValueError("invalid or oversized Git diff")
    if diff_include is not None or diff_exclude:
        from coverwhy_diff_scope import select_patch
        diff = list(select_patch(diff_text, include=diff_include or (), exclude=diff_exclude,
                                 normalize_separators=normalize_separators).entries)
    else:
        diff = parse_git_diff(diff_text)
    # Report-derived missing line identities and ambiguous multi-root aliases
    # must never be presented as exact hit evidence.
    uncertain = frozenset(ambiguous | {path for path, _ in profile.incomplete})
    lines, withheld = _report_paths(raw_lines, uncertain, report_root, normalize_separators)
    counts = dict(covered=0, uncovered=0, unmeasured=0, unknown=0, opaque_files=0)
    python_proof = fmt == "coverage-py" and python_excluded is not None
    excluded_paths: dict[str, dict[int, bool]] = {}
    if python_proof and python_excluded is not None:
        excluded_paths, _ = _report_paths(python_excluded, uncertain, report_root, normalize_separators)
        counts["non_code"] = 0
    immutable_proved = immutable_source_check is not None
    rows = []
    seen_targets = set()
    source_verified = source_root is not None
    for entry in diff:
        raw_path = entry.new_path if entry.new_path is not None else entry.old_path
        assert raw_path is not None
        path = _relative(_path(raw_path, normalize_separators))
        if entry.new_path is not None:
            if path in seen_targets:
                raise ValueError("duplicate normalized diff target")
            seen_targets.add(path)
        added = sorted({number for hunk in entry.hunks for number, _ in hunk.added_lines})
        row: dict[str, Any] = dict(path=path, status="no_changed_lines", covered=[], uncovered=[],
                                   unmeasured=[], unknown=[], reason=None)
        if python_proof:
            row["non_code"] = []
        if entry.new_path is None:
            pass  # Deleted lines have no candidate measurement.
        elif entry.is_binary or entry.status == "copied":
            row.update(status="opaque", unknown=added, reason="binary or copy has no complete candidate identity evidence")
            counts["opaque_files"] += 1
            counts["unknown"] += len(added)
            source_verified = False
        elif added:
            known = lines.get(path)
            excluded = excluded_paths.get(path, {})
            source = (_checked_source_bytes(Path(source_root), path, entry, {**(known or {}), **excluded})
                      if source_root is not None else None)
            if source is None:
                source_verified = False
            if known is None or path in withheld:
                row.update(status="unknown", unknown=added,
                           reason="ambiguous or incomplete report identity" if path in withheld else "no exact report path")
            else:
                row.update(status="observed",
                           covered=[line for line in added if known.get(line) is True],
                           uncovered=[line for line in added if known.get(line) is False],
                           unmeasured=[line for line in added if line not in known])
                if (python_proof and source is not None and Path(path).suffix.lower() in (".py", ".pyw")
                        and not profile.notes and not profile.incomplete):
                    raw, text = source
                    proven = _plain_python_non_code(raw, text, added)
                    if proven.intersection(known):
                        raise ValueError("candidate coverage measures a source-proved plain Python non-code line")
                    if immutable_source_check is not None and proven and not immutable_source_check(path, raw):
                        immutable_proved = False
                        proven.clear()
                    # Explicit producer exclusions are never converted into
                    # a source waiver, even if the text is comment-like.
                    plain = proven.difference(excluded)
                    row["non_code"] = sorted(plain)
                    row["unmeasured"] = [line for line in row["unmeasured"] if line not in plain]
                    counts["non_code"] += len(row["non_code"])
            for category in ("covered", "uncovered", "unmeasured", "unknown"):
                counts[category] += len(row[category])
        rows.append(row)
    measured = counts["covered"] + counts["uncovered"]
    if counts["unknown"] or counts["unmeasured"] or counts["opaque_files"] or profile.notes or profile.incomplete:
        status = "inconclusive"
    elif not measured:
        status = "no_measured_changed_lines"
    elif not source_verified:
        status = "inconclusive"
    else:
        status = "complete"
    result: dict[str, Any] = dict(format=fmt, status=status, counts=counts, files=rows,
                coverage_percent=f"{100 * counts['covered'] / measured:.2f}" if measured else None,
                source_verified=source_verified, report_note_count=len(profile.notes),
                report_incomplete_count=len(profile.incomplete),
                limits=["Only measured candidate lines contribute to the observed percentage.",
                        "Unmeasured lines are not inferred to be executable or non-executable.",
                        "Matching source text is not proof of coverage-report provenance.",
                        "No branch, function, statement, or runtime coverage equivalence is asserted."])
    if python_proof:
        result["immutable_source_non_code_verified"] = bool(immutable_proved and counts["non_code"] > 0)
        result["limits"].append("Plain Python non-code additions require whole-file AST/token evidence; explicit producer exclusions and other unmeasured text remain unresolved.")
    return result


# The paired review deliberately has its own evidence contract. Candidate-only
# changed-line coverage cannot tell whether an existing line lost coverage.
_MAX_INDIRECT_PATHS = 256
_MAX_INDIRECT_LINES = 250_000
_MAX_INDIRECT_SOURCE_TOTAL = 32 * 1024 * 1024
_MAX_INDIRECT_SOURCE_LINES = 500_000


def compare_indirect_coverage(base_data: bytes, head_data: bytes, fmt: str, *,
                              acquisition, repo_root: Path,
                              base_report_root: Optional[str] = None,
                              head_report_root: Optional[str] = None,
                              normalize_separators: bool = False) -> dict[str, Any]:
    """Review surviving measured identities against immutable local Git blobs.

    No source text is returned: the two saved reports are caller-supplied and
    neither their producing commits nor the completeness of unreported files
    is independently attested. The strict result covers only the union of the
    explicitly reported line identities, never unobserved repository coverage.
    """
    import time
    from coverwhy_git_diff import GitPatch, RenameGitPatch, _Git, _SHA, MAX_SECONDS, acquire_git_diff
    from pydiff import _LineMapper, _validate_hunks_and_build_mapper, _prevalidate_source_path

    if (not isinstance(acquisition, GitPatch) or isinstance(acquisition, RenameGitPatch)
            or acquisition.mode not in ("committed", "merge-base")
            or acquisition.untracked_paths_omitted
            or not isinstance(acquisition.base_commit, str) or not _SHA.fullmatch(acquisition.base_commit)
            or not isinstance(acquisition.head_commit, str) or not _SHA.fullmatch(acquisition.head_commit)):
        raise ValueError("indirect coverage requires immutable native Git scope without rename detection")
    # Reacquire against the already resolved immutable endpoints. This also
    # prevents a hand-crafted or substituted GitPatch object from concealing
    # real changed lines when this helper is called outside the CLI.
    exact = acquire_git_diff(repo_root, mode="committed", base=acquisition.base_commit,
                             head=acquisition.head_commit)
    if exact.sha256 != acquisition.sha256 or exact.text != acquisition.text:
        raise ValueError("indirect coverage patch does not match immutable Git endpoints")

    def parse(data):
        checksums = {}
        if fmt == "lcov":
            profile, lines, ambiguous = parse_lcov_lines(data.decode("utf-8-sig"), line_checksums=checksums)
            roots = ()
        elif fmt == "cobertura":
            from cobertura import parse_cobertura_line_evidence
            profile, lines, ambiguous, roots = parse_cobertura_line_evidence(data)
        else:
            raise ValueError("indirect coverage supports only explicit LCOV and Cobertura reports")
        return profile, lines, ambiguous, roots, checksums

    bp, raw_b, ambiguous_b, roots_b, checksums_b = parse(base_data)
    hp, raw_h, ambiguous_h, roots_h, checksums_h = parse(head_data)
    if sum(len(lines) for lines in raw_b.values()) + sum(len(lines) for lines in raw_h.values()) > _MAX_INDIRECT_LINES:
        raise ValueError("indirect coverage exceeds its measured line bound")
    if len(raw_b) + len(raw_h) > 2 * _MAX_INDIRECT_PATHS:
        raise ValueError("indirect coverage exceeds its report path bound")

    def mapped_report(lines, ambiguous, roots, prefix, checksums):
        # Source roots are producer path evidence, not trusted filesystem paths.
        # Only lexically combine each declaration with relative class filenames.
        # An absolute source root may be anchored to the selected repository
        # root exactly, or to the explicit per-report checkout prefix. Distinct
        # potential targets remain unresolved; never choose by suffix/existence.
        result, withheld, mapping = {}, set(), {}
        local_prefix = Path(repo_root).resolve().as_posix()
        for raw, items in lines.items():
            filename = _path(raw, normalize_separators)
            candidates = set()
            for root in roots or ("",):
                selected = filename
                anchor = prefix
                root_form = root.replace("\\", "/") if normalize_separators else root
                if not _absolute(filename) and root_form not in ("", ".", "./"):
                    root_path = _path(root, normalize_separators, allow_root=True)
                    selected = root_path.rstrip("/") + "/" + filename
                    if anchor is None and _absolute(root_path):
                        anchor = local_prefix
                one, _ = _report_paths({selected: items}, frozenset(), anchor, normalize_separators)
                candidates.update(one if one else (None,))
            if len(candidates) != 1 or None in candidates:
                continue
            key = next(iter(candidates))
            if key in result:
                raise ValueError("report path normalization collision")
            result[key] = items
            mapping[raw] = key
            if raw in ambiguous:
                withheld.add(key)
        mapped_checksums = {(mapping[path], number): value for (path, number), value in checksums.items()
                            if path in mapping}
        return result, withheld, mapped_checksums

    b, withheld_b, b_checksums = mapped_report(raw_b, ambiguous_b | {p for p, _ in bp.incomplete},
                                              roots_b, base_report_root, checksums_b)
    h, withheld_h, h_checksums = mapped_report(raw_h, ambiguous_h | {p for p, _ in hp.incomplete},
                                              roots_h, head_report_root, checksums_h)
    paths = sorted(b.keys() | h.keys())
    if len(paths) > _MAX_INDIRECT_PATHS:
        raise ValueError("indirect coverage exceeds its report path bound")
    unmapped = len(raw_b) - len(b) + len(raw_h) - len(h)
    # Reject any lossy parser alteration. Producer warnings can be legitimate,
    # but no such report certifies the strict absence of indirect loss.
    report_uncertain = bool(bp.notes or hp.notes or bp.incomplete or hp.incomplete
                            or ambiguous_b or ambiguous_h or unmapped
                            or set(bp.files) != set(raw_b) or set(hp.files) != set(raw_h)
                            or any(bp.files.get(p) != (sum(bool(v) for v in data.values()), len(data))
                                   for p, data in raw_b.items())
                            or any(hp.files.get(p) != (sum(bool(v) for v in data.values()), len(data))
                                   for p, data in raw_h.items()))
    entries = {}
    for diff_entry in parse_git_diff(acquisition.text):
        path = diff_entry.new_path if diff_entry.new_path is not None else diff_entry.old_path
        assert path is not None
        if diff_entry.old_path is not None and diff_entry.new_path is not None and diff_entry.old_path != diff_entry.new_path:
            raise ValueError("indirect coverage does not infer rename or copy identities")
        if path in entries:
            raise ValueError("duplicate native Git diff path")
        entries[path] = diff_entry

    # Literal tree queries use only validated report paths. The local Git
    # helper disables lazy network fetches and ambient external Git commands.
    git = _Git(Path(repo_root).resolve(strict=True), time.monotonic() + MAX_SECONDS)
    for path in paths:
        _relative(_path(path, False))
        _prevalidate_source_path(Path(repo_root), Path(path))

    def tree(commit):
        if not paths:
            return {}
        _, raw = git.run("ls-tree", "--full-tree", "-z", commit, "--", *[":(literal)" + p for p in paths],
                         reject_stderr=True)
        if raw and not raw.endswith(b"\0"):
            raise ValueError("incomplete native Git tree evidence")
        result = {}
        for record in raw.split(b"\0")[:-1]:
            meta, name = record.split(b"\t", 1)
            mode, kind, oid = meta.split()
            path = name.decode("utf-8")
            if path not in paths or path in result or not _SHA.fullmatch(oid.decode("ascii")):
                raise ValueError("unexpected native Git tree identity")
            # Non-regular tree entries (symlinks/gitlinks/directories) are
            # retained as unknown, not mistaken for absent source files.
            result[path] = oid.decode("ascii") if mode in (b"100644", b"100755") and kind == b"blob" else None
        return result

    bt, ht = tree(acquisition.base_commit), tree(acquisition.head_commit)
    # No-rename mode expands renames into deletion + introduction. If at
    # least one such endpoint is reported and the opposite kind exists,
    # avoid certifying a complete existing-line result: a moved identity
    # might have lost coverage (including a missing destination report).
    any_added = any(entry.old_path is None for entry in entries.values())
    any_deleted = any(entry.new_path is None for entry in entries.values())
    cross_path_uncertain = bool((any_added and any(p in bt and p not in ht for p in b))
                                or (any_deleted and any(p in ht and p not in bt for p in h)))
    cache: dict[str, Optional[list[str]]] = {}
    remaining = _MAX_INDIRECT_SOURCE_TOTAL
    remaining_lines = _MAX_INDIRECT_SOURCE_LINES

    def lines_for(oid: str) -> Optional[list[str]]:
        nonlocal remaining, remaining_lines
        if oid not in cache:
            if remaining <= 0:
                raise ValueError("indirect coverage exceeds its total source byte bound")
            _, raw = git.run("cat-file", "blob", oid, limit=min(remaining, _MAX_SOURCE_BYTES), reject_stderr=True)
            remaining -= len(raw)
            try:
                decoded = raw.decode("utf-8-sig").replace("\r\n", "\n")
                if "\0" in decoded or "\r" in decoded:
                    cache[oid] = None
                else:
                    physical_count = decoded.count("\n") + (not decoded.endswith("\n"))
                    if not decoded:
                        physical_count = 0
                    remaining_lines -= physical_count
                    if remaining_lines < 0:
                        raise ValueError("indirect coverage exceeds its total source line bound")
                    pieces = decoded.split("\n")
                    if pieces[-1] == "":
                        pieces.pop()
                    cache[oid] = pieces
            except UnicodeError:
                cache[oid] = None
        return cache[oid]

    counts = dict(compared=0, lost=0, gained=0, no_longer_measured=0, newly_measured=0,
                  deleted_reported=0, added_reported=0, unknown_files=0,
                  unmapped_report_paths=unmapped)
    rows = []
    for path in paths:
        old, new = b.get(path, {}), h.get(path, {})
        entry = entries.get(path)
        old_present, new_present = path in bt, path in ht
        old_oid, new_oid = bt.get(path), ht.get(path)
        reason = None
        if path in withheld_b or path in withheld_h:
            reason = "report line identities are ambiguous or incomplete"
        elif ((path in b and not old_oid) or (path in h and not new_oid)
              or (old_present and not old_oid) or (new_present and not new_oid)):
            reason = "reported path is not an exact regular source in its selected revision"
        elif entry is not None and entry.is_binary:
            reason = "native patch does not expose text identities"
        elif old_present != new_present and (entry is None or entry.status != ("added" if new_present else "deleted")):
            reason = "native patch does not account for the source scope change"
        elif old_present and new_present and (entry is None or not entry.hunks) and old_oid != new_oid:
            reason = "source changed but native patch has no usable line mapping"
        if reason is not None:
            counts["unknown_files"] += 1
            rows.append({"path": path, "status": "unknown", "reason": reason})
            continue
        old_source = lines_for(old_oid) if old_oid else []
        new_source = lines_for(new_oid) if new_oid else []
        if (old_source is None or new_source is None
                or (old and max(old) > len(old_source)) or (new and max(new) > len(new_source))):
            counts["unknown_files"] += 1
            rows.append({"path": path, "status": "unknown", "reason": "unavailable text or report line outside selected source"})
            continue
        if not old_present or not new_present:
            counts["deleted_reported"] += len(old)
            counts["added_reported"] += len(new)
            rows.append({"path": path, "status": "introduced" if new_present else "removed",
                         "deleted_reported": len(old), "added_reported": len(new)})
            continue
        # All observed hunk identities must match the pinned source blobs,
        # including added/deleted lines that the surviving-line mapper omits.
        if entry is not None:
            def matches(source, number, text):
                if number == 1:
                    text = text.removeprefix("\ufeff")
                return 1 <= number <= len(source) and source[number - 1] == text
            if any(not matches(old_source, number, text) for hunk in entry.hunks
                       for number, text in hunk.deleted_lines) or any(
                       not matches(new_source, number, text) for hunk in entry.hunks
                       for number, text in hunk.added_lines) or any(
                       not matches(old_source, old_number, text) or not matches(new_source, new_number, text)
                       for hunk in entry.hunks for old_number, new_number, text in hunk.context_lines):
                counts["unknown_files"] += 1
                rows.append({"path": path, "status": "unknown", "reason": "native patch hunk disagrees with pinned source"})
                continue
        mapper = (_validate_hunks_and_build_mapper(entry.hunks, path) if entry and entry.hunks
                  else _LineMapper([], 1, 0))
        lost, gained, no_longer, newly = [], [], [], []
        compared = deleted = added = 0
        bad_mapping = False
        checksum_conflict = False
        for old_ln, hit in sorted(old.items()):
            new_ln = mapper.map_old_to_new(old_ln)
            if new_ln is None:
                deleted += 1
                continue
            if (not 1 <= new_ln <= len(new_source) or mapper.map_new_to_old(new_ln) != old_ln
                    or old_source[old_ln - 1] != new_source[new_ln - 1]):
                bad_mapping = True
                break
            pair = {"old_line": old_ln, "new_line": new_ln}
            if new_ln not in new:
                no_longer.append(pair)
            else:
                old_checksum = b_checksums.get((path, old_ln))
                new_checksum = h_checksums.get((path, new_ln))
                if old_checksum and new_checksum and old_checksum != new_checksum:
                    checksum_conflict = True
                    break
                compared += 1
                if hit and not new[new_ln]:
                    lost.append(pair)
                elif not hit and new[new_ln]:
                    gained.append(pair)
        if not bad_mapping and not checksum_conflict:
            for new_ln in sorted(new):
                old_ln = mapper.map_new_to_old(new_ln)
                if old_ln is None:
                    added += 1
                    continue
                if (not 1 <= old_ln <= len(old_source) or mapper.map_old_to_new(old_ln) != new_ln
                        or old_source[old_ln - 1] != new_source[new_ln - 1]):
                    bad_mapping = True
                    break
                if old_ln not in old:
                    newly.append({"old_line": old_ln, "new_line": new_ln})
        if bad_mapping or checksum_conflict:
            report_uncertain |= checksum_conflict
            counts["unknown_files"] += 1
            rows.append({"path": path, "status": "unknown", "reason": (
                "mapped surviving LCOV line has conflicting producer checksums" if checksum_conflict
                else "mapped source text or coordinates disagree")})
            continue
        row = {"path": path, "status": "compared", "compared": compared,
               "lost": lost, "gained": gained, "no_longer_measured": no_longer,
               "newly_measured": newly, "deleted_reported": deleted, "added_reported": added}
        rows.append(row)
        counts["compared"] += compared
        counts["deleted_reported"] += deleted
        counts["added_reported"] += added
        for key in ("lost", "gained", "no_longer_measured", "newly_measured"):
            counts[key] += len(row[key])
    complete = bool(counts["compared"] and not report_uncertain and not cross_path_uncertain and not counts["unknown_files"]
                    and not counts["no_longer_measured"] and not counts["newly_measured"])
    return {"format": fmt, "status": "complete" if complete else "inconclusive",
            "scope": "surviving_reported_line_identities", "report_provenance_verified": False,
            "report_uncertain": report_uncertain, "cross_path_identity_uncertain": cross_path_uncertain, "counts": counts,
            "complete_loss_count": counts["lost"] if complete else None, "files": rows,
            "limitation": "No report-to-commit provenance or coverage of files absent from both reports is established."}
