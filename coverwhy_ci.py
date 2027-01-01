"""Portable, provider-neutral CI report collector, validator, comparator, and CLI.

Stdlib-only (Python >= 3.9). Reuses CoverWhy's existing parsers, triage engine,
and escaping helpers without modifying them or duplicating optional external
flag-inventory / provenance-receipt modules.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import re
import stat
import subprocess
import sys
import tempfile
import zipfile
import zlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Type

try:
    import lzma

    _LZMA_ERRORS: Tuple[Type[BaseException], ...] = (lzma.LZMAError,)
except ImportError:  # pragma: no cover - depends on Python build
    _LZMA_ERRORS = ()

_REPO_ROOT = Path(__file__).resolve().parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import coverwhy  # noqa: E402
import coverwhy_triage  # noqa: E402
import summary as coverwhy_summary  # noqa: E402
from coverwhy_workspace import formats as ws_formats  # noqa: E402
from coverwhy_workspace import safeio as ws_safeio  # noqa: E402
from testhealth import ReportError as JUnitReportError  # noqa: E402

SCHEMA_VERSION = "coverwhy-ci-report-v1"
MANIFEST_SCHEMA = "coverwhy-ci-manifest-v1"

DEFAULT_MAX_FILES = 128
DEFAULT_MAX_FILE_BYTES = coverwhy.MAX_REPORT_BYTES
DEFAULT_MAX_TOTAL_BYTES = 200 * 1024 * 1024
DEFAULT_MAX_MANIFEST_BYTES = 1 * 1024 * 1024
DEFAULT_MAX_ZIP_RATIO = 100.0
DEFAULT_MAX_DEPTH = 32
DEFAULT_MAX_FUTURE_SKEW_SECONDS = 300
RATIO_CHECK_MIN_BYTES = 64 * 1024
MAX_SUMMARY_ROWS = 30
MAX_SUMMARY_CELL = 200
MAX_SUMMARY_MESSAGE = 600
MAX_ENV_VALUE_LEN = 256
GIT_TIMEOUT_SECONDS = 10

MODES = ("advisory", "strict")
NATIVE_STATUSES = ("passed", "failed", "cancelled", "timed_out", "skipped", "unknown")
FAILING_NATIVE_STATUSES = frozenset({"failed", "cancelled", "timed_out"})
BASELINE_KINDS = (
    "base-tip",
    "merge-base",
    "previous-successful-run",
    "last-comparable",
    "explicit-user",
    "none",
)
BASELINE_STATUSES = (
    "verified",
    "missing",
    "stale",
    "mismatch",
    "incompatible",
    "ambiguous",
    "shallow_clone",
    "skipped",
    "corrupt",
)
PROVIDERS = (
    "github-actions",
    "circleci",
    "buildkite",
    "gitlab-ci",
    "jenkins",
    "azure-devops",
    "bitbucket-pipelines",
    "local",
)

PROVENANCE_HONESTY_NOTE = (
    "SHA-256 digests detect accidental changes or duplicate bytes; "
    "they do NOT prove report authenticity, origin integrity, or test-run completeness."
)

_ARCHIVE_ERRORS: Tuple[Type[BaseException], ...] = (
    zipfile.BadZipFile,
    RuntimeError,
    NotImplementedError,
    OSError,
    EOFError,
    ValueError,
    zlib.error,
) + _LZMA_ERRORS

_WIN_RESERVED_RE = re.compile(
    r"^(?:nul|aux|prn|con|conin\$|conout\$|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3]) *(?:\..*)?$",
    re.IGNORECASE,
)
_SHA_HEX_RE = re.compile(r"^[0-9a-f]{7,64}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_INVISIBLE_RE = re.compile(
    r"[\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb]"
)

# Explicit non-secret CI environment allowlist. Tokens, passwords, and auth
# headers are never inspected or copied into output.
_PROVIDER_ALLOWLIST: Dict[str, Dict[str, str]] = {
    "github-actions": {
        "repository": "GITHUB_REPOSITORY",
        "commit_sha": "GITHUB_SHA",
        "branch": "GITHUB_REF_NAME",
        "head_ref": "GITHUB_HEAD_REF",
        "base_ref": "GITHUB_BASE_REF",
        "run_id": "GITHUB_RUN_ID",
        "run_attempt": "GITHUB_RUN_ATTEMPT",
        "workflow": "GITHUB_WORKFLOW",
        "job": "GITHUB_JOB",
        "event": "GITHUB_EVENT_NAME",
    },
    "circleci": {
        "project_username": "CIRCLE_PROJECT_USERNAME",
        "project_reponame": "CIRCLE_PROJECT_REPONAME",
        "commit_sha": "CIRCLE_SHA1",
        "branch": "CIRCLE_BRANCH",
        "workflow": "CIRCLE_WORKFLOW_ID",
        "run_id": "CIRCLE_BUILD_NUM",
        "job": "CIRCLE_JOB",
    },
    "buildkite": {
        "repository": "BUILDKITE_PIPELINE_SLUG",
        "commit_sha": "BUILDKITE_COMMIT",
        "branch": "BUILDKITE_BRANCH",
        "base_ref": "BUILDKITE_PULL_REQUEST_BASE_BRANCH",
        "run_id": "BUILDKITE_BUILD_ID",
        "build_number": "BUILDKITE_BUILD_NUMBER",
        "run_attempt": "BUILDKITE_RETRY_COUNT",
        "job": "BUILDKITE_STEP_KEY",
        "workflow": "BUILDKITE_LABEL",
    },
    "gitlab-ci": {
        "repository": "CI_PROJECT_PATH",
        "commit_sha": "CI_COMMIT_SHA",
        "branch": "CI_COMMIT_BRANCH",
        "base_ref": "CI_MERGE_REQUEST_TARGET_BRANCH_NAME",
        "merge_base_sha": "CI_MERGE_REQUEST_DIFF_BASE_SHA",
        "run_id": "CI_PIPELINE_ID",
        "job_id": "CI_JOB_ID",
        "job": "CI_JOB_NAME",
    },
    "jenkins": {
        "workflow": "JOB_NAME",
        "run_id": "BUILD_NUMBER",
        "build_id": "BUILD_ID",
        "commit_sha": "GIT_COMMIT",
        "branch": "GIT_BRANCH",
        "head_ref": "CHANGE_BRANCH",
        "base_ref": "CHANGE_TARGET",
        "build_tag": "BUILD_TAG",
    },
    "azure-devops": {
        "repository": "BUILD_REPOSITORY_NAME",
        "commit_sha": "BUILD_SOURCEVERSION",
        "branch": "BUILD_SOURCEBRANCHNAME",
        "base_ref": "SYSTEM_PULLREQUEST_TARGETBRANCH",
        "run_id": "BUILD_BUILDID",
        "build_number": "BUILD_BUILDNUMBER",
        "job": "SYSTEM_JOBNAME",
        "workflow": "SYSTEM_DEFINITIONNAME",
        "run_attempt": "SYSTEM_JOBATTEMPT",
    },
    "bitbucket-pipelines": {
        "repository": "BITBUCKET_REPO_FULL_NAME",
        "commit_sha": "BITBUCKET_COMMIT",
        "branch": "BITBUCKET_BRANCH",
        "base_ref": "BITBUCKET_PR_DESTINATION_BRANCH",
        "run_id": "BITBUCKET_BUILD_NUMBER",
        "pipeline_uuid": "BITBUCKET_PIPELINE_UUID",
        "step_uuid": "BITBUCKET_STEP_UUID",
    },
}


class CIReportError(ValueError):
    """Structured error carrying a machine-readable status code."""

    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class CollectionLimits:
    max_files: int = DEFAULT_MAX_FILES
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES
    max_manifest_bytes: int = DEFAULT_MAX_MANIFEST_BYTES
    max_zip_ratio: float = DEFAULT_MAX_ZIP_RATIO
    max_depth: int = DEFAULT_MAX_DEPTH

    def validate(self) -> None:
        if self.max_files < 1:
            raise CIReportError("corrupt", "max_files must be >= 1")
        if self.max_file_bytes < 1:
            raise CIReportError("corrupt", "max_file_bytes must be >= 1")
        if self.max_total_bytes < 1:
            raise CIReportError("corrupt", "max_total_bytes must be >= 1")
        if self.max_manifest_bytes < 1:
            raise CIReportError("corrupt", "max_manifest_bytes must be >= 1")
        if not math.isfinite(self.max_zip_ratio) or self.max_zip_ratio < 1.0:
            raise CIReportError("corrupt", "max_zip_ratio must be finite and >= 1.0")
        if self.max_depth < 1:
            raise CIReportError("corrupt", "max_depth must be >= 1")


@dataclass
class CollectedFile:
    logical_name: str
    source_path: str
    source_kind: str  # file | directory | zip | manifest
    declared_kind: Optional[str]  # coverage | junit | None
    declared_format: Optional[str]
    sha256: str
    size_bytes: int
    fmt: str
    unit: str
    mode: str
    temp_path: Optional[Path] = None
    content: bytes = b""
    parse_error: Optional[str] = None


@dataclass
class SideCollection:
    side: str
    files: List[CollectedFile] = field(default_factory=list)
    expected_reports: List[Dict[str, Any]] = field(default_factory=list)
    declared_provenance: Dict[str, Any] = field(default_factory=dict)
    duplicate_paths: List[str] = field(default_factory=list)
    duplicate_digests: List[Dict[str, Any]] = field(default_factory=list)
    errors: List[Dict[str, str]] = field(default_factory=list)
    manifest_refs: Dict[str, Optional[str]] = field(default_factory=dict)


# ---------------------------------------------------------------- sanitization


def _clean_text(value: Any, limit: int = MAX_ENV_VALUE_LEN) -> str:
    text = _INVISIBLE_RE.sub("", _CONTROL_RE.sub(" ", str(value)))
    text = text.replace("\r", " ").replace("\n", " ").strip()
    if len(text) > limit:
        return text[: limit - 1] + "\u2026"
    return text


def _md_cell(value: Any, limit: int = MAX_SUMMARY_CELL) -> str:
    """Sanitize untrusted text for Markdown cells using summary._cell plus workflow guards."""
    cleaned = _INVISIBLE_RE.sub("", _CONTROL_RE.sub(" ", str(value)))
    escaped = coverwhy_summary._cell(cleaned, limit=limit)
    # Neutralize GitHub Actions / Azure DevOps workflow command prefixes.
    # summary._cell escapes '[' to '&#91;', so handle '##&#91;' as well as raw '##['.
    escaped = escaped.replace("##&#91;", "#&#35;&#91;").replace("##[", "#&#35;[")
    escaped = escaped.replace("::", "&#58;&#58;")
    return escaped


def _sanitize_error_msg(value: Any) -> str:
    return _clean_text(coverwhy._printable(str(value)), limit=MAX_SUMMARY_MESSAGE)


def _sanitize_stderr_msg(value: Any) -> str:
    """Neutralize CI workflow command prefixes when writing untrusted text to stderr."""
    return (
        _sanitize_error_msg(value)
        .replace("##[", "#&#35;&#91;")
        .replace("::", "&#58;&#58;")
    )


# ---------------------------------------------------------------- path checks


def _has_unsafe_chars(raw: str) -> bool:
    if not raw or "\x00" in raw:
        return True
    return not ws_safeio.printable(raw)


def _is_win_reserved(segment: str) -> bool:
    return bool(_WIN_RESERVED_RE.fullmatch(segment))


def _validate_relative_path(raw: str, *, label: str = "path") -> str:
    """Validate a portable relative archive/manifest path (spaces allowed, no traversal)."""
    if not isinstance(raw, str) or _has_unsafe_chars(raw):
        raise CIReportError("corrupt", f"unsafe {label}: {raw!r}")
    if "\\" in raw:
        raise CIReportError("corrupt", f"backslash rejected in {label}: {raw!r}")
    if raw.startswith("/") or raw.endswith("/"):
        raise CIReportError("corrupt", f"leading or trailing slash rejected in {label}: {raw!r}")
    if PureWindowsPath(raw).drive or raw.startswith("//"):
        raise CIReportError("corrupt", f"drive or UNC prefix rejected in {label}: {raw!r}")
    parts = raw.split("/")
    if len(parts) > DEFAULT_MAX_DEPTH:
        raise CIReportError("corrupt", f"path too deep in {label}: {raw!r}")
    for part in parts:
        if not part or part in (".", ".."):
            raise CIReportError("corrupt", f"traversal or empty segment rejected in {label}: {raw!r}")
        if ":" in part:
            raise CIReportError("corrupt", f"colon rejected in {label}: {raw!r}")
        if _is_win_reserved(part):
            raise CIReportError("corrupt", f"Windows reserved device name rejected in {label}: {raw!r}")
        if part.endswith((".", " ")):
            raise CIReportError("corrupt", f"trailing dot or space segment rejected in {label}: {raw!r}")
    return "/".join(parts)


def _validate_fs_path(raw: str, *, label: str = "input path") -> Path:
    """Validate a local filesystem path supplied on the CLI."""
    if not isinstance(raw, str) or _has_unsafe_chars(raw):
        raise CIReportError("corrupt", f"unsafe {label}: {raw!r}")
    if raw.startswith(("\\\\.\\", "\\\\?\\", "\\\\")):
        raise CIReportError("corrupt", f"Windows device/UNC namespace rejected in {label}: {raw!r}")
    if os.name != "nt" and ("\\" in raw or PureWindowsPath(raw).drive):
        raise CIReportError("corrupt", f"Windows path syntax rejected in {label}: {raw!r}")
    if os.name == "nt" and ":" in raw[2:]:
        raise CIReportError("corrupt", f"alternate data stream rejected in {label}: {raw!r}")
    p = Path(raw)
    if not p.is_absolute():
        parts = raw.split("/")
        if ".." in parts:
            raise CIReportError("corrupt", f"parent traversal rejected in {label}: {raw!r}")
    for part in p.parts:
        if part in (p.anchor, "/", "\\"):
            continue
        if _is_win_reserved(part):
            raise CIReportError("corrupt", f"Windows reserved device name rejected in {label}: {raw!r}")
    return p


def _check_safe_regular_stat(st: os.stat_result, max_bytes: int, path_label: str) -> None:
    if ws_safeio.linked(st):
        raise CIReportError("corrupt", f"symlink or reparse point rejected: {path_label}")
    if not stat.S_ISREG(st.st_mode):
        raise CIReportError("corrupt", f"non-regular file rejected: {path_label}")
    if st.st_nlink > 1:
        raise CIReportError("corrupt", f"hardlinked file (st_nlink={st.st_nlink}) rejected: {path_label}")
    if st.st_size > max_bytes:
        raise CIReportError("corrupt", f"file exceeds max size ({max_bytes} bytes): {path_label}")


def _read_safe_file(path: Path, max_bytes: int) -> Tuple[bytes, str]:
    """Read a regular non-symlink, non-hardlink file safely and return (bytes, sha256)."""
    label = _sanitize_error_msg(path)
    try:
        before = os.lstat(path)
    except FileNotFoundError as exc:
        raise CIReportError("missing", f"file not found: {label}") from exc
    except OSError as exc:
        raise CIReportError("corrupt", f"cannot stat file {label}: {exc}") from exc
    _check_safe_regular_stat(before, max_bytes, label)

    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise CIReportError("corrupt", f"cannot safely open file {label}: {exc}") from exc

    digest = hashlib.sha256()
    chunks = bytearray()
    try:
        with os.fdopen(fd, "rb", buffering=0) as stream:
            opened = os.fstat(stream.fileno())
            _check_safe_regular_stat(opened, max_bytes, label)
            if not os.path.samestat(before, opened):
                raise CIReportError("corrupt", f"file changed while opening: {label}")
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                if len(chunks) + len(chunk) > max_bytes:
                    raise CIReportError("corrupt", f"file grew beyond max size ({max_bytes} bytes): {label}")
                chunks.extend(chunk)
                digest.update(chunk)
            after = os.fstat(stream.fileno())
            if not os.path.samestat(opened, after) or len(chunks) != after.st_size:
                raise CIReportError("corrupt", f"file modified during read: {label}")
    except CIReportError:
        raise
    except OSError as exc:
        raise CIReportError("corrupt", f"error reading file {label}: {exc}") from exc
    return bytes(chunks), digest.hexdigest()


# ---------------------------------------------------------------- zip safety


def _check_zip_ratio(uncompressed: int, compressed: int, max_ratio: float, member: str) -> None:
    if uncompressed <= RATIO_CHECK_MIN_BYTES:
        return
    if compressed <= 0:
        raise CIReportError("corrupt", f"zip member has suspicious zero compressed size: {member!r}")
    ratio = uncompressed / compressed
    if ratio > max_ratio:
        raise CIReportError(
            "corrupt",
            f"zip member exceeds max decompression ratio ({ratio:.1f}x > {max_ratio:.1f}x): {member!r}",
        )


def _safe_extract_zip(
    zip_path: Path,
    limits: CollectionLimits,
    staging_root: Path,
) -> List[Tuple[str, Path, bytes, str]]:
    """Safely extract a ZIP archive into staging_root; return sorted (rel_name, path, data, sha256)."""
    label = _sanitize_error_msg(zip_path)
    raw_zip, _zip_sha = _read_safe_file(zip_path, limits.max_total_bytes)
    try:
        st_tmp = os.lstat(staging_root)
        if not stat.S_ISDIR(st_tmp.st_mode) or ws_safeio.linked(st_tmp):
            raise CIReportError("corrupt", "ZIP staging root must be a real directory")
    except OSError as exc:
        raise CIReportError("corrupt", f"invalid ZIP staging root: {exc}") from exc

    staging_resolved = staging_root.resolve()
    archive_dir = Path(tempfile.mkdtemp(prefix="archive-", dir=str(staging_root)))
    archive_resolved = archive_dir.resolve()

    extracted: List[Tuple[str, Path, bytes, str]] = []
    try:
        with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
            infos = zf.infolist()
            if not infos:
                raise CIReportError("corrupt", f"empty ZIP archive: {label}")
            if len(infos) > limits.max_files:
                raise CIReportError(
                    "corrupt",
                    f"ZIP archive entry count ({len(infos)}) exceeds max_files ({limits.max_files}): {label}",
                )
            seen_exact = set()
            seen_folded: Dict[str, str] = {}
            declared_total = 0

            for info in infos:
                name = info.filename
                if info.orig_filename != name:
                    raise CIReportError("corrupt", f"ZIP member name normalization mismatch: {name!r}")
                if info.flag_bits & 0x1:
                    raise CIReportError("corrupt", f"encrypted ZIP member rejected: {name!r}")
                mode = info.external_attr >> 16
                if info.is_dir() or (info.external_attr & 0x10) or stat.S_IFMT(mode) not in (0, stat.S_IFREG):
                    raise CIReportError("corrupt", f"non-regular ZIP member rejected: {name!r}")
                norm_name = _validate_relative_path(name, label="ZIP member")
                if norm_name in seen_exact:
                    raise CIReportError("corrupt", f"duplicate ZIP member rejected: {norm_name!r}")
                folded = norm_name.casefold()
                if folded in seen_folded:
                    raise CIReportError(
                        "corrupt",
                        f"case-colliding ZIP members rejected: {seen_folded[folded]!r} vs {norm_name!r}",
                    )
                seen_exact.add(norm_name)
                seen_folded[folded] = norm_name

                if info.file_size < 0 or info.file_size > limits.max_file_bytes:
                    raise CIReportError(
                        "corrupt",
                        f"ZIP member exceeds max_file_bytes ({limits.max_file_bytes}): {norm_name!r}",
                    )
                declared_total += info.file_size
                if declared_total > limits.max_total_bytes:
                    raise CIReportError(
                        "corrupt",
                        f"ZIP archive exceeds max_total_bytes ({limits.max_total_bytes}): {label}",
                    )
                _check_zip_ratio(info.file_size, info.compress_size, limits.max_zip_ratio, norm_name)

            # Extract deterministically sorted by member name.
            actual_total = 0
            for info in sorted(infos, key=lambda item: item.filename):
                rel = info.filename
                dest = archive_dir.joinpath(*rel.split("/"))
                # Double-check resolved target remains strictly inside staging dir.
                dest_resolved = dest.resolve()
                try:
                    dest_resolved.relative_to(archive_resolved)
                    dest_resolved.relative_to(staging_resolved)
                except ValueError as exc:
                    raise CIReportError("corrupt", f"ZIP extraction escaped staging directory: {rel!r}") from exc
                dest.parent.mkdir(parents=True, exist_ok=True)
                digest = hashlib.sha256()
                buf = bytearray()
                with zf.open(info, "r") as src, dest.open("xb") as dst:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        actual_total += len(chunk)
                        buf.extend(chunk)
                        if len(buf) > limits.max_file_bytes:
                            raise CIReportError(
                                "corrupt",
                                f"ZIP member expanded beyond max_file_bytes ({limits.max_file_bytes}): {rel!r}",
                            )
                        if actual_total > limits.max_total_bytes:
                            raise CIReportError(
                                "corrupt",
                                f"ZIP archive expanded beyond max_total_bytes ({limits.max_total_bytes}): {label}",
                            )
                        _check_zip_ratio(len(buf), info.compress_size, limits.max_zip_ratio, rel)
                        digest.update(chunk)
                        dst.write(chunk)
                extracted.append((rel, dest, bytes(buf), digest.hexdigest()))
    except CIReportError:
        raise
    except _ARCHIVE_ERRORS as exc:
        raise CIReportError("corrupt", f"invalid ZIP archive {label}: {exc}") from exc
    return extracted


# ---------------------------------------------------------------- JSON & manifest


def _load_strict_json_bytes(data: bytes, label: str) -> Dict[str, Any]:
    if not data.strip():
        raise CIReportError("corrupt", f"empty JSON file: {label}")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CIReportError("corrupt", f"invalid UTF-8 in JSON {label}: {exc}") from exc
    try:
        obj = json.loads(
            text,
            object_pairs_hook=coverwhy._reject_duplicate_json_keys,
            parse_constant=coverwhy._reject_json_constant,
        )
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise CIReportError("corrupt", f"invalid JSON in {label}: {exc}") from exc
    if not isinstance(obj, dict):
        raise CIReportError("corrupt", f"JSON root must be an object in {label}")
    return obj


def _parse_iso_utc(raw: Any, label: str = "created_at") -> datetime:
    if not isinstance(raw, str) or not raw.strip():
        raise CIReportError("corrupt", f"{label} must be an ISO-8601 UTC timestamp")
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except (ValueError, OverflowError) as exc:
        raise CIReportError("corrupt", f"invalid {label} timestamp: {raw!r}") from exc
    if dt.tzinfo is None:
        raise CIReportError("corrupt", f"{label} must include timezone offset: {raw!r}")
    return dt.astimezone(timezone.utc)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_manifest_expected(items: Any) -> List[Dict[str, Any]]:
    if items is None:
        return []
    if not isinstance(items, list):
        raise CIReportError("corrupt", "manifest.expected_reports must be a list")
    out: List[Dict[str, Any]] = []
    for item in items:
        if isinstance(item, str):
            name = _validate_relative_path(item, label="expected_reports entry")
            out.append({"name": name, "kind": None, "format": None, "required": True})
        elif isinstance(item, dict):
            raw_name = item.get("name")
            if not isinstance(raw_name, str):
                raise CIReportError("corrupt", "expected_reports entry name must be a string")
            name = _validate_relative_path(raw_name, label="expected_reports entry name")
            kind = item.get("kind")
            if kind is not None and kind not in ("coverage", "junit"):
                raise CIReportError("corrupt", f"invalid expected_reports kind: {kind!r}")
            fmt = item.get("format")
            if fmt is not None and not isinstance(fmt, str):
                raise CIReportError("corrupt", f"invalid expected_reports format: {fmt!r}")
            required = item.get("required", True)
            if not isinstance(required, bool):
                raise CIReportError("corrupt", "expected_reports.required must be boolean")
            out.append({"name": name, "kind": kind, "format": fmt, "required": required})
        else:
            raise CIReportError("corrupt", "manifest.expected_reports items must be string or object")
    return out


# ---------------------------------------------------------------- identification


def _identify_bytes(data: bytes, declared_format: Optional[str] = None) -> Tuple[str, str, str]:
    """Return (format, unit, mode) using coverwhy_workspace.formats.identify and coverwhy.UNITS."""
    fmt, unit, mode = ws_formats.identify(data)
    if fmt in coverwhy.UNITS:
        unit = coverwhy.UNITS[fmt]
    if declared_format and declared_format not in ("auto", fmt):
        raise CIReportError(
            "incompatible",
            f"declared format {declared_format!r} does not match detected format {fmt!r}",
        )
    return fmt, unit, mode


def _safe_temp_copy(data: bytes, suffix: str, staging_root: Path) -> Path:
    fd, raw_path = tempfile.mkstemp(prefix="rpt-", suffix=suffix, dir=str(staging_root))
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
    except BaseException:
        try:
            os.unlink(raw_path)
        except OSError:
            pass
        raise
    return Path(raw_path)


def _format_suffix(fmt: str) -> str:
    return {
        "go": ".out",
        "coverage-py": ".json",
        "lcov": ".info",
        "cobertura": ".xml",
        "junit": ".xml",
    }.get(fmt, ".txt")


def _register_file(
    collection: SideCollection,
    *,
    logical_name: str,
    source_path: str,
    source_kind: str,
    data: bytes,
    sha256: str,
    declared_kind: Optional[str],
    declared_format: Optional[str],
    staging_root: Path,
    temp_path: Optional[Path] = None,
) -> None:
    fmt = "unknown"
    unit = "unknown"
    mode = ""
    parse_error: Optional[str] = None
    try:
        fmt, unit, mode = _identify_bytes(data, declared_format=declared_format)
        if declared_kind == "junit" and fmt != "junit":
            raise CIReportError("incompatible", f"expected JUnit report but detected {fmt}")
        if declared_kind == "coverage" and fmt == "junit":
            raise CIReportError("incompatible", "expected coverage report but detected junit")
    except CIReportError as exc:
        parse_error = _sanitize_error_msg(exc)
        collection.errors.append({"status": exc.status, "path": logical_name, "message": parse_error})
    except ValueError as exc:
        parse_error = _sanitize_error_msg(exc)
        collection.errors.append({"status": "corrupt", "path": logical_name, "message": parse_error})

    if temp_path is None and parse_error is None:
        temp_path = _safe_temp_copy(data, _format_suffix(fmt), staging_root)

    collection.files.append(
        CollectedFile(
            logical_name=logical_name,
            source_path=source_path,
            source_kind=source_kind,
            declared_kind=declared_kind,
            declared_format=declared_format,
            sha256=sha256,
            size_bytes=len(data),
            fmt=fmt,
            unit=unit,
            mode=mode,
            temp_path=temp_path,
            content=data,
            parse_error=parse_error,
        )
    )


def _walk_directory(
    root: Path,
    limits: CollectionLimits,
    *,
    depth: int = 0,
    rel_prefix: str = "",
) -> List[Tuple[str, Path]]:
    """Deterministically list regular files under root while rejecting symlinks/special files."""
    if depth > limits.max_depth:
        raise CIReportError("corrupt", f"directory nesting exceeds max_depth ({limits.max_depth})")
    try:
        root_st = os.lstat(root)
    except FileNotFoundError as exc:
        raise CIReportError("missing", f"directory not found: {_sanitize_error_msg(root)}") from exc
    except OSError as exc:
        raise CIReportError("corrupt", f"cannot stat directory {_sanitize_error_msg(root)}: {exc}") from exc
    if ws_safeio.linked(root_st) or not stat.S_ISDIR(root_st.st_mode):
        raise CIReportError("corrupt", f"directory must not be a symlink or non-directory: {_sanitize_error_msg(root)}")

    results: List[Tuple[str, Path]] = []
    try:
        entries = sorted(os.scandir(root), key=lambda e: e.name)
    except OSError as exc:
        raise CIReportError("corrupt", f"cannot list directory {_sanitize_error_msg(root)}: {exc}") from exc

    for entry in entries:
        if _has_unsafe_chars(entry.name) or _is_win_reserved(entry.name):
            raise CIReportError("corrupt", f"unsafe entry name in directory: {entry.name!r}")
        rel = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError as exc:
            raise CIReportError("corrupt", f"cannot stat entry {rel!r}: {exc}") from exc
        if ws_safeio.linked(st):
            raise CIReportError("corrupt", f"symlink rejected inside directory: {rel!r}")
        if stat.S_ISDIR(st.st_mode):
            results.extend(_walk_directory(Path(entry.path), limits, depth=depth + 1, rel_prefix=rel))
        elif stat.S_ISREG(st.st_mode):
            if st.st_nlink > 1:
                raise CIReportError("corrupt", f"hardlinked file (st_nlink={st.st_nlink}) rejected: {rel!r}")
            results.append((rel, Path(entry.path)))
        else:
            raise CIReportError("corrupt", f"special file rejected inside directory: {rel!r}")
    return results


def _ingest_manifest(
    manifest_path: Path,
    collection: SideCollection,
    limits: CollectionLimits,
    staging_root: Path,
    totals: Dict[str, int],
) -> None:
    raw, _sha = _read_safe_file(manifest_path, limits.max_manifest_bytes)
    data = _load_strict_json_bytes(raw, _sanitize_error_msg(manifest_path))
    if data.get("schema") != MANIFEST_SCHEMA:
        raise CIReportError(
            "corrupt",
            f"manifest schema must be {MANIFEST_SCHEMA!r}, got {data.get('schema')!r}",
        )

    for key in (
        "provider",
        "commit_sha",
        "run_id",
        "run_attempt",
        "repository",
        "branch",
        "workflow",
        "config_hash",
        "created_at",
    ):
        val = data.get(key)
        if val is not None:
            if isinstance(val, bool) or not isinstance(val, (str, int)):
                raise CIReportError("corrupt", f"manifest.{key} must be string or int")
            cleaned = _clean_text(val)
            existing = collection.declared_provenance.get(key)
            if existing is not None:
                same = (
                    existing.strip().lower() == cleaned.strip().lower()
                    if key == "commit_sha"
                    else existing == cleaned
                )
                if not same:
                    raise CIReportError(
                        "mismatch",
                        f"conflicting manifest.{key} across manifests: {existing!r} vs {cleaned!r}",
                    )
            else:
                collection.declared_provenance[key] = cleaned

    for ref_key in ("expected_inventory_ref", "provenance_receipt_ref"):
        val = data.get(ref_key)
        if val is not None:
            if not isinstance(val, str):
                raise CIReportError("corrupt", f"manifest.{ref_key} must be string")
            cleaned_ref = _clean_text(val)
            existing_ref = collection.manifest_refs.get(ref_key)
            if existing_ref is not None and existing_ref != cleaned_ref:
                raise CIReportError(
                    "corrupt",
                    f"conflicting manifest.{ref_key} across manifests: {existing_ref!r} vs {cleaned_ref!r}",
                )
            collection.manifest_refs[ref_key] = cleaned_ref

    collection.expected_reports.extend(_parse_manifest_expected(data.get("expected_reports")))

    reports = data.get("reports")
    if reports is None:
        raise CIReportError("corrupt", "manifest.reports is required and must be a list")
    if not isinstance(reports, list):
        raise CIReportError("corrupt", "manifest.reports must be a list")

    base_dir = manifest_path.parent
    base_resolved = base_dir.resolve()
    parsed_entries: List[Tuple[str, str, Optional[str], Optional[str]]] = []
    for item in reports:
        if isinstance(item, str):
            rel = _validate_relative_path(item, label="manifest report path")
            parsed_entries.append((rel, rel, None, None))
        elif isinstance(item, dict):
            raw_path = item.get("path")
            if not isinstance(raw_path, str):
                raise CIReportError("corrupt", "manifest report path must be a string")
            rel = _validate_relative_path(raw_path, label="manifest report path")
            name_raw = item.get("name", rel)
            logical = _validate_relative_path(name_raw, label="manifest report name")
            kind = item.get("kind")
            if kind is not None and kind not in ("coverage", "junit"):
                raise CIReportError("corrupt", f"invalid manifest report kind: {kind!r}")
            fmt = item.get("format")
            if fmt is not None and not isinstance(fmt, str):
                raise CIReportError("corrupt", f"invalid manifest report format: {fmt!r}")
            parsed_entries.append((logical, rel, kind, fmt))
        else:
            raise CIReportError("corrupt", "manifest.reports entries must be string or object")

    for logical, rel, kind, fmt in sorted(parsed_entries, key=lambda x: (x[0], x[1])):
        totals["files"] += 1
        if totals["files"] > limits.max_files:
            raise CIReportError("corrupt", f"file count exceeds max_files ({limits.max_files})")
        target = base_dir.joinpath(*rel.split("/"))
        # Verify lexical containment inside manifest parent before reading.
        try:
            target.resolve().relative_to(base_resolved)
        except ValueError as exc:
            raise CIReportError("corrupt", f"manifest report escapes manifest directory: {rel!r}") from exc
        content, sha = _read_safe_file(target, limits.max_file_bytes)
        totals["bytes"] += len(content)
        if totals["bytes"] > limits.max_total_bytes:
            raise CIReportError("corrupt", f"total bytes exceed max_total_bytes ({limits.max_total_bytes})")
        _register_file(
            collection,
            logical_name=logical,
            source_path=_clean_text(str(target), 512),
            source_kind="manifest",
            data=content,
            sha256=sha,
            declared_kind=kind,
            declared_format=fmt,
            staging_root=staging_root,
        )


def _ingest_path(
    raw_path: str,
    collection: SideCollection,
    limits: CollectionLimits,
    staging_root: Path,
    totals: Dict[str, int],
    *,
    declared_kind: Optional[str] = None,
) -> None:
    path = _validate_fs_path(raw_path, label=f"{collection.side} path")
    try:
        st = os.lstat(path)
    except FileNotFoundError as exc:
        raise CIReportError("missing", f"missing {collection.side} input: {_sanitize_error_msg(raw_path)}") from exc
    except OSError as exc:
        raise CIReportError("corrupt", f"cannot stat {collection.side} input {_sanitize_error_msg(raw_path)}: {exc}") from exc

    if ws_safeio.linked(st):
        raise CIReportError("corrupt", f"symlink rejected: {_sanitize_error_msg(raw_path)}")

    if stat.S_ISDIR(st.st_mode):
        entries = _walk_directory(path, limits)
        for rel, file_path in entries:
            totals["files"] += 1
            if totals["files"] > limits.max_files:
                raise CIReportError("corrupt", f"file count exceeds max_files ({limits.max_files})")
            content, sha = _read_safe_file(file_path, limits.max_file_bytes)
            totals["bytes"] += len(content)
            if totals["bytes"] > limits.max_total_bytes:
                raise CIReportError("corrupt", f"total bytes exceed max_total_bytes ({limits.max_total_bytes})")
            _register_file(
                collection,
                logical_name=rel,
                source_path=_clean_text(str(file_path), 512),
                source_kind="directory",
                data=content,
                sha256=sha,
                declared_kind=declared_kind,
                declared_format=None,
                staging_root=staging_root,
            )
        return

    if not stat.S_ISREG(st.st_mode):
        raise CIReportError("corrupt", f"non-regular input rejected: {_sanitize_error_msg(raw_path)}")

    if path.suffix.lower() == ".zip":
        members = _safe_extract_zip(path, limits, staging_root)
        for rel, dest_path, content, sha in members:
            totals["files"] += 1
            if totals["files"] > limits.max_files:
                raise CIReportError("corrupt", f"file count exceeds max_files ({limits.max_files})")
            totals["bytes"] += len(content)
            if totals["bytes"] > limits.max_total_bytes:
                raise CIReportError("corrupt", f"total bytes exceed max_total_bytes ({limits.max_total_bytes})")
            _register_file(
                collection,
                logical_name=rel,
                source_path=_clean_text(f"{path}!{rel}", 512),
                source_kind="zip",
                data=content,
                sha256=sha,
                declared_kind=declared_kind,
                declared_format=None,
                staging_root=staging_root,
                temp_path=dest_path,
            )
        return

    totals["files"] += 1
    if totals["files"] > limits.max_files:
        raise CIReportError("corrupt", f"file count exceeds max_files ({limits.max_files})")
    content, sha = _read_safe_file(path, limits.max_file_bytes)
    totals["bytes"] += len(content)
    if totals["bytes"] > limits.max_total_bytes:
        raise CIReportError("corrupt", f"total bytes exceed max_total_bytes ({limits.max_total_bytes})")
    _register_file(
        collection,
        logical_name=path.name,
        source_path=_clean_text(str(path), 512),
        source_kind="file",
        data=content,
        sha256=sha,
        declared_kind=declared_kind,
        declared_format=None,
        staging_root=staging_root,
    )


def _detect_duplicates(collection: SideCollection) -> None:
    by_name: Dict[str, int] = defaultdict(int)
    by_sha: Dict[str, List[str]] = defaultdict(list)
    for item in collection.files:
        by_name[item.logical_name] += 1
        by_sha[item.sha256].append(item.logical_name)
    collection.duplicate_paths = sorted(name for name, count in by_name.items() if count > 1)
    collection.duplicate_digests = [
        {"sha256": sha, "paths": sorted(names)}
        for sha, names in sorted(by_sha.items())
        if len(names) > 1
    ]


def _collect_side(
    side: str,
    *,
    paths: Sequence[str],
    coverage_paths: Sequence[str],
    junit_paths: Sequence[str],
    manifests: Sequence[str],
    expected_reports: Sequence[Dict[str, Any]],
    limits: CollectionLimits,
    staging_root: Path,
) -> SideCollection:
    collection = SideCollection(side=side, expected_reports=list(expected_reports))
    totals = {"files": 0, "bytes": 0}
    try:
        for m in manifests:
            m_path = _validate_fs_path(m, label=f"{side} manifest")
            _ingest_manifest(m_path, collection, limits, staging_root, totals)
        for p in paths:
            _ingest_path(p, collection, limits, staging_root, totals, declared_kind=None)
        for p in coverage_paths:
            _ingest_path(p, collection, limits, staging_root, totals, declared_kind="coverage")
        for p in junit_paths:
            _ingest_path(p, collection, limits, staging_root, totals, declared_kind="junit")
    except CIReportError as exc:
        collection.errors.append({"status": exc.status, "path": side, "message": _sanitize_error_msg(exc)})

    collection.files.sort(key=lambda item: (item.logical_name, item.sha256, item.source_path))
    _detect_duplicates(collection)
    return collection


# ---------------------------------------------------------------- expectations


def _evaluate_expected_reports(collection: SideCollection) -> Dict[str, Any]:
    if not collection.expected_reports:
        return {
            "expected": [],
            "present": [],
            "missing": [],
            "ambiguous": [],
            "unexpected": [],
            "status": "not_specified",
        }
    present: List[str] = []
    missing: List[str] = []
    ambiguous: List[str] = []
    matched_names = set()

    by_exact: Dict[str, List[CollectedFile]] = defaultdict(list)
    by_base: Dict[str, List[CollectedFile]] = defaultdict(list)
    for item in collection.files:
        by_exact[item.logical_name].append(item)
        by_base[item.logical_name.rsplit("/", 1)[-1]].append(item)

    expected_names = []
    for spec in sorted(collection.expected_reports, key=lambda s: s["name"]):
        name = spec["name"]
        required = spec.get("required", True)
        kind = spec.get("kind")
        expected_names.append(name)

        matches = by_exact.get(name, [])
        if not matches and "/" not in name:
            matches = by_base.get(name, [])
        if kind == "junit":
            matches = [m for m in matches if m.fmt == "junit"]
        elif kind == "coverage":
            matches = [m for m in matches if m.fmt != "junit" and m.fmt != "unknown"]

        if len(matches) == 1:
            present.append(name)
            matched_names.add(matches[0].logical_name)
        elif len(matches) > 1:
            ambiguous.append(name)
        else:
            if required:
                missing.append(name)

    unexpected = sorted({f.logical_name for f in collection.files if f.logical_name not in matched_names})
    if ambiguous:
        status = "ambiguous"
    elif missing:
        status = "missing_artifact"
    else:
        status = "complete"
    return {
        "expected": expected_names,
        "present": sorted(present),
        "missing": sorted(missing),
        "ambiguous": sorted(ambiguous),
        "unexpected": unexpected,
        "status": status,
    }


# ---------------------------------------------------------------- provider env


def detect_provider_context(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Detect CI provider and extract ONLY an explicit allowlist of non-secret variables."""
    source = env if env is not None else os.environ
    provider = "local"
    if source.get("GITHUB_ACTIONS", "").lower() == "true":
        provider = "github-actions"
    elif source.get("CIRCLECI", "").lower() == "true":
        provider = "circleci"
    elif source.get("BUILDKITE", "").lower() == "true":
        provider = "buildkite"
    elif source.get("GITLAB_CI", "").lower() == "true":
        provider = "gitlab-ci"
    elif source.get("JENKINS_URL") or source.get("JENKINS_HOME"):
        provider = "jenkins"
    elif (
        source.get("TF_BUILD", "").lower() == "true"
        or source.get("SYSTEM_TEAMFOUNDATIONCOLLECTIONURI")
    ):
        provider = "azure-devops"
    elif source.get("BITBUCKET_BUILD_NUMBER") or source.get("BITBUCKET_PIPELINE_UUID"):
        provider = "bitbucket-pipelines"

    mapping = _PROVIDER_ALLOWLIST.get(provider, {})
    fields: Dict[str, str] = {}
    for field_name, env_key in sorted(mapping.items()):
        raw = source.get(env_key)
        if raw is not None and str(raw).strip():
            fields[field_name] = _clean_text(raw)
    if provider == "circleci" and "repository" not in fields:
        user = fields.get("project_username")
        repo = fields.get("project_reponame")
        if user and repo:
            fields["repository"] = _clean_text(f"{user}/{repo}")

    return {"provider": provider, "fields": fields}


# ---------------------------------------------------------------- provenance


def _merge_provenance(
    *,
    cli_values: Mapping[str, Optional[str]],
    manifest_values: Mapping[str, Any],
    provider_ctx: Mapping[str, Any],
    use_provider_defaults: bool,
) -> Dict[str, Optional[str]]:
    provider_fields = provider_ctx.get("fields", {}) if use_provider_defaults else {}
    keys = (
        "provider",
        "commit_sha",
        "run_id",
        "run_attempt",
        "repository",
        "branch",
        "workflow",
        "config_hash",
        "created_at",
    )
    out: Dict[str, Optional[str]] = {}
    for key in keys:
        if cli_values.get(key) is not None:
            out[key] = _clean_text(cli_values[key])
        elif manifest_values.get(key) is not None:
            out[key] = _clean_text(manifest_values[key])
        elif key == "provider":
            out[key] = _clean_text(provider_ctx.get("provider", "local"))
        elif use_provider_defaults and provider_fields.get(key) is not None:
            out[key] = _clean_text(provider_fields[key])
        else:
            out[key] = None
    return out


def _validate_provenance(
    declared: Mapping[str, Optional[str]],
    *,
    expected_commit: Optional[str] = None,
    expected_repo: Optional[str] = None,
    expected_branch: Optional[str] = None,
    max_age_days: Optional[float] = None,
    now: Optional[datetime] = None,
) -> Tuple[str, List[Dict[str, str]]]:
    issues: List[Dict[str, str]] = []
    worst = "verified"

    def _bump(status: str, field_name: str, msg: str) -> None:
        nonlocal worst
        issues.append({"status": status, "field": field_name, "message": msg})
        order = {"verified": 0, "stale": 1, "mismatch": 2, "corrupt": 3}
        if order.get(status, 0) > order.get(worst, 0):
            worst = status

    if expected_commit:
        want = expected_commit.strip().lower()
        got = (declared.get("commit_sha") or "").strip().lower()
        if not got:
            _bump("mismatch", "commit_sha", f"expected commit_sha {want!r}, but none was declared")
        elif got != want:
            _bump("mismatch", "commit_sha", f"commit_sha mismatch: declared {got!r}, expected {want!r}")

    if expected_repo:
        want = expected_repo.strip()
        got = (declared.get("repository") or "").strip()
        if not got:
            _bump("mismatch", "repository", f"expected repository {want!r}, but none was declared")
        elif got != want:
            _bump("mismatch", "repository", f"repository mismatch: declared {got!r}, expected {want!r}")

    if expected_branch:
        want = expected_branch.strip()
        got = (declared.get("branch") or "").strip()
        if not got:
            _bump("mismatch", "branch", f"expected branch {want!r}, but none was declared")
        elif got != want:
            _bump("mismatch", "branch", f"branch mismatch: declared {got!r}, expected {want!r}")

    if max_age_days is not None:
        if not math.isfinite(max_age_days) or max_age_days < 0:
            _bump("corrupt", "max_age_days", "max_age_days must be finite and >= 0")
        else:
            raw_ts = declared.get("created_at")
            if not raw_ts:
                _bump("stale", "created_at", "max_age_days set, but created_at timestamp is missing")
            else:
                try:
                    created = _parse_iso_utc(raw_ts, label="created_at")
                except CIReportError as exc:
                    _bump("corrupt", "created_at", _sanitize_error_msg(exc))
                else:
                    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
                    if created > ref_now + timedelta(seconds=DEFAULT_MAX_FUTURE_SKEW_SECONDS):
                        _bump("corrupt", "created_at", f"created_at is in the future: {_format_utc(created)}")
                    elif ref_now - created > timedelta(days=max_age_days):
                        age_days = (ref_now - created).total_seconds() / 86400.0
                        _bump(
                            "stale",
                            "created_at",
                            f"report age {age_days:.2f}d exceeds max_age_days {max_age_days:g}d",
                        )

    return worst, issues


# ---------------------------------------------------------------- git baseline


def _run_git(git_dir: Path, args: Sequence[str]) -> Tuple[int, str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "LANG": "C",
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
    }
    try:
        proc = subprocess.run(
            ["git", "-C", str(git_dir), *args],
            capture_output=True,
            text=True,
            timeout=GIT_TIMEOUT_SECONDS,
            shell=False,
            check=False,
            env=env,
        )
    except FileNotFoundError:
        return 127, "", "git executable not found"
    except subprocess.TimeoutExpired:
        return 124, "", "git command timed out"
    except OSError as exc:
        return 126, "", str(exc)
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def _check_git_baseline(
    git_dir_raw: Optional[str],
    *,
    baseline_kind: str,
    base_commit: Optional[str],
    head_commit: Optional[str],
) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "checked": False,
        "is_shallow_clone": None,
        "status": None,
        "detail": None,
    }
    if not git_dir_raw or baseline_kind == "none":
        return info
    try:
        git_dir = _validate_fs_path(git_dir_raw, label="git-dir")
    except CIReportError as exc:
        info["status"] = "corrupt"
        info["detail"] = _sanitize_error_msg(exc)
        return info
    if not git_dir.is_dir():
        info["status"] = "corrupt"
        info["detail"] = f"git-dir is not a directory: {_sanitize_error_msg(git_dir)}"
        return info

    rc, out, err = _run_git(git_dir, ["rev-parse", "--is-shallow-repository"])
    info["checked"] = True
    if rc != 0:
        info["status"] = "corrupt"
        info["detail"] = f"git rev-parse failed: {_clean_text(err or out)}"
        return info
    is_shallow = out.lower() == "true"
    info["is_shallow_clone"] = is_shallow
    if is_shallow:
        info["status"] = "shallow_clone"
        info["detail"] = "shallow repository detected; baseline ancestry and merge-base cannot be verified reliably"
        return info

    if base_commit:
        bc = base_commit.strip().lower()
        if not _SHA_HEX_RE.fullmatch(bc):
            info["status"] = "corrupt"
            info["detail"] = f"invalid base commit SHA: {bc!r}"
            return info
        rc, _o, err = _run_git(git_dir, ["cat-file", "-e", f"{bc}^{{commit}}"])
        if rc != 0:
            info["status"] = "missing"
            info["detail"] = f"base commit {bc} not reachable in git-dir"
            return info
        if head_commit:
            hc = head_commit.strip().lower()
            if _SHA_HEX_RE.fullmatch(hc):
                rc_h, _oh, _eh = _run_git(git_dir, ["cat-file", "-e", f"{hc}^{{commit}}"])
                if rc_h == 0 and baseline_kind == "merge-base":
                    rc_mb, mb_out, mb_err = _run_git(git_dir, ["merge-base", bc, hc])
                    if rc_mb != 0:
                        info["status"] = "mismatch"
                        info["detail"] = f"merge-base failed: {_clean_text(mb_err)}"
                        return info
                    resolved_mb = mb_out.strip().lower()
                    info["resolved_merge_base"] = resolved_mb
                    if not (resolved_mb == bc or resolved_mb.startswith(bc) or bc.startswith(resolved_mb)):
                        info["status"] = "mismatch"
                        info["detail"] = f"baseline commit {bc} is not merge-base {resolved_mb} of head {hc}"
                        return info
                elif rc_h == 0 and baseline_kind in ("base-tip", "previous-successful-run", "last-comparable"):
                    rc_anc, _oa, _ea = _run_git(git_dir, ["merge-base", "--is-ancestor", bc, hc])
                    info["is_ancestor"] = rc_anc == 0
    return info


# ---------------------------------------------------------------- coverage & junit


def _group_key(item: CollectedFile) -> Tuple[str, str, str]:
    return (item.fmt, item.unit, item.mode)


def _group_label(key: Tuple[str, str, str]) -> str:
    fmt, unit, mode = key
    return f"{fmt}:{unit}:{mode}" if mode else f"{fmt}:{unit}"


def _analyze_coverage(
    base: Optional[SideCollection],
    head: SideCollection,
    *,
    min_coverage: Optional[str],
    max_drop_pp: Optional[str],
    strict_scope: bool,
    normalize_separators: bool,
    exclude: Sequence[str],
    by_package: bool,
) -> Dict[str, Any]:
    head_cov = [f for f in head.files if f.parse_error is None and f.fmt != "junit"]
    base_cov = [f for f in (base.files if base else []) if f.parse_error is None and f.fmt != "junit"]
    needs_pair = max_drop_pp is not None or strict_scope
    missing_required: List[str] = []
    if (min_coverage is not None or needs_pair) and not head_cov:
        missing_required.append("configured coverage gate requires a usable head coverage report")
    if needs_pair and not base_cov:
        missing_required.append("max-drop-pp or strict-scope requires usable base coverage reports")

    head_groups: Dict[Tuple[str, str, str], List[CollectedFile]] = defaultdict(list)
    base_groups: Dict[Tuple[str, str, str], List[CollectedFile]] = defaultdict(list)
    for item in head_cov:
        head_groups[_group_key(item)].append(item)
    for item in base_cov:
        base_groups[_group_key(item)].append(item)

    all_keys = sorted(set(head_groups.keys()) | set(base_groups.keys()))
    incomparable = len(all_keys) > 1
    incomparable_groups = [
        {
            "key": _group_label(k),
            "format": k[0],
            "unit": k[1],
            "mode": k[2],
            "base_files": sorted(f.logical_name for f in base_groups.get(k, [])),
            "head_files": sorted(f.logical_name for f in head_groups.get(k, [])),
        }
        for k in all_keys
    ] if incomparable else []

    head_dup_shas = {d["sha256"] for d in head.duplicate_digests}
    base_dup_shas = {d["sha256"] for d in base.duplicate_digests} if base else set()
    head_dup_names = set(head.duplicate_paths)
    base_dup_names = set(base.duplicate_paths) if base else set()

    group_results: List[Dict[str, Any]] = []
    threshold_failures: List[str] = []
    scope_changed_any = False
    warnings: List[str] = []
    has_ambiguous = False
    has_incompatible = False
    has_corrupt = False

    if base_groups and head_groups and set(base_groups.keys()) != set(head_groups.keys()):
        has_incompatible = True
        warnings.append(
            "base and head contain incompatible coverage metric groups: "
            f"base={[_group_label(k) for k in sorted(base_groups)]}, "
            f"head={[_group_label(k) for k in sorted(head_groups)]}"
        )
    if incomparable:
        warnings.append(
            "multiple incomparable metric groups detected; counts are NEVER summed across groups"
        )

    for key in all_keys:
        fmt, unit, mode = key
        label = _group_label(key)
        b_files = sorted(base_groups.get(key, []), key=lambda f: f.logical_name)
        h_files = sorted(head_groups.get(key, []), key=lambda f: f.logical_name)
        # One report on either side compares directly; a multi-report group
        # needs all matching named reports before it can prove a comparison gate.
        pair_missing = needs_pair and (
            not b_files or not h_files or
            (max(len(b_files), len(h_files)) > 1 and
             {f.logical_name for f in b_files} != {f.logical_name for f in h_files})
        )
        pair_warning = "configured comparison gate requires matching base and head reports"
        if pair_missing and base_cov and head_cov:
            missing_required.append(f"{label}: {pair_warning}")

        g_ambiguous = any(
            f.sha256 in head_dup_shas or f.logical_name in head_dup_names for f in h_files
        ) or any(
            f.sha256 in base_dup_shas or f.logical_name in base_dup_names for f in b_files
        )
        if g_ambiguous:
            has_ambiguous = True
            group_results.append({
                "key": label,
                "format": fmt,
                "unit": unit,
                "mode": mode,
                "status": "ambiguous",
                "aggregation": "refused_duplicate_reports",
                "base_files": [f.logical_name for f in b_files],
                "head_files": [f.logical_name for f in h_files],
                "failures": [],
                "warnings": ["duplicate report path or SHA-256 bytes detected; refusing to sum"],
            })
            warnings.append(f"{label}: duplicate report path or SHA-256 bytes detected; refusing to sum")
            continue

        if not h_files:
            has_incompatible = True
            group_results.append({
                "key": label,
                "format": fmt,
                "unit": unit,
                "mode": mode,
                "status": "missing_head",
                "aggregation": "none",
                "base_files": [f.logical_name for f in b_files],
                "head_files": [],
                "failures": [],
                "warnings": ["base reports present for this metric group but head reports are missing"],
            })
            continue

        try:
            if len(h_files) == 1 and len(b_files) == 1:
                b_prof = coverwhy.read_profile(b_files[0].temp_path, fmt=fmt)
                h_prof = coverwhy.read_profile(h_files[0].temp_path, fmt=fmt)
                report = coverwhy.compare(
                    b_prof,
                    h_prof,
                    normalize_separators=normalize_separators,
                    exclude=tuple(exclude),
                    by_package=by_package,
                )
                failures = coverwhy.evaluate_thresholds(
                    report, min_coverage=min_coverage, max_drop_pp=max_drop_pp
                )
                gaps = coverwhy.coverage_gaps(report, strict=strict_scope)
                sc = bool(report.get("scope_changed", False))
                if sc:
                    scope_changed_any = True
                if failures:
                    threshold_failures.extend(f"{label}: {m}" for m in failures)
                if gaps:
                    warnings.extend(f"{label}: {m}" for m in gaps)
                status = "threshold_failed" if failures else ("scope_changed" if (strict_scope and sc) else "ok")
                group_results.append({
                    "key": label,
                    "format": fmt,
                    "unit": unit,
                    "mode": mode,
                    "status": status,
                    "aggregation": "single_pair",
                    "base_files": [b_files[0].logical_name],
                    "head_files": [h_files[0].logical_name],
                    "before": report["before"],
                    "after": report["after"],
                    "delta_pp": report["delta_pp"],
                    "scope_changed": sc,
                    "failures": failures,
                    "warnings": gaps,
                })
            elif len(h_files) == 1 and len(b_files) == 0:
                h_prof = coverwhy.read_profile(h_files[0].temp_path, fmt=fmt)
                report = coverwhy.inspect_profile(
                    h_prof,
                    normalize_separators=normalize_separators,
                    exclude=tuple(exclude),
                )
                failures = coverwhy.evaluate_thresholds(
                    report, min_coverage=min_coverage, max_drop_pp=None
                )
                gaps = coverwhy.coverage_gaps(report, strict=False)
                if pair_missing:
                    gaps = [*gaps, pair_warning]
                if failures:
                    threshold_failures.extend(f"{label}: {m}" for m in failures)
                if gaps:
                    warnings.extend(f"{label}: {m}" for m in gaps)
                status = ("missing_artifact" if pair_missing else
                          "threshold_failed" if failures else "ok")
                group_results.append({
                    "key": label,
                    "format": fmt,
                    "unit": unit,
                    "mode": mode,
                    "status": status,
                    "aggregation": "single_head",
                    "base_files": [],
                    "head_files": [h_files[0].logical_name],
                    "after": report["total"],
                    "pct": report["pct"],
                    "failures": failures,
                    "warnings": gaps,
                })
            else:
                # Multiple distinct shards in the same (format, unit, mode).
                # Do NOT blindly sum overlapping line/statement counts!
                h_by_name = {f.logical_name: f for f in h_files}
                b_by_name = {f.logical_name: f for f in b_files}
                shard_entries: List[Dict[str, Any]] = []
                g_failures: List[str] = []
                g_scope_changed = False
                g_warnings: List[str] = [
                    "multiple shards present; reported individually without summing potentially overlapping counts"
                ]
                if pair_missing:
                    g_warnings.append(pair_warning)
                for s_name in sorted(set(h_by_name) | set(b_by_name)):
                    bf = b_by_name.get(s_name)
                    hf = h_by_name.get(s_name)
                    if hf and bf:
                        bp = coverwhy.read_profile(bf.temp_path, fmt=fmt)
                        hp = coverwhy.read_profile(hf.temp_path, fmt=fmt)
                        rep = coverwhy.compare(
                            bp,
                            hp,
                            normalize_separators=normalize_separators,
                            exclude=tuple(exclude),
                            by_package=by_package,
                        )
                        fls = coverwhy.evaluate_thresholds(
                            rep, min_coverage=min_coverage, max_drop_pp=max_drop_pp
                        )
                        sc = bool(rep.get("scope_changed", False))
                        if sc:
                            scope_changed_any = True
                            g_scope_changed = True
                        if fls:
                            g_failures.extend(f"{s_name}: {m}" for m in fls)
                        shard_entries.append({
                            "name": s_name,
                            "before": rep["before"],
                            "after": rep["after"],
                            "delta_pp": rep["delta_pp"],
                            "scope_changed": sc,
                            "failures": fls,
                        })
                    elif hf:
                        hp = coverwhy.read_profile(hf.temp_path, fmt=fmt)
                        rep = coverwhy.inspect_profile(
                            hp,
                            normalize_separators=normalize_separators,
                            exclude=tuple(exclude),
                        )
                        fls = coverwhy.evaluate_thresholds(rep, min_coverage=min_coverage, max_drop_pp=None)
                        if fls:
                            g_failures.extend(f"{s_name}: {m}" for m in fls)
                        shard_entries.append({
                            "name": s_name,
                            "after": rep["total"],
                            "pct": rep["pct"],
                            "failures": fls,
                            **({"status": "missing_base"} if needs_pair else {}),
                        })
                    else:
                        g_warnings.append(f"shard missing in head: {s_name}")
                        shard_entries.append({"name": s_name, "status": "missing_head"})
                if g_failures:
                    threshold_failures.extend(f"{label}: {m}" for m in g_failures)
                warnings.extend(f"{label}: {m}" for m in g_warnings)
                g_status = (
                    "missing_artifact" if pair_missing else "threshold_failed"
                    if g_failures
                    else ("scope_changed" if (strict_scope and g_scope_changed) else "ok")
                )
                group_results.append({
                    "key": label,
                    "format": fmt,
                    "unit": unit,
                    "mode": mode,
                    "status": g_status,
                    "aggregation": "not_summed_shards",
                    "base_files": [f.logical_name for f in b_files],
                    "head_files": [f.logical_name for f in h_files],
                    "shards": shard_entries,
                    "failures": g_failures,
                    "warnings": g_warnings,
                })
        except (ValueError, OSError) as exc:
            has_corrupt = True
            msg = _sanitize_error_msg(exc)
            group_results.append({
                "key": label,
                "format": fmt,
                "unit": unit,
                "mode": mode,
                "status": "corrupt",
                "aggregation": "none",
                "base_files": [f.logical_name for f in b_files],
                "head_files": [f.logical_name for f in h_files],
                "failures": [],
                "warnings": [msg],
            })
            warnings.append(f"{label}: {msg}")

    return {
        "_missing_required": missing_required,
        "groups": group_results,
        "incomparable_metric_groups": incomparable_groups,
        "threshold_failures": threshold_failures,
        "scope_changed": scope_changed_any,
        "has_ambiguous": has_ambiguous,
        "has_incompatible": has_incompatible,
        "has_corrupt": has_corrupt,
        "warnings": warnings,
    }


def _analyze_junit(base: Optional[SideCollection], head: SideCollection) -> Dict[str, Any]:
    head_junit = [f for f in head.files if f.parse_error is None and f.fmt == "junit"]
    base_junit = [f for f in (base.files if base else []) if f.parse_error is None and f.fmt == "junit"]
    if not head_junit and not base_junit:
        return {"status": "none", "present": False}
    if not head_junit:
        return {
            "status": "missing_artifact",
            "present": False,
            "base_files": [f.logical_name for f in base_junit],
            "head_files": [],
            "error": "JUnit base provided without JUnit head report",
        }
    head_paths = [str(f.temp_path) for f in head_junit if f.temp_path is not None]
    base_paths = [str(f.temp_path) for f in base_junit if f.temp_path is not None]
    try:
        head_run = coverwhy_triage.read_run(head_paths)
        if base_paths:
            base_run = coverwhy_triage.read_run(base_paths)
            res = coverwhy_triage.compare_runs(base_run, head_run)
            return {
                "status": "compared",
                "present": True,
                "base_files": [f.logical_name for f in base_junit],
                "head_files": [f.logical_name for f in head_junit],
                "headline": _clean_text(res.get("headline", ""), MAX_SUMMARY_MESSAGE),
                "before": res.get("before"),
                "after": res.get("after"),
                "diff_counts": res.get("counts"),
                "ambiguous_missing": res.get("ambiguous_missing", 0),
                "matching_reliable": res.get("matching_reliable"),
            }
        res = coverwhy_triage.diagnose_run(head_run)
        return {
            "status": "diagnosed",
            "present": True,
            "base_files": [],
            "head_files": [f.logical_name for f in head_junit],
            "headline": _clean_text(res.get("headline", ""), MAX_SUMMARY_MESSAGE),
            "counts": res.get("counts"),
            "completeness": res.get("completeness"),
        }
    except (JUnitReportError, OSError, ValueError) as exc:
        return {
            "status": "corrupt",
            "present": True,
            "base_files": [f.logical_name for f in base_junit],
            "head_files": [f.logical_name for f in head_junit],
            "error": _sanitize_error_msg(exc),
        }


# ---------------------------------------------------------------- serialization


def _file_records(collection: Optional[SideCollection]) -> List[Dict[str, Any]]:
    if collection is None:
        return []
    return [
        {
            "logical_name": f.logical_name,
            "source_kind": f.source_kind,
            "format": f.fmt,
            "unit": f.unit,
            "mode": f.mode,
            "size_bytes": f.size_bytes,
            "sha256": f.sha256,
            "parse_error": f.parse_error,
        }
        for f in collection.files
    ]


def _normalize_native_exit(code: Optional[int], status: str) -> Tuple[bool, int]:
    """Return (native_failed, effective_nonzero_exit_code)."""
    if code is not None and code != 0:
        if 1 <= code <= 255:
            return True, code
        if code < 0:
            sig = abs(code)
            return True, (128 + sig) if (128 + sig) <= 255 else 1
        return True, 1
    if status in FAILING_NATIVE_STATUSES:
        return True, 1
    return False, 0


def _decide_exit(
    *,
    mode: str,
    native_exit_code: Optional[int],
    native_test_status: str,
    diagnostic_status: str,
    has_hard_error: bool,
    has_threshold_fail: bool,
    has_scope_fail: bool,
) -> Tuple[str, int]:
    native_failed, native_code = _normalize_native_exit(native_exit_code, native_test_status)
    if native_failed:
        return "native_failed", native_code
    if mode == "strict":
        if has_hard_error:
            return "error", 2
        if has_threshold_fail or has_scope_fail:
            return "fail", 1
        return "pass", 0
    # advisory mode: exit 0 on completed diagnostics even with warnings/drops,
    # but NEVER masquerade as a passed gate when any error or failure occurred.
    if (
        diagnostic_status == "ok"
        and not has_hard_error
        and not has_threshold_fail
        and not has_scope_fail
    ):
        return "pass", 0
    return "advisory", 0


def format_json_report(report: Mapping[str, Any]) -> str:
    """Serialize report deterministically with strict JSON rules."""
    return json.dumps(report, sort_keys=True, ensure_ascii=True, allow_nan=False, indent=2) + "\n"


def render_markdown_summary(report: Mapping[str, Any]) -> str:
    """Render bounded, sanitized Markdown summary safe for CI job logs and PRs."""
    lines: List[str] = []
    mode = report["mode"] if report["mode"] in MODES else _md_cell(report["mode"])
    diag = report["diagnostic_status"] if re.fullmatch(r"[a-z_]+", str(report["diagnostic_status"])) else _md_cell(report["diagnostic_status"])
    gate = report["gate_status"] if re.fullmatch(r"[a-z_]+", str(report["gate_status"])) else _md_cell(report["gate_status"])
    native_status = report["native_test_status"] if report["native_test_status"] in NATIVE_STATUSES else _md_cell(report["native_test_status"])
    native_code = report["native_exit_code"]
    eff_code = report["effective_exit_code"]
    baseline_status = report["baseline"]["status"] if report["baseline"]["status"] in BASELINE_STATUSES else _md_cell(report["baseline"]["status"])
    baseline_kind = report["baseline"]["kind"] if report["baseline"]["kind"] in BASELINE_KINDS else _md_cell(report["baseline"]["kind"])

    gate_note = " (NOT a passing gate)" if gate == "advisory" else ""
    lines.append(f"## CoverWhy CI Report ({gate}){gate_note}")
    lines.append("")
    lines.append(f"- Mode: `{mode}`")
    lines.append(f"- Diagnostic status: `{diag}`")
    lines.append(f"- Gate status: `{gate}`{gate_note} (effective exit code: `{eff_code}`)")
    lines.append(f"- Native test status: `{native_status}` (exit code: `{native_code if native_code is not None else 'unset'}`)")
    lines.append(f"- Baseline: `{baseline_kind}` (`{baseline_status}`)")
    lines.append(f"- Provider: `{_md_cell(report['provenance']['head'].get('provider') or 'local')}`")
    lines.append("")

    cov = report["coverage"]
    lines.append("### Coverage Groups")
    lines.append("")
    if not cov["groups"]:
        lines.append("No valid coverage reports collected.")
    else:
        lines.append("| Group | Aggregation | Before | After | Delta | Status |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for g in cov["groups"][:MAX_SUMMARY_ROWS]:
            bef = f"{g['before'][0]}/{g['before'][1]}" if "before" in g else "-"
            aft = f"{g['after'][0]}/{g['after'][1]}" if "after" in g else "-"
            dlt = f"{g['delta_pp']:+.3f} pp" if "delta_pp" in g else "-"
            agg = g["aggregation"] if re.fullmatch(r"[a-z_]+", str(g["aggregation"])) else _md_cell(g["aggregation"])
            g_status = g["status"] if re.fullmatch(r"[a-z_]+", str(g["status"])) else _md_cell(g["status"])
            lines.append(
                f"| `{_md_cell(g['key'])}` | `{agg}` | {bef} | {aft} | {dlt} | `{g_status}` |"
            )
    if cov["incomparable_metric_groups"]:
        lines.append("")
        lines.append("**Incomparable metric groups:** counts are kept separate and never summed.")
    if cov["threshold_failures"]:
        lines.append("")
        lines.append("**Threshold failures:**")
        for msg in cov["threshold_failures"][:MAX_SUMMARY_ROWS]:
            lines.append(f"- {_md_cell(msg, MAX_SUMMARY_MESSAGE)}")

    junit = report["junit"]
    if junit.get("present") or junit.get("status") != "none":
        lines.append("")
        lines.append("### Test Diagnostics (JUnit)")
        lines.append("")
        lines.append(f"- Status: `{_md_cell(junit['status'])}`")
        if junit.get("headline"):
            lines.append(f"- Headline: {_md_cell(junit['headline'], MAX_SUMMARY_MESSAGE)}")
        if junit.get("error"):
            lines.append(f"- Error: {_md_cell(junit['error'], MAX_SUMMARY_MESSAGE)}")
        lines.append("- Note: JUnit diagnostics are reported separately from coverage verdicts.")

    dups = report["duplicates"]
    if dups["head"]["paths"] or dups["head"]["digests"] or dups["base"]["paths"] or dups["base"]["digests"]:
        lines.append("")
        lines.append("### Duplicates Detected")
        lines.append("")
        for side_name in ("base", "head"):
            sd = dups[side_name]
            for dp in sd["paths"][:MAX_SUMMARY_ROWS]:
                lines.append(f"- `{side_name}` duplicate path: `{_md_cell(dp)}`")
            for dg in sd["digests"][:MAX_SUMMARY_ROWS]:
                joined = ", ".join(_md_cell(p) for p in dg["paths"][:10])
                lines.append(f"- `{side_name}` duplicate SHA-256 `{_md_cell(dg['sha256'][:12])}`: {joined}")

    if report["errors"]:
        lines.append("")
        lines.append("### Validation Errors")
        lines.append("")
        for err in report["errors"][:MAX_SUMMARY_ROWS]:
            lines.append(f"- `{_md_cell(err['status'])}`: {_md_cell(err['message'], MAX_SUMMARY_MESSAGE)}")

    lines.append("")
    lines.append(f"> {_md_cell(report['provenance_note'], MAX_SUMMARY_MESSAGE)}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- orchestrator


def evaluate_ci(
    *,
    head_paths: Sequence[str] = (),
    coverage_head: Sequence[str] = (),
    junit_head: Sequence[str] = (),
    head_manifests: Sequence[str] = (),
    base_paths: Sequence[str] = (),
    coverage_base: Sequence[str] = (),
    junit_base: Sequence[str] = (),
    base_manifests: Sequence[str] = (),
    expect: Sequence[str] = (),
    expect_junit: Sequence[str] = (),
    mode: str = "advisory",
    native_exit_code: Optional[int] = None,
    native_test_status: str = "unknown",
    min_coverage: Optional[str] = None,
    max_drop_pp: Optional[str] = None,
    strict_scope: bool = False,
    normalize_separators: bool = False,
    exclude: Sequence[str] = (),
    by_package: bool = False,
    baseline_kind: Optional[str] = None,
    git_dir: Optional[str] = None,
    expected_commit: Optional[str] = None,
    expected_base_commit: Optional[str] = None,
    expected_repo: Optional[str] = None,
    expected_branch: Optional[str] = None,
    expected_base_branch: Optional[str] = None,
    max_age_days: Optional[float] = None,
    provider: str = "auto",
    commit_sha: Optional[str] = None,
    run_id: Optional[str] = None,
    run_attempt: Optional[str] = None,
    repository: Optional[str] = None,
    branch: Optional[str] = None,
    workflow: Optional[str] = None,
    config_hash: Optional[str] = None,
    created_at: Optional[str] = None,
    expected_inventory_ref: Optional[str] = None,
    provenance_receipt_ref: Optional[str] = None,
    limits: Optional[CollectionLimits] = None,
    env: Optional[Mapping[str, str]] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    if mode not in MODES:
        raise CIReportError("corrupt", f"invalid mode {mode!r}; expected one of {MODES}")
    if native_test_status not in NATIVE_STATUSES:
        raise CIReportError("corrupt", f"invalid native_test_status {native_test_status!r}")
    if provider != "auto" and provider not in PROVIDERS:
        raise CIReportError("corrupt", f"invalid provider {provider!r}")

    has_base_inputs = bool(base_paths or coverage_base or junit_base or base_manifests)
    eff_baseline_kind = baseline_kind or ("explicit-user" if has_base_inputs else "none")
    if eff_baseline_kind not in BASELINE_KINDS:
        raise CIReportError("corrupt", f"invalid baseline_kind {eff_baseline_kind!r}")

    eff_limits = limits or CollectionLimits()
    eff_limits.validate()

    provider_ctx = detect_provider_context(env)
    if provider != "auto":
        provider_ctx = {"provider": provider, "fields": provider_ctx["fields"] if provider_ctx["provider"] == provider else {}}

    expected_specs: List[Dict[str, Any]] = []
    for name in expect:
        norm = _validate_relative_path(name, label="--expect")
        expected_specs.append({"name": norm, "kind": None, "format": None, "required": True})
    for name in expect_junit:
        norm = _validate_relative_path(name, label="--expect-junit")
        expected_specs.append({"name": norm, "kind": "junit", "format": "junit", "required": True})

    with tempfile.TemporaryDirectory(prefix="coverwhy-ci-stage-") as tmp_dir:
        staging_root = Path(tmp_dir)
        head = _collect_side(
            "head",
            paths=head_paths,
            coverage_paths=coverage_head,
            junit_paths=junit_head,
            manifests=head_manifests,
            expected_reports=expected_specs,
            limits=eff_limits,
            staging_root=staging_root,
        )
        base: Optional[SideCollection] = None
        if has_base_inputs:
            base = _collect_side(
                "base",
                paths=base_paths,
                coverage_paths=coverage_base,
                junit_paths=junit_base,
                manifests=base_manifests,
                expected_reports=(),
                limits=eff_limits,
                staging_root=staging_root,
            )

        expected_eval = _evaluate_expected_reports(head)

        head_cli_values: Dict[str, Optional[str]] = {
            "provider": provider if provider != "auto" else None,
            "commit_sha": commit_sha,
            "run_id": run_id,
            "run_attempt": run_attempt,
            "repository": repository,
            "branch": branch,
            "workflow": workflow,
            "config_hash": config_hash,
            "created_at": created_at,
        }
        head_prov = _merge_provenance(
            cli_values=head_cli_values,
            manifest_values=head.declared_provenance,
            provider_ctx=provider_ctx,
            use_provider_defaults=True,
        )
        head_prov_status, head_prov_issues = _validate_provenance(
            head_prov,
            expected_commit=expected_commit,
            expected_repo=expected_repo,
            expected_branch=expected_branch,
            max_age_days=max_age_days,
            now=now,
        )
        for p_key, cli_val in head_cli_values.items():
            man_val = head.declared_provenance.get(p_key)
            if cli_val is None or man_val is None:
                continue
            cleaned_cli = _clean_text(cli_val)
            cleaned_man = _clean_text(man_val)
            same = (
                cleaned_cli.strip().lower() == cleaned_man.strip().lower()
                if p_key == "commit_sha"
                else cleaned_cli == cleaned_man
            )
            if not same:
                head_prov_issues.append({
                    "status": "mismatch",
                    "field": p_key,
                    "message": f"CLI {p_key} {cleaned_cli!r} conflicts with manifest {cleaned_man!r}",
                })
                if head_prov_status in ("verified", "stale"):
                    head_prov_status = "mismatch"

        base_prov: Optional[Dict[str, Optional[str]]] = None
        base_prov_status = "skipped"
        base_prov_issues: List[Dict[str, str]] = []
        if base is not None:
            base_prov = _merge_provenance(
                cli_values={"provider": provider if provider != "auto" else None},
                manifest_values=base.declared_provenance,
                provider_ctx=provider_ctx,
                use_provider_defaults=False,
            )
            base_prov_status, base_prov_issues = _validate_provenance(
                base_prov,
                expected_commit=expected_base_commit,
                expected_repo=expected_repo,
                expected_branch=expected_base_branch,
                max_age_days=max_age_days,
                now=now,
            )
        elif expected_base_commit is not None or expected_base_branch is not None:
            base_prov_status = "missing"
            base_prov_issues.append({
                "status": "missing_artifact",
                "field": "baseline",
                "message": "expected base identity was supplied without a baseline report",
            })

        git_info = _check_git_baseline(
            git_dir,
            baseline_kind=eff_baseline_kind,
            base_commit=(base_prov or {}).get("commit_sha") or expected_base_commit,
            head_commit=head_prov.get("commit_sha"),
        )

        coverage = _analyze_coverage(
            base,
            head,
            min_coverage=min_coverage,
            max_drop_pp=max_drop_pp,
            strict_scope=strict_scope,
            normalize_separators=normalize_separators,
            exclude=exclude,
            by_package=by_package,
        )
        junit = _analyze_junit(base, head)

        all_errors: List[Dict[str, str]] = [
            {"status": "missing_artifact", "message": reason}
            for reason in coverage.pop("_missing_required")
        ]
        all_errors.extend(head.errors)
        if base is not None:
            all_errors.extend(base.errors)
        for iss in head_prov_issues:
            all_errors.append({"status": iss["status"], "message": f"head provenance {iss['field']}: {iss['message']}"})
        for iss in base_prov_issues:
            all_errors.append({"status": iss["status"], "message": f"base provenance {iss['field']}: {iss['message']}"})
        if git_info.get("status"):
            all_errors.append({"status": git_info["status"], "message": git_info.get("detail") or git_info["status"]})
        if expected_eval["missing"]:
            all_errors.append({
                "status": "missing_artifact",
                "message": f"missing expected reports: {', '.join(expected_eval['missing'])}",
            })
        if expected_eval["ambiguous"]:
            all_errors.append({
                "status": "ambiguous",
                "message": f"ambiguous expected reports: {', '.join(expected_eval['ambiguous'])}",
            })
        if junit.get("status") == "corrupt":
            all_errors.append({"status": "corrupt", "message": f"JUnit error: {junit.get('error', 'unreadable')}"})
        elif junit.get("status") == "missing_artifact":
            all_errors.append({"status": "missing_artifact", "message": junit.get("error", "JUnit head missing")})
        if not head.files and not head.errors and not expected_eval["missing"]:
            all_errors.append({
                "status": "missing_artifact",
                "message": "no reports collected for head",
            })

        # Determine distinct baseline lifecycle status.
        if base is None and (base_prov_status == "missing" or max_drop_pp is not None or strict_scope):
            baseline_status = "missing"
        elif eff_baseline_kind == "none":
            baseline_status = "skipped"
        elif base is None:
            baseline_status = "missing"
        elif any(e["status"] == "missing" for e in base.errors):
            baseline_status = "missing"
        elif any(e["status"] == "corrupt" for e in base.errors):
            baseline_status = "corrupt"
        elif base.duplicate_paths or base.duplicate_digests:
            baseline_status = "ambiguous"
        elif git_info.get("status") in BASELINE_STATUSES:
            baseline_status = str(git_info["status"])
        elif base_prov_status == "corrupt":
            baseline_status = "corrupt"
        elif base_prov_status == "mismatch":
            baseline_status = "mismatch"
        elif base_prov_status == "stale":
            baseline_status = "stale"
        elif coverage["has_incompatible"]:
            baseline_status = "incompatible"
        elif not base.files:
            baseline_status = "missing"
        else:
            baseline_status = "verified"

        err_statuses = {e["status"] for e in all_errors}
        has_dup = bool(head.duplicate_paths or head.duplicate_digests or (base and (base.duplicate_paths or base.duplicate_digests)))
        has_threshold_fail = bool(coverage["threshold_failures"])
        has_scope_fail = bool(strict_scope and coverage["scope_changed"])
        has_hard_error = bool(
            err_statuses & {"missing", "missing_artifact", "corrupt", "mismatch", "stale", "incompatible", "ambiguous", "shallow_clone"}
            or coverage["has_ambiguous"]
            or coverage["has_incompatible"]
            or coverage["has_corrupt"]
            or has_dup
            or (eff_baseline_kind != "none" and baseline_status not in ("verified", "skipped"))
        )

        native_failed, _ = _normalize_native_exit(native_exit_code, native_test_status)
        if native_failed:
            diagnostic_status = "native_failed"
        elif "missing_artifact" in err_statuses or "missing" in err_statuses:
            diagnostic_status = "missing_artifact"
        elif "corrupt" in err_statuses or coverage["has_corrupt"]:
            diagnostic_status = "corrupt"
        elif "shallow_clone" in err_statuses or baseline_status == "shallow_clone":
            diagnostic_status = "shallow_clone"
        elif "ambiguous" in err_statuses or coverage["has_ambiguous"] or has_dup:
            diagnostic_status = "ambiguous"
        elif "incompatible" in err_statuses or coverage["has_incompatible"]:
            diagnostic_status = "incompatible"
        elif "mismatch" in err_statuses:
            diagnostic_status = "mismatch"
        elif "stale" in err_statuses:
            diagnostic_status = "stale"
        elif has_threshold_fail:
            diagnostic_status = "threshold_failed"
        elif has_scope_fail:
            diagnostic_status = "scope_changed"
        else:
            diagnostic_status = "ok"

        gate_status, effective_exit_code = _decide_exit(
            mode=mode,
            native_exit_code=native_exit_code,
            native_test_status=native_test_status,
            diagnostic_status=diagnostic_status,
            has_hard_error=has_hard_error,
            has_threshold_fail=has_threshold_fail,
            has_scope_fail=has_scope_fail,
        )

        eff_inv_ref = expected_inventory_ref if expected_inventory_ref is not None else head.manifest_refs.get("expected_inventory_ref")
        eff_prov_ref = provenance_receipt_ref if provenance_receipt_ref is not None else head.manifest_refs.get("provenance_receipt_ref")
        flag_inv_status = "external_ref" if eff_inv_ref else "not_attached"

        return {
            "schema": SCHEMA_VERSION,
            "mode": mode,
            "native_exit_code": native_exit_code,
            "native_test_status": native_test_status,
            "diagnostic_status": diagnostic_status,
            "gate_status": gate_status,
            "gate_passed": gate_status == "pass",
            "effective_exit_code": effective_exit_code,
            "provenance_note": PROVENANCE_HONESTY_NOTE,
            "expected_inventory_ref": eff_inv_ref,
            "provenance_receipt_ref": eff_prov_ref,
            "flag_inventory_status": flag_inv_status,
            "limits": {
                "max_files": eff_limits.max_files,
                "max_file_bytes": eff_limits.max_file_bytes,
                "max_total_bytes": eff_limits.max_total_bytes,
                "max_zip_ratio": eff_limits.max_zip_ratio,
            },
            "provenance": {
                "head": head_prov,
                "head_status": head_prov_status,
                "head_checks_requested": bool(expected_commit or expected_repo or expected_branch or max_age_days is not None),
                "base": base_prov,
                "base_status": base_prov_status,
                "base_checks_requested": bool(expected_base_commit or expected_repo or expected_base_branch or max_age_days is not None),
            },
            "baseline": {
                "kind": eff_baseline_kind,
                "status": baseline_status,
                "provenance_checks_requested": bool(
                    expected_base_commit or expected_repo or expected_base_branch or max_age_days is not None or git_dir
                ),
                "git": git_info,
            },
            "expected_reports": expected_eval,
            "duplicates": {
                "base": {
                    "paths": base.duplicate_paths if base else [],
                    "digests": base.duplicate_digests if base else [],
                },
                "head": {
                    "paths": head.duplicate_paths,
                    "digests": head.duplicate_digests,
                },
            },
            "files": {
                "base": _file_records(base),
                "head": _file_records(head),
            },
            "coverage": coverage,
            "junit": junit,
            "errors": all_errors,
        }


# ---------------------------------------------------------------- CLI


class _Once(argparse.Action):
    """Reject repeated single-valued CLI options instead of last-value-wins."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: Optional[str] = None,
    ) -> None:
        seen = namespace.__dict__.setdefault("_once_seen", set())
        if self.dest in seen:
            label = option_string or self.dest
            parser.error(f"duplicate option {label} (single-valued flags may not be repeated)")
        seen.add(self.dest)
        setattr(namespace, self.dest, values)


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="coverwhy-ci",
        description="Portable, provider-neutral CI report collector, validator, and comparator.",
    )
    p.add_argument("--head", action="append", default=[], help="Head report file, directory, or ZIP archive")
    p.add_argument("--coverage-head", action="append", default=[], help="Explicit head coverage report path")
    p.add_argument("--junit-head", action="append", default=[], help="Explicit head JUnit report path")
    p.add_argument("--manifest", action="append", default=[], help="Head manifest JSON (coverwhy-ci-manifest-v1)")

    p.add_argument("--base", action="append", default=[], help="Base report file, directory, or ZIP archive")
    p.add_argument("--coverage-base", action="append", default=[], help="Explicit base coverage report path")
    p.add_argument("--junit-base", action="append", default=[], help="Explicit base JUnit report path")
    p.add_argument("--base-manifest", action="append", default=[], help="Base manifest JSON (coverwhy-ci-manifest-v1)")

    p.add_argument("--expect", action="append", default=[], help="Expected report name/shard in head")
    p.add_argument("--expect-junit", action="append", default=[], help="Expected JUnit report name/shard in head")

    p.add_argument("--mode", action=_Once, choices=MODES, default="advisory", help="Gate mode (default: advisory)")
    p.add_argument("--native-exit-code", action=_Once, type=int, default=None, help="Native test command exit code")
    p.add_argument("--native-test-status", action=_Once, choices=NATIVE_STATUSES, default="unknown", help="Native test job status")

    p.add_argument("--min-coverage", action=_Once, default=None, help="Minimum coverage threshold percentage (requires head coverage)")
    p.add_argument("--max-drop-pp", action=_Once, default=None, help="Maximum allowed coverage drop in percentage points (requires comparable base and head coverage)")
    p.add_argument("--strict-scope", action="store_true", help="Fail if file scope changed between base and head (requires comparable coverage)")
    p.add_argument("--normalize-separators", action="store_true", help="Normalize path separators when comparing")
    p.add_argument("--exclude", action="append", default=[], help="Exclude pattern (repeatable)")
    p.add_argument("--by-package", action="store_true", help="Compare by package")

    p.add_argument("--baseline-kind", action=_Once, choices=BASELINE_KINDS, default=None, help="Explicit baseline lifecycle kind")
    p.add_argument("--git-dir", action=_Once, default=None, help="Local git repository directory for shallow/ancestry checks")

    p.add_argument("--expected-commit", action=_Once, default=None, help="Expected head commit SHA")
    p.add_argument("--expected-base-commit", action=_Once, default=None, help="Expected base commit SHA")
    p.add_argument("--expected-repo", action=_Once, default=None, help="Expected repository identifier")
    p.add_argument("--expected-branch", action=_Once, default=None, help="Expected head branch name")
    p.add_argument("--expected-base-branch", action=_Once, default=None, help="Expected base branch name")
    p.add_argument("--max-age-days", action=_Once, type=float, default=None, help="Maximum report age in days")

    p.add_argument("--provider", action=_Once, choices=("auto",) + PROVIDERS, default="auto", help="CI provider override")
    p.add_argument("--commit-sha", action=_Once, default=None, help="Declared head commit SHA")
    p.add_argument("--run-id", action=_Once, default=None, help="Declared CI run ID")
    p.add_argument("--run-attempt", action=_Once, default=None, help="Declared CI run attempt")
    p.add_argument("--repository", action=_Once, default=None, help="Declared repository identifier")
    p.add_argument("--branch", action=_Once, default=None, help="Declared branch name")
    p.add_argument("--workflow", action=_Once, default=None, help="Declared workflow name")
    p.add_argument("--config-hash", action=_Once, default=None, help="Declared config hash")
    p.add_argument("--created-at", action=_Once, default=None, help="Declared ISO-8601 UTC creation timestamp")

    p.add_argument("--expected-inventory-ref", action=_Once, default=None, help="Optional external expected flag inventory ref")
    p.add_argument("--provenance-receipt-ref", action=_Once, default=None, help="Optional external provenance receipt ref")

    p.add_argument("--max-files", action=_Once, type=int, default=DEFAULT_MAX_FILES)
    p.add_argument("--max-file-bytes", action=_Once, type=int, default=DEFAULT_MAX_FILE_BYTES)
    p.add_argument("--max-total-bytes", action=_Once, type=int, default=DEFAULT_MAX_TOTAL_BYTES)
    p.add_argument("--max-zip-ratio", action=_Once, type=float, default=DEFAULT_MAX_ZIP_RATIO)

    p.add_argument("--json", action="store_true", help="Write deterministic JSON report to stdout")
    p.add_argument("--json-out", action=_Once, default=None, help="Write deterministic JSON report to PATH")
    p.add_argument("--markdown", action="store_true", help="Write sanitized Markdown summary to stdout")
    p.add_argument("--summary-out", action=_Once, default=None, help="Write sanitized Markdown summary to PATH")
    return p


def _write_output_file(raw_path: str, text: str) -> None:
    path = _validate_fs_path(raw_path, label="output path")
    if path.exists() and os.path.islink(path):
        raise CIReportError("corrupt", f"refusing to write through symlink: {_sanitize_error_msg(raw_path)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        limits = CollectionLimits(
            max_files=args.max_files,
            max_file_bytes=args.max_file_bytes,
            max_total_bytes=args.max_total_bytes,
            max_zip_ratio=args.max_zip_ratio,
        )
        report = evaluate_ci(
            head_paths=args.head,
            coverage_head=args.coverage_head,
            junit_head=args.junit_head,
            head_manifests=args.manifest,
            base_paths=args.base,
            coverage_base=args.coverage_base,
            junit_base=args.junit_base,
            base_manifests=args.base_manifest,
            expect=args.expect,
            expect_junit=args.expect_junit,
            mode=args.mode,
            native_exit_code=args.native_exit_code,
            native_test_status=args.native_test_status,
            min_coverage=args.min_coverage,
            max_drop_pp=args.max_drop_pp,
            strict_scope=args.strict_scope,
            normalize_separators=args.normalize_separators,
            exclude=args.exclude,
            by_package=args.by_package,
            baseline_kind=args.baseline_kind,
            git_dir=args.git_dir,
            expected_commit=args.expected_commit,
            expected_base_commit=args.expected_base_commit,
            expected_repo=args.expected_repo,
            expected_branch=args.expected_branch,
            expected_base_branch=args.expected_base_branch,
            max_age_days=args.max_age_days,
            provider=args.provider,
            commit_sha=args.commit_sha,
            run_id=args.run_id,
            run_attempt=args.run_attempt,
            repository=args.repository,
            branch=args.branch,
            workflow=args.workflow,
            config_hash=args.config_hash,
            created_at=args.created_at,
            expected_inventory_ref=args.expected_inventory_ref,
            provenance_receipt_ref=args.provenance_receipt_ref,
            limits=limits,
        )
        json_text = format_json_report(report)
        md_text = render_markdown_summary(report)
        if args.json_out:
            _write_output_file(args.json_out, json_text)
        if args.summary_out:
            _write_output_file(args.summary_out, md_text)
        if args.json:
            sys.stdout.write(json_text)
        elif args.markdown or (not args.json_out and not args.summary_out):
            sys.stdout.write(md_text)
        return int(report["effective_exit_code"])
    except (CIReportError, ValueError, OSError) as exc:
        print(f"coverwhy-ci error: {_sanitize_stderr_msg(exc)}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
