"""Explicit, caller-trusted external diagnostic adapter capture.

The executable is never discovered, installed, imported or selected from
repository configuration. The caller supplies its absolute local path,
exact SHA-256, literal argument tokens, explicit source paths and affirmative
execution attestation. CoverWhy copies the verified executable bytes and
source snapshot into a private workspace and invokes the copy without a shell.

THIS IS NOT AN OS SANDBOX. A trusted executable (including an interpreter,
dynamic libraries and other dependencies it chooses to load) runs with the
caller's privileges. It may read or change host files, inspect host state,
make network connections or escape its process group. We do not authorize
or promise prevention of those operations. Use only an independently
trusted checker; use the saved-report workflow for untrusted tools or
platforms where bounded process-group cleanup is unavailable. In particular,
the interpreter and executable dependencies are not pinned by the executable
digest. No raw argv, executable path, source bytes or stderr enter receipts.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import tempfile
import time
from typing import Any, Sequence
import unicodedata

from coverwhy_evidence_io import EvidenceIOError, read_selected_bytes
from coverwhy_workspace.safeio import allowed, printable

MAX_EXECUTABLE_BYTES = 64 * 1024 * 1024
MAX_SOURCE_FILES = 256
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_SOURCE_BYTES = 32 * 1024 * 1024
MAX_SOURCE_DIRECTORIES = 2048
MAX_PATH_BYTES = 1024
MAX_ARGUMENTS = 128
MAX_ARGUMENT_BYTES = 4096
MAX_USER_ARGV_BYTES = 32 * 1024
MAX_FINAL_ARGV_BYTES = 64 * 1024
MAX_STDOUT_BYTES = 16 * 1024 * 1024
MAX_STDERR_BYTES = 64 * 1024
MAX_SECONDS = 60
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class ExternalAdapterError(ValueError):
    """Fixed public failure, never raw adapter output or private argument text."""


@dataclass(frozen=True)
class TrustedExternalResult:
    stdout: bytes
    receipt: dict[str, Any]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ExternalAdapterError(message)


def _digest(value: object) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _platform_supported() -> bool:
    # waitid(WNOWAIT) lets us inspect exit without reaping the session leader.
    # The PID cannot be recycled into another process group before cleanup.
    return (os.name == "posix"
            and all(hasattr(os, name) for name in ("waitid", "P_PID", "WEXITED", "WNOHANG",
                                                   "WNOWAIT", "killpg", "set_blocking"))
            and signal.getsignal(signal.SIGCHLD) == signal.SIG_DFL)


def _source_paths(paths: Sequence[str]) -> tuple[list[str], set[str]]:
    _require(isinstance(paths, (tuple, list)) and 1 <= len(paths) <= MAX_SOURCE_FILES,
             "Provide 1–256 explicit source paths; no source discovery is performed.")
    files: dict[str, str] = {}
    dirs: dict[str, str] = {}
    result: list[str] = []

    def key(path: str) -> str:
        return unicodedata.normalize("NFC", path.casefold())

    for path in paths:
        _require(type(path) is str and bool(path) and len(path) <= MAX_PATH_BYTES and printable(path),
                 "Source paths must be bounded canonical repository-relative names.")
        try:
            parts = path.split("/")
            _require(len(path.encode("utf-8")) <= MAX_PATH_BYTES and len(parts) <= 64
                     and all(allowed(part) for part in parts),
                     "Source paths must be safe canonical repository-relative slash paths.")
        except UnicodeError:
            raise ExternalAdapterError("Source paths must be UTF-8.") from None
        identity = key(path)
        _require(identity not in files and identity not in dirs,
                 "Source inventory contains duplicate, aliased or file/directory-conflicting paths.")
        files[identity] = path
        result.append(path)
        for depth in range(1, len(parts)):
            parent = "/".join(parts[:depth])
            parent_key = key(parent)
            _require(parent_key not in files and (parent_key not in dirs or dirs[parent_key] == parent),
                     "Source inventory contains aliased or file/directory-conflicting paths.")
            dirs[parent_key] = parent
            _require(len(dirs) <= MAX_SOURCE_DIRECTORIES, "Source directory inventory exceeds its bound.")
    return result, set(dirs.values())


def _arguments(argv: Sequence[str], paths: list[str]) -> list[str]:
    _require(isinstance(argv, (list, tuple)) and len(argv) <= MAX_ARGUMENTS,
             "Supply only an explicit bounded list of literal argument tokens.")
    result: list[str] = []
    total = 0
    for token in argv:
        _require(type(token) is str and len(token) <= MAX_ARGUMENT_BYTES and printable(token),
                 "Adapter argument tokens must be bounded printable UTF-8 strings.")
        try:
            size = len(token.encode("utf-8"))
        except UnicodeError:
            raise ExternalAdapterError("Adapter argument tokens must be UTF-8.") from None
        _require(size <= MAX_ARGUMENT_BYTES, "Adapter argument token exceeds its byte bound.")
        total += size + 1
        _require(total <= MAX_USER_ARGV_BYTES, "Explicit adapter arguments exceed their aggregate bound.")
        result.append(token)
    # Prefix every filename with './' so a legal file beginning with '-' or
    # '@' cannot become an option or a common response-file argument.
    result.extend("./" + path for path in paths)
    _require(sum(len(arg.encode("utf-8")) + 1 for arg in result) <= MAX_FINAL_ARGV_BYTES,
             "Adapter invocation exceeds the total argument byte bound.")
    return result


def _verified_executable(executable: Path, expected: str) -> bytes:
    _require(isinstance(executable, Path) and executable.is_absolute(),
             "Choose one explicit absolute trusted executable path; no PATH discovery.")
    _require(type(expected) is str and _SHA256.fullmatch(expected) is not None,
             "Specify the exact lowercase SHA-256 of the trusted executable.")
    info = executable.lstat()
    _require(stat.S_ISREG(info.st_mode) and bool(info.st_mode & 0o111)
             and not bool(info.st_mode & (stat.S_ISUID | stat.S_ISGID)),
             "Trusted executable must be an unlinked regular executable without set-ID bits.")
    # The anchored reader rejects symlinks, hardlinks, unsafe selected names,
    # linked parents and changing file identity. No mode bits from the original
    # are propagated. The launched file is the digest-verified copy, not the
    # original path after a hash/check race.
    data = read_selected_bytes(executable, MAX_EXECUTABLE_BYTES)
    _require(bool(data) and sha256(data).hexdigest() == expected, "Trusted executable SHA-256 mismatch.")
    if data.startswith(b"#!"):
        first = data.split(b"\n", 1)[0]
        fields = first[2:].split()
        _require(len(first) <= 255 and bool(fields) and fields[0].startswith(b"/")
                 and fields[0].rsplit(b"/", 1)[-1] != b"env",
                 "Trusted script requires an explicit absolute interpreter shebang, not interpreter discovery.")
    return data


def _environment(home: Path, tmp: Path) -> dict[str, str]:
    # Never extend inherited environment. Python wrappers can use a pinned
    # absolute interpreter in their shebang, not a discovered interpreter.
    # Empty PATH is deliberate. Caller-trusted code can still choose to read
    # its host environment or dependencies outside this copied workspace.
    return {"HOME": str(home), "XDG_CONFIG_HOME": str(home), "XDG_CACHE_HOME": str(home),
            "TMPDIR": str(tmp), "TMP": str(tmp), "TEMP": str(tmp), "PATH": "",
            "LC_ALL": "C", "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1"}


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    _require(remaining > 0, "Trusted adapter exceeded its time limit; no report accepted.")
    return remaining


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        raise ExternalAdapterError("Could not clean up the trusted adapter process group.") from None


def _capture(command: list[str], cwd: Path, home: Path, tmp: Path, deadline: float) -> tuple[int, bytes]:
    _remaining(deadline)
    process = subprocess.Popen(command, cwd=cwd, env=_environment(home, tmp),
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               shell=False, close_fds=True, start_new_session=True, umask=0o077)
    assert process.stdout is not None and process.stderr is not None
    streams = (process.stdout, process.stderr)
    output = (bytearray(), bytearray())
    limits = (MAX_STDOUT_BYTES, MAX_STDERR_BYTES)
    leader_owned = True

    def receive(selector: selectors.BaseSelector, key: selectors.SelectorKey) -> bool:
        try:
            raw = os.read(key.fd, 65536)
        except BlockingIOError:
            return False
        if not raw:
            selector.unregister(key.fd)
            return True
        index = int(key.data)
        _require(len(output[index]) + len(raw) <= limits[index],
                 "Trusted adapter exceeded its output limit; no report accepted.")
        output[index].extend(raw)
        return True

    try:
        with selectors.DefaultSelector() as selector:
            for index, stream in enumerate(streams):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream.fileno(), selectors.EVENT_READ, index)
            while True:
                remaining = _remaining(deadline)
                # Never call Popen.poll()/wait() here. Keep the leader's PID
                # reserved until its process group is signalled. A competing
                # SIGCHLD reaper is not a supported caller environment.
                try:
                    status = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                except ChildProcessError:
                    leader_owned = False
                    raise ExternalAdapterError("Trusted adapter child ownership was lost; no report accepted.") from None
                if status is not None and status.si_pid == process.pid:
                    # A completed checker must close stdout/stderr. If a
                    # descendant inherited either pipe, do not accept a
                    # potentially partial output stream, even if JSON parses.
                    for key in list(selector.get_map().values()):
                        while key.fd in selector.get_map():
                            _remaining(deadline)
                            _require(receive(selector, key),
                                     "Trusted adapter exited with open descendant output pipes; no report accepted.")
                    break
                if selector.get_map():
                    for key, _ in selector.select(timeout=min(remaining, 0.05)):
                        receive(selector, key)
                else:
                    # The checker may have closed its output before it exits.
                    time.sleep(min(remaining, 0.05))
    finally:
        # The leader is still unreaped here unless an external reaper violated
        # our caller contract. Kill the original process group, including
        # ordinary child processes, before reaping and closing pipes. A program
        # with caller privileges can deliberately detach/escape this group.
        try:
            if leader_owned:
                _kill_group(process.pid)
        finally:
            for stream in streams:
                stream.close()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                raise ExternalAdapterError("Trusted adapter process cleanup did not finish; no report accepted.") from None

    _require(not output[1], "Trusted adapter wrote stderr; no report accepted. Run it yourself to inspect diagnostics.")
    _require(process.returncode in (0, 1), "Trusted adapter did not complete with an expected status (0 or 1).")
    _require(bool(output[0]), "Trusted adapter emitted no diagnostic report.")
    assert process.returncode is not None
    return process.returncode, bytes(output[0])


def _verify_copied_inventory(cwd: Path, paths: list[str], directories: set[str]) -> None:
    # Do not wander through unexpected entries or follow any introduced link.
    # Iterate only the exact expected directory inventory; abort on the first
    # unexpected name/type (rather than reading arbitrary output trees).
    expected = set(paths)
    for relative in ("", *sorted(directories)):
        folder = cwd / relative
        _require(stat.S_ISDIR(folder.lstat().st_mode), "Trusted adapter changed its copied source directory.")
        with os.scandir(folder) as entries:
            for item in entries:
                child = relative + "/" + item.name if relative else item.name
                if child in directories:
                    _require(item.is_dir(follow_symlinks=False), "Trusted adapter changed its copied source directory.")
                else:
                    _require(child in expected and item.is_file(follow_symlinks=False),
                             "Trusted adapter changed its copied source inventory.")


def run_trusted_external(executable: Path, executable_sha256: str, argv: Sequence[str],
                         source_paths: Sequence[str], source_root: Path, *,
                         attest_execution: bool = False, timeout_seconds: int = 30) -> TrustedExternalResult:
    """Capture one trusted external diagnostic report, never certify a gate.

    Only explicit provided source files are copied; each is appended to argv
    as a literal './path' argument in caller order. All option tokens are
    caller-provided and hashed, not inferred from configuration or a patch.
    The report decoder and scope association must validate stdout separately.
    An executable return code of 0 or 1 alone is not a coverage/quality verdict.
    """
    _require(attest_execution is True,
             "Explicitly attest trusted local execution (with caller privileges; NOT an OS sandbox), or provide a saved report.")
    _require(_platform_supported(),
             "Trusted executable process-group cleanup is unavailable on this platform; run the adapter yourself and provide a saved report.")
    _require(type(timeout_seconds) is int and 1 <= timeout_seconds <= MAX_SECONDS,
             "Trusted adapter timeout must be an integer from 1 to 60 seconds.")
    _require(isinstance(source_root, Path), "Provide an explicit local source root.")
    deadline = time.monotonic() + timeout_seconds
    try:
        paths, directories = _source_paths(source_paths)
        args = _arguments(argv, paths)
        exe = _verified_executable(executable, executable_sha256)
        sources: list[dict[str, Any]] = []
        total = 0
        with tempfile.TemporaryDirectory(prefix="coverwhy-external-") as private:
            # Resolve the newly created private workspace, never the supplied
            # original file/root paths; /tmp can be an OS standard alias.
            scratch = Path(private).resolve(strict=True)
            cwd, home, tmp = scratch / "sources", scratch / "home", scratch / "temporary"
            for directory in (cwd, home, tmp):
                directory.mkdir(mode=0o700)
            copied_exe = scratch / "adapter"
            copied_exe.write_bytes(exe)
            copied_exe.chmod(0o500)
            for path in paths:
                _remaining(deadline)
                original = source_root / path
                _require(original.absolute() != executable, "Executable cannot be part of the selected source inventory.")
                data = read_selected_bytes(original, MAX_FILE_BYTES)
                total += len(data)
                _require(total <= MAX_SOURCE_BYTES, "Trusted adapter source snapshot exceeds its aggregate byte bound.")
                target = cwd / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                target.chmod(0o400)
                sources.append({"path": path, "sha256": sha256(data).hexdigest(), "bytes": len(data)})
            rc, stdout = _capture([str(copied_exe), *args], cwd, home, tmp, deadline)
            _verify_copied_inventory(cwd, paths, directories)
            for item in sources:
                _remaining(deadline)
                path = item["path"]
                # Bind the output to the offered copy, not a mutated input.
                snapshot = read_selected_bytes(cwd / path, MAX_FILE_BYTES)
                original_bytes = read_selected_bytes(source_root / path, MAX_FILE_BYTES)
                _require(len(snapshot) == item["bytes"] and sha256(snapshot).hexdigest() == item["sha256"]
                         and original_bytes == snapshot,
                         "Trusted adapter source snapshot changed during review; no report accepted.")
            # Check the executable copy did not change during execution. This
            # is a postcondition, not a security guarantee against a process
            # executing other code or modifying/replacing then restoring bytes.
            _require(sha256(read_selected_bytes(copied_exe, MAX_EXECUTABLE_BYTES)).hexdigest() == executable_sha256,
                     "Trusted adapter executable copy changed during review; no report accepted.")
            _remaining(deadline)
        return TrustedExternalResult(stdout, {
            "kind": "explicit_trusted_external_executable",
            "executable_sha256": executable_sha256,
            "argv_sha256": _digest(args),
            "source_files": sources,
            "source_scope_sha256": _digest(sources),
            "stdout_sha256": sha256(stdout).hexdigest(),
            "exit_code": rc,
            "source_snapshot_verified": True,
            "caller_attested_execution": True,
            "report_provenance_verified": False,
            "isolation": "copied_sources_not_os_sandbox",
        })
    except ExternalAdapterError:
        raise
    except (EvidenceIOError, OSError, ValueError, TypeError, UnicodeError, OverflowError, subprocess.SubprocessError):
        raise ExternalAdapterError("Unable to complete bounded trusted adapter review; no report accepted.") from None
