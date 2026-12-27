"""Offline inspection and exact comparison of saved wheel and npm package artifacts.

Never extracts, installs or executes anything. Sensitive-type member names are
review clues only; their individual payloads are not decoded/hashed and exact
content comparisons become incomplete. All reports are advisory.
"""
from __future__ import annotations

import argparse
import base64
from collections import Counter
import configparser
import csv
from dataclasses import dataclass, field
from contextlib import contextmanager, suppress
from email import policy
from email.parser import Parser
from email.errors import MessageError
import hashlib
import io
import json
import os
import re
import stat
import struct
import sys
import tarfile
import unicodedata
import zipfile
import zlib
from typing import Any, BinaryIO, Iterator, NoReturn, Optional, Sequence

from coverwhy_safe_output import (
    broken_stdout_error as _broken_stdout_error,
    discard_failed_stdout as _discard_failed_stdout,
    stdout_is_pipe as _stdout_is_pipe,
)

MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
MAX_MEMBER_BYTES = 8 * 1024 * 1024
MAX_TAR_BYTES = 64 * 1024 * 1024
MAX_MEMBERS = 4096
MAX_DIRECTORY_BYTES = 4 * 1024 * 1024
MAX_ZIP_UNCOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_METADATA_BYTES = 2 * 1024 * 1024
MAX_FIELD = 8192
_EOCD = struct.Struct("<4s4H2LH")
_HEADER = struct.Struct("<4s5H3L2H")
_DESCRIPTOR = struct.Struct("<3L")
_ZIP_MAGIC = b"PK\x03\x04"
_END_MAGIC = b"PK\x05\x06"
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
_SHA256 = re.compile(r"[0-9a-fA-F]{64}\Z", re.ASCII)
_WHEEL_SHA256 = re.compile(r"sha256=[A-Za-z0-9_-]{43}\Z", re.ASCII)
_INVALID_NAMES = {'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$'} | {
    prefix + suffix for prefix in ('COM', 'LPT') for suffix in '123456789¹²³'
}
_LIMITS = [
    "Saved archive contents only. No installation, execution, resolution, signing or provenance validation.",
    "Member hashes establish equality of inspected bytes, not whether those bytes are trustworthy or safe.",
    "Sensitive filename patterns are heuristic; neither a warning nor absence of warnings establishes actual secret exposure.",
    "Private names and values are withheld by default; review even ordinal references/counts before sharing.",
]


class ArtifactInputError(ValueError):
    """Curated errors omit input paths, member names and untrusted payloads."""


@dataclass(frozen=True)
class _ZipRecord:
    info: zipfile.ZipInfo
    data_offset: int


@contextmanager
def _open_regular(path: str) -> Iterator[tuple[BinaryIO, os.stat_result]]:
    if not path or _URL.match(path) or path.replace("\\", "/").startswith(("//", "/??/")):
        raise ArtifactInputError("select a local regular package file")
    try:
        before = os.lstat(path)
        if (
            not stat.S_ISREG(before.st_mode)
            or getattr(before, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        ):
            raise ArtifactInputError("select a regular package file, not a directory, link or device")
        flags = os.O_RDONLY
        for flag in ("O_BINARY", "O_NOFOLLOW", "O_NONBLOCK"):
            flags |= getattr(os, flag, 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            after = os.fstat(stream.fileno())
            if not stat.S_ISREG(after.st_mode) or not os.path.samestat(before, after):
                raise ArtifactInputError("artifact changed while opening; select a stable, regular file")
            yield stream, after
            end = os.fstat(stream.fileno())
            if (
                end.st_size != after.st_size
                or end.st_mtime_ns != after.st_mtime_ns
                or end.st_ctime_ns != after.st_ctime_ns
            ):
                raise ArtifactInputError("artifact changed while reading; select a stable, saved artifact")
    except ArtifactInputError:
        raise
    except (OSError, ValueError):
        raise ArtifactInputError("cannot read this file; check the path and read permission") from None


def _bounded_read(stream: BinaryIO, maximum: int) -> bytes:
    # A BufferedReader's bounded read returns at most the requested byte count.
    payload = stream.read(maximum + 1)
    if len(payload) > maximum:
        raise ArtifactInputError(f"artifact exceeds {maximum} bytes")
    return payload


def _inflate(payload: bytes, wbits: int, maximum: int) -> bytes:
    try:
        obj = zlib.decompressobj(wbits)
        out = obj.decompress(payload, maximum + 1)
    except zlib.error:
        raise ArtifactInputError("compressed artifact is corrupt or unsupported") from None
    if len(out) > maximum:
        raise ArtifactInputError(f"expanded artifact exceeds {maximum} bytes")
    if not obj.eof or obj.unconsumed_tail or obj.unused_data:
        raise ArtifactInputError("compressed artifact is incomplete or contains extra streams/data")
    return out


def _validate_name(name: str, is_dir: bool) -> str:
    if (
        not name or len(name) > 1024 or "\\" in name
        or name.startswith("/") or name.endswith("//") or name.endswith("/") != is_dir
        or any(c in '<>:"|?*' or unicodedata.category(c).startswith("C")
               or unicodedata.category(c) in {"Zl", "Zp"} for c in name)
    ):
        raise ArtifactInputError("ZIP has an unsafe member name")
    components = name.rstrip("/").split("/")
    if any(
        not c or c in {".", ".."} or c.endswith((".", " "))
        or c.split(".")[0].rstrip(" ").upper() in _INVALID_NAMES
        for c in components
    ):
        raise ArtifactInputError("ZIP has an unsafe member name")
    return unicodedata.normalize("NFC", name.rstrip("/")).casefold()


def _read_directory_end(payload: bytes) -> tuple[int, int]:
    """Reject ZIP64/split archives and bound central-directory parsing up front."""
    eos = payload.rfind(_END_MAGIC, max(0, len(payload) - 65_557))
    if eos < 0 or len(payload) - eos < _EOCD.size:
        raise ArtifactInputError("ZIP directory is missing or incomplete")
    _, disk, cd_disk, disk_entries, entries, size, offset, comment = _EOCD.unpack_from(payload, eos)
    if disk or cd_disk or disk_entries != entries or entries == 0xffff:
        raise ArtifactInputError("split or ZIP64 package archives are unsupported")
    if entries > MAX_MEMBERS or size > MAX_DIRECTORY_BYTES:
        raise ArtifactInputError("ZIP member count or central directory exceeds its limit")
    if eos + _EOCD.size + comment != len(payload) or offset + size != eos:
        raise ArtifactInputError("ZIP directory is malformed or uses an unsupported layout")
    return entries, offset


def _check_member_header(payload: bytes, info: zipfile.ZipInfo, upper: int) -> int:
    start = info.header_offset
    if not 0 <= start <= upper - _HEADER.size:
        raise ArtifactInputError("ZIP has malformed or overlapping members")
    sig, _, flags, method, _, _, crc, compressed, size, name_len, extra_len = _HEADER.unpack_from(payload, start)
    name_start = start + _HEADER.size
    data_start = name_start + name_len + extra_len
    data_end = data_start + info.compress_size
    if (
        sig != _ZIP_MAGIC or flags != info.flag_bits or method != info.compress_type
        or data_start > upper or data_end > upper
    ):
        raise ArtifactInputError("ZIP has malformed or overlapping members")
    try:
        name = payload[name_start:name_start + name_len].decode("utf-8" if flags & 0x800 else "cp437")
    except UnicodeDecodeError:
        raise ArtifactInputError("ZIP member name encoding is invalid") from None
    if name != info.orig_filename:
        raise ArtifactInputError("ZIP member names disagree")
    expected = (info.CRC, info.compress_size, info.file_size)
    if flags & 8:
        # Streaming writers may leave CRC and sizes zero in local header.
        if any(actual not in (0, want) for actual, want in zip((crc, compressed, size), expected)):
            raise ArtifactInputError("ZIP member size or checksum fields disagree")
        descriptor_start = data_end
        if payload[descriptor_start:descriptor_start + 4] == b"PK\x07\x08":
            descriptor_start += 4
        if descriptor_start + _DESCRIPTOR.size != upper:
            raise ArtifactInputError("ZIP data descriptor is malformed or unsupported")
        if _DESCRIPTOR.unpack_from(payload, descriptor_start) != expected:
            raise ArtifactInputError("ZIP data descriptor disagrees with directory")
    elif (crc, compressed, size) != expected or data_end != upper:
        raise ArtifactInputError("ZIP member fields or archive layout disagree")
    return data_start


def _zip_records(payload: bytes) -> list[_ZipRecord]:
    entries, offset = _read_directory_end(payload)
    try:
        with zipfile.ZipFile(io.BytesIO(payload), "r") as archive:
            infos = archive.infolist()
    except (zipfile.BadZipFile, UnicodeDecodeError, OSError, ValueError, NotImplementedError, OverflowError, struct.error):
        raise ArtifactInputError("ZIP directory is corrupt or unsupported") from None
    if len(infos) != entries:
        raise ArtifactInputError("ZIP directory count is inconsistent")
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
            raise ArtifactInputError("ZIP contains a linked or special member")
        if info.flag_bits & ~0x80e or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ArtifactInputError("ZIP contains encrypted or unsupported data")
        if info.volume or info.extract_version >= 45:
            raise ArtifactInputError("split or ZIP64 package archives are unsupported")
        if is_dir and (info.file_size != 0 or info.CRC != 0):
            raise ArtifactInputError("ZIP directory member contains data")
        if not 0 <= info.file_size <= MAX_MEMBER_BYTES or not 0 <= info.compress_size <= MAX_ARCHIVE_BYTES:
            raise ArtifactInputError("ZIP member exceeds its size limit")
        total += info.file_size
        if total > MAX_ZIP_UNCOMPRESSED_BYTES:
            raise ArtifactInputError("ZIP expanded total exceeds its limit")
        key = _validate_name(info.orig_filename, is_dir)
        if key in seen:
            raise ArtifactInputError("ZIP contains duplicate or ambiguous member names")
        seen[key] = is_dir
    for key in seen:
        parts = key.split("/")
        for end in range(1, len(parts)):
            if seen.get("/".join(parts[:end])) is False:
                raise ArtifactInputError("ZIP file and directory member names conflict")
    ordered = sorted(infos, key=lambda i: i.header_offset)
    if ordered and ordered[0].header_offset != 0:
        raise ArtifactInputError("ZIP has an unsupported prefix")
    records = []
    for i, info in enumerate(ordered):
        upper = ordered[i + 1].header_offset if i + 1 < len(ordered) else offset
        records.append(_ZipRecord(info, _check_member_header(payload, info, upper)))
    return records


def _zip_payload(payload: bytes, record: _ZipRecord) -> bytes:
    info = record.info
    compressed = payload[record.data_offset:record.data_offset + info.compress_size]
    out = compressed if info.compress_type == zipfile.ZIP_STORED else _inflate(compressed, -15, info.file_size)
    if len(out) != info.file_size or zlib.crc32(out) != info.CRC:
        raise ArtifactInputError("ZIP member size or checksum does not match")
    return out


@dataclass(frozen=True)
class _TarRecord:
    info: tarfile.TarInfo = field(repr=False)
    data_offset: int


@dataclass(frozen=True)
class Member:
    record: int
    path: str = field(repr=False)
    size: int
    digest: Optional[str] = field(repr=False)
    metadata: tuple[Any, ...] = field(repr=False)
    sensitive_name: bool
    category: str


@dataclass(frozen=True)
class Archive:
    kind: str
    members: dict[str, Member] = field(repr=False)
    archive_digest: Optional[str] = field(repr=False)
    directory_count: int
    compatibility: Optional[dict[str, Any]] = field(repr=False)
    checklist: dict[str, Any]
    record_check: Optional[dict[str, Any]]


def _path_tree(paths: list[tuple[str, bool]]) -> None:
    """Reject aliasing at every ancestor as well as exact file/dir collisions."""
    explicit: dict[str, bool] = {}
    prefixes: dict[str, str] = {}
    for raw, is_dir in paths:
        if raw.endswith("//") or not is_dir and raw.endswith("/"):
            raise ArtifactInputError("archive has a malformed file or directory path")
        canonical = raw.removesuffix("/")
        _validate_name(canonical + ("/" if is_dir else ""), is_dir)
        if canonical in explicit:
            raise ArtifactInputError("archive has duplicate member paths")
        explicit[canonical] = is_dir
        parts = canonical.split("/")
        if len(parts) > 64:
            raise ArtifactInputError("archive member path exceeds its depth limit")
        for i in range(1, len(parts) + 1):
            prefix = "/".join(parts[:i])
            folded = unicodedata.normalize("NFC", prefix).casefold()
            if folded in prefixes and prefixes[folded] != prefix:
                raise ArtifactInputError("archive has case or Unicode-normalization path collisions")
            prefixes[folded] = prefix
    for original in explicit:
        parts = original.split("/")
        for i in range(1, len(parts)):
            if explicit.get("/".join(parts[:i])) is False:
                raise ArtifactInputError("archive file and directory paths conflict")


def _tar_records(payload: bytes) -> list[_TarRecord]:
    records: list[_TarRecord] = []
    offset = 0
    size = len(payload)
    total = 0
    # Use the standard library's checksum/header decoder; deliberately reject
    # extension records instead of permitting PAX/GNU name/size overrides.
    while offset + 512 <= size:
        block = payload[offset:offset + 512]
        if block == b"\0" * 512:
            if offset + 1024 > size or any(payload[offset:]):
                raise ArtifactInputError("tar has incomplete end markers or trailing data")
            break
        if len(records) >= MAX_MEMBERS or block[257:263] not in (b"ustar\0", b"ustar "):
            raise ArtifactInputError("tar exceeds its member limit or uses an unsupported layout")
        for segment in (block[:100], block[345:500] if block[257:263] == b"ustar\0" else b""):
            if b"\0" in segment and any(segment.split(b"\0", 1)[1]):
                raise ArtifactInputError("tar contains an ambiguous padded member name")
        try:
            info = tarfile.TarInfo.frombuf(block, "utf-8", "strict")
        except (tarfile.TarError, UnicodeError, ValueError, OverflowError):
            raise ArtifactInputError("tar member header is malformed") from None
        if info.type not in (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE):
            raise ArtifactInputError("tar contains linked, special or extended members")
        if info.sparse is not None or not 0 <= info.size <= MAX_MEMBER_BYTES or info.isdir() and info.size:
            raise ArtifactInputError("tar member size or type is unsupported")
        total += info.size
        if total > MAX_TAR_BYTES:
            raise ArtifactInputError("tar expanded members exceed their total size limit")
        end = offset + 512 + info.size
        next_offset = (end + 511) // 512 * 512
        if next_offset > size or any(payload[end:next_offset]):
            raise ArtifactInputError("tar member is truncated or has unsupported padding")
        records.append(_TarRecord(info, offset + 512))
        offset = next_offset
    else:
        raise ArtifactInputError("tar is missing complete end markers")
    _path_tree([(r.info.name, r.info.isdir()) for r in records])
    return records


def _sensitive(path: str) -> bool:
    parts = [p.casefold() for p in path.split("/")]
    name = parts[-1]
    return (name == ".env" or name.startswith(".env.") or name in {
        ".npmrc", ".pypirc", ".netrc", "credentials", "credentials.json",
        "credentials.yml", "credentials.yaml", "id_rsa", "id_ed25519", "id_ecdsa",
        "secrets.json", "secrets.yml", "secrets.yaml",
    } or name.endswith((".pem", ".key", ".p12", ".pfx", ".kdbx"))
        or ".ssh" in parts or ".git" in parts)


def _category(path: str) -> str:
    parts = path.casefold().split("/")
    leaf = parts[-1]
    if any(p.endswith(".dist-info") for p in parts):
        return "wheel_metadata"
    if "node_modules" in parts:
        return "bundled_dependency"
    if any(p in ("tests", "test", "__tests__") for p in parts):
        return "test_files"
    if any(p in ("docs", "doc") for p in parts) or leaf.startswith(("readme", "license", "changelog")):
        return "documentation"
    if leaf.endswith((".pyc", ".pyo")) or "__pycache__" in parts or leaf.endswith(".map"):
        return "generated_or_debug"
    if any(p in (".github", ".gitlab", ".circleci") for p in parts):
        return "ci_configuration"
    if leaf.endswith((".py", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".json")):
        return "source_or_configuration"
    if leaf.endswith((".so", ".pyd", ".dll", ".dylib", ".exe", ".node")):
        return "native_binary"
    return "other"


def _metadata_text(raw: bytes) -> str:
    if len(raw) > MAX_METADATA_BYTES:
        raise ArtifactInputError("package metadata exceeds its limit")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ArtifactInputError("package metadata is not supported UTF-8") from None
    if "\0" in text or len(text.splitlines()) > 65_536:
        raise ArtifactInputError("package metadata contains unsupported text or too many lines")
    return text


def _header_values(raw: bytes, fields: tuple[str, ...]) -> dict[str, list[str]]:
    text = _metadata_text(raw)
    try:
        # compat32 avoids interpreting arbitrary MIME encoded values into headers.
        parsed = Parser(policy=policy.compat32).parsestr(text, headersonly=True)
        if parsed.defects:
            raise ArtifactInputError("package metadata has malformed headers")
        result = {}
        for key in fields:
            values = parsed.get_all(key, [])
            if len(values) > MAX_MEMBERS or any(len(str(v)) > MAX_FIELD for v in values):
                raise ArtifactInputError("package metadata header exceeds its limit")
            result[key] = [str(v).strip() for v in values]
        return result
    except ArtifactInputError:
        raise
    except (ValueError, TypeError, UnicodeError, MessageError):
        raise ArtifactInputError("package metadata headers could not be parsed") from None


def _singleton(fields: dict[str, list[str]], key: str) -> Optional[str]:
    values = fields[key]
    if len(values) > 1:
        raise ArtifactInputError("package metadata has duplicate singleton headers")
    return values[0] if values and values[0] else None


def _entrypoints(raw: bytes) -> dict[tuple[str, str], str]:
    parser = configparser.ConfigParser(interpolation=None, strict=True, delimiters=("=",))
    parser.optionxform = str  # type: ignore[assignment]
    try:
        parser.read_string(_metadata_text(raw))
        if parser.defaults():
            raise ArtifactInputError("entry point metadata has unsupported inherited defaults")
        result = {(section, key): value for section in parser.sections() for key, value in parser.items(section, raw=True)}
        if len(result) > MAX_MEMBERS or any(len(value) > MAX_FIELD for value in result.values()):
            raise ArtifactInputError("entry point records exceed their limits")
        return result
    except ArtifactInputError:
        raise
    except (configparser.Error, ValueError):
        raise ArtifactInputError("entry point metadata is malformed or ambiguous") from None


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ArtifactInputError("package JSON has duplicate object keys")
        obj[key] = value
    return obj


def _invalid_constant(_: str) -> None:
    raise ArtifactInputError("package JSON contains invalid numeric data")


def _integer(raw: str) -> int:
    if len(raw) > 128:
        raise ArtifactInputError("package JSON number exceeds its limit")
    return int(raw)


def _json(raw: bytes) -> dict[str, Any]:
    text = _metadata_text(raw)
    try:
        obj = json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid_constant, parse_int=_integer)
    except ArtifactInputError:
        raise
    except (ValueError, RecursionError, OverflowError):
        raise ArtifactInputError("invalid package or inventory JSON") from None
    if not isinstance(obj, dict):
        raise ArtifactInputError("expected a JSON object")
    return obj


def _map(obj: dict[str, Any], key: str) -> Optional[dict[str, str]]:
    if key not in obj:
        return None
    value = obj[key]
    if not isinstance(value, dict) or len(value) > MAX_MEMBERS or any(
        not isinstance(v, str) or len(k) > MAX_FIELD or len(v) > MAX_FIELD for k, v in value.items()
    ):
        raise ArtifactInputError("unsupported package metadata declaration map")
    return value


def _literal_target(target: Any, prefix: str, members: dict[str, Member]) -> str:
    if not isinstance(target, str) or not target:
        return "unsupported"
    path = target.removeprefix("./")
    try:
        _validate_name(path, False)
    except ArtifactInputError:
        return "unsupported"
    return "present" if prefix + path in members else "literal_target_not_found"


# Files that packaging tools put in dist-info themselves; none of them is a license.
_DIST_INFO_NAMES = frozenset({
    "METADATA", "WHEEL", "RECORD", "RECORD.jws", "RECORD.p7s", "INSTALLER", "REQUESTED", "direct_url.json",
    "entry_points.txt", "top_level.txt", "namespace_packages.txt", "zip-safe",
})


def _license_targets(declared: list[str], metadata_version: Optional[str], prefix: str,
                     members: dict[str, Member]) -> dict[str, int]:
    """Locate declared license files.

    PEP 639 (Metadata-Version 2.4) fixes them under dist-info/licenses/. Earlier
    versions leave the place open: bdist_wheel copied each file by its base name
    directly into dist-info, other tools kept the relative path.
    """
    version = re.fullmatch(r"([0-9]{1,3})\.([0-9]{1,3})", metadata_version or "")
    flat = version is not None and (int(version[1]), int(version[2])) < (2, 4)
    base_names = Counter(path.rsplit("/", 1)[-1] for path in set(declared))
    result: Counter[str] = Counter()
    for value in declared:
        status = _literal_target(value, prefix + "licenses/", members)
        if flat and status == "literal_target_not_found":
            name = value.rsplit("/", 1)[-1]
            # A base name shared by two declarations, or used by the format itself, proves nothing.
            by_name = base_names[name] == 1 and name not in _DIST_INFO_NAMES
            if by_name and prefix + name in members or "/" in value and _literal_target(value, prefix, members) == "present":
                status = "present"
        result[status] += 1
    return dict(result)


def _wheel_metadata(members: dict[str, Member], captured: dict[str, bytes]) -> tuple[Optional[dict[str, Any]], dict[str, Any], Optional[dict[str, Any]]]:
    roots = {p.split("/", 1)[0] for p in members if "/" in p and p.split("/", 1)[0].endswith(".dist-info")}
    checklist: dict[str, Any] = {"dist_info_roots": len(roots), "essential_metadata_files": {}, "declared_license_targets": {}}
    if len(roots) != 1:
        return None, checklist, None
    prefix = next(iter(roots)) + "/"
    for label in ("METADATA", "WHEEL", "RECORD"):
        checklist["essential_metadata_files"][label] = prefix + label in members
    compatibility = None
    if prefix + "METADATA" in captured:
        wheel_fields = (_header_values(captured[prefix + "WHEEL"], ("Wheel-Version", "Root-Is-Purelib", "Tag"))
                        if prefix + "WHEEL" in captured else None)
        values = _header_values(captured[prefix + "METADATA"],
                                ("Name", "Version", "Metadata-Version", "Requires-Python", "Requires-Dist", "Provides-Extra", "License-File"))
        names = {key: _singleton(values, key) for key in ("Name", "Version", "Metadata-Version", "Requires-Python")}
        checklist["metadata_required_headers_present"] = all(names[k] is not None for k in ("Name", "Version", "Metadata-Version"))
        checklist["declared_license_targets"] = _license_targets(values["License-File"], names["Metadata-Version"],
                                                                 prefix, members)
        compatibility = {
            "identity": (names["Name"], names["Version"]), "metadata_version": names["Metadata-Version"],
            "requires_python": names["Requires-Python"], "dependency_records": Counter(values["Requires-Dist"]),
            "extras": Counter(values["Provides-Extra"]),
            "wheel_version": _singleton(wheel_fields, "Wheel-Version") if wheel_fields is not None else None,
            "purelib": _singleton(wheel_fields, "Root-Is-Purelib") if wheel_fields is not None else None,
            "wheel_tags": Counter(wheel_fields["Tag"]) if wheel_fields is not None else None,
            "entrypoints": _entrypoints(captured[prefix + "entry_points.txt"]) if prefix + "entry_points.txt" in captured else (
                None if prefix + "entry_points.txt" in members else {}),
        }
    record = (_verify_record(captured[prefix + "RECORD"], prefix + "RECORD", members)
              if prefix + "RECORD" in captured else None)
    return compatibility, checklist, record


def _npm_metadata(members: dict[str, Member], captured: dict[str, bytes]) -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
    present = "package/package.json" in members
    checklist: dict[str, Any] = {"essential_package_json_present": present, "declared_literal_targets": {},
                                  "complex_exports_not_checked": False}
    if "package/package.json" not in captured:
        return None, checklist
    obj = _json(captured["package/package.json"])
    for key in ("name", "version"):
        if key in obj and (not isinstance(obj[key], str) or not obj[key] or len(obj[key]) > MAX_FIELD):
            raise ArtifactInputError("package JSON name/version metadata is unsupported")
    checklist["metadata_required_headers_present"] = all(key in obj for key in ("name", "version"))
    targets: dict[str, Any] = {}
    for key in ("main", "types", "typings"):
        if key in obj:
            targets[key] = _literal_target(obj[key], "package/", members)
    if "bin" in obj:
        value = obj["bin"]
        if isinstance(value, str):
            targets["bin"] = {_literal_target(value, "package/", members): 1}
        elif isinstance(value, dict):
            if len(value) > MAX_MEMBERS:
                raise ArtifactInputError("npm bin declarations exceed their limit")
            targets["bin"] = dict(Counter(_literal_target(v, "package/", members) for v in value.values()))
        else:
            targets["bin"] = {"unsupported": 1}
    if isinstance(obj.get("exports"), str) and obj["exports"].startswith("./") and "*" not in obj["exports"]:
        targets["exports"] = _literal_target(obj["exports"], "package/", members)
    elif "exports" in obj:
        checklist["complex_exports_not_checked"] = True
    checklist["declared_literal_targets"] = targets
    return {
        "identity": (obj.get("name"), obj.get("version")),
        **{key: _map(obj, key) for key in ("engines", "dependencies", "devDependencies", "optionalDependencies",
                                         "peerDependencies", "scripts")},
    }, checklist


def _record_rows(raw: bytes) -> list[tuple[str, str, str]]:
    try:
        rows: list[tuple[str, str, str]] = []
        for row in csv.reader(io.StringIO(_metadata_text(raw), newline=""), strict=True):
            if len(row) != 3 or len(rows) >= MAX_MEMBERS or any(len(v) > MAX_FIELD for v in row):
                raise ArtifactInputError("wheel RECORD has malformed or oversized rows")
            rows.append((row[0], row[1], row[2]))
        return rows
    except ArtifactInputError:
        raise
    except (csv.Error, ValueError):
        raise ArtifactInputError("wheel RECORD could not be parsed") from None


def _verify_record(raw: bytes, own_path: str, members: dict[str, Member]) -> dict[str, Any]:
    rows = _record_rows(raw)
    paths = [(path, False) for path, _, _ in rows]
    _path_tree(paths)
    expected: dict[str, tuple[Optional[str], Optional[int]]] = {}
    unsupported = 0
    for path, checksum, size in rows:
        if path == own_path:
            if checksum or size:
                raise ArtifactInputError("wheel RECORD self row must have empty hash and size")
            expected[path] = (None, None)
            continue
        if not re.fullmatch(r"[0-9]{1,9}", size) or int(size) > MAX_MEMBER_BYTES:
            raise ArtifactInputError("wheel RECORD has a malformed size")
        digest = None
        if _WHEEL_SHA256.fullmatch(checksum):
            hash_text = checksum.split("=")[1]
            digest_bytes = base64.urlsafe_b64decode(hash_text + "=")
            if base64.urlsafe_b64encode(digest_bytes).decode("ascii").rstrip("=") != hash_text:
                raise ArtifactInputError("wheel RECORD has a malformed hash encoding")
            digest = digest_bytes.hex()
        else:
            # Other algorithms are not interpreted. Never assert a complete
            # integrity match from partially supported declared hashes.
            unsupported += 1
        expected[path] = (digest, int(size))
    missing = expected.keys() - members.keys()
    unexpected = members.keys() - expected.keys()
    # The wheel format exempts exactly these two files from being listed. They
    # are never checked here, so a complete match cannot be claimed either.
    signatures = unexpected & {own_path + ".jws", own_path + ".p7s"}
    unexpected -= signatures
    mismatch = verified = skipped = 0
    row_number = {path: n for n, path in enumerate(expected, 1)}
    findings = [{"status": "missing_declared", "record_row": row_number[path], "archive_record": None}
                for path in expected if path in missing]
    findings.extend({"status": "unlisted_file", "record_row": None, "archive_record": members[path].record}
                    for path in members if path in unexpected)
    findings.extend({"status": "signature_file_not_verified", "record_row": None, "archive_record": members[path].record}
                    for path in members if path in signatures)
    for path in expected.keys() & members.keys():
        if path == own_path:
            continue
        expected_hash, expected_size = expected[path]
        member = members[path]
        if member.digest is None or expected_hash is None:
            skipped += 1
            findings.append({"status": "withheld_or_unsupported", "record_row": row_number[path], "archive_record": member.record})
        elif (member.digest, member.size) != (expected_hash, expected_size):
            mismatch += 1
            findings.append({"status": "mismatched", "record_row": row_number[path], "archive_record": member.record})
        else:
            verified += 1
    status = "inconclusive" if unsupported or skipped else ("mismatch" if missing or unexpected or mismatch or own_path not in expected else
                                                             "inconclusive" if signatures else "matched_nonself_members")
    return {"status": status, "verified_nonself_files": verified,
            "missing_declared_files": len(missing), "unlisted_archive_files": len(unexpected),
            "unverified_signature_files": len(signatures),
            "mismatched_files": mismatch, "withheld_or_unsupported_files": skipped,
            "unsupported_hash_rows": unsupported, "self_row_present": own_path in expected,
            "self_hash_not_possible": True, "findings": sorted(findings, key=lambda item: (
                item["record_row"] is None, item["record_row"] or item["archive_record"]))}


def _capture_path(path: str, kind: str) -> bool:
    if kind == "wheel":
        return "/" in path and path.split("/", 1)[0].endswith(".dist-info") and path.rsplit("/", 1)[-1] in {
            "METADATA", "WHEEL", "RECORD", "entry_points.txt"
        } and path.count("/") == 1
    return path == "package/package.json"


def _member(number: int, path: str, size: int, raw: Optional[bytes], metadata: tuple[Any, ...]) -> Member:
    return Member(number, path, size, hashlib.sha256(raw).hexdigest() if raw is not None else None,
                  metadata, _sensitive(path), _category(path))


def read_artifact(path: str) -> Archive:
    with _open_regular(path) as (stream, st):
        if st.st_size > MAX_ARCHIVE_BYTES:
            raise ArtifactInputError("artifact exceeds its input size limit")
        original = _bounded_read(stream, MAX_ARCHIVE_BYTES)
    members: dict[str, Member] = {}
    captured: dict[str, bytes] = {}
    dir_count = 0
    if original.startswith((_ZIP_MAGIC, _END_MAGIC)):
        kind = "wheel"
        zip_records = _zip_records(original)
        _path_tree([(r.info.orig_filename, r.info.is_dir()) for r in zip_records])
        for n, item in enumerate(zip_records, 1):
            zi = item.info
            if zi.is_dir():
                _zip_payload(original, item)
                dir_count += 1
                continue
            name = zi.orig_filename
            raw = None if _sensitive(name) else _zip_payload(original, item)
            members[name] = _member(n, name, zi.file_size, raw,
                                    (zi.date_time, zi.external_attr, zi.compress_type, zi.flag_bits, zi.create_system))
            if raw is not None and _capture_path(name, kind):
                if len(raw) > MAX_METADATA_BYTES:
                    raise ArtifactInputError("package metadata exceeds its limit")
                captured[name] = raw
        compatibility, checklist, record_check = _wheel_metadata(members, captured)
    else:
        kind = "npm_tar"
        tar_data = _inflate(original, 31, MAX_TAR_BYTES) if original.startswith(b"\x1f\x8b") else original
        tar_records = _tar_records(tar_data)
        if not tar_records or any(
            not r.info.name.startswith("package/") and not (r.info.isdir() and r.info.name.rstrip("/") == "package")
            for r in tar_records
        ):
            raise ArtifactInputError("only npm-style tar archives with a package/ root are supported")
        for n, tar_item in enumerate(tar_records, 1):
            ti = tar_item.info
            if ti.isdir():
                dir_count += 1
                continue
            name = ti.name
            raw = None if _sensitive(name) else tar_data[tar_item.data_offset:tar_item.data_offset + ti.size]
            members[name] = _member(n, name, ti.size, raw, (ti.mode, ti.mtime, ti.uid, ti.gid, ti.type))
            if raw is not None and _capture_path(name, kind):
                if len(raw) > MAX_METADATA_BYTES:
                    raise ArtifactInputError("package metadata exceeds its limit")
                captured[name] = raw
        compatibility, checklist = _npm_metadata(members, captured)
        record_check = None
    if not members:
        raise ArtifactInputError("package archive has no regular files")
    complete = all(member.digest is not None for member in members.values())
    return Archive(kind, members, hashlib.sha256(original).hexdigest() if complete else None,
                   dir_count, compatibility, checklist, record_check)


def _member_view(member: Optional[Member], private: bool) -> Optional[dict[str, Any]]:
    if member is None:
        return None
    out = {"record": member.record, "category": member.category, "size": member.size if not member.sensitive_name else None,
           "sensitive_name_candidate": member.sensitive_name}
    if private and not member.sensitive_name:
        out["path"] = member.path
    return out


def _counts(archive: Archive, private: bool) -> dict[str, Any]:
    categories: dict[str, int] = dict(Counter(m.category for m in archive.members.values()))
    suspects = [_member_view(m, False) for m in archive.members.values() if m.sensitive_name]
    data: dict[str, Any] = {
        "kind": archive.kind, "file_members": len(archive.members), "directory_members": archive.directory_count,
        "observed_file_categories": categories, "content_hashing_complete": archive.archive_digest is not None,
        "sensitive_type_filename_candidates": suspects, "package_metadata_checklist": archive.checklist,
        "wheel_record_check": archive.record_check,
    }
    compat = archive.compatibility
    if compat is None:
        data["compatibility_declarations"] = {"status": "metadata_missing_or_unavailable"}
    elif archive.kind == "wheel":
        data["compatibility_declarations"] = {
            "status": "observed", "requires_python_recorded": compat["requires_python"] is not None,
            "requires_dist_records": sum(compat["dependency_records"].values()),
            "entry_point_records": len(compat["entrypoints"]) if compat["entrypoints"] is not None else None,
            "wheel_tag_records": sum(compat["wheel_tags"].values()) if compat["wheel_tags"] is not None else None,
        }
    else:
        data["compatibility_declarations"] = {
            "status": "observed", "counts": {key: len(compat[key]) if compat[key] is not None else None for key in (
                "engines", "dependencies", "devDependencies", "optionalDependencies", "peerDependencies", "scripts")},
            "lifecycle_scripts_declared": [name for name in ("preinstall", "install", "postinstall", "prepare", "prepack", "postpack")
                                           if name in (compat["scripts"] or {})],
        }
    if private:
        data["private_members"] = [_member_view(m, private) for m in archive.members.values()]
    return data


def _map_delta(left: Optional[dict[Any, str]], right: Optional[dict[Any, str]]) -> dict[str, Any]:
    if left is None and right is None:
        return {"status": "not_recorded_on_either_side"}
    a, b = left or {}, right or {}
    return {"status": "observed", "declaration_presence_changed": (left is None) != (right is None),
            "added": len(b.keys() - a.keys()), "removed": len(a.keys() - b.keys()),
            "changed": sum(a[k] != b[k] for k in a.keys() & b.keys())}


def _scalar_delta(a: Any, b: Any) -> str:
    if a is None and b is None:
        return "not_recorded"
    if a is None:
        return "became_recorded"
    if b is None:
        return "no_longer_recorded"
    return "same_recorded_text" if a == b else "recorded_text_changed"


def _compatibility(a: Archive, b: Archive) -> dict[str, Any]:
    left, right = a.compatibility, b.compatibility
    if left is None or right is None:
        return {"status": "inconclusive_metadata_missing"}
    if a.kind == "wheel":
        return {"status": "observed", "package_name": _scalar_delta(left["identity"][0], right["identity"][0]),
                "package_version": _scalar_delta(left["identity"][1], right["identity"][1]),
                "metadata_version": _scalar_delta(left["metadata_version"], right["metadata_version"]),
                "requires_python": _scalar_delta(left["requires_python"], right["requires_python"]),
                "wheel_version": _scalar_delta(left["wheel_version"], right["wheel_version"]),
                "purelib_declaration": _scalar_delta(left["purelib"], right["purelib"]),
                "wheel_tag_records_changed": (left["wheel_tags"] != right["wheel_tags"]
                                              if left["wheel_tags"] is not None and right["wheel_tags"] is not None else None),
                "requires_dist_records_removed": sum((left["dependency_records"] - right["dependency_records"]).values()),
                "requires_dist_records_added": sum((right["dependency_records"] - left["dependency_records"]).values()),
                "provides_extra_records_changed": left["extras"] != right["extras"],
                "entry_point_declarations": (_map_delta(left["entrypoints"], right["entrypoints"])
                                             if left["entrypoints"] is not None and right["entrypoints"] is not None
                                             else {"status": "inconclusive_metadata_withheld"})}
    return {"status": "observed", "package_name": _scalar_delta(left["identity"][0], right["identity"][0]),
            "package_version": _scalar_delta(left["identity"][1], right["identity"][1]),
            "declarations": {key: _map_delta(left[key], right[key]) for key in (
                "engines", "dependencies", "devDependencies", "optionalDependencies", "peerDependencies", "scripts")},
            "candidate_lifecycle_scripts_declared": [name for name in ("preinstall", "install", "postinstall", "prepare", "prepack", "postpack")
                                                      if name in (right["scripts"] or {})]}


def inspect_artifact(archive: Archive, *, private: bool = False) -> dict[str, Any]:
    return {"schema_version": 1, "mode": "inspect", "advisory_only": True,
            "status": "observed" if archive.archive_digest else "incomplete_content_observation",
            "archive": _counts(archive, private), "limits": _LIMITS}


def compare_artifacts(base: Archive, candidate: Archive, *, private: bool = False) -> dict[str, Any]:
    if base.kind != candidate.kind:
        raise ArtifactInputError("compare artifacts of the same package format")
    counts = dict.fromkeys(("added", "removed", "content_changed", "same_bytes", "content_withheld"), 0)
    file_meta_changes = 0
    rows = []
    for path in list(base.members) + [p for p in candidate.members if p not in base.members]:
        a, b = base.members.get(path), candidate.members.get(path)
        if a is None:
            status = "added"
        elif b is None:
            status = "removed"
        elif a.digest is None or b.digest is None:
            status = "content_withheld"
        else:
            status = "same_bytes" if (a.digest, a.size) == (b.digest, b.size) else "content_changed"
        meta_changed = a is not None and b is not None and a.metadata != b.metadata
        file_meta_changes += int(meta_changed)
        counts[status] += 1
        if status != "same_bytes" or meta_changed:
            rows.append({"status": status, "base": _member_view(a, private), "candidate": _member_view(b, private),
                         "recorded_member_metadata_changed": meta_changed})
    complete = base.archive_digest is not None and candidate.archive_digest is not None
    envelope_equal = base.archive_digest == candidate.archive_digest if complete else None
    if not complete:
        representation = "incomplete_content_observation"
    elif counts["added"] or counts["removed"] or counts["content_changed"]:
        representation = "member_inventory_or_bytes_changed"
    elif envelope_equal:
        representation = "identical_archive_bytes"
    else:
        representation = "same_file_member_bytes_different_archive_representation"
    # Cross-archive spelling aliases are explicitly visible; never normalize
    # them into the same file in the exact-byte comparison.
    prior_fold = {unicodedata.normalize("NFC", p).casefold(): p for p in base.members}
    alias_changes = sum(prior_fold.get(unicodedata.normalize("NFC", p).casefold()) not in (None, p)
                        for p in candidate.members)
    left_summary, right_summary = _counts(base, False), _counts(candidate, False)
    left_categories, right_categories = left_summary["observed_file_categories"], right_summary["observed_file_categories"]
    category_deltas = {key: right_categories.get(key, 0) - left_categories.get(key, 0)
                       for key in sorted(left_categories.keys() | right_categories.keys())
                       if right_categories.get(key, 0) != left_categories.get(key, 0)}
    return {"schema_version": 1, "mode": "compare", "advisory_only": True,
            "status": "observed" if complete else "incomplete_content_observation",
            "representation": representation, "archive_bytes_equal": envelope_equal,
            "base": left_summary, "candidate": right_summary, "counts": counts,
            "file_category_count_deltas": category_deltas,
            "recorded_file_metadata_changes": file_meta_changes, "cross_archive_path_spelling_changes": alias_changes,
            "changes": rows, "compatibility_metadata_changes": _compatibility(base, candidate),
            "limits": _LIMITS + ["Different archive representation can mean timestamps, headers, directory entries, ordering or compression."]}


def verify_inventory(archive: Archive, data: dict[str, Any]) -> dict[str, Any]:
    if set(data) != {"schema_version", "members"} or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
        raise ArtifactInputError("expected inventory schema version 1")
    records = data.get("members")
    if not isinstance(records, list) or len(records) > MAX_MEMBERS:
        raise ArtifactInputError("expected inventory member list is missing or oversized")
    expected = {}
    paths = []
    total_size = 0
    for record in records:
        if not isinstance(record, dict) or set(record) != {"path", "size", "sha256"}:
            raise ArtifactInputError("inventory requires exact path, size and sha256 fields")
        name, size, checksum = record["path"], record["size"], record["sha256"]
        if not isinstance(name, str) or type(size) is not int or not 0 <= size <= MAX_MEMBER_BYTES or not isinstance(checksum, str) or not _SHA256.fullmatch(checksum):
            raise ArtifactInputError("inventory member fields are invalid")
        total_size += size
        if total_size > MAX_ZIP_UNCOMPRESSED_BYTES:
            raise ArtifactInputError("inventory declared size exceeds its total limit")
        paths.append((name, False))
        expected[name] = (size, checksum.lower())
    _path_tree(paths)
    missing = expected.keys() - archive.members.keys()
    added = archive.members.keys() - expected.keys()
    mismatch = withheld = verified = 0
    row_number = {path: n for n, path in enumerate(expected, 1)}
    findings = [{"status": "missing_expected", "inventory_record": row_number[path], "archive_record": None}
                for path in expected if path in missing]
    findings.extend({"status": "unexpected_file", "inventory_record": None, "archive_record": archive.members[path].record}
                    for path in archive.members if path in added)
    for path in archive.members.keys() & expected.keys():
        member = archive.members[path]
        if member.digest is None:
            withheld += 1
            findings.append({"status": "withheld", "inventory_record": row_number[path], "archive_record": member.record})
        elif (member.size, member.digest) == expected[path]:
            verified += 1
        else:
            mismatch += 1
            findings.append({"status": "mismatched", "inventory_record": row_number[path], "archive_record": member.record})
    complete = archive.archive_digest is not None
    status = "inconclusive" if not complete else ("mismatch" if missing or added or mismatch else "exact_observed_match")
    return {"schema_version": 1, "mode": "verify_inventory", "advisory_only": True, "status": status,
            "expected_files": len(expected), "observed_files": len(archive.members), "verified_files": verified,
            "missing_expected_files": len(missing), "unexpected_files": len(added), "mismatched_files": mismatch,
            "withheld_files": withheld, "content_observation_complete": complete,
            "findings": sorted(findings, key=lambda item: (
                item["inventory_record"] is None, item["inventory_record"] or item["archive_record"])),
            "limits": _LIMITS + [
                "Exact comparison checks regular file paths, byte lengths and SHA-256. Directory metadata and archive container bytes are outside expected inventory."]}


def _text(report: dict[str, Any]) -> str:
    lines = [report["mode"].replace("_", " ").capitalize() + ": " + report["status"] + "."]
    if report["mode"] == "verify_inventory":
        lines.append(f"Expected files: {report['expected_files']}; observed: {report['observed_files']}; "
                     f"verified: {report['verified_files']}; missing: {report['missing_expected_files']}; "
                     f"unexpected: {report['unexpected_files']}; mismatched: {report['mismatched_files']}.")
        lines.extend(json.dumps(row, ensure_ascii=True) for row in report["findings"][:20])
        if len(report["findings"]) > 20:
            lines.append("Showing first 20 inventory findings; --json contains bounded references.")
    elif report["mode"] == "inspect":
        summary = report["archive"]
        lines.append(f"Package kind: {summary['kind']}; files: {summary['file_members']}; "
                     f"sensitive-type filename candidates: {len(summary['sensitive_type_filename_candidates'])}.")
        lines.append("Checklist: " + json.dumps(summary["package_metadata_checklist"], ensure_ascii=True))
        lines.append("Compatibility declarations: " + json.dumps(summary["compatibility_declarations"], ensure_ascii=True))
        if summary["wheel_record_check"] is not None:
            checks = summary["wheel_record_check"]
            lines.append("Wheel RECORD: " + json.dumps({k: v for k, v in checks.items() if k != "findings"}, ensure_ascii=True))
            lines.extend(json.dumps(row, ensure_ascii=True) for row in checks["findings"][:20])
            if len(checks["findings"]) > 20:
                lines.append("Showing first 20 RECORD findings; --json includes bounded references.")
        if "private_members" in summary:
            lines.append("Private member listing:")
            for member in summary["private_members"][:100]:
                lines.append(json.dumps(member, ensure_ascii=True))
            if len(summary["private_members"]) > 100:
                lines.append("Showing first 100; --json includes bounded full listing.")
    else:
        counts = report["counts"]
        lines.append(f"Before/after file members: {report['base']['file_members']} -> {report['candidate']['file_members']}.")
        lines.append(", ".join(f"{count} {name}" for name, count in counts.items()) + ".")
        lines.append("Archive representation: " + report["representation"] + ".")
        lines.append("File category count changes: " + json.dumps(report["file_category_count_deltas"], ensure_ascii=True))
        lines.append("Compatibility declarations: " + json.dumps(report["compatibility_metadata_changes"], ensure_ascii=True))
        for row in report["changes"][:20]:
            lines.append(json.dumps(row, ensure_ascii=True))
        if len(report["changes"]) > 20:
            lines.append("Showing first 20; --json includes all bounded changes.")
    lines.extend(report["limits"])
    return "\n".join(lines)


class _PrivateParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, "coverwhy-package-artifacts: invalid arguments; use --help for usage\n")


def _emit_report(output: str, intended_status: int) -> int:
    pipe = _stdout_is_pipe()
    try:
        print(output, flush=True)
    except OSError as exc:
        _discard_failed_stdout()
        if not _broken_stdout_error(exc, pipe):
            with suppress(OSError, ValueError):
                print("Package artifact evidence: Cannot write report output.", file=sys.stderr, flush=True)
            return 2
    return intended_status


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _PrivateParser(prog="coverwhy-package-artifacts", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("inspect")
    inspect.add_argument("artifact")
    compare = sub.add_parser("compare")
    compare.add_argument("base")
    compare.add_argument("candidate")
    verify = sub.add_parser("verify-inventory")
    verify.add_argument("artifact")
    verify.add_argument("inventory")
    for command in (inspect, compare):
        command.add_argument("--show-private-names", action="store_true")
    for command in (inspect, compare, verify):
        command.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.command == "inspect":
            report = inspect_artifact(read_artifact(args.artifact), private=args.show_private_names)
        elif args.command == "compare":
            report = compare_artifacts(read_artifact(args.base), read_artifact(args.candidate), private=args.show_private_names)
        else:
            with _open_regular(args.inventory) as (stream, st):
                if st.st_size > MAX_METADATA_BYTES:
                    raise ArtifactInputError("expected inventory exceeds its metadata limit")
                expected = _json(_bounded_read(stream, MAX_METADATA_BYTES))
            report = verify_inventory(read_artifact(args.artifact), expected)
    except ArtifactInputError as exc:
        if args.json:
            return _emit_report(json.dumps({"schema_version": 1, "advisory_only": True,
                                            "status": "inconclusive", "error": str(exc)}), 2)
        print(f"coverwhy-package-artifacts: INCONCLUSIVE: {exc}", file=sys.stderr)
        return 2
    return _emit_report(json.dumps(report, ensure_ascii=True, indent=2) if args.json else _text(report), 0)


if __name__ == "__main__":
    raise SystemExit(main())
