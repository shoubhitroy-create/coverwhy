"""Opt-in bounded saved-log input: gzip, ZIP member, BOM, progress, tail window.

No archive extraction, external processes, network, or content-driven file reads.
The caller must keep original logs private and never emit the returned strings
as public excerpts. The only intentional name disclosure is an explicit ZIP
listing. All input errors omit path and content.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import stat
import struct
import sys
import unicodedata
import zipfile
import zlib
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from typing import BinaryIO, Iterator, Optional

from log_input import (
    MAX_BYTES, MAX_LINE_BYTES, MAX_LINES, LogInputError,
    _redact_line, _strip_line, _URL,
)

MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
MAX_MEMBERS = 512
MAX_DIRECTORY_BYTES = 1024 * 1024
MAX_ZIP_UNCOMPRESSED_BYTES = 128 * 1024 * 1024
_EOCD = struct.Struct("<4s4H2LH")
_HEADER = struct.Struct("<4s5H3L2H")
_DESCRIPTOR = struct.Struct("<3L")
_ZIP_MAGIC = b"PK\x03\x04"
_END_MAGIC = b"PK\x05\x06"
_UTF16_LE = b"\xff\xfe"
_UTF16_BE = b"\xfe\xff"
_UTF8_BOM = b"\xef\xbb\xbf"
_INVALID_NAMES = {'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$'} | {
    prefix + suffix for prefix in ('COM', 'LPT') for suffix in '123456789¹²³'
}


@dataclass
class LogReadResult:
    lines: list[str]
    source_format: str
    encoding: str
    partial: bool
    omitted_prefix_bytes: int
    line_reference: str
    overwritten_lines: int


@dataclass(frozen=True)
class LogMember:
    name: str
    size: int


@dataclass(frozen=True)
class _ZipRecord:
    info: zipfile.ZipInfo
    data_offset: int


@contextmanager
def _open_regular(path: str) -> Iterator[tuple[BinaryIO, os.stat_result]]:
    if not path or _URL.match(path) or path.replace("\\", "/").startswith(("//", "/??/")):
        raise LogInputError("select a local regular log file")
    try:
        before = os.lstat(path)
        if (
            not stat.S_ISREG(before.st_mode)
            or getattr(before, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        ):
            raise LogInputError("select a regular log file, not a directory, link or device")
        flags = os.O_RDONLY
        for flag in ("O_BINARY", "O_NOFOLLOW", "O_NONBLOCK"):
            flags |= getattr(os, flag, 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            after = os.fstat(stream.fileno())
            if not stat.S_ISREG(after.st_mode) or not os.path.samestat(before, after):
                raise LogInputError("log changed while opening; select a stable, regular file")
            yield stream, after
            end = os.fstat(stream.fileno())
            if (
                end.st_size != after.st_size
                or end.st_mtime_ns != after.st_mtime_ns
                or end.st_ctime_ns != after.st_ctime_ns
            ):
                raise LogInputError("log changed while reading; select a stable, saved log")
    except LogInputError:
        raise
    except (OSError, ValueError):
        raise LogInputError("cannot read this file; check the path and read permission") from None


def _bounded_read(stream: BinaryIO, maximum: int) -> bytes:
    # A BufferedReader's bounded read returns at most the requested byte count.
    payload = stream.read(maximum + 1)
    if len(payload) > maximum:
        raise LogInputError(f"log input exceeds {maximum} bytes; select one job or step")
    return payload


def _inflate(payload: bytes, wbits: int, maximum: int) -> bytes:
    try:
        obj = zlib.decompressobj(wbits)
        out = obj.decompress(payload, maximum + 1)
    except zlib.error:
        raise LogInputError("compressed log is corrupt or unsupported") from None
    if len(out) > maximum:
        raise LogInputError(f"expanded log exceeds {maximum} bytes; select one job or step")
    if not obj.eof or obj.unconsumed_tail or obj.unused_data:
        raise LogInputError("compressed log is incomplete or contains extra streams/data")
    return out


def _validate_name(name: str, is_dir: bool) -> str:
    if (
        not name or len(name) > 1024 or "\\" in name
        or name.startswith("/") or name.endswith("/") != is_dir
        or any(c in '<>:"|?*' or unicodedata.category(c).startswith("C")
               or unicodedata.category(c) in {"Zl", "Zp"} for c in name)
    ):
        raise LogInputError("ZIP has an unsafe member name")
    components = name.rstrip("/").split("/")
    if any(
        not c or c in {".", ".."} or c.endswith((".", " "))
        or c.split(".")[0].upper() in _INVALID_NAMES
        for c in components
    ):
        raise LogInputError("ZIP has an unsafe member name")
    return unicodedata.normalize("NFC", name.rstrip("/")).casefold()


def _read_directory_end(payload: bytes) -> tuple[int, int]:
    """Reject ZIP64/split archives and bound central-directory parsing up front."""
    eos = payload.rfind(_END_MAGIC, max(0, len(payload) - 65_557))
    if eos < 0 or len(payload) - eos < _EOCD.size:
        raise LogInputError("ZIP directory is missing or incomplete")
    _, disk, cd_disk, disk_entries, entries, size, offset, comment = _EOCD.unpack_from(payload, eos)
    if disk or cd_disk or disk_entries != entries or entries == 0xffff:
        raise LogInputError("split or ZIP64 log archives are unsupported")
    if entries > MAX_MEMBERS or size > MAX_DIRECTORY_BYTES:
        raise LogInputError("ZIP member count or central directory exceeds its limit")
    if eos + _EOCD.size + comment != len(payload) or offset + size != eos:
        raise LogInputError("ZIP directory is malformed or uses an unsupported layout")
    return entries, offset


def _check_member_header(payload: bytes, info: zipfile.ZipInfo, upper: int) -> int:
    start = info.header_offset
    if not 0 <= start <= upper - _HEADER.size:
        raise LogInputError("ZIP has malformed or overlapping members")
    sig, _, flags, method, _, _, crc, compressed, size, name_len, extra_len = _HEADER.unpack_from(payload, start)
    name_start = start + _HEADER.size
    data_start = name_start + name_len + extra_len
    data_end = data_start + info.compress_size
    if (
        sig != _ZIP_MAGIC or flags != info.flag_bits or method != info.compress_type
        or data_start > upper or data_end > upper
    ):
        raise LogInputError("ZIP has malformed or overlapping members")
    try:
        name = payload[name_start:name_start + name_len].decode("utf-8" if flags & 0x800 else "cp437")
    except UnicodeDecodeError:
        raise LogInputError("ZIP member name encoding is invalid") from None
    if name != info.orig_filename:
        raise LogInputError("ZIP member names disagree")
    expected = (info.CRC, info.compress_size, info.file_size)
    if flags & 8:
        # Streaming writers may leave CRC and sizes zero in local header.
        if any(actual not in (0, want) for actual, want in zip((crc, compressed, size), expected)):
            raise LogInputError("ZIP member size or checksum fields disagree")
        descriptor_start = data_end
        if payload[descriptor_start:descriptor_start + 4] == b"PK\x07\x08":
            descriptor_start += 4
        if descriptor_start + _DESCRIPTOR.size != upper:
            raise LogInputError("ZIP data descriptor is malformed or unsupported")
        if _DESCRIPTOR.unpack_from(payload, descriptor_start) != expected:
            raise LogInputError("ZIP data descriptor disagrees with directory")
    elif (crc, compressed, size) != expected or data_end != upper:
        raise LogInputError("ZIP member fields or archive layout disagree")
    return data_start


def _zip_records(payload: bytes) -> list[_ZipRecord]:
    entries, offset = _read_directory_end(payload)
    try:
        with zipfile.ZipFile(io.BytesIO(payload), "r") as archive:
            infos = archive.infolist()
    except (zipfile.BadZipFile, UnicodeDecodeError, OSError, ValueError, NotImplementedError, OverflowError):
        raise LogInputError("ZIP directory is corrupt or unsupported") from None
    if len(infos) != entries:
        raise LogInputError("ZIP directory count is inconsistent")
    seen: dict[str, bool] = {}
    total = 0
    for info in infos:
        # Permit directory records but reject anything not a regular file/directory.
        is_dir = info.is_dir()
        mode = stat.S_IFMT((info.external_attr >> 16) & 0xffff)
        if (
            mode not in (0, stat.S_IFDIR if is_dir else stat.S_IFREG)
            or info.external_attr & 0x400  # Windows FILE_ATTRIBUTE_REPARSE_POINT
            or bool(info.external_attr & 0x10) and not is_dir
        ):
            raise LogInputError("ZIP contains a linked or special member")
        if info.flag_bits & ~0x80e or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise LogInputError("ZIP contains encrypted or unsupported data")
        if info.volume or info.extract_version >= 45:
            raise LogInputError("split or ZIP64 log archives are unsupported")
        if is_dir and (info.file_size != 0 or info.CRC != 0):
            raise LogInputError("ZIP directory member contains data")
        if not 0 <= info.file_size <= MAX_BYTES or not 0 <= info.compress_size <= MAX_ARCHIVE_BYTES:
            raise LogInputError("ZIP member exceeds its size limit")
        total += info.file_size
        if total > MAX_ZIP_UNCOMPRESSED_BYTES:
            raise LogInputError("ZIP expanded total exceeds its limit")
        key = _validate_name(info.orig_filename, is_dir)
        if key in seen:
            raise LogInputError("ZIP contains duplicate or ambiguous member names")
        seen[key] = is_dir
    for key in seen:
        parts = key.split("/")
        for end in range(1, len(parts)):
            if seen.get("/".join(parts[:end])) is False:
                raise LogInputError("ZIP file and directory member names conflict")
    ordered = sorted(infos, key=lambda i: i.header_offset)
    if ordered and ordered[0].header_offset != 0:
        raise LogInputError("ZIP has an unsupported prefix")
    records = []
    for i, info in enumerate(ordered):
        upper = ordered[i + 1].header_offset if i + 1 < len(ordered) else offset
        records.append(_ZipRecord(info, _check_member_header(payload, info, upper)))
    return records


def _read_member(payload: bytes, member: str) -> bytes:
    records = _zip_records(payload)
    selected = next((record for record in records if record.info.orig_filename == member
                     and not record.info.is_dir()), None)
    if selected is None:
        raise LogInputError("ZIP member not found; list members and choose one named log")
    info = selected.info
    compressed = payload[selected.data_offset:selected.data_offset + info.compress_size]
    if info.compress_type == zipfile.ZIP_STORED:
        out = compressed
    else:
        out = _inflate(compressed, -15, info.file_size)
    if len(out) != info.file_size or zlib.crc32(out) != info.CRC:
        raise LogInputError("ZIP member size or checksum does not match")
    return out


def list_zip_members(path: str) -> list[LogMember]:
    """List validated file members of an explicitly named ZIP, without decoding payloads."""
    if path == "-":
        raise LogInputError("ZIP listing needs a named local archive")
    with _open_regular(path) as (stream, st):
        if st.st_size > MAX_ARCHIVE_BYTES:
            raise LogInputError("ZIP archive exceeds its compressed size limit")
        payload = _bounded_read(stream, MAX_ARCHIVE_BYTES)
        records = _zip_records(payload)
        return [LogMember(r.info.orig_filename, r.info.file_size) for r in records if not r.info.is_dir()]


def _encoding(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\xff\xfe\x00\x00") or data.startswith(b"\x00\x00\xfe\xff"):
        raise LogInputError("UTF-32 logs are unsupported; export UTF-8 text instead")
    for bom, name in ((_UTF16_LE, "utf-16-le"), (_UTF16_BE, "utf-16-be"), (_UTF8_BOM, "utf-8-sig")):
        if data.startswith(bom):
            return name, data[len(bom):].decode("utf-8" if name == "utf-8-sig" else name)
    return "utf-8", data.decode("utf-8")


def _decode_lines(data: bytes) -> tuple[list[str], str, int]:
    if len(data) > MAX_BYTES:
        raise LogInputError(f"expanded log exceeds {MAX_BYTES} bytes; select one job or step")
    try:
        encoding, text = _encoding(data)
    except UnicodeDecodeError:
        raise LogInputError("log is not valid UTF-8 or BOM-marked UTF-16; export UTF-8 text") from None
    if "\0" in text:
        raise LogInputError("log contains NUL; export a plain-text job log")
    # Normalized input to pre-existing engines keeps the same UTF-8 budget.
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise LogInputError("decoded log exceeds its text size limit")
    count = text.count("\n") + bool(text and not text.endswith("\n"))
    if count > MAX_LINES:
        raise LogInputError(f"log exceeds {MAX_LINES} lines; select one job or step")
    if not text:
        return [], encoding, 0
    lines = []
    state = ""
    in_key = False
    overwritten_lines = 0
    for n, physical in enumerate(text.removesuffix("\n").split("\n"), 1):
        physical = physical.removesuffix("\r")
        if len(physical.encode("utf-8")) > MAX_LINE_BYTES:
            raise LogInputError(f"log line {n} exceeds {MAX_LINE_BYTES} bytes; select a shorter job record")
        # CR progress redraws are not extra log events. Retain the last visible
        # nonblank frame, and count records whose preceding frames were omitted.
        frame = ""
        prior = False
        overwritten = False
        parts = physical.split("\r")
        pieces = []
        for index, part in enumerate(parts):
            cleaned, state = _strip_line(part, state)
            pieces.append(cleaned)
            # CRs inside terminal control payloads are not visible redraws.
            if state and index < len(parts) - 1:
                continue
            clean, in_key = _redact_line("".join(pieces), in_key)
            pieces.clear()
            if clean.strip():
                overwritten |= prior
                prior = True
                frame = clean
        lines.append(frame)
        overwritten_lines += int(overwritten)
    if state:
        raise LogInputError("log ends inside a terminal control sequence; export plain text")
    return lines, encoding, overwritten_lines


def _format(prefix: bytes, path: str) -> str:
    name = path.lower()
    if prefix.startswith((_ZIP_MAGIC, _END_MAGIC)) or name.endswith(".zip"):
        return "zip"
    if prefix.startswith(b"\x1f\x8b") or name.endswith((".gz", ".gzip")):
        return "gzip"
    return "plain"


def _tail(stream: BinaryIO, st: os.stat_result, amount: int) -> tuple[bytes, int]:
    if st.st_size <= amount:
        return _bounded_read(stream, amount), 0
    # Partial UTF-16 seeking requires more elaborate code unit alignment. Do not
    # guess an encoding or silently reinterpret the suffix.
    if stream.read(4).startswith((_UTF16_LE, _UTF16_BE, b"\x00\x00\xfe\xff")):
        raise LogInputError("tail windows only support UTF-8 logs; export UTF-8 text")
    start = st.st_size - amount
    stream.seek(start - 1)
    preceding = stream.read(1)
    data = _bounded_read(stream, amount)
    if preceding != b"\n":
        index = data.find(b"\n")
        if index < 0 or index == len(data) - 1:
            raise LogInputError("tail window has no complete line; increase the window or export one step")
        data = data[index + 1:]
        start += index + 1
    # A UTF-8 BOM in the suffix is not a file BOM. The normalizer strips
    # format marks; metadata for a partial window remains UTF-8.
    return data, start


def read_log_extended(
    path: str, *, member: Optional[str] = None, tail_bytes: Optional[int] = None,
) -> LogReadResult:
    """Analyze one local log in memory; return metadata for honest reporting."""
    omitted = 0
    if tail_bytes is not None and (type(tail_bytes) is not int or not 1 <= tail_bytes <= MAX_BYTES):
        raise LogInputError(f"tail window must be 1 to {MAX_BYTES} bytes")
    if member is not None and tail_bytes is not None:
        raise LogInputError("tail windows cannot be used on ZIP members")
    if path == "-":
        if tail_bytes is not None or member is not None:
            raise LogInputError("tail windows and ZIP members require a named local file")
        if sys.stdin.isatty():
            raise LogInputError("standard input requires piped or redirected log bytes")
        source = getattr(sys.stdin, "buffer", None)
        if source is None:
            text = sys.stdin.read(MAX_BYTES + 1)
            if len(text) > MAX_BYTES:
                raise LogInputError("log exceeds its text size limit")
            try:
                payload = text.encode("utf-8")
            except UnicodeEncodeError:
                raise LogInputError("standard input contains unsupported text") from None
            if len(payload) > MAX_BYTES:
                raise LogInputError("log exceeds its text size limit")
        else:
            payload = _bounded_read(source, MAX_ARCHIVE_BYTES)
        kind = _format(payload[:4], path)
    else:
        with _open_regular(path) as (stream, st):
            kind = _format(stream.read(4), path)
            stream.seek(0)
            if tail_bytes is not None:
                if kind != "plain":
                    raise LogInputError("tail windows require an uncompressed plain-text file")
                payload, omitted = _tail(stream, st, tail_bytes)
            else:
                limit = MAX_BYTES if kind == "plain" else MAX_ARCHIVE_BYTES
                if st.st_size > limit:
                    raise LogInputError("log exceeds its input size limit; select one job or step")
                payload = _bounded_read(stream, limit)
    if kind == "zip":
        if member is None:
            raise LogInputError("choose a single ZIP member; list members first")
        payload = _read_member(payload, member)
    elif member is not None:
        raise LogInputError("a member can only be selected from a ZIP archive")
    elif kind == "gzip":
        payload = _inflate(payload, 31, MAX_BYTES)
    if omitted and payload.startswith((_UTF16_LE, _UTF16_BE, b"\x00\x00\xfe\xff")):
        raise LogInputError("tail window contains invalid UTF-8; export UTF-8 text")
    lines, encoding, overwritten = _decode_lines(payload)
    if omitted and encoding == "utf-8-sig":
        encoding = "utf-8"
    return LogReadResult(lines, kind, encoding, bool(omitted), omitted,
                         "retained_window" if omitted else "source", overwritten)


def main() -> int:
    """Standalone safe smoke interface (metadata only, no raw log data)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path")
    parser.add_argument("--member")
    parser.add_argument("--tail-bytes", type=int)
    parser.add_argument("--list-members", action="store_true")
    args = parser.parse_args()
    try:
        if args.list_members:
            if args.member is not None or args.tail_bytes is not None:
                raise LogInputError("list members separately from reading a log")
            output = {"private": True, "members": [asdict(item) for item in list_zip_members(args.path)]}
        else:
            result = read_log_extended(args.path, member=args.member, tail_bytes=args.tail_bytes)
            # Intentionally omit normalized lines from the public smoke output.
            output = {
                "line_count": len(result.lines), "source_format": result.source_format,
                "encoding": result.encoding, "partial": result.partial,
                "omitted_prefix_bytes": result.omitted_prefix_bytes, "line_reference": result.line_reference,
                "overwritten_lines": result.overwritten_lines,
            }
        print(json.dumps(output, ensure_ascii=True))
    except LogInputError as exc:
        print(f"log input: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
