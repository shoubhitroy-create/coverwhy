"""Bounded, explicitly requested local Git patch acquisition.

No report is proven to correspond to a selected commit, index or worktree.
The caller must bind the reports separately and honor the declared patch scope.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
from typing import Optional

MAX_PATCH_BYTES = 32 * 1024 * 1024
MAX_METADATA_BYTES = 1024 * 1024
MAX_ERROR_BYTES = 64 * 1024
MAX_SECONDS = 30
MAX_RENAME_LIMIT = 1000
_SHA = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
_IMMUTABLE_MODES = ("committed", "merge-base")
_MUTABLE_MERGE_BASE_MODES = ("merge-base-staged", "merge-base-working-tree")
WORKTREE_MODES = ("working-tree", "unstaged", "merge-base-working-tree")
_MODES = (*_IMMUTABLE_MODES, "staged", "unstaged", "working-tree", *_MUTABLE_MERGE_BASE_MODES)


class GitDiffError(ValueError):
    """Fixed errors; don't echo potentially private Git subprocess output."""


@dataclass(frozen=True)
class GitPatch:
    text: str
    mode: str
    base_commit: Optional[str]
    head_commit: Optional[str]
    requested_base_commit: Optional[str]
    sha256: str
    untracked_paths_omitted: bool
    report_provenance_verified: bool = False
    submodule_worktree_contents_included: bool = False
    # HEAD used to find an ancestor for a mutable comparison, never the
    # candidate (which is an index or working tree rather than a commit).
    comparison_head_commit: Optional[str] = None



@dataclass(frozen=True)
class RenameGitPatch(GitPatch):
    # Extra receipt field only on opt-in acquisitions: ordinary receipt
    # schemas and default full-destination semantics remain unchanged.
    rename_detection: str = "git-find-renames-50-percent"


def _environment(*, read_standard_eol_config: bool = False) -> dict[str, str]:
    # Remove injected repository selection, index/object paths, config, external
    # diff drivers, and other Git-specific environment overrides.
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_COUNT="0", GIT_OPTIONAL_LOCKS="0",
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="",
               GIT_PROTOCOL_FROM_USER="0", GIT_NO_LAZY_FETCH="1",
               GIT_NO_REPLACE_OBJECTS="1", LC_ALL="C")
    # Only a read-only, whitelisted config lookup may see standard system
    # and user Git configuration. It cannot execute a diff/filter or a hook.
    # The actual acquisition commands continue to omit ambient configuration.
    if read_standard_eol_config:
        del env["GIT_CONFIG_NOSYSTEM"]
        del env["GIT_CONFIG_GLOBAL"]
    return env


class _Git:
    def __init__(self, root: Path, deadline: float):
        binary = shutil.which("git")
        if binary is None:
            raise GitDiffError("Git executable is unavailable")
        self.command = [os.path.abspath(binary), "--no-pager", "-c", "core.fsmonitor=false",
                        "-c", "core.hooksPath=" + os.devnull, "-c", "diff.autoRefreshIndex=false",
                        "-c", "core.quotePath=true", "-c", "core.warnAmbiguousRefs=true",
                        "-c", "diff.suppressBlankEmpty=false", "-c", "diff.interHunkContext=0"]
        self.root = root
        self.deadline = deadline

    def run(self, *args: str, limit: int = MAX_METADATA_BYTES,
            allowed: tuple[int, ...] = (0,), reject_stderr: bool = False,
            read_standard_eol_config: bool = False) -> tuple[int, bytes]:
        if read_standard_eol_config and args not in (
            ("config", "--type=bool-or-str", "--get", "core.autocrlf"),
            ("config", "--get", "core.eol"),
        ):
            raise GitDiffError("Standard Git configuration is read-only and limited to line endings")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise GitDiffError("Git acquisition exceeded its time limit")
        try:
            process = subprocess.Popen(self.command + list(args), cwd=self.root,
                                       env=_environment(read_standard_eol_config=read_standard_eol_config),
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       shell=False)
        except OSError:
            raise GitDiffError("Could not start local Git") from None

        buffers = [bytearray(), bytearray()]
        overflow = threading.Event()
        read_failure = threading.Event()

        def kill() -> None:
            try:
                process.kill()
            except OSError:
                pass

        def read(stream, number: int, maximum: int) -> None:
            try:
                with stream:
                    while True:
                        data = stream.read(65536)
                        if not data:
                            break
                        if len(buffers[number]) + len(data) > maximum:
                            overflow.set()
                            kill()
                            return
                        buffers[number].extend(data)
            except OSError:
                read_failure.set()
                kill()

        threads = [threading.Thread(target=read, args=(process.stdout, 0, limit), daemon=True),
                   threading.Thread(target=read, args=(process.stderr, 1, MAX_ERROR_BYTES), daemon=True)]
        for thread in threads:
            thread.start()
        try:
            process.wait(timeout=max(0.001, self.deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            kill()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
            raise GitDiffError("Git acquisition exceeded its time limit") from None
        finally:
            for thread in threads:
                thread.join(timeout=max(0, min(0.5, self.deadline - time.monotonic())))
        if overflow.is_set():
            raise GitDiffError("Git acquisition exceeded its output limit")
        if read_failure.is_set() or any(thread.is_alive() for thread in threads):
            raise GitDiffError("Could not capture complete Git output")
        if process.returncode not in allowed or (reject_stderr and buffers[1]):
            raise GitDiffError("Git rejected the repository, reference or requested patch scope")
        return process.returncode, bytes(buffers[0])


def _text(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeError:
        raise GitDiffError("Git output is not UTF-8; use an explicit supported patch file") from None


def _apply_builtin_eol_config(git: _Git) -> None:
    """Preserve safe native text conversion, without inheriting executable config.

    In particular, Git for Windows commonly stages LF but leaves CRLF working
    files. Dropping its normal core.autocrlf setting would falsely classify
    unchanged lines as additions. Read only the two built-in settings through
    a bounded config query, accept a fixed enum, then pass the literal values
    to the otherwise isolated acquisition commands. Never ignore CR bytes in
    a patch and never enable user-supplied clean/process/textconv drivers.
    """
    options = (
        ("core.autocrlf", ("config", "--type=bool-or-str", "--get", "core.autocrlf"),
         ("true", "false", "input")),
        ("core.eol", ("config", "--get", "core.eol"), ("lf", "crlf", "native")),
    )
    for key, args, values in options:
        code, raw = git.run(*args, allowed=(0, 1), reject_stderr=True,
                            read_standard_eol_config=True, limit=1024)
        if code == 1 and not raw:
            continue
        lines = _text(raw).splitlines()
        if code != 0 or len(lines) != 1 or lines[0].lower() not in values:
            raise GitDiffError("Unsupported effective Git line-ending configuration; use an explicit patch")
        git.command.extend(("-c", key + "=" + lines[0].lower()))


def _reference(git: _Git, name: str) -> str:
    """Accept literal local refs or object IDs, never arbitrary revision expressions."""
    if (not isinstance(name, str) or not name or len(name) > 1024
            or name.startswith("-") or name != name.strip() or not name.isprintable()
            or any(token in name for token in ("..", "@{", "~", "^", ":", "\\", "\x00"))
            or name == "@"):
        raise GitDiffError("Use a literal local Git ref, HEAD or commit object ID")
    # check-ref-format rejects malformed path components, whitespace, glob
    # characters and syntax that could be interpreted outside the selected ref.
    if name != "HEAD" and not re.fullmatch(r"[0-9a-fA-F]{7,64}", name):
        git.run("check-ref-format", "--allow-onelevel", name, reject_stderr=True)
    _, output = git.run("rev-parse", "--verify", "--end-of-options", name + "^{commit}",
                        reject_stderr=True)
    commit = _text(output).strip()
    if not _SHA.fullmatch(commit):
        raise GitDiffError("Git did not return one unambiguous commit object ID")
    return commit


def _merge_base(git: _Git, source: str, candidate: str) -> str:
    _, merged = git.run("merge-base", "--all", source, candidate, reject_stderr=True)
    hashes = _text(merged).splitlines()
    if len(hashes) != 1 or not _SHA.fullmatch(hashes[0]):
        raise GitDiffError("Expected exactly one unambiguous merge base")
    return hashes[0]


def acquire_git_diff(repo_root: Path, *, mode: str, base: Optional[str] = None,
                     head: Optional[str] = None, detect_renames: bool = False) -> GitPatch:
    """Capture a local Git patch from exactly one explicitly selected scope.

    committed: two explicit commits; merge-base: explicit commits but use their
    single merge base as the before endpoint. staged: optional base (HEAD by
    default) to index. working-tree: optional base (HEAD by default) to tracked
    working tree, including staged changes. unstaged: index to tracked worktree.
    merge-base-staged and merge-base-working-tree: explicitly select a base
    ref and compare its unique common ancestor with current local HEAD to
    the index or tracked working tree. These are coherent net snapshots,
    not unions of independently numbered patches. Untracked files are never
    included here, and no mutable snapshot is atomic.
    """
    if type(detect_renames) is not bool:
        raise GitDiffError("Rename detection must be an explicit boolean")
    if detect_renames and mode not in _IMMUTABLE_MODES:
        raise GitDiffError("Rename detection requires immutable committed or merge-base scope")
    if mode not in _MODES:
        raise GitDiffError("Choose an explicit supported immutable or net mutable Git comparison mode")
    if mode in _IMMUTABLE_MODES:
        if base is None or head is None:
            raise GitDiffError("Committed and merge-base modes require both explicit refs")
    elif mode in _MUTABLE_MERGE_BASE_MODES and base is None:
        raise GitDiffError("Merge-base mutable modes require an explicit base ref and use current local HEAD")
    elif head is not None or (mode == "unstaged" and base is not None):
        raise GitDiffError("These mutable Git scopes cannot take a head ref; unstaged cannot take a base ref")
    try:
        root = Path(repo_root).resolve(strict=True)
        if not root.is_dir():
            raise OSError
    except (OSError, RuntimeError):
        raise GitDiffError("Supply an existing trusted Git worktree root") from None
    git = _Git(root, time.monotonic() + MAX_SECONDS)
    _, top_bytes = git.run("rev-parse", "--show-toplevel", reject_stderr=True)
    top = Path(_text(top_bytes).rstrip("\r\n"))
    if not top.is_absolute() or top.resolve() != root:
        raise GitDiffError("Supply the exact Git worktree root, not a nested directory")
    # Older Git versions may not honor GIT_NO_LAZY_FETCH. Refuse partial
    # repositories in addition to disabling every transport protocol.
    promisor, _ = git.run("config", "--get-regexp", r"^(remote\..*\.promisor|extensions\.partialclone)$",
                         allowed=(0, 1), reject_stderr=True)
    if promisor == 0:
        raise GitDiffError("Partial/promisor repositories are unavailable for offline Git acquisition")

    source: Optional[str] = None
    candidate: Optional[str] = None
    requested_source: Optional[str] = None
    comparison_head: Optional[str] = None
    untracked = False
    endpoints: list[str]
    if mode in _IMMUTABLE_MODES:
        assert base is not None and head is not None
        source = requested_source = _reference(git, base)
        candidate = _reference(git, head)
        if mode == "merge-base":
            source = _merge_base(git, source, candidate)
        endpoints = [source, candidate]
    else:
        _, unmerged = git.run("ls-files", "--unmerged", "-z", reject_stderr=True)
        if unmerged:
            raise GitDiffError("Resolve unmerged index entries before acquiring a patch")
        if mode in WORKTREE_MODES:
            _apply_builtin_eol_config(git)
            # Git may execute local configured clean/process filters while
            # checking working files. Refuse rather than run them.
            status, _ = git.run("config", "--get-regexp", r"^filter\.", allowed=(0, 1), reject_stderr=True)
            if status == 0:
                raise GitDiffError("Working-tree patch capture is unavailable with configured Git filter drivers")
            # -v uses lowercase tags for assume-unchanged entries; S
            # indicates skip-worktree. Both can suppress real modifications
            # from native diff without any warning. Refuse mutable scopes
            # rather than certify a silently incomplete tracked-file patch.
            _, inventory = git.run("ls-files", "-v", "-z", reject_stderr=True)
            if inventory and not inventory.endswith(b"\0"):
                raise GitDiffError("Could not verify Git index visibility")
            for item in inventory.split(b"\0")[:-1]:
                if len(item) < 3 or item[1:2] != b" " or item[:1] not in (b"H", b"S", b"M", b"R", b"C", b"K", b"?", b"U",
                                                                                 b"h", b"s", b"m", b"r", b"c", b"k", b"u"):
                    raise GitDiffError("Could not verify Git index visibility")
                if item[:1] == b"S" or item[:1].islower():
                    raise GitDiffError("Mutable Git scope has assume-unchanged or skip-worktree entries; use an explicit committed/staged patch")
            _, other = git.run("ls-files", "--others", "--exclude-standard", "-z", reject_stderr=True)
            untracked = bool(other)
        if mode == "unstaged":
            endpoints = []
        else:
            source = requested_source = _reference(git, base if base is not None else "HEAD")
            if mode in _MUTABLE_MERGE_BASE_MODES:
                comparison_head = _reference(git, "HEAD")
                source = _merge_base(git, requested_source, comparison_head)
            endpoints = [source] if mode in WORKTREE_MODES else ["--cached", source]

    # Default to full-destination additions. Explicit immutable rename-only
    # detection uses a fixed similarity/expense bound and never requests copy
    # detection or break-rewrites. Git warnings (including incomplete rename
    # detection) are rejected rather than presenting a partial scope.
    rename_args = (("--no-renames", "--find-renames=50%", f"-l{MAX_RENAME_LIMIT}")
                   if detect_renames else ("--no-renames",))
    # No external-diff/textconv/pager; never run network commands.
    _, patch = git.run(
        "diff", "--patch", "--no-ext-diff", "--no-textconv", "--no-color", *rename_args,
        "--src-prefix=a/", "--dst-prefix=b/", "--no-relative", "--unified=3",
        "--diff-algorithm=myers", "--no-indent-heuristic",
        "--submodule=short", "--ignore-submodules=dirty",
        "-O" + os.devnull, *endpoints, "--", limit=MAX_PATCH_BYTES, reject_stderr=True,
    )
    if comparison_head is not None and _reference(git, "HEAD") != comparison_head:
        raise GitDiffError("Local HEAD changed during merge-base mutable patch capture")
    receipt_class = RenameGitPatch if detect_renames else GitPatch
    return receipt_class(_text(patch), mode, source, candidate, requested_source,
                         hashlib.sha256(patch).hexdigest(), untracked,
                         comparison_head_commit=comparison_head)
