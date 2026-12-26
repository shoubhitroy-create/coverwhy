"""Bounded local CI-log ingestion. No fetches, extraction, or shell commands.

Inputs must be UTF-8 text. Line numbers refer to physical LF/CRLF records.
Redaction is best effort, *not* permission to publish a log: arbitrary secrets,
internal names and personal data can still be present. Prefer fixed diagnoses
and line numbers over excerpts. An explicitly selected local path may reside on
a filesystem mounted by the OS; we neither discover nor follow log references.
"""
from __future__ import annotations

import os
import re
import stat
import sys
import unicodedata
from typing import BinaryIO, TextIO, Union

MAX_BYTES = 8 * 1024 * 1024
MAX_LINES = 100_000
MAX_LINE_BYTES = 64 * 1024
_MASK = "[REDACTED]"
_SAFE_ASCII = re.compile(r"^[ -~]*\Z")
_KEY = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")
_END_KEY = re.compile(r"-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----")
_AUTH = re.compile(r"\b(?:proxy-authorization|authorization|set-cookie|cookie)\s*:", re.I)
# Once an assignment is found withhold the rest of that line; shell quoting,
# whitespace, and separators are not reliable boundaries for a secret.
_FIELD = (r"(?:[a-z0-9]+[_-]){0,6}"
          r"(?:password|passwd|token|secret|api[_-]?key|access[_-]?key(?:[_-]?id)?|credential)")
_ASSIGN = re.compile(r"(?i)(?<![\w-])" + _FIELD + r"[\"']?\s*[:=]")
_OPTION = re.compile(r"(?i)(?<![\w-])--" + _FIELD + r"(?:[=\s]|$)")
_TOKEN = re.compile(
    r"\b(?:gh[pousr]_[a-zA-Z0-9_]{12,}|github_pat_[a-zA-Z0-9_]{12,}"
    r"|glpat-[a-zA-Z0-9_-]{12,}|xox[baprs]-[a-zA-Z0-9-]{8,}"
    r"|AKIA[A-Z0-9]{16}|ASIA[A-Z0-9]{16})"
)
_USERINFO = re.compile(r"(?i)([a-z][a-z0-9+.-]{0,20}://)[^\s/@?#]+@")
_BEARER = re.compile(r"(?i)\b(Bearer|Basic) +[a-zA-Z0-9+/_=.-]{8,}")
_URL = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")


class LogInputError(ValueError):
    """A diagnostic suitable for display, without the input path or log content."""


def _strip_line(line: str, state: str) -> tuple[str, str]:
    if state == "" and _SAFE_ASCII.fullmatch(line):
        return line, ""
    out = []
    for ch in line:
        if state == "string":
            if ch in ("\x07", "\x9c"):
                state = ""
            elif ch == "\x1b":
                state = "string-esc"
        elif state == "string-esc":
            state = "" if ch in ("\\", "\x07", "\x9c") else ("string-esc" if ch == "\x1b" else "string")
        elif state == "esc":
            if ch == "[":
                state = "csi"
            elif ch in "]PX^_":
                state = "string"
            elif " " <= ch <= "/":
                state = "intermediate"
            else:
                state = "esc" if ch == "\x1b" else ""
        elif state == "intermediate":
            if not " " <= ch <= "/":
                state = ""
        elif state == "csi":
            if "@" <= ch <= "~":
                state = ""
            elif ch == "\x1b":
                state = "esc"
        elif ch == "\x1b":
            state = "esc"
        elif ch == "\x9b":
            state = "csi"
        elif ch in "\x90\x98\x9d\x9e\x9f":
            state = "string"
        elif ch in "\r\t":
            out.append(" ")
        elif ch.isascii():
            if " " <= ch <= "~":
                out.append(ch)
        elif unicodedata.category(ch) not in {"Cc", "Cf", "Cs", "Zl", "Zp"}:
            out.append(ch)
    return "".join(out), state


def normalize_text(text: str) -> str:
    """Strip terminal controls across lines, retaining physical line boundaries."""
    lines = []
    state = ""
    for line in text.split("\n"):
        cleaned, state = _strip_line(line.removesuffix("\r"), state)
        lines.append(cleaned)
    return "\n".join(lines)


def _redact_line(line: str, in_key: bool) -> tuple[str, bool]:
    if in_key or _KEY.search(line):
        return _MASK, _END_KEY.search(line) is None
    # Remove the earliest matching sensitive assignment/header and its value.
    matches = [m.start() for pat in (_AUTH, _ASSIGN, _OPTION) if (m := pat.search(line))]
    if matches:
        line = line[:min(matches)] + _MASK
    line = _TOKEN.sub(_MASK, line)
    line = _USERINFO.sub(lambda m: m.group(1) + _MASK + "@", line)
    return _BEARER.sub(lambda m: m.group(1) + " " + _MASK, line), False


def redact_text(text: str) -> str:
    """Return normalized text with common credentials masked; not anonymization."""
    lines = []
    in_key = False
    for line in normalize_text(text).split("\n"):
        redacted, in_key = _redact_line(line, in_key)
        lines.append(redacted)
    return "\n".join(lines)


def _read(stream: Union[BinaryIO, TextIO]) -> list[str]:
    lines: list[str] = []
    size = 0
    state = ""
    in_key = False
    while True:
        record = stream.readline(MAX_LINE_BYTES + 2)
        if not record:
            if state:
                raise LogInputError("log ends inside a terminal control sequence; export the job as plain text")
            return lines
        if len(lines) >= MAX_LINES:
            raise LogInputError(f"log exceeds {MAX_LINES} lines; select one job or step")
        raw = record.encode("utf-8") if isinstance(record, str) else record
        size += len(raw)
        if size > MAX_BYTES:
            raise LogInputError(f"log exceeds {MAX_BYTES} bytes; select one job or step")
        if raw.endswith(b"\n"):
            raw = raw[:-1].removesuffix(b"\r")
        if len(raw) > MAX_LINE_BYTES:
            raise LogInputError(f"log line {len(lines) + 1} exceeds {MAX_LINE_BYTES} bytes; use a plain-text job log")
        try:
            decoded = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise LogInputError(f"log line {len(lines) + 1} is not UTF-8; export a UTF-8 text log") from None
        if "\0" in decoded:
            raise LogInputError(f"log line {len(lines) + 1} contains a NUL; export a UTF-8 text log")
        line, state = _strip_line(decoded, state)
        line, in_key = _redact_line(line, in_key)
        lines.append(line)


def read_log(path: str) -> list[str]:
    """Read a named local regular file (not a symlink) or '-' for standard input."""
    if path == "-":
        return _read(getattr(sys.stdin, "buffer", sys.stdin))
    if not path or _URL.match(path) or path.replace("\\", "/").startswith(("//", "/??/")):
        raise LogInputError("select a local UTF-8 log file, or '-' for standard input")
    before = os.lstat(path)
    if not stat.S_ISREG(before.st_mode) or getattr(before, "st_file_attributes", 0) & getattr(
        stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
    ):
        raise LogInputError("select a regular log file, not a directory, link or device")
    if before.st_size > MAX_BYTES:
        raise LogInputError(f"log exceeds {MAX_BYTES} bytes; select one job or step")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        after = os.fstat(stream.fileno())
        if not stat.S_ISREG(after.st_mode) or not os.path.samestat(before, after):
            raise LogInputError("log changed while opening; select a stable, regular file")
        return _read(stream)
