"""Opt-in trust bindings for ``coverwhy-check``. See docs/policy-trust.md.

The caller (normally CI, from event metadata) names what must be true; a change
under review cannot supply these values. This is integrity checking against the
caller's values. It does not authenticate who produced a coverage report.

Any mismatch raises LockError: exit 2, no verdict, also with ``--advisory``.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import stat
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Optional

from coverwhy_git_diff import MAX_SECONDS, GitDiffError, _Git, acquire_git_diff

MAX_POLICY_BYTES = 1024 * 1024
_COMMIT = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})\Z", re.ASCII)
_SHA256 = re.compile(r"[0-9a-fA-F]{64}\Z", re.ASCII)


class LockError(ValueError):
    """A trust binding does not hold or cannot be established."""


def add_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group(
        "trust bindings", "take these values from trusted CI metadata, never from the change under review")
    group.add_argument("--policy-commit", metavar="SHA",
                       help="use the --config file as committed at this trusted commit, not the checkout's copy")
    group.add_argument("--expect-policy-sha256", metavar="HEX",
                       help="refuse a policy file with another SHA-256 (CRLF counted as LF)")
    group.add_argument("--expect-tested-commit", metavar="SHA",
                       help="refuse unless Git HEAD is this commit and tracked files are unmodified")


def requested(args: argparse.Namespace) -> bool:
    return any(value is not None for value in
               (args.policy_commit, args.expect_policy_sha256, args.expect_tested_commit))


def policy_sha256(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def _commit(value: Optional[str], option: str) -> Optional[str]:
    if value is None:
        return None
    if not _COMMIT.fullmatch(value):
        raise LockError(f"{option} needs a full 40/64-character commit SHA, not a ref or abbreviation")
    return value.lower()


def _resolve(git: _Git, expression: str) -> str:
    _, output = git.run("rev-parse", "--verify", "--end-of-options", expression + "^{commit}",
                        reject_stderr=True)
    return output.decode("ascii", "replace").strip()


def _repository(directory: Path) -> tuple:
    """(git runner, resolved worktree root, lexical path of directory below it)."""
    lexical = Path(os.path.abspath(directory))
    if not lexical.is_dir():
        raise LockError("the policy directory does not exist in this checkout")

    def linked(path: Path) -> bool:
        info = path.lstat()
        return (stat.S_ISLNK(info.st_mode)
                or bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)))

    ancestors = tuple(reversed((lexical, *lexical.parents)))
    # Check the lexical route *before* asking Git on the resolved target. A
    # candidate can commit ci -> . or ci -> another checkout at the same SHA.
    # Either must not reinterpret the trusted path ci/coverwhy.json as the
    # root coverwhy.json. Standard aliases above a real worktree (e.g. /tmp
    # on macOS) do not themselves change its repository-relative policy path.
    try:
        if directory.resolve(strict=True) != lexical.resolve(strict=True):
            raise LockError("the policy directory is reached through a link inside the checkout")
        within_checkout = False
        for ancestor in ancestors:
            if within_checkout and linked(ancestor):
                raise LockError("the policy directory is reached through a link inside the checkout")
            if (ancestor / ".git").exists():
                within_checkout = True
    except (OSError, RuntimeError):
        raise LockError("cannot establish the policy directory's lexical identity") from None
    probe = _Git(lexical, time.monotonic() + MAX_SECONDS)
    _, output = probe.run("rev-parse", "--show-toplevel", reject_stderr=True)
    top = Path(os.fsdecode(output.rstrip(b"\r\n"))).resolve()
    # Select the outermost matching lexical ancestor, not a nested alias back
    # to the root. Refuse a linked worktree root itself as well.
    for ancestor in ancestors:
        if ancestor.resolve() == top:
            below = lexical.relative_to(ancestor)
            if linked(ancestor) or lexical.resolve() != top / below:
                raise LockError("the policy directory is reached through a link inside the checkout")
            return _Git(top, time.monotonic() + MAX_SECONDS), top, below
    raise LockError("the policy directory is not inside its Git worktree")


def _committed_policy(git: _Git, commit: str, path: str) -> bytes:
    if _resolve(git, commit) != commit:
        raise LockError("--policy-commit does not name a commit object")
    _, listing = git.run("--literal-pathspecs", "ls-tree", "-z", "--full-tree", commit, "--", path,
                         reject_stderr=True)
    entries = listing.split(b"\0")[:-1]
    if len(entries) != 1:
        raise LockError("the policy file does not exist at --policy-commit")
    mode, kind, oid = entries[0].split(b"\t", 1)[0].split()
    if kind != b"blob" or mode not in (b"100644", b"100755"):
        raise LockError("the policy at --policy-commit is not a regular file")
    # cat-file of an object ID applies no filter, textconv or hook.
    _, data = git.run("cat-file", "blob", oid.decode("ascii"), limit=MAX_POLICY_BYTES, reject_stderr=True)
    return data


def _checkout_policy(path: Path) -> Optional[bytes]:
    """The checkout's own copy, or None unless it is a plain regular file."""
    try:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
            return None
        with path.open("rb") as handle:
            data = handle.read(MAX_POLICY_BYTES + 1)
    except OSError:
        return None
    return data if len(data) <= MAX_POLICY_BYTES else None


class Lock:
    def __init__(self, args: argparse.Namespace):
        config = Path(args.config)
        self.policy_commit = _commit(args.policy_commit, "--policy-commit")
        self.tested_commit = _commit(args.expect_tested_commit, "--expect-tested-commit")
        expected = args.expect_policy_sha256
        if expected is not None and not _SHA256.fullmatch(expected):
            raise LockError("--expect-policy-sha256 needs 64 hexadecimal characters")
        if args.baseline and not (args.git_base or args.expect_baseline_commit):
            raise LockError("with trust bindings, --baseline also needs --git-base or --expect-baseline-commit")
        self._git: Optional[_Git] = None
        self._top: Optional[Path] = None
        if self.policy_commit or self.tested_commit:
            self._git, self._top, below = _repository(config.parent)
            self.base = self._top / below
        else:
            self.base = config.resolve().parent

        if self.tested_commit:
            assert self._git is not None and self._top is not None
            if _resolve(self._git, "HEAD") != self.tested_commit:
                raise LockError("Git HEAD is not the --expect-tested-commit (merge commit vs branch head?)")
            if acquire_git_diff(self._top, mode="working-tree", base="HEAD").text:
                raise LockError("tracked files differ from the tested commit (dirty worktree)")

        local = _checkout_policy(config)
        if self.policy_commit:
            assert self._git is not None and self._top is not None
            relative = (self.base / config.name).relative_to(self._top).as_posix()
            self.data = _committed_policy(self._git, self.policy_commit, relative)
            if local is None or policy_sha256(local) != policy_sha256(self.data):
                print("coverwhy-check: note: the checkout's policy differs from --policy-commit; "
                      "the trusted commit's policy is applied", file=sys.stderr)
        else:
            if local is None:
                raise LockError("policy configuration must be a regular non-symlink file of at most 1 MiB")
            self.data = local
        self.sha256 = policy_sha256(self.data)
        if expected is not None and self.sha256 != expected.lower():
            raise LockError("policy SHA-256 differs from --expect-policy-sha256")

    def load_policy(self, loader: Callable[[Path], Any]) -> Any:
        """Parse exactly the verified bytes, never a second read of the checkout."""
        with tempfile.TemporaryDirectory(prefix="coverwhy-policy-") as temporary:
            copy = Path(temporary) / "coverwhy.json"
            copy.write_bytes(self.data)
            return loader(copy)

    def verify_inputs(self, root: Path, inputs: list) -> None:
        """Evidence must be produced by the job, not shipped inside the change."""
        if self._git is None or self._top is None:
            return
        if root != self._top and self._top not in root.parents:
            raise LockError("source root is outside the Git worktree being verified")
        _, staged = self._git.run("ls-files", "--stage", "-z", limit=32 * MAX_POLICY_BYTES, reject_stderr=True)
        submodules = [os.fsdecode(entry.split(b"\t", 1)[1]) for entry in staged.split(b"\0")[:-1]
                      if entry.startswith(b"160000 ")]
        for path in inputs:
            # Both the name used and the file it really is: either may be committed.
            names = set()
            lexical = Path(os.path.abspath(path))
            try:
                info = lexical.stat()
            except OSError:
                info = None  # The ordinary reader reports missing/unreadable inputs.
            if info is not None and stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
                # A hardlink can share a committed file's inode without any
                # pathname resolving to the tracked name. With Git bindings
                # we cannot prove such an alias was produced by this run.
                raise LockError("input has multiple hardlinks; committed-file aliases cannot be ruled out")
            for candidate in (lexical.parent.resolve() / lexical.name, lexical.resolve()):
                if self._top in candidate.parents:
                    names.add(candidate.relative_to(self._top).as_posix())
            for name in sorted(names):
                if any(name == module or name.startswith(module + "/") for module in submodules):
                    raise LockError(f"input lies inside a submodule: {name}")
                _, tracked = self._git.run("ls-files", "-z", "--", ":(icase,literal)" + name,
                                           reject_stderr=True)
                if tracked:
                    raise LockError(f"input is committed in the change, not produced by this run: {name}")

    def record(self) -> dict:
        return {"policy_sha256": self.sha256, "policy_commit": self.policy_commit,
                "tested_commit": self.tested_commit}


def open_lock(args: argparse.Namespace) -> Lock:
    try:
        return Lock(args)
    except GitDiffError as error:
        raise LockError(f"cannot establish a trust binding: {error}") from None
