"""Offline facts about explicitly supplied standard Git unified patches."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
import hashlib
import os
import re
import stat
import sys
from typing import Any, NoReturn, Optional, Sequence
import unicodedata
import zlib

MAX_BYTES = 8 * 1024 * 1024
MAX_LINES = 100_000
MAX_LINE_BYTES = 65_536
MAX_FILES = 4096
MAX_BINARY_EXPANDED = 64 * 1024 * 1024
MAX_HUNK_NUMBER = 1_000_000_000
_MODES = {"100644", "100755", "120000", "160000"}
_HUNK = re.compile(r"@@ -([0-9]{1,10})(?:,([0-9]{1,10}))? \+([0-9]{1,10})(?:,([0-9]{1,10}))? @@(?: .*)?")
_INDEX = re.compile(r"index ([0-9a-fA-F]{4,64})\.\.([0-9a-fA-F]{4,64})(?: ([0-9]{6}))?")
_PERCENT = re.compile(r"(similarity|dissimilarity) index (100|[0-9]{1,2})%")
_BINARY = re.compile(r"(literal|delta) (0|[1-9][0-9]{0,8})")
_BASE85 = {ch: i for i, ch in enumerate("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!#$%&()*+-;<=>?@^_`{|}~")}
_SCOPE = ("Only the supplied patch records were inspected. The patch may omit paths, commits, files or hunks; "
          "no checkout, tests, source files or complete repository history were examined. "
          "Patch line counts are not executable lines, test coverage, code quality or a claim of safety.")
_PRIVATE = "Paths are withheld by default. Review numeric counts, modes, classifications and any opted-in paths before sharing."


class PatchError(ValueError):
    """Fixed, privacy-safe diagnostics. No input content in exceptions."""


@dataclass(frozen=True)
class Hunk:
    patch_line: int
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    added: int
    deleted: int
    context: int


@dataclass(frozen=True)
class Change:
    before: Optional[str]
    after: Optional[str]
    kind: str
    patch_line: int
    old_mode: Optional[str]
    new_mode: Optional[str]
    binary: Optional[str]
    similarity: Optional[int]
    dissimilarity: Optional[int]
    hunks: tuple[Hunk, ...]

    @property
    def identity(self) -> tuple[Optional[str], Optional[str]]:
        return self.before, self.after


def _fail(line: int, message: str) -> NoReturn:
    raise PatchError(f"Patch line {line}: {message}.")


def _read(path: str) -> bytes:
    if path == "-":
        if sys.stdin.isatty():
            raise PatchError("Pipe a saved patch into standard input")
        payload = sys.stdin.buffer.read(MAX_BYTES + 1)
    else:
        if not path or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", path) or path.replace("\\", "/").startswith(("//", "/??/")):
            raise PatchError("Select a named local regular file or pipe the patch on stdin")
        before = os.lstat(path)
        if (not stat.S_ISREG(before.st_mode) or
                getattr(before, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            raise PatchError("Select a regular file, not a link, directory or device")
        if before.st_size > MAX_BYTES:
            raise PatchError("Patch exceeds the 8 MiB input limit")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(before, opened):
                raise PatchError("File changed while opening")
            payload = stream.read(MAX_BYTES + 1)
            after = os.fstat(stream.fileno())
            if (opened.st_size != after.st_size or opened.st_mtime_ns != after.st_mtime_ns or
                    opened.st_ctime_ns != after.st_ctime_ns):
                raise PatchError("File changed during reading")
    if len(payload) > MAX_BYTES:
        raise PatchError("Patch exceeds the 8 MiB input limit")
    return payload


def _lines(payload: bytes) -> list[str]:
    if len(payload) > MAX_BYTES:
        raise PatchError("Patch exceeds the 8 MiB input limit")
    if not payload:
        return []
    if not payload.endswith(b"\n"):
        raise PatchError("Patch does not end with a complete LF record; export the complete Git patch")
    if b"\0" in payload:
        raise PatchError("Patch contains NUL bytes; use a standard textual Git patch")
    raw = payload[:-1].split(b"\n")
    if len(raw) > MAX_LINES:
        raise PatchError("Patch exceeds the 100,000-line input limit")
    lines = []
    for n, record in enumerate(raw, 1):
        if len(record) > MAX_LINE_BYTES:
            _fail(n, "line exceeds the 64 KiB input limit")
        try:
            lines.append(record.removesuffix(b"\r").decode("utf-8"))
        except UnicodeDecodeError:
            _fail(n, "patch is not UTF-8; export a UTF-8 patch")
    return lines


def _decode_name(raw: str, line: int) -> str:
    if not raw:
        _fail(line, "missing path")
    if raw.startswith('"'):
        if len(raw) < 2 or not raw.endswith('"'):
            _fail(line, "incomplete quoted Git path")
        data = bytearray()
        i = 1
        while i < len(raw) - 1:
            ch = raw[i]
            if ch == '"':
                _fail(line, "unexpected quote in Git path")
            if ch != "\\":
                data.extend(ch.encode("utf-8"))
                i += 1
                continue
            i += 1
            if i >= len(raw) - 1:
                _fail(line, "truncated Git path escape")
            ch = raw[i]
            if ch in ('"', "\\"):
                data.extend(ch.encode("ascii"))
                i += 1
            elif ch in "abtnvfr":
                data.append({"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13}[ch])
                i += 1
            elif ch in "0123" and re.fullmatch(r"[0-7]{3}", raw[i:i + 3]):
                data.append(int(raw[i:i + 3], 8))
                i += 3
            else:
                _fail(line, "unsupported Git path escape")
        try:
            value = data.decode("utf-8")
        except UnicodeDecodeError:
            _fail(line, "Git path does not decode as UTF-8")
    else:
        value = raw
        if '"' in value or "\\" in value:
            _fail(line, "Git path quoting is missing")
    if (not value or len(value.encode("utf-8")) > 4096 or
            any(unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in value)):
        _fail(line, "unsupported control character or length in Git path")
    return value


def _relative(value: str, line: int) -> str:
    if value.startswith("/") or any(piece in ("", ".", "..") for piece in value.split("/")):
        _fail(line, "path is not an unambiguous repository-relative Git path")
    return value


def _side(raw: str, prefix: str, line: int, *, allow_null: bool = False) -> Optional[str]:
    value = _decode_name(raw, line)
    if allow_null and value == "/dev/null":
        return None
    if not value.startswith(prefix + "/"):
        _fail(line, "expected standard a/ and b/ Git path prefixes")
    return _relative(value[2:], line)


def _path_header(raw: str, prefix: str, line: int) -> Optional[str]:
    # Git appends a tab separator to unquoted path headers containing spaces.
    # Timestamps/nonempty trailing fields belong to other diff formats.
    return _side(raw.removesuffix("\t"), prefix, line, allow_null=True)


def _paired_candidates(raw: str, line: int) -> set[tuple[str, str]]:
    splits = [m.start() for m in re.finditer(r' (?=b/|"b/)', raw)]
    if len(splits) > 64:
        _fail(line, "too many possible Git path boundaries")
    pairs = set()
    for index in splits:
        try:
            a = _side(raw[:index], "a", line)
            b = _side(raw[index + 1:], "b", line)
            if a is not None and b is not None:
                pairs.add((a, b))
        except PatchError:
            continue
    if not pairs:
        _fail(line, "unsupported or malformed diff --git paths")
    return pairs


def _binary_names(raw: str, before: Optional[str], after: Optional[str], line: int) -> None:
    if not raw.endswith(" differ"):
        _fail(line, "malformed binary file marker")
    content = raw[len("Binary files "):-len(" differ")]
    splits = [m.start() for m in re.finditer(r" and ", content)]
    if len(splits) > 64:
        _fail(line, "ambiguous binary marker")
    matches = 0
    for index in splits:
        try:
            a = _side(content[:index], "a", line, allow_null=True)
            b = _side(content[index + 5:], "b", line, allow_null=True)
        except PatchError:
            continue
        if (a, b) == (before, after):
            matches += 1
    if matches != 1:
        _fail(line, "binary marker paths disagree with the file header")


def _delta_shape(data: bytes, patch_line: int) -> tuple[int, int]:
    # Validate Git delta framing without ever constructing the resulting blob.
    at = 0

    def varint() -> int:
        nonlocal at
        result = 0
        for shift in range(0, 63, 7):
            if at >= len(data):
                _fail(patch_line, "truncated binary delta size")
            value = data[at]
            at += 1
            result |= (value & 0x7F) << shift
            if not value & 0x80:
                return result
        _fail(patch_line, "binary delta size is excessive")

    source, target = varint(), varint()
    written = 0
    while at < len(data):
        op = data[at]
        at += 1
        if op == 0:
            _fail(patch_line, "invalid binary delta instruction")
        if op & 0x80:
            offset = 0
            amount = 0
            for bit in range(7):
                if op & (1 << bit):
                    if at >= len(data):
                        _fail(patch_line, "truncated binary delta copy instruction")
                    value = data[at]
                    at += 1
                    if bit < 4:
                        offset |= value << (8 * bit)
                    else:
                        amount |= value << (8 * (bit - 4))
            amount = amount or 0x10000
            if offset + amount > source:
                _fail(patch_line, "binary delta copy extends outside declared source")
        else:
            amount = op
            if at + amount > len(data):
                _fail(patch_line, "truncated binary delta insertion")
            at += amount
        written += amount
        if written > target:
            _fail(patch_line, "binary delta exceeds declared result size")
    if written != target:
        _fail(patch_line, "binary delta result count disagrees")
    return source, target


def _binary_block(lines: list[str], start: int, budget: int) -> tuple[int, int, Optional[int], int]:
    if start >= len(lines):
        _fail(start + 1, "binary patch block is missing")
    m = _BINARY.fullmatch(lines[start])
    if m is None:
        _fail(start + 1, "expected a Git binary literal or delta block")
    size = int(m[2])
    if size > budget:
        _fail(start + 1, "binary expanded data exceeds the aggregate verification limit")
    compressed = bytearray()
    i = start + 1
    while i < len(lines) and lines[i]:
        row = lines[i]
        prefix = row[0]
        if "A" <= prefix <= "Z":
            count = ord(prefix) - ord("A") + 1
        elif "a" <= prefix <= "z":
            count = ord(prefix) - ord("a") + 27
        else:
            _fail(i + 1, "invalid Git binary data line length")
        coded = row[1:]
        if len(coded) != 5 * ((count + 3) // 4):
            _fail(i + 1, "invalid Git binary encoding length")
        decoded = bytearray()
        for j in range(0, len(coded), 5):
            n = 0
            for ch in coded[j:j+5]:
                if ch not in _BASE85:
                    _fail(i + 1, "invalid Git binary encoding")
                n = n * 85 + _BASE85[ch]
            if n > 0xFFFFFFFF:
                _fail(i + 1, "invalid Git binary encoded value")
            decoded.extend(n.to_bytes(4, "big"))
        if any(decoded[count:]):
            _fail(i + 1, "nonzero Git binary encoding padding")
        compressed.extend(decoded[:count])
        i += 1
    if i >= len(lines) or not compressed:
        _fail(start + 1, "truncated Git binary patch block")
    try:
        dec = zlib.decompressobj()
        data = dec.decompress(bytes(compressed), size + 1)
        if len(data) != size or not dec.eof or dec.unused_data or dec.unconsumed_tail:
            _fail(start + 1, "binary block length or compressed stream disagrees")
    except zlib.error:
        _fail(start + 1, "invalid compressed binary block")
    # For delta records validate structure and declared target size only; do
    # not reconstruct, read or apply either binary object.
    source, target = _delta_shape(data, start + 1) if m[1] == "delta" else (None, size)
    return i + 1, size, source, target


def _range(start: int, count: int, line: int) -> tuple[int, int]:
    if start > MAX_HUNK_NUMBER or count > MAX_HUNK_NUMBER or (count and not start):
        _fail(line, "invalid hunk range")
    begin = start - 1 if count else start
    return begin, begin + count


def _parse_hunks(lines: list[str], i: int) -> tuple[tuple[Hunk, ...], int]:
    hunks = []
    old_end = new_end = 0
    old_eof = new_eof = False
    while i < len(lines) and lines[i].startswith("@@"):
        begin = i + 1
        m = _HUNK.fullmatch(lines[i])
        if m is None:
            _fail(begin, "invalid or unsupported unified hunk header")
        old, nold, new, nnew = int(m[1]), int(m[2] or "1"), int(m[3]), int(m[4] or "1")
        ob, oe = _range(old, nold, begin)
        nb, ne = _range(new, nnew, begin)
        if ob < old_end or nb < new_end or ob - old_end != nb - new_end:
            _fail(begin, "overlapping or inconsistent hunk coordinates")
        if (old_eof and (nold or ob != old_end)) or (new_eof and (nnew or nb != new_end)):
            _fail(begin, "hunk follows a recorded end-of-file marker")
        i += 1
        remaining_old, remaining_new = nold, nnew
        plus = minus = same = 0
        previous = ""
        while i < len(lines):
            body = lines[i]
            if body == "\\ No newline at end of file":
                if previous not in (" ", "-", "+"):
                    _fail(i + 1, "end-of-file marker does not follow a hunk content line")
                if previous in (" ", "-"):
                    if old_eof:
                        _fail(i + 1, "duplicate old end-of-file marker")
                    old_eof = True
                if previous in (" ", "+"):
                    if new_eof:
                        _fail(i + 1, "duplicate new end-of-file marker")
                    new_eof = True
                previous = ""
                i += 1
                continue
            if not remaining_old and not remaining_new:
                break
            if not body or body[0] not in " +-":
                _fail(i + 1, "truncated or malformed hunk content")
            tag = body[0]
            if tag in " -" and (remaining_old <= 0 or old_eof):
                _fail(i + 1, "old hunk content exceeds range or end of file")
            if tag in " +" and (remaining_new <= 0 or new_eof):
                _fail(i + 1, "new hunk content exceeds range or end of file")
            if tag in " -":
                remaining_old -= 1
            if tag in " +":
                remaining_new -= 1
            plus += tag == "+"
            minus += tag == "-"
            same += tag == " "
            previous = tag
            i += 1
        if remaining_old or remaining_new:
            _fail(begin, "hunk ended before declared counts were satisfied")
        if not plus and not minus:
            _fail(begin, "hunk has no changed lines")
        old_end, new_end = oe, ne
        hunks.append(Hunk(begin, old, nold, new, nnew, plus, minus, same))
    return tuple(hunks), i


def parse_patch(payload: bytes) -> list[Change]:
    """Parse standard Git patch bytes, without reading or applying any source."""
    lines = _lines(payload)
    changes: list[Change] = []
    seen: set[tuple[Optional[str], Optional[str]]] = set()
    destinations = set()
    deletions = set()
    binary_budget = MAX_BINARY_EXPANDED
    i = 0
    while i < len(lines):
        if len(changes) >= MAX_FILES:
            _fail(i + 1, "too many file sections")
        start = i + 1
        header = lines[i]
        if not header.startswith("diff --git "):
            _fail(start, "expected standard diff --git file header")
        pairs = _paired_candidates(header[len("diff --git "):], start)
        i += 1
        values: dict[str, Any] = {}
        while i < len(lines):
            line = lines[i]
            field = next((p for p in ("old mode ", "new mode ", "new file mode ", "deleted file mode ",
                                       "rename from ", "rename to ", "copy from ", "copy to ") if line.startswith(p)), None)
            if field is not None:
                name = field.strip()
                if name in values:
                    _fail(i + 1, "duplicate file metadata field")
                raw = line[len(field):]
                if "mode" in name:
                    if raw not in _MODES:
                        _fail(i + 1, "unsupported Git file mode")
                    value: Any = raw
                else:
                    value = _relative(_decode_name(raw, i + 1), i + 1)
                values[name] = value
                i += 1
                continue
            m = _PERCENT.fullmatch(line)
            if m:
                if m[1] in values:
                    _fail(i + 1, "duplicate similarity metadata")
                values[m[1]] = int(m[2])
                i += 1
                continue
            m = _INDEX.fullmatch(line)
            if m:
                if "index" in values or (m[3] is not None and m[3] not in _MODES):
                    _fail(i + 1, "duplicate or unsupported Git index metadata")
                values["index"] = (m[1], m[2], m[3])
                i += 1
                continue
            break
        created = "new file mode" in values
        deleted = "deleted file mode" in values
        renamed = "rename from" in values or "rename to" in values
        copied = "copy from" in values or "copy to" in values
        if sum((created, deleted, renamed, copied)) > 1:
            _fail(start, "conflicting file lifecycle metadata")
        mode_change = "old mode" in values or "new mode" in values
        if mode_change and (created or deleted or "old mode" not in values or "new mode" not in values):
            _fail(start, "incomplete or inconsistent mode-change metadata")
        if mode_change and values["old mode"] == values["new mode"]:
            _fail(start, "mode change has identical old and new modes")
        pair_kind = "rename" if renamed else "copy" if copied else ""
        if pair_kind:
            a, b = values.get(pair_kind + " from"), values.get(pair_kind + " to")
            if a is None or b is None or a == b or "similarity" not in values:
                _fail(start, "incomplete rename/copy metadata")
            pairs &= {(a, b)}
        elif "similarity" in values:
            _fail(start, "similarity metadata requires rename or copy")
        else:
            pairs = {(a, b) for a, b in pairs if a == b}

        text_headers = False
        text_before: Optional[str] = None
        text_after: Optional[str] = None
        if i < len(lines) and lines[i].startswith("--- "):
            text_headers = True
            text_before = _path_header(lines[i][4:], "a", i + 1)
            i += 1
            if i >= len(lines) or not lines[i].startswith("+++ "):
                _fail(i + 1, "missing unified new-file path header")
            text_after = _path_header(lines[i][4:], "b", i + 1)
            i += 1
            if (text_before is None) != created or (text_after is None) != deleted:
                _fail(start, "unified path headers disagree with new/deleted metadata")
            pairs = {(a, b) for a, b in pairs
                     if (created or a == text_before) and (deleted or b == text_after)}
        if len(pairs) != 1:
            _fail(start, "ambiguous or inconsistent file paths")
        source, target = next(iter(pairs))
        before = None if created else source
        after = None if deleted else target

        binary: Optional[str] = None
        hunks: tuple[Hunk, ...] = ()
        if i < len(lines) and lines[i].startswith("Binary files "):
            if text_headers:
                _fail(i + 1, "binary marker cannot follow text path headers")
            _binary_names(lines[i], before, after, i + 1)
            binary = "marker_only"
            i += 1
        elif i < len(lines) and lines[i] == "GIT binary patch":
            if text_headers:
                _fail(i + 1, "binary patch cannot follow text path headers")
            binary = "encoded_blocks"
            i += 1
            binary_shapes = []
            for _ in range(2):
                i, used, src_size, dst_size = _binary_block(lines, i, binary_budget)
                binary_budget -= used
                binary_shapes.append((src_size, dst_size))
            forward, reverse = binary_shapes
            if ((forward[0] is not None and forward[0] != reverse[1]) or
                    (reverse[0] is not None and reverse[0] != forward[1])):
                _fail(start, "forward and reverse binary block sizes disagree")
            if (created and reverse[1] != 0) or (deleted and forward[1] != 0):
                _fail(start, "binary blocks disagree with file lifecycle")
        elif text_headers:
            hunks, i = _parse_hunks(lines, i)
            if not hunks:
                _fail(start, "text path headers have no unified hunks")
            if created and (any(h.old_count or h.old_start for h in hunks) or hunks[0].new_start != 1):
                _fail(start, "new-file hunks disagree with empty old side")
            if deleted and (any(h.new_count or h.new_start for h in hunks) or hunks[0].old_start != 1):
                _fail(start, "deleted-file hunks disagree with empty new side")
        elif not (created or deleted or pair_kind or mode_change):
            _fail(start, "file section has no recognized patch evidence")
        if i < len(lines) and not lines[i].startswith("diff --git "):
            _fail(i + 1, "unexpected data after file section")
        index = values.get("index")
        if (hunks or binary) and index is None:
            _fail(start, "content-change section has no Git index record")
        if not hunks and not binary:
            if created or deleted:
                # A standard Git empty-file creation/deletion has only mode
                # and an index whose nonzero ID is the empty blob's prefix.
                # This catches common truncation after a non-empty index;
                # it is not proof that an abbreviated hash is unique.
                if index is None:
                    _fail(start, "file lifecycle has no content or Git index record")
                blob_id = index[1 if created else 0].lower()
                empty_ids = (hashlib.sha1(b"blob 0\0").hexdigest(), hashlib.sha256(b"blob 0\0").hexdigest())
                if not any(value.startswith(blob_id) for value in empty_ids):
                    _fail(start, "non-empty file index has no content evidence")
            if pair_kind and (values["similarity"] != 100 or index is not None and index[0] != index[1]):
                _fail(start, "non-identical rename/copy has no content evidence")
            if "dissimilarity" in values:
                _fail(start, "dissimilarity metadata has no content evidence")
            if mode_change and index is not None and index[0] != index[1]:
                _fail(start, "mode change with different object IDs lacks content evidence")
        if index is not None:
            if (hunks or binary) and index[0].lower() == index[1].lower():
                _fail(start, "content-change section has identical Git index IDs")
            old_zero = not int(index[0], 16)
            new_zero = not int(index[1], 16)
            if old_zero != created or new_zero != deleted:
                _fail(start, "Git index zero hash disagrees with file lifecycle")
            if index[2] is not None and (mode_change or created or deleted):
                _fail(start, "index mode conflicts with explicit mode metadata")
        old_mode = values.get("deleted file mode", values.get("old mode", index[2] if index else None))
        new_mode = values.get("new file mode", values.get("new mode", index[2] if index else None))
        if created:
            old_mode = None
        if deleted:
            new_mode = None
        kind = ("create" if created else "delete" if deleted else pair_kind if pair_kind else
                "mode_only" if mode_change and not hunks and not binary else "modify")
        if (before, after) in seen or (after is not None and after in destinations) or (deleted and before in deletions):
            _fail(start, "duplicate file identity or destination")
        seen.add((before, after))
        if after is not None:
            destinations.add(after)
        if deleted:
            deletions.add(before)
        changes.append(Change(before, after, kind, start, old_mode, new_mode, binary,
                              values.get("similarity"), values.get("dissimilarity"), hunks))
    return changes


_DOC_NAMES = {"readme", "license", "licence", "changelog", "contributing", "code_of_conduct", "security", "authors"}
_CONFIG_NAMES = {"dockerfile", "makefile", "jenkinsfile", "gemfile", "gemfile.lock", "package.json", "package-lock.json",
                 "pnpm-lock.yaml", "yarn.lock", "pyproject.toml", "setup.cfg", "tox.ini", "pytest.ini", "go.mod",
                 "go.sum", "cargo.toml", "cargo.lock", "pom.xml", "build.gradle", "build.gradle.kts",
                 "settings.gradle", "settings.gradle.kts", "tsconfig.json", ".gitignore", ".gitattributes",
                 ".editorconfig", ".pre-commit-config.yaml", ".gitlab-ci.yml", "compose.yml", "compose.yaml"}
_SOURCE_EXT = {".py", ".go", ".rs", ".js", ".jsx", ".ts", ".tsx", ".c", ".h", ".cpp", ".hpp", ".cc", ".cs",
               ".java", ".kt", ".kts", ".rb", ".php", ".swift", ".dart", ".sh", ".ps1", ".lua", ".scala", ".sql",
               ".vue", ".svelte", ".html", ".css", ".scss", ".m", ".mm", ".ex", ".exs"}
_DOC_EXT = {".md", ".rst", ".adoc", ".asciidoc"}
_CATEGORY_NOTE = ("Heuristics use the named path only, in precedence order: recognized config/build/CI names "
                  "and config directories; docs directories/extensions/names; test directories or conventional "
                  "test filename patterns; known source suffixes; otherwise unknown. For renames/copies, "
                  "both path categories are recorded; composition uses destination, or source for a deletion.")


def classify_path(path: str) -> str:
    parts = path.lower().split("/")
    name = parts[-1]
    stem, ext = os.path.splitext(name)
    original_stem = os.path.splitext(path.split("/")[-1])[0]
    # Use Git slash paths regardless of host OS; filename matching is case insensitive.
    if (name in _CONFIG_NAMES or name.startswith("requirements") and ext == ".txt" or
            any(piece in {"config", "configs", ".circleci"} for piece in parts[:-1]) or
            (len(parts) >= 3 and parts[:2] == [".github", "workflows"]) or
            name.endswith(".csproj") or name.endswith(".sln")):
        return "config"
    if any(piece in {"docs", "documentation"} for piece in parts[:-1]) or ext in _DOC_EXT or stem in _DOC_NAMES:
        return "docs"
    if (any(piece in {"test", "tests", "__tests__", "spec", "specs", "testdata"} for piece in parts[:-1]) or
            stem.startswith(("test_", "test-")) or stem.endswith(("_test", "-test", "_tests", "_spec")) or
            ".test." in name or ".spec." in name or
            (ext in {".java", ".cs", ".kt"} and original_stem.endswith(("Test", "Tests")))):
        return "test"
    return "source" if ext in _SOURCE_EXT else "unknown"


def _counts(change: Change) -> dict[str, int]:
    return {"added": sum(h.added for h in change.hunks), "deleted": sum(h.deleted for h in change.hunks),
            "context": sum(h.context for h in change.hunks), "hunks": len(change.hunks)}


def _effective_category(change: Change) -> str:
    return classify_path(change.after if change.after is not None else change.before or "")


def _facts(change: Change, slot: int, show_paths: bool) -> dict[str, Any]:
    a, b = change.before, change.after
    result: dict[str, Any] = {
        "slot": slot, "patch_line": change.patch_line, "kind": change.kind,
        "before_category": classify_path(a) if a is not None else None,
        "after_category": classify_path(b) if b is not None else None,
        "category": _effective_category(change),
        "binary": change.binary, "old_mode": change.old_mode, "new_mode": change.new_mode,
        "mode_changed": change.old_mode is not None and change.new_mode is not None and change.old_mode != change.new_mode,
        "similarity_percent": change.similarity, "dissimilarity_percent": change.dissimilarity,
        "text_counts": _counts(change), "text_counts_available": change.binary is None,
        "hunk_refs": [h.patch_line for h in change.hunks[:8]],
        "hunk_ranges": [{"patch_line": h.patch_line, "old_start": h.old_start,
                         "old_count": h.old_count, "new_start": h.new_start,
                         "new_count": h.new_count, "added": h.added,
                         "deleted": h.deleted, "context": h.context} for h in change.hunks[:8]],
        "omitted_hunk_refs": max(0, len(change.hunks) - 8),
    }
    if show_paths:
        result["before_path"] = a
        result["after_path"] = b
    return result


def _identity_sort(change: Change) -> tuple[str, str]:
    return change.before or "", change.after or ""


def _checklist(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def add(code: str, evidence: list[int], message: str) -> None:
        if evidence:
            items.append({"code": code, "slots": evidence[:20], "observed_sections": len(evidence), "review": message})
    items: list[dict[str, Any]] = []
    categories = {r["before_category"] for r in rows} | {r["after_category"] for r in rows}
    add("config_changes", [r["slot"] for r in rows if "config" in (r["before_category"], r["after_category"])],
        "Review changed configuration/build/CI behavior and any required local or CI validation.")
    if "test" not in categories:
        add("source_without_recognized_test_paths", [r["slot"] for r in rows if "source" in (r["before_category"], r["after_category"])],
            "No recognized test-path section occurs in this supplied patch. Review whether existing or new tests cover the intended change; the patch alone cannot answer that.")
    add("binary_changes", [r["slot"] for r in rows if r["binary"]],
        "Inspect the relevant binary artifact using appropriate local tooling; no text-line counts are available for binary content.")
    add("lifecycle_changes", [r["slot"] for r in rows if r["kind"] in {"rename", "copy", "delete", "create"}],
        "Review references, build/package inclusion, and intended new, removed, copied or moved paths.")
    add("mode_changes", [r["slot"] for r in rows if r["mode_changed"] or
                         r["old_mode"] in ("120000", "160000") or r["new_mode"] in ("120000", "160000")],
        "Review executable-bit, symbolic-link or submodule changes using the actual repository metadata.")
    add("large_text_sections", [r["slot"] for r in rows
                               if r["text_counts"]["added"] + r["text_counts"]["deleted"] >= 500],
        "A listed file section records at least 500 added/deleted patch lines; consider splitting review by purpose.")
    add("unknown_paths", [r["slot"] for r in rows if "unknown" in (r["before_category"], r["after_category"])],
        "Inspect unclassified path types locally; the heuristic cannot infer their role.")
    return items


def summarize_changes(changes: list[Change], *, show_paths: bool = False) -> dict[str, Any]:
    """Summarize patch sections; path slots are local to the output report."""
    rows = [_facts(c, slot, show_paths) for slot, c in enumerate(sorted(changes, key=_identity_sort), 1)]
    total: Counter[str] = Counter()
    categories: dict[str, dict[str, int]] = {}
    for row in rows:
        counts = row["text_counts"]
        total.update(counts)
        group = categories.setdefault(row["category"], {"sections": 0, "added": 0, "deleted": 0, "binary_sections": 0})
        group["sections"] += 1
        group["added"] += counts["added"]
        group["deleted"] += counts["deleted"]
        group["binary_sections"] += bool(row["binary"])
    return {"schema_version": 1, "mode": "summarize", "advisory_only": True,
            "paths_included": show_paths, "section_count": len(rows),
            "text_counts": {k: total[k] for k in ("added", "deleted", "context", "hunks")},
            "binary_sections": sum(bool(row["binary"]) for row in rows),
            "lifecycle_counts": dict(sorted(Counter(row["kind"] for row in rows).items())),
            "composition": dict(sorted(categories.items())), "sections": rows,
            "review_checklist": _checklist(rows),
            "classification": _CATEGORY_NOTE, "interpretation": _SCOPE, "privacy": _PRIVATE}


def compare_changes(base: list[Change], candidate: list[Change], *, show_paths: bool = False) -> dict[str, Any]:
    """Compare patch statistics by exact before/after path pair, not content."""
    left = {c.identity: c for c in base}
    right = {c.identity: c for c in candidate}
    if len(left) != len(base) or len(right) != len(candidate):
        raise PatchError("Duplicate patch identities")
    all_ids = sorted(left.keys() | right.keys(), key=lambda pair: (pair[0] or "", pair[1] or ""))
    rows = []
    for n, ident in enumerate(all_ids, 1):
        old, new = left.get(ident), right.get(ident)
        base_facts = _facts(old, n, show_paths) if old else None
        new_facts = _facts(new, n, show_paths) if new else None
        delta = ({key: new_facts["text_counts"][key] - base_facts["text_counts"][key] for key in
                  ("added", "deleted", "hunks", "context")}
                 if base_facts is not None and new_facts is not None and
                    base_facts["text_counts_available"] and new_facts["text_counts_available"] else None)
        rows.append({"slot": n, "presence": "both_supplied" if old and new else
                     "only_in_base_patch" if old else "only_in_candidate_patch",
                     "base": base_facts, "candidate": new_facts, "text_count_delta": delta})
    a, b = summarize_changes(base), summarize_changes(candidate)
    select = ("section_count", "text_counts", "binary_sections", "lifecycle_counts", "composition")
    return {"schema_version": 1, "mode": "compare", "advisory_only": True, "paths_included": show_paths,
            "base": {k: a[k] for k in select}, "candidate": {k: b[k] for k in select},
            "presence_counts": dict(sorted(Counter(r["presence"] for r in rows).items())),
            "matches": rows, "scope_verified": False,
            "scope_note": ("Matches require the exact before/after path pair; different lifecycle or rename pairs are not guessed to be equivalent. "
                           "Missing sections are only absent from the supplied patch. Equal patch statistics do not prove equal content. "
                           "Compare patches from the same intended scope; no baseline or revision equality was verified."),
            "classification": _CATEGORY_NOTE, "interpretation": _SCOPE, "privacy": _PRIVATE}


def format_changes(report: dict[str, Any]) -> str:
    def total_line(name: str, r: dict[str, Any]) -> str:
        counts = r["text_counts"]
        return (f"{name}: {r['section_count']} file sections; +{counts['added']} -{counts['deleted']} recorded "
                f"text patch lines, {counts['hunks']} hunks, {r['binary_sections']} binary sections.")
    if report["mode"] == "summarize":
        rows = [total_line("Patch", report)]
        for category, counts in report["composition"].items():
            rows.append(f"- {category}: {counts['sections']} sections; +{counts['added']} -{counts['deleted']}.")
        for section in report["sections"][:20]:
            label = "section " + str(section["slot"])
            if report["paths_included"]:
                label += ": " + json.dumps([section["before_path"], section["after_path"]], ensure_ascii=True)
            count = section["text_counts"]
            detail = ("binary evidence, text counts unavailable" if section["binary"] else
                      f"+{count['added']} -{count['deleted']} recorded text lines")
            rows.append(f"- {label} (patch line {section['patch_line']}): {section['kind']}, "
                        f"{section['category']}; {detail}.")
        if len(report["sections"]) > 20:
            rows.append("Additional sections in JSON.")
        if report["review_checklist"]:
            rows.append("Review prompts (not risk findings):")
            rows.extend(f"- {item['review']} ({item['observed_sections']} observed sections; slots {item['slots']})"
                        for item in report["review_checklist"])
    else:
        rows = [total_line("Base", report["base"]), total_line("Candidate", report["candidate"])]
        rows.extend(f"- {key}: {value}" for key, value in report["presence_counts"].items())
        for item in report["matches"][:20]:
            fact = item["candidate"] or item["base"]
            label = "section " + str(item["slot"])
            if report["paths_included"]:
                label += ": " + json.dumps([fact["before_path"], fact["after_path"]], ensure_ascii=True)
            delta = item["text_count_delta"] if item["text_count_delta"] is not None else "unavailable"
            rows.append(f"- {label}: {item['presence']}; recorded text count delta {delta}.")
        if len(report["matches"]) > 20:
            rows.append("Additional exact-identity rows in JSON.")
        rows.append(report["scope_note"])
    rows.extend((report["classification"], report["interpretation"], report["privacy"]))
    return "\n".join(rows)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("invalid arguments; use --help for supported syntax")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _Parser(description=__doc__)
    cmds = parser.add_subparsers(dest="mode", required=True)
    single = cmds.add_parser("summarize", help="describe one saved Git patch")
    single.add_argument("patch")
    dual = cmds.add_parser("compare", help="compare two saved Git patches")
    dual.add_argument("base")
    dual.add_argument("candidate")
    for cmd in (single, dual):
        cmd.add_argument("--json", action="store_true", help="machine-readable report")
        cmd.add_argument("--show-paths", action="store_true", help="include private Git path names explicitly")
    arg = parser.parse_args(argv)
    try:
        if arg.mode == "summarize":
            result = summarize_changes(parse_patch(_read(arg.patch)), show_paths=arg.show_paths)
        else:
            if arg.base == arg.candidate == "-":
                raise PatchError("At most one saved patch can be supplied on stdin")
            result = compare_changes(parse_patch(_read(arg.base)), parse_patch(_read(arg.candidate)),
                                     show_paths=arg.show_paths)
    except PatchError as exc:
        print("coverwhy-changes: " + str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError):
        print("coverwhy-changes: cannot read selected local patch", file=sys.stderr)
        return 2
    try:
        print(json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False) if arg.json else format_changes(result))
        sys.stdout.flush()
    except BrokenPipeError:
        with open(os.devnull, "w") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
