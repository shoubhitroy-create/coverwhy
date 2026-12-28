"""Shared output quarantine for advisory CLI commands.

Internal contract: discover pipe status before the write, classify the
write/flush error without swallowing unrelated file/device errors, then replace
the already-failed stdout buffer before interpreter shutdown. The caller
retains its original success/error policy and diagnostic wording.
"""
from __future__ import annotations

import contextlib
import errno
import os
import stat
import sys


def stdout_is_pipe() -> bool:
    """Return false if the current stdout cannot be inspected."""
    try:
        return stat.S_ISFIFO(os.fstat(sys.stdout.fileno()).st_mode)
    except (AttributeError, OSError, ValueError):
        return False


def broken_stdout_error(error: OSError, pipe: bool) -> bool:
    """Recognize a closed output pipe, not other write failures."""
    # Windows CRT writes to an anonymous pipe whose reader closed can raise
    # EINVAL rather than BrokenPipeError. Restrict that mapping to pipe handles.
    return (isinstance(error, BrokenPipeError) or error.errno == errno.EPIPE
            or os.name == "nt" and pipe and (
                error.errno == errno.EINVAL or getattr(error, "winerror", None) in (109, 232, 233)))


def discard_failed_stdout() -> None:
    """Quarantine failed stdout before shutdown, while preserving error policy.

    Call only after a write or flush failed and only when the command is done
    with stdout. Merely dup2'ing fd 1 can leave a Windows wrapper with an
    unwritten buffer. Keep a live null stream in the interpreter references.
    Opening the null sink retains the migrated callers' existing propagation
    policy; those with a different policy deliberately keep their own helper.
    """
    old = sys.stdout
    sink = open(os.devnull, "w", encoding="utf-8")
    with contextlib.suppress(AttributeError, OSError, ValueError):
        os.dup2(sink.fileno(), old.fileno())
    with contextlib.suppress(OSError, ValueError):
        old.flush()
    sys.stdout = sink
    if sys.__stdout__ is old:
        sys.__stdout__ = sink  # type: ignore[misc]  # retain the live null stream
    with contextlib.suppress(OSError, ValueError):
        old.close()
