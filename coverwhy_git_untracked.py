"""Explicit, bounded untracked-file patch inclusion over trusted local Git."""
from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import time
import unicodedata
from typing import Optional

from coverwhy_evidence_io import _check_windows_drive, _lexical_path, read_selected_bytes
from coverwhy_git_diff import GitDiffError, GitPatch, MAX_PATCH_BYTES, MAX_METADATA_BYTES, MAX_SECONDS, WORKTREE_MODES, _Git, acquire_git_diff
from coverwhy_workspace import safeio
from pydiff import parse_git_diff

MAX_UNTRACKED_FILES = 128
MAX_UNTRACKED_FILE_BYTES = 1024 * 1024
MAX_UNTRACKED_BYTES = 8 * 1024 * 1024
MAX_UNTRACKED_LINES = 200_000
ERROR = "Unable to establish a bounded, stable untracked-file scope; use an explicit patch or stage the intended files."


@dataclass(frozen=True)
class UntrackedAcquisition:
    patch: GitPatch
    inclusion_requested: bool
    included_files: int = 0
    textual_added_lines: int = 0
    opaque_files: int = 0
    snapshot_sha256: Optional[str] = None
    # Two reads and two identical tracked patches improve race detection,
    # without asserting an atomic worktree snapshot or report provenance.
    atomic_snapshot: bool = False


def _need(condition: bool) -> None:
    if not condition:
        raise GitDiffError(ERROR)


def _inventory(git: _Git) -> tuple[str, ...]:
    _, raw = git.run("ls-files", "--others", "--exclude-standard", "-z", limit=MAX_METADATA_BYTES, reject_stderr=True)
    _need(not raw or raw.endswith(b"\0"))
    values = raw[:-1].split(b"\0") if raw else []
    _need(len(values) <= MAX_UNTRACKED_FILES)
    paths = []
    for value in values:
        path = value.decode("utf-8")
        parts = path.split("/")
        _need(0 < len(value) <= 4096 and len(parts) <= 64 and all(safeio.allowed(part) and not part.startswith("-") for part in parts))
        paths.append(path)
    _need(len({p.casefold() for p in paths}) == len(paths))
    return tuple(sorted(paths))


_ATTRIBUTES = ("diff", "text", "working-tree-encoding", "filter")


def _attributes(git: _Git, path: str) -> tuple[str, ...]:
    _, raw = git.run("check-attr", "-z", *_ATTRIBUTES, "--", path, reject_stderr=True)
    _need(raw.endswith(b"\0"))
    entries = raw[:-1].split(b"\0")
    _need(len(entries) == len(_ATTRIBUTES)*3)
    values = []
    for i, attribute in enumerate(_ATTRIBUTES):
        name, key, value = entries[i*3:i*3+3]
        _need(name.decode("utf-8") == path and key.decode("utf-8") == attribute)
        values.append(value.decode("utf-8"))
    return tuple(values)


def _quote(path: str) -> str:
    # Quote both headers deterministically, including spaces and UTF-8 bytes.
    # The existing Git patch parser interprets standard octal path escapes.
    return '"' + "".join(chr(b) if 32 <= b < 127 and b not in (34, 92) else "\\%03o" % b
                         for b in path.encode("utf-8")) + '"'


def _empty_blob_id(git: _Git) -> str:
    # The Git process has an empty stdin and does not write an object or run
    # a path-based filter. Ask the selected repository for its native hash
    # format (SHA-1 or SHA-256) and verify the full empty-blob identity.
    _, raw = git.run("hash-object", "--stdin", limit=128, reject_stderr=True)
    blob_id = raw.decode("ascii").rstrip("\r\n")
    _need(blob_id in (hashlib.sha1(b"blob 0\0").hexdigest(), hashlib.sha256(b"blob 0\0").hexdigest()))
    return blob_id


def _entry(path: str, data: bytes, attributes: tuple[str,...], empty_blob: Optional[str]) -> tuple[str,int,bool]:
    a,b=_quote("a/"+path),_quote("b/"+path)
    header=f"diff --git {a} {b}\nnew file mode 100644\n"
    # This is a synthetic source content patch, not a staging-mode simulation.
    # Unfamiliar diff/filter/encoding attributes are conservatively opaque.
    force_opaque=(attributes[0] not in ("unspecified","set") or attributes[1] not in ("unspecified","set","auto")
                  or attributes[2]!="unspecified" or attributes[3]!="unspecified")
    try:
        text=data.decode("utf-8-sig").replace("\r\n","\n")
    except UnicodeError:
        force_opaque=True
        text=""
    if any(unicodedata.category(c) in ("Cc","Cf","Cs","Zl","Zp") and c not in ("\t","\n") for c in text):
        force_opaque=True
    if force_opaque:
        return header+f"Binary files /dev/null and {b} differ\n",0,True
    if not text:
        if data:
            # UTF-8 BOM-only bytes have no normalized text, but are not an
            # empty Git blob. Do not advertise absent executable content.
            return header+f"Binary files /dev/null and {b} differ\n",0,True
        if empty_blob is None:
            raise GitDiffError(ERROR)
        return header+f"index {'0' * len(empty_blob)}..{empty_blob}\n",0,False
    # Keep exact LF hunk coordinates and explicit terminal newline state.
    lines=text.split("\n")
    ended=lines[-1]==""
    if ended:
        lines.pop()
    _need(0<len(lines)<=MAX_UNTRACKED_LINES)
    output=header+f"--- /dev/null\n+++ {b}\n@@ -0,0 +1,{len(lines)} @@\n"+"".join("+"+line+"\n" for line in lines)
    if not ended:
        output+="\\ No newline at end of file\n"
    return output,len(lines),False


def acquire_git_diff_with_untracked(repo_root: Path, *, mode: str,
                                    base: Optional[str]=None, head: Optional[str]=None,
                                    include_untracked: bool=False) -> UntrackedAcquisition:
    """Only explicit opt-in reads and expands untracked nonignored files.

    The caller selects a trusted, unlinked local worktree root. Existing Git
    acquisition retains its filter, hidden-index, exact-root and offline
    protections. Staged/immutable scopes cannot opt into mutable untracked
    files. No file is added to the index or modified.
    """
    try:
        _need(type(include_untracked) is bool)
        if not include_untracked:
            return UntrackedAcquisition(acquire_git_diff(repo_root,mode=mode,base=base,head=head),False)
        _need(mode in WORKTREE_MODES and head is None and isinstance(repo_root,Path))
        _lexical_path(repo_root,windows=os.name=="nt")
        root=safeio.validate_root(repo_root)
        _lexical_path(root,windows=os.name=="nt")
        if os.name=="nt":
            _check_windows_drive(root)
        with safeio.directory(root) as opened:
            before=acquire_git_diff(root,mode=mode,base=base)
            git=_Git(root,time.monotonic()+MAX_SECONDS)
            paths=_inventory(git)
            _need(bool(paths)==before.untracked_paths_omitted)
            # An index-removed path may also appear untracked. Combining its
            # deletion and synthesized addition could misattribute identity.
            # Fail closed rather than guessing the intended comparison.
            tracked=parse_git_diff(before.text)
            old_new={p.casefold() for e in tracked for p in (e.old_path,e.new_path) if p is not None}
            _need(not any(p.casefold() in old_new for p in paths))
            entries=[]
            identities=[]
            total_bytes=total_lines=opaque=0
            empty_blob: Optional[str] = None
            for path in paths:
                attrs=_attributes(git,path)
                data=read_selected_bytes(root.joinpath(*path.split("/")),MAX_UNTRACKED_FILE_BYTES)
                total_bytes+=len(data)
                _need(total_bytes<=MAX_UNTRACKED_BYTES)
                if not data and empty_blob is None:
                    empty_blob = _empty_blob_id(git)
                patch,count,is_opaque=_entry(path,data,attrs,empty_blob)
                total_lines+=count
                opaque+=int(is_opaque)
                _need(total_lines<=MAX_UNTRACKED_LINES)
                identities.append((path,hashlib.sha256(data).hexdigest(),attrs))
                entries.append(patch)
            # Recheck every path/digest and attributes after capture rather
            # than silently ignoring a disappeared, tracked, or changed file.
            _need(paths==_inventory(git))
            for path,digest,attrs in identities:
                _need(_attributes(git,path)==attrs and hashlib.sha256(read_selected_bytes(
                    root.joinpath(*path.split("/")),MAX_UNTRACKED_FILE_BYTES)).hexdigest()==digest)
            after=acquire_git_diff(root,mode=mode,base=base)
            _need(before==after and paths==_inventory(git))
            with safeio.directory(root) as current:
                _need(os.path.samestat(os.fstat(opened.fd),os.fstat(current.fd)))
            combined=before.text
            if entries:
                if combined and not combined.endswith("\n"):
                    combined+="\n"
                combined+="".join(entries)
            raw=combined.encode("utf-8")
            _need(len(raw)<=MAX_PATCH_BYTES)
            # Validate generated entries against the same parser used by the
            # actual changed-line gate, not only our own generator.
            parsed=parse_git_diff(combined)
            _need(len(parsed)==len(tracked)+len(paths))
            generated=parsed[len(tracked):]
            _need(tuple(e.new_path for e in generated)==paths and all(e.old_path is None for e in generated))
            digest=hashlib.sha256(json.dumps(identities,ensure_ascii=True,separators=(",",":")).encode()).hexdigest()
            return UntrackedAcquisition(replace(before,text=combined,sha256=hashlib.sha256(raw).hexdigest(),
                untracked_paths_omitted=False),True,len(paths),total_lines,opaque,digest)
    except (ValueError,TypeError,OSError,RecursionError,OverflowError):
        raise GitDiffError(ERROR) from None
