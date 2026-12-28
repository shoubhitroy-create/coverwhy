"""Shared explicit-file and stdout boundary for new offline evidence tools.

This adapter deliberately narrows input to a caller-selected local unlinked
regular file. It does not discover, import, execute or extract evidence, and
does not define parsing, identity, report scope or redaction semantics.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
import re
import sys
from typing import Any, NoReturn, Optional, Union

from coverwhy_safe_output import broken_stdout_error, discard_failed_stdout, stdout_is_pipe
from coverwhy_workspace import safeio

MAX_PATH_CHARS = 8192
MAX_COMPONENTS = 64
MAX_INPUT_BYTES = 64 * 1024 * 1024
MAX_OUTPUT_BYTES = 16 * 1024 * 1024
INPUT_ERROR = "Unable to read a bounded, explicit, unlinked local evidence file."
OUTPUT_ERROR = "Unable to write bounded evidence output."
ARGUMENT_ERROR = "Invalid evidence command arguments. Use --help."


class EvidenceIOError(ValueError):
    """Fixed public boundary failure, not an input path or OS message."""


def _lexical_path(value: Union[str, Path], *, windows: bool) -> PurePath:
    """Check local path syntax only. Do not resolve, stat, or open it."""
    if not isinstance(value, (str, Path)):
        raise EvidenceIOError(INPUT_ERROR)
    raw = str(value)
    if (not raw or len(raw) > MAX_PATH_CHARS or not safeio.printable(raw)
            or "://" in raw or raw.replace("\\", "/").startswith("//")):
        raise EvidenceIOError(INPUT_ERROR)
    if windows:
        path: PurePath = PureWindowsPath(raw)
        # A drive-relative or rooted-current-drive path is ambiguous. Reject
        # UNC, devices, extended aliases and ADS before any filesystem call.
        if path.drive:
            if not re.fullmatch(r"[A-Za-z]:", path.drive) or not path.is_absolute():
                raise EvidenceIOError(INPUT_ERROR)
        elif path.root:
            raise EvidenceIOError(INPUT_ERROR)
        if ":" in raw[2:] or (":" in raw and not path.drive):
            raise EvidenceIOError(INPUT_ERROR)
    else:
        if "\\" in raw or ":" in raw:
            raise EvidenceIOError(INPUT_ERROR)
        path = PurePosixPath(raw)
    components = path.parts[1:] if path.anchor else path.parts
    # PurePath keeps explicit parent traversal components; insignificant "./"
    # separators are harmless. A root directory alone cannot select a file.
    if (not components or len(components) > MAX_COMPONENTS
            or not all(safeio.allowed(part) for part in components)):
        raise EvidenceIOError(INPUT_ERROR)
    return path


def _check_windows_drive(target: PurePath) -> None:
    """Reject Windows mapped network/unknown roots before opening a directory."""
    import ctypes
    from ctypes import wintypes

    # Query local drive classification, not a path on a network server. A
    # DOS drive letter can itself be a mapped network drive. Only established
    # non-remote drive kinds are supported; no shell or command execution.
    api = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    get_drive_type = api.GetDriveTypeW
    get_drive_type.argtypes = (wintypes.LPCWSTR,)
    get_drive_type.restype = wintypes.UINT
    if get_drive_type(target.anchor) not in (2, 3, 5, 6):
        raise EvidenceIOError(INPUT_ERROR)


def read_selected_bytes(path: Union[str, Path], limit: int) -> bytes:
    """Read one exact caller-selected file via existing anchored safeio.

    The caller keeps its own format-specific size, syntax and scope limits.
    This reader rejects links, hardlinks, private paths, non-regular files and
    changing identity/size using the same protected directory/handle policy as
    the workspace reader. No path normalization follows symlinks. POSIX
    filesystem mount provenance is not independently attested.
    """
    if type(limit) is not int or not 0 < limit <= MAX_INPUT_BYTES:
        raise EvidenceIOError(INPUT_ERROR)
    windows = os.name == "nt"
    _lexical_path(path, windows=windows)
    try:
        target = safeio.validate_root(path)
        # Apply the same lexical policy to absolute cwd components as well
        # as to the selected relative name. Never use Path.resolve().
        _lexical_path(target, windows=windows)
        if windows:
            _check_windows_drive(target)
        with safeio.directory(target.parent) as parent:
            return parent.read(target.name, parent.stat(target.name), limit)
    except (OSError, ValueError, TypeError, OverflowError, AttributeError):
        raise EvidenceIOError(INPUT_ERROR) from None


def read_selected_pair(first: Union[str, Path], second: Union[str, Path], limit: int) -> tuple[bytes, bytes]:
    """Read two explicit inputs independently; not an atomic paired snapshot."""
    return read_selected_bytes(first, limit), read_selected_bytes(second, limit)


def _fixed_error(message: str) -> None:
    try:
        sys.stderr.write(message + "\n")
        sys.stderr.flush()
    except (OSError, UnicodeError, ValueError):
        # The user may have closed the diagnostic stream too. Never let an
        # error while explaining the original error produce a traceback.
        pass


def emit_stdout(text: str, *, end: str = "\n", limit_bytes: int = MAX_OUTPUT_BYTES) -> int:
    """Emit already-redacted text, with a bounded UTF-8 projection and closed-pipe handling.

    Returns 0 for completed output or a recognized closed stdout pipe, 2
    for ordinary device/encoding/output errors. It does not redact reports
    or change an analyzer's finding/advisory status. The caller supplies
    a finished text projection and retains the responsibility for redaction.
    The limit counts the UTF-8 encoding of text plus end; actual stdout
    encoding and platform newline translation can differ.
    """
    if (not isinstance(text, str) or not isinstance(end, str)
            or type(limit_bytes) is not int or not 0 < limit_bytes <= MAX_OUTPUT_BYTES
            or len(text) + len(end) > limit_bytes):
        _fixed_error(OUTPUT_ERROR)
        return 2
    try:
        # The cheap character bound above prevents an unbounded UTF-8 copy.
        if len(text.encode("utf-8")) + len(end.encode("utf-8")) > limit_bytes:
            _fixed_error(OUTPUT_ERROR)
            return 2
    except UnicodeError:
        _fixed_error(OUTPUT_ERROR)
        return 2
    pipe = stdout_is_pipe()
    try:
        sys.stdout.write(text)
        sys.stdout.write(end)
        sys.stdout.flush()
    except OSError as error:
        broken = broken_stdout_error(error, pipe)
        try:
            discard_failed_stdout()
        except (OSError, ValueError):
            pass
        if broken:
            return 0
        _fixed_error(OUTPUT_ERROR)
        return 2
    except (UnicodeError, ValueError):
        _fixed_error(OUTPUT_ERROR)
        return 2
    return 0


class EvidenceArgumentParser(argparse.ArgumentParser):
    """Static non-echo argparse diagnostics, including closed stdout help."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> NoReturn:
        # Never echo rejected values, filenames or arbitrary argv.
        _fixed_error(ARGUMENT_ERROR)
        raise SystemExit(2)

    def _print_message(self, message: Optional[str], file: Any = None) -> None:
        if not message:
            return
        if file is sys.stdout:
            # argparse's HelpAction exits immediately after printing. Flush
            # while we can classify closed pipe errors instead of deferring
            # to interpreter shutdown (which may otherwise return 120).
            if emit_stdout(message, end="") != 0:
                raise SystemExit(2)
        else:
            super()._print_message(message, file)
