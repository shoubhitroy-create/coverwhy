"""Immutable baseline manifest creation, verification, and safe GitHub artifact retrieval for CoverWhy."""
import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Type

_ARCHIVE_ERRORS: Tuple[Type[BaseException], ...] = (
    zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError, ValueError, zlib.error)
try:
    import lzma
    _ARCHIVE_ERRORS += (lzma.LZMAError,)
except ImportError:  # without lzma, zipfile refuses such members with RuntimeError
    pass


sys.path.insert(0, str(Path(__file__).resolve().parent))
from coverwhy import (  # noqa: E402
    UNITS,
    _escape_unprintable_output,
    _printable,
    _reject_duplicate_json_keys,
    _reject_json_constant,
    read_profile,
)

SCHEMA_VERSION = 2
MAX_REPORT_BYTES = 50 * 1024 * 1024
MAX_MANIFEST_BYTES = 256 * 1024
MAX_ARCHIVE_BYTES = 50 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 8
MAX_DECOMPRESSION_RATIO = 100
DECOMPRESSION_RATIO_MIN_BYTES = 1024 * 1024
MAX_ARTIFACT_PAGES = 10
DEFAULT_MAX_AGE_DAYS = 14
MAX_FUTURE_SKEW_SECONDS = 300

BASELINE_KINDS = (
    "base-tip",
    "merge-base",
    "previous-successful-run",
    "last-comparable",
    "explicit-user",
)

FORMAT_TO_LANGUAGE = {
    "go": "go",
    "coverage-py": "python",
    "lcov": "mixed",
    "cobertura": "mixed",
}
FORMAT_TO_METRIC = {
    "go": "statement-coverage",
    "coverage-py": "executable-line-coverage",
    "lcov": "line-coverage",
    "cobertura": "line-coverage",
}
FORMAT_TO_EXT = {
    "go": ".out",
    "coverage-py": ".json",
    "lcov": ".info",
    "cobertura": ".xml",
}
ALLOWED_FORMATS = tuple(FORMAT_TO_METRIC.keys())

SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
# Only normalize separators in a demonstrably simple ASCII shell command.
# Quotes, escapes, expansions, operators, newlines and non-ASCII text may affect
# execution. Preserve such commands verbatim rather than guessing semantics.
SIMPLE_COMMAND_RE = re.compile(r"[ \t]*[A-Za-z0-9_./:=+%,@-]+(?:[ \t]+[A-Za-z0-9_./:=+%,@-]+)*[ \t]*")


class BaselineError(ValueError):
    """Structured error carrying a machine-readable verification status."""

    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


def _validate_commit_sha(raw: str, label: str = "commit_sha") -> str:
    value = raw.strip().lower()
    if not SHA1_RE.fullmatch(value):
        raise ValueError(f"{label} must be a full 40-character hexadecimal Git SHA, got {raw!r}")
    return value


def _validate_repo(raw: str) -> str:
    value = raw.strip()
    if not REPO_RE.fullmatch(value) or ".." in value.split("/"):
        raise ValueError(f"invalid repository name {raw!r}; expected owner/repo")
    return value


def _validate_safe_filename(raw: str) -> str:
    if not raw or raw in (".", "..") or not SAFE_FILENAME_RE.fullmatch(raw) or ".." in raw:
        raise BaselineError("corrupt", f"unsafe report filename in manifest: {raw!r}")
    return raw


def _sha256_file(path: Path, max_bytes: int) -> Tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise BaselineError("corrupt", f"{path}: exceeds maximum allowed size of {max_bytes} bytes")
            digest.update(chunk)
    return digest.hexdigest(), total


def _parse_iso_utc(raw: str) -> datetime:
    if not isinstance(raw, str) or not raw.strip():
        raise BaselineError("corrupt", "manifest.created_at must be an ISO-8601 UTC timestamp")
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            raise BaselineError("corrupt", f"manifest.created_at must include timezone offset: {raw!r}")
        return dt.astimezone(timezone.utc)
    except BaselineError:
        raise
    except (ValueError, OverflowError) as exc:  # overflow: an offset past year 1 or 9999
        raise BaselineError("corrupt", f"invalid manifest.created_at timestamp: {raw!r}") from exc


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _load_strict_json(path: Path, max_bytes: int = MAX_MANIFEST_BYTES) -> Dict[str, Any]:
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise BaselineError("missing", f"missing manifest file: {path}") from exc
    if stat.S_ISLNK(st.st_mode):
        raise BaselineError("corrupt", f"manifest path must not be a symlink: {path}")
    if not stat.S_ISREG(st.st_mode):
        raise BaselineError("corrupt", f"manifest path must be a regular file: {path}")
    if st.st_size > max_bytes:
        raise BaselineError("corrupt", f"manifest exceeds maximum size ({max_bytes} bytes)")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise BaselineError("corrupt", f"cannot read manifest {path}: {exc}") from exc
    if not text.strip():
        raise BaselineError("corrupt", f"empty manifest file: {path}")
    try:
        data = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_json_keys,
            parse_constant=_reject_json_constant,
        )
    except (json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise BaselineError("corrupt", f"invalid manifest JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise BaselineError("corrupt", "manifest root must be a JSON object")
    return data


def _parse_kv_pairs(items: Sequence[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for item in items:
        if "=" not in item:
            raise ValueError(f"invalid --extra entry {item!r}; expected KEY=VALUE")
        key, val = item.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError(f"empty key in --extra entry {item!r}")
        if key in out:
            raise ValueError(f"duplicate --extra key {key!r}")
        out[key] = val
    return out


def compute_config_hash(
    *,
    fmt: str,
    toolchain: str,
    test_command: str,
    config_files: Sequence[Path] = (),
    config_root: Optional[Path] = None,
    exclude: Sequence[str] = (),
    extra: Optional[Dict[str, str]] = None,
) -> Tuple[str, Dict[str, Any]]:
    """Compute a deterministic SHA-256 fingerprint over language, metric, toolchain, and test config."""
    if fmt not in FORMAT_TO_METRIC:
        raise ValueError(f"unsupported format {fmt!r}; expected one of {', '.join(ALLOWED_FORMATS)}")
    if not toolchain.strip():
        raise ValueError("toolchain must not be empty")
    if not test_command.strip():
        raise ValueError("test_command must not be empty")
    cmd = " ".join(test_command.split()) if SIMPLE_COMMAND_RE.fullmatch(test_command) else test_command

    root_resolved = config_root.resolve() if config_root is not None else None
    file_entries: List[Dict[str, Any]] = []
    seen_paths = set()
    for raw_path in config_files:
        path = Path(raw_path)
        if not path.is_file():
            raise ValueError(f"config file does not exist: {path}")
        if os.path.islink(path):
            raise ValueError(f"config file must not be a symlink: {path}")
        if root_resolved is not None:
            resolved = path.resolve()
            try:
                rel = resolved.relative_to(root_resolved).as_posix()
            except ValueError as exc:
                raise ValueError(f"config file {path} is outside --config-root {config_root}") from exc
        else:
            rel = path.as_posix()
        if rel in seen_paths:
            raise ValueError(f"duplicate config file {rel!r}")
        seen_paths.add(rel)
        digest, size = _sha256_file(path, MAX_REPORT_BYTES)
        file_entries.append({"path": rel, "sha256": digest, "bytes": size})
    file_entries.sort(key=lambda item: item["path"])

    normalized_extra = {str(k): str(v) for k, v in sorted((extra or {}).items())}
    payload: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "language": FORMAT_TO_LANGUAGE[fmt],
        "format": fmt,
        "unit": UNITS[fmt],
        "metric": FORMAT_TO_METRIC[fmt],
        "toolchain": toolchain,
        "test_command": cmd,
        "config_files": file_entries,
        "exclude": sorted({p for p in exclude if p}),
        "extra": normalized_extra,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest(), payload


def build_cache_key(fmt: str, config_hash: str, commit_sha: str) -> str:
    if fmt not in FORMAT_TO_METRIC:
        raise ValueError(f"unsupported format {fmt!r}")
    if not SHA256_RE.fullmatch(config_hash):
        raise ValueError(f"config_hash must be a 64-char hex SHA-256, got {config_hash!r}")
    sha = _validate_commit_sha(commit_sha)
    metric = FORMAT_TO_METRIC[fmt]
    return f"coverwhy-baseline-v{SCHEMA_VERSION}-{fmt}-{metric}-{config_hash}-{sha}"


def build_artifact_name(fmt: str, config_hash: str, commit_sha: str) -> str:
    if fmt not in FORMAT_TO_METRIC:
        raise ValueError(f"unsupported format {fmt!r}")
    if not SHA256_RE.fullmatch(config_hash):
        raise ValueError(f"config_hash must be a 64-char hex SHA-256, got {config_hash!r}")
    sha = _validate_commit_sha(commit_sha)
    return f"coverwhy-baseline-v{SCHEMA_VERSION}-{fmt}-{config_hash}-{sha}"


def _git_output(args: Sequence[str], cwd: Path) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _write_github_output(pairs: Sequence[Tuple[str, str]]) -> None:
    out_path = os.environ.get("GITHUB_OUTPUT", "").strip()
    if not out_path:
        return
    with open(out_path, "a", encoding="utf-8") as stream:
        for key, value in pairs:
            text = str(value).replace("\r", " ").replace("\n", " ")
            print(f"{key}={text}", file=stream)


def create_baseline_manifest(
    *,
    report_path: Path,
    manifest_path: Path,
    commit_sha: str,
    tree_sha: Optional[str] = None,
    repository: str,
    branch: str = "",
    workflow: str = "",
    run_id: str = "",
    run_attempt: str = "",
    fmt: str = "auto",
    toolchain: str,
    test_command: str,
    config_files: Sequence[Path] = (),
    config_root: Optional[Path] = None,
    exclude: Sequence[str] = (),
    extra: Optional[Dict[str, str]] = None,
    test_status: str = "passed",
    baseline_kind: Optional[str] = None,
    copy_report_to_dir: Optional[Path] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Validate a passing native coverage report and emit an immutable baseline manifest."""
    if test_status != "passed":
        raise BaselineError(
            "failed_tests",
            f"refusing to cache baseline because test_status is {test_status!r} (expected 'passed')",
        )
    if baseline_kind is not None and baseline_kind not in BASELINE_KINDS:
        raise ValueError(f"unsupported baseline_kind {baseline_kind!r}; expected one of {', '.join(BASELINE_KINDS)}")
    if not report_path.is_file() or os.path.islink(report_path):
        raise ValueError(f"report must be a regular non-symlink file: {report_path}")

    commit = _validate_commit_sha(commit_sha, "commit_sha")
    tree = _validate_commit_sha(tree_sha, "tree_sha") if tree_sha else None
    repo = _validate_repo(repository)

    parsed = read_profile(report_path, fmt=fmt)
    if parsed.format not in FORMAT_TO_METRIC:
        raise ValueError(f"unsupported parsed format {parsed.format!r}")

    config_hash, config_payload = compute_config_hash(
        fmt=parsed.format,
        toolchain=toolchain,
        test_command=test_command,
        config_files=config_files,
        config_root=config_root,
        exclude=exclude,
        extra=extra,
    )
    report_sha256, report_bytes = _sha256_file(report_path, MAX_REPORT_BYTES)

    if copy_report_to_dir is not None:
        bundle_dir = Path(copy_report_to_dir)
        bundle_dir.mkdir(parents=True, exist_ok=True)
        report_filename = f"report{FORMAT_TO_EXT[parsed.format]}"
        dest = bundle_dir / report_filename
        if dest.is_symlink():
            raise ValueError(f"refusing to overwrite symlink destination: {dest}")
        if dest.resolve() != report_path.resolve():
            _atomic_copy_file(report_path, dest)
    else:
        report_filename = _validate_safe_filename(report_path.name)

    covered = sum(c for c, _ in parsed.files.values())
    total = sum(n for _, n in parsed.files.values())
    created_at = _format_utc(now or datetime.now(timezone.utc))
    cache_key = build_cache_key(parsed.format, config_hash, commit)
    artifact_name = build_artifact_name(parsed.format, config_hash, commit)

    manifest: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "repository": repo,
        "commit_sha": commit,
        "tree_sha": tree,
        "branch": branch.strip(),
        "workflow": workflow.strip(),
        "run_id": str(run_id).strip(),
        "run_attempt": str(run_attempt).strip(),
        "created_at": created_at,
        "test_status": test_status,
        "language": FORMAT_TO_LANGUAGE[parsed.format],
        "format": parsed.format,
        "unit": parsed.unit,
        "metric": FORMAT_TO_METRIC[parsed.format],
        "branch_data_present": bool(parsed.branch_data_present),
        "toolchain": config_payload["toolchain"],
        "test_command": config_payload["test_command"],
        "config_files": config_payload["config_files"],
        "exclude": config_payload["exclude"],
        "extra": config_payload["extra"],
        "config_hash": config_hash,
        "cache_key": cache_key,
        "artifact_name": artifact_name,
        "report_file": report_filename,
        "report_sha256": report_sha256,
        "report_bytes": report_bytes,
        "summary": {
            "covered": covered,
            "total": total,
            "file_count": len(parsed.files),
        },
    }
    if baseline_kind is not None:
        manifest["baseline_kind"] = baseline_kind

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_bytes(manifest_path, (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    return manifest


def _reject_symlink_dest(target: Path) -> None:
    try:
        st = os.lstat(target)
    except FileNotFoundError:
        return
    if stat.S_ISLNK(st.st_mode):
        raise ValueError(f"refusing to overwrite symlink destination: {target}")
    if not stat.S_ISREG(st.st_mode):
        raise ValueError(f"destination must be a regular file: {target}")


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    _reject_symlink_dest(target)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        _reject_symlink_dest(target)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_copy_file(src: Path, dest: Path) -> None:
    _reject_symlink_dest(dest)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with src.open("rb") as inp, os.fdopen(fd, "wb") as out:
            shutil.copyfileobj(inp, out)
        _reject_symlink_dest(dest)
        os.replace(tmp_path, dest)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _require_str(manifest: Dict[str, Any], key: str) -> str:
    val = manifest.get(key)
    if not isinstance(val, str):
        raise BaselineError("corrupt", f"manifest.{key} must be a string")
    return val


def _validate_manifest_schema(manifest: Dict[str, Any]) -> None:
    sv = manifest.get("schema_version")
    if type(sv) is not int or sv != SCHEMA_VERSION:
        raise BaselineError(
            "corrupt",
            f"unsupported manifest schema_version {sv!r} (expected {SCHEMA_VERSION}); "
            "regenerate the baseline with a compatible producer",
        )
    for key in (
        "repository",
        "commit_sha",
        "created_at",
        "test_status",
        "language",
        "format",
        "unit",
        "metric",
        "toolchain",
        "test_command",
        "config_hash",
        "report_file",
        "report_sha256",
    ):
        val = _require_str(manifest, key)
        if not val.strip():
            raise BaselineError("corrupt", f"manifest.{key} must not be empty")
    try:
        _validate_repo(manifest["repository"])
        _validate_commit_sha(manifest["commit_sha"], "manifest.commit_sha")
        if manifest.get("tree_sha") is not None:
            if not isinstance(manifest["tree_sha"], str):
                raise BaselineError("corrupt", "manifest.tree_sha must be a 40-char hex SHA or null")
            _validate_commit_sha(manifest["tree_sha"], "manifest.tree_sha")
    except ValueError as exc:
        raise BaselineError("corrupt", str(exc)) from exc
    if not SHA256_RE.fullmatch(manifest["config_hash"]):
        raise BaselineError("corrupt", f"invalid manifest.config_hash: {manifest['config_hash']!r}")
    if not SHA256_RE.fullmatch(manifest["report_sha256"]):
        raise BaselineError("corrupt", f"invalid manifest.report_sha256: {manifest['report_sha256']!r}")
    if manifest["format"] not in FORMAT_TO_METRIC:
        raise BaselineError("corrupt", f"unsupported manifest.format: {manifest['format']!r}")
    if type(manifest.get("report_bytes")) is not int or manifest["report_bytes"] <= 0:
        raise BaselineError("corrupt", "manifest.report_bytes must be a positive integer")
    if manifest["report_bytes"] > MAX_REPORT_BYTES:
        raise BaselineError("corrupt", f"manifest.report_bytes exceeds maximum ({MAX_REPORT_BYTES})")
    _validate_safe_filename(manifest["report_file"])
    if "cache_key" in manifest and not isinstance(manifest["cache_key"], str):
        raise BaselineError("corrupt", "manifest.cache_key must be a string")
    if "artifact_name" in manifest and not isinstance(manifest["artifact_name"], str):
        raise BaselineError("corrupt", "manifest.artifact_name must be a string")
    if "branch" in manifest and not isinstance(manifest["branch"], str):
        raise BaselineError("corrupt", "manifest.branch must be a string")
    if "workflow" in manifest and not isinstance(manifest["workflow"], str):
        raise BaselineError("corrupt", "manifest.workflow must be a string")
    if "branch_data_present" in manifest and type(manifest["branch_data_present"]) is not bool:
        raise BaselineError("corrupt", "manifest.branch_data_present must be a boolean")
    if "baseline_kind" in manifest:
        if not isinstance(manifest["baseline_kind"], str) or manifest["baseline_kind"] not in BASELINE_KINDS:
            raise BaselineError(
                "corrupt",
                f"invalid manifest.baseline_kind: {manifest['baseline_kind']!r} "
                f"(expected one of {', '.join(BASELINE_KINDS)})",
            )


def verify_baseline(
    *,
    manifest_path: Path,
    expected_commit: str,
    expected_repo: str,
    expected_tree: Optional[str] = None,
    expected_format: Optional[str] = None,
    expected_metric: Optional[str] = None,
    expected_config_hash: Optional[str] = None,
    expected_branch: Optional[str] = None,
    expected_workflow: Optional[str] = None,
    expected_baseline_kind: Optional[str] = None,
    report_path_override: Optional[Path] = None,
    max_age_days: Optional[int] = DEFAULT_MAX_AGE_DAYS,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Strictly verify a cached baseline manifest and its coverage report file."""
    exp_commit = _validate_commit_sha(expected_commit, "--expected-commit")
    exp_repo = _validate_repo(expected_repo)
    exp_tree = _validate_commit_sha(expected_tree, "--expected-tree") if expected_tree else None
    if expected_config_hash is not None and not SHA256_RE.fullmatch(expected_config_hash.strip().lower()):
        raise ValueError(f"--expected-config-hash must be a 64-char hex SHA-256, got {expected_config_hash!r}")
    if expected_baseline_kind is not None and expected_baseline_kind not in BASELINE_KINDS:
        raise ValueError(
            f"--expected-baseline-kind must be one of {', '.join(BASELINE_KINDS)}, got {expected_baseline_kind!r}"
        )
    exp_cfg = expected_config_hash.strip().lower() if expected_config_hash else None
    if max_age_days is not None and max_age_days < 0:
        raise ValueError("--max-age-days must be >= 0")

    def fail(status: str, reason: str, manifest: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return {
            "verified": False,
            "status": status,
            "reasons": [reason],
            "report_path": None,
            "manifest": manifest,
        }

    try:
        manifest = _load_strict_json(manifest_path)
        _validate_manifest_schema(manifest)
    except BaselineError as exc:
        return fail(exc.status, str(exc))

    # 1. Passing test status required before trusting anything else
    if manifest["test_status"] != "passed":
        return fail(
            "failed_tests",
            f"baseline test run did not pass (test_status={manifest['test_status']!r})",
            manifest,
        )

    # 2. Provenance & identity checks
    mismatches: List[str] = []
    if manifest["repository"] != exp_repo:
        mismatches.append(f"repository mismatch: manifest={manifest['repository']!r}, expected={exp_repo!r}")
    if manifest["commit_sha"].lower() != exp_commit:
        mismatches.append(f"commit SHA mismatch: manifest={manifest['commit_sha']}, expected={exp_commit}")
    if exp_tree is not None:
        m_tree = manifest.get("tree_sha")
        if m_tree is None:
            mismatches.append(f"tree SHA missing in manifest (expected {exp_tree})")
        elif m_tree.lower() != exp_tree:
            mismatches.append(f"tree SHA mismatch: manifest={m_tree}, expected={exp_tree}")
    if expected_format and manifest["format"] != expected_format:
        mismatches.append(f"format mismatch: manifest={manifest['format']!r}, expected={expected_format!r}")
    exp_lang = FORMAT_TO_LANGUAGE[manifest["format"]]
    if manifest["language"] != exp_lang:
        mismatches.append(f"language mismatch: manifest={manifest['language']!r}, expected={exp_lang!r}")
    exp_unit = UNITS[manifest["format"]]
    if manifest["unit"] != exp_unit:
        mismatches.append(f"unit mismatch: manifest={manifest['unit']!r}, expected={exp_unit!r}")
    canonical_metric = FORMAT_TO_METRIC[manifest["format"]]
    if manifest["metric"] != canonical_metric:
        mismatches.append(f"metric mismatch: manifest={manifest['metric']!r}, expected={canonical_metric!r}")
    if expected_metric and manifest["metric"] != expected_metric:
        mismatches.append(f"metric mismatch: manifest={manifest['metric']!r}, expected={expected_metric!r}")
    if exp_cfg is not None and manifest["config_hash"].lower() != exp_cfg:
        mismatches.append(
            f"config/toolchain hash mismatch: manifest={manifest['config_hash'][:12]}, expected={exp_cfg[:12]}"
        )
    if expected_branch and manifest.get("branch", "") != expected_branch:
        mismatches.append(f"branch mismatch: manifest={manifest.get('branch', '')!r}, expected={expected_branch!r}")
    if expected_workflow and manifest.get("workflow", "") != expected_workflow:
        mismatches.append(f"workflow mismatch: manifest={manifest.get('workflow', '')!r}, expected={expected_workflow!r}")
    if expected_baseline_kind is not None:
        m_kind = manifest.get("baseline_kind")
        if m_kind is None:
            mismatches.append(f"baseline_kind missing in manifest (expected {expected_baseline_kind!r})")
        elif m_kind != expected_baseline_kind:
            mismatches.append(f"baseline_kind mismatch: manifest={m_kind!r}, expected={expected_baseline_kind!r}")
    if mismatches:
        return {
            "verified": False,
            "status": "mismatch",
            "reasons": mismatches,
            "report_path": None,
            "manifest": manifest,
        }

    # 3. Freshness / staleness check
    try:
        created_dt = _parse_iso_utc(manifest["created_at"])
    except BaselineError as exc:
        return fail(exc.status, str(exc), manifest)
    current_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    age = current_dt - created_dt
    if age < -timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
        return fail(
            "stale",
            f"manifest.created_at ({manifest['created_at']}) is unreasonably far in the future",
            manifest,
        )
    if max_age_days is not None and age > timedelta(days=max_age_days):
        age_days = age.total_seconds() / 86400.0
        return fail(
            "stale",
            f"baseline manifest is stale ({age_days:.1f} days old, max_age_days={max_age_days})",
            manifest,
        )

    # 4. Report file path containment, symlink refusal, size & SHA-256 digest verification
    base_dir = manifest_path.parent.resolve()
    if report_path_override is not None:
        report_path = Path(report_path_override)
    else:
        report_path = base_dir / manifest["report_file"]
        try:
            st_check = os.lstat(report_path)
        except OSError as exc:
            return fail("missing", f"missing baseline report file: {report_path} ({exc})", manifest)
        if stat.S_ISLNK(st_check.st_mode):
            return fail("corrupt", f"baseline report must not be a symlink: {report_path}", manifest)
        try:
            report_path.resolve().relative_to(base_dir)
        except ValueError:
            return fail("corrupt", f"baseline report resolves outside manifest directory: {report_path}", manifest)

    try:
        st = os.lstat(report_path)
    except OSError as exc:
        return fail("missing", f"missing baseline report file: {report_path} ({exc})", manifest)
    if stat.S_ISLNK(st.st_mode):
        return fail("corrupt", f"baseline report must not be a symlink: {report_path}", manifest)
    if not stat.S_ISREG(st.st_mode):
        return fail("corrupt", f"baseline report must be a regular file: {report_path}", manifest)
    try:
        actual_sha256, actual_bytes = _sha256_file(report_path, MAX_REPORT_BYTES)
    except BaselineError as exc:
        return fail(exc.status, str(exc), manifest)
    if actual_bytes != manifest["report_bytes"]:
        return fail(
            "corrupt",
            f"baseline report size mismatch: actual={actual_bytes}, manifest={manifest['report_bytes']}",
            manifest,
        )
    if actual_sha256 != manifest["report_sha256"]:
        return fail(
            "corrupt",
            f"baseline report SHA-256 mismatch: actual={actual_sha256[:12]}, manifest={manifest['report_sha256'][:12]}",
            manifest,
        )

    # 5. Re-parse report to guarantee it matches declared format & unit and is valid
    try:
        parsed = read_profile(report_path, fmt="auto")
    except (ValueError, OSError) as exc:
        return fail("corrupt", f"baseline report failed validation: {exc}", manifest)
    if parsed.format != manifest["format"] or parsed.unit != manifest["unit"]:
        return fail(
            "mismatch",
            f"report content format ({parsed.format}/{parsed.unit}) disagrees with manifest ({manifest['format']}/{manifest['unit']})",
            manifest,
        )

    # Confirm cache_key and artifact_name match canonical identities derived from manifest fields
    expected_key = build_cache_key(manifest["format"], manifest["config_hash"], manifest["commit_sha"])
    if manifest.get("cache_key") is not None and manifest["cache_key"] != expected_key:
        return fail(
            "corrupt",
            f"manifest.cache_key mismatch: manifest={manifest['cache_key']!r}, computed={expected_key!r}",
            manifest,
        )
    expected_artifact = build_artifact_name(manifest["format"], manifest["config_hash"], manifest["commit_sha"])
    if manifest.get("artifact_name") is not None and manifest["artifact_name"] != expected_artifact:
        return fail(
            "corrupt",
            f"manifest.artifact_name mismatch: manifest={manifest['artifact_name']!r}, computed={expected_artifact!r}",
            manifest,
        )

    return {
        "verified": True,
        "status": "ok",
        "reasons": [],
        "report_path": str(report_path),
        "cache_key": expected_key,
        "manifest": manifest,
    }


class _SafeCrossOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Strip Authorization header when following cross-origin redirects (e.g. GitHub -> blob storage)."""

    def __init__(self, allow_insecure_http: bool = False):
        self._allow_insecure_http = allow_insecure_http

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        parsed_new = urllib.parse.urlparse(newurl)
        if parsed_new.scheme not in (("https", "http") if self._allow_insecure_http else ("https",)):
            raise urllib.error.URLError(f"refusing redirect to disallowed scheme {parsed_new.scheme!r}")
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is None:
            return None
        orig_host = urllib.parse.urlparse(req.full_url).netloc.lower()
        new_host = parsed_new.netloc.lower()
        if orig_host != new_host:
            new_req.headers.pop("Authorization", None)
            new_req.unredirected_hdrs.pop("Authorization", None)
        return new_req


def _safe_extract_bundle_zip(zip_path: Path, dest_dir: Path) -> Path:
    """Extract only a flat manifest/report pair, without exposing a partial bundle."""
    if dest_dir.is_symlink() or (dest_dir.exists() and (
        not dest_dir.is_dir() or any(dest_dir.iterdir())
    )):
        raise BaselineError("corrupt", f"extraction destination must be an empty regular directory: {dest_dir}")
    allowed_reports = {f"report{ext}" for ext in FORMAT_TO_EXT.values()}
    allowed_names = allowed_reports | {"manifest.json"}
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    total_copied = 0
    try:
        if zip_path.stat().st_size > MAX_ARCHIVE_BYTES:
            raise BaselineError("corrupt", f"artifact archive exceeds maximum size ({MAX_ARCHIVE_BYTES})")
        with tempfile.TemporaryDirectory(prefix=".coverwhy-extract-", dir=str(dest_dir.parent)) as tmp:
            staged = Path(tmp) / "bundle"
            staged.mkdir()
            with zipfile.ZipFile(zip_path, "r") as zf:
                infos = zf.infolist()
                if not infos or len(infos) > MAX_ARCHIVE_ENTRIES:
                    raise BaselineError("corrupt", f"artifact archive has invalid entry count ({len(infos)})")
                seen_names = set()
                total_uncompressed = 0
                for info in infos:
                    name = info.filename
                    # Compare raw, exact names: no normalization of paths, NULs,
                    # directory records, metadata files, or platform separators.
                    if info.orig_filename != name or name not in allowed_names:
                        raise BaselineError("corrupt", f"artifact archive contains unexpected entry: {name!r}")
                    mode = info.external_attr >> 16
                    if info.is_dir() or info.external_attr & 0x10 or stat.S_IFMT(mode) not in (0, stat.S_IFREG):
                        raise BaselineError("corrupt", f"artifact archive contains non-regular entry: {name!r}")
                    if info.flag_bits & 1:
                        raise BaselineError("corrupt", f"artifact archive contains encrypted entry: {name!r}")
                    if name in seen_names:
                        raise BaselineError("corrupt", f"artifact archive contains duplicate entry: {name!r}")
                    seen_names.add(name)
                    limit = MAX_MANIFEST_BYTES if name == "manifest.json" else MAX_REPORT_BYTES
                    if info.file_size > limit:
                        raise BaselineError("corrupt", f"artifact entry exceeds maximum size ({limit}): {name!r}")
                    if info.file_size > DECOMPRESSION_RATIO_MIN_BYTES and (
                        info.compress_size <= 0 or info.file_size > info.compress_size * MAX_DECOMPRESSION_RATIO
                    ):
                        raise BaselineError(
                            "corrupt",
                            f"artifact entry exceeds maximum decompression ratio ({MAX_DECOMPRESSION_RATIO}x): {name!r}",
                        )
                    total_uncompressed += info.file_size
                    if total_uncompressed > MAX_ARCHIVE_BYTES:
                        raise BaselineError("corrupt", f"artifact archive exceeds maximum uncompressed size ({MAX_ARCHIVE_BYTES})")
                if len(seen_names) > 2:
                    raise BaselineError("corrupt", "artifact archive must contain exactly one manifest and one report")
                if "manifest.json" not in seen_names or not (seen_names & allowed_reports):
                    raise BaselineError("missing", "artifact archive is missing manifest.json or its report")
                for info in infos:
                    name = info.filename
                    limit = MAX_MANIFEST_BYTES if name == "manifest.json" else MAX_REPORT_BYTES
                    member_copied = 0
                    with zf.open(info, "r") as src, (staged / name).open("xb") as dst:
                        while True:
                            chunk = src.read(65536)
                            if not chunk:
                                break
                            total_copied += len(chunk)
                            member_copied += len(chunk)
                            if total_copied > MAX_ARCHIVE_BYTES or member_copied > limit:
                                raise BaselineError("corrupt", "artifact archive expanded beyond size limit")
                            if member_copied > DECOMPRESSION_RATIO_MIN_BYTES and (
                                info.compress_size <= 0
                                or member_copied > info.compress_size * MAX_DECOMPRESSION_RATIO
                            ):
                                raise BaselineError(
                                    "corrupt",
                                    f"artifact entry expanded beyond maximum decompression ratio ({MAX_DECOMPRESSION_RATIO}x): {name!r}",
                                )
                            dst.write(chunk)
            manifest = _load_strict_json(staged / "manifest.json")
            _validate_manifest_schema(manifest)
            expected_name = f"report{FORMAT_TO_EXT[manifest['format']]}"
            if manifest["report_file"] != expected_name or seen_names != {"manifest.json", expected_name}:
                raise BaselineError("corrupt", "artifact report filename does not match manifest format")
            # A locally staged pair is not yet trusted. fetch_github_artifact
            # verifies report bytes, actual format and expected run/config/repo/
            # revision/freshness before replacing its public destination.
            if dest_dir.is_symlink():
                raise BaselineError("corrupt", "extraction destination must not be a symlink")
            if dest_dir.exists():
                dest_dir.rmdir()  # only an empty directory; works on Windows too
            os.replace(staged, dest_dir)
    except BaselineError:
        raise
    except _ARCHIVE_ERRORS as exc:
        raise BaselineError("corrupt", f"invalid artifact zip archive: {exc}") from exc
    return dest_dir / "manifest.json"


def _parse_next_link(header_val: Optional[str]) -> Optional[str]:
    if not header_val:
        return None
    for part in header_val.split(","):
        pieces = part.split(";")
        if len(pieces) < 2:
            continue
        url_part = pieces[0].strip()
        if any(p.strip().lower() == 'rel="next"' for p in pieces[1:]):
            if url_part.startswith("<") and url_part.endswith(">"):
                return url_part[1:-1].strip()
    return None


def _destination_comparison_key(path: Path) -> str:
    """Normalize a path spelling for safety comparisons only (never for I/O)."""
    text = str(path)
    if os.name == "nt":
        if text.startswith("\\\\?\\"):
            rest = text[4:]
            if len(rest) >= 3 and rest[0].isascii() and rest[0].isalpha() and rest[1:3] == ":\\":
                text = rest
            elif rest[:4].lower() == "unc\\":
                tail = rest[4:]
                parts = tail.split("\\")
                if len(parts) >= 2 and parts[0] and parts[1]:
                    text = "\\\\" + tail
                else:
                    raise BaselineError("corrupt", f"unsupported Windows device namespace in destination path: {path}")
            else:
                raise BaselineError("corrupt", f"unsupported Windows device namespace in destination path: {path}")
        elif text.startswith(("\\\\.\\", "\\??\\")):
            raise BaselineError("corrupt", f"unsupported Windows device namespace in destination path: {path}")
    return os.path.normcase(os.path.normpath(text))


def _checked_directory_path(path: Path) -> Path:
    """Return an absolute directory path without accepting symlink/reparse-point components."""
    _destination_comparison_key(path)  # reject unsupported Windows device namespaces before any I/O
    absolute = path.absolute()
    for component in (*reversed(absolute.parents), absolute):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if (not stat.S_ISDIR(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise BaselineError("corrupt", f"destination path component must be a regular directory: {component}")
    return absolute.resolve()


def _validate_fetch_destination(path: Path) -> Path:
    """Only a new or empty dedicated directory may receive a fetched bundle."""
    target = _checked_directory_path(path)
    cwd = Path.cwd().resolve()
    target_key = _destination_comparison_key(target)
    if (target_key == _destination_comparison_key(cwd)
            or target_key in {_destination_comparison_key(parent) for parent in cwd.parents}
            or target_key == _destination_comparison_key(target.parent)):
        raise BaselineError("corrupt", f"destination must not be the working directory, an ancestor, or a root: {path}")
    if target.exists() and any(target.iterdir()):
        raise BaselineError("corrupt", f"destination must be absent or an empty directory; choose a fresh path: {path}")
    return target


def fetch_github_artifact(
    *,
    repository: str,
    expected_commit: str,
    expected_format: str,
    expected_config_hash: str,
    dest_dir: Path,
    token: Optional[str] = None,
    expected_branch: Optional[str] = None,
    expected_tree: Optional[str] = None,
    expected_workflow: Optional[str] = None,
    max_age_days: Optional[int] = DEFAULT_MAX_AGE_DAYS,
    api_base: str = "https://api.github.com",
    allow_insecure_http: bool = False,
    opener: Optional[Callable[..., Any]] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Retrieve the exact immutable baseline artifact by name & commit SHA (never 'latest') and verify it."""
    repo = _validate_repo(repository)
    commit = _validate_commit_sha(expected_commit, "--expected-commit")
    if expected_format not in FORMAT_TO_METRIC:
        raise ValueError(f"unsupported format {expected_format!r}")
    artifact_name = build_artifact_name(expected_format, expected_config_hash.strip().lower(), commit)

    parsed_base = urllib.parse.urlparse(api_base)
    if parsed_base.scheme not in (("https", "http") if allow_insecure_http else ("https",)):
        raise ValueError(f"disallowed api_base scheme {parsed_base.scheme!r}; expected https")

    base_clean = api_base.rstrip("/")
    query = urllib.parse.urlencode({"name": artifact_name, "per_page": "100"})
    next_url: Optional[str] = f"{base_clean}/repos/{repo}/actions/artifacts?{query}"

    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "coverwhy-baseline/1",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    open_fn = opener or urllib.request.build_opener(
        _SafeCrossOriginRedirectHandler(allow_insecure_http=allow_insecure_http)
    ).open

    def fail(status: str, reason: str) -> Dict[str, Any]:
        return {
            "verified": False,
            "status": status,
            "reasons": [reason],
            "report_path": None,
            "artifact_name": artifact_name,
            "manifest": None,
        }

    try:
        target_dir = _validate_fetch_destination(dest_dir)
    except BaselineError as exc:
        return fail(exc.status, str(exc))
    except (OSError, RuntimeError) as exc:
        return fail("error", f"cannot inspect destination: {exc}")

    artifacts: List[Any] = []
    pages_fetched = 0
    while next_url is not None:
        if pages_fetched >= MAX_ARTIFACT_PAGES:
            return fail(
                "error",
                f"GitHub artifacts listing exceeded pagination limit ({MAX_ARTIFACT_PAGES} pages); refusing partial search",
            )
        parsed_next = urllib.parse.urlparse(next_url)
        if parsed_next.scheme not in (("https", "http") if allow_insecure_http else ("https",)):
            return fail("corrupt", f"disallowed pagination URL scheme {parsed_next.scheme!r}")
        if parsed_next.netloc.lower() != parsed_base.netloc.lower():
            return fail("corrupt", f"refusing cross-origin pagination URL host {parsed_next.netloc!r}")
        try:
            req = urllib.request.Request(next_url, headers=headers)
            with open_fn(req, timeout=30) as resp:
                raw_list = resp.read(MAX_MANIFEST_BYTES * 4 + 1)
                if len(raw_list) > MAX_MANIFEST_BYTES * 4:
                    return fail("corrupt", "GitHub artifacts API response exceeded size limit")
                resp_headers = getattr(resp, "headers", None)
                link_header = resp_headers.get("Link") if resp_headers is not None else None
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                return fail(
                    "permission_denied",
                    f"GitHub API denied artifact listing (HTTP {exc.code}); fork PRs or tokens without actions:read cannot download Actions artifacts",
                )
            if exc.code == 404:
                return fail("missing", f"artifact listing endpoint returned HTTP 404 for {repo}")
            return fail("error", f"GitHub API error listing artifacts: HTTP {exc.code}")
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            return fail("error", f"network error listing artifacts: {exc}")

        try:
            listing = json.loads(
                raw_list.decode("utf-8"),
                object_pairs_hook=_reject_duplicate_json_keys,
                parse_constant=_reject_json_constant,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
            return fail("corrupt", f"invalid GitHub artifacts API response: {exc}")

        page_items = listing.get("artifacts") if isinstance(listing, dict) else None
        if not isinstance(page_items, list):
            return fail("corrupt", "GitHub artifacts API response missing 'artifacts' list")
        artifacts.extend(page_items)
        pages_fetched += 1
        next_url = _parse_next_link(link_header)

    exact_matches = [a for a in artifacts if isinstance(a, dict) and a.get("name") == artifact_name]
    if not exact_matches:
        return fail(
            "missing",
            f"no baseline artifact named {artifact_name!r} found for commit {commit}",
        )

    valid_candidates: List[Dict[str, Any]] = []
    saw_expired = False
    saw_wrong_provenance = False
    for art in exact_matches:
        if art.get("expired") is True:
            saw_expired = True
            continue
        wr = art.get("workflow_run")
        if not isinstance(wr, dict):
            saw_wrong_provenance = True
            continue
        wr_id = wr.get("id")
        if type(wr_id) is not int or wr_id <= 0:
            saw_wrong_provenance = True
            continue
        wr_sha = wr.get("head_sha")
        wr_branch = wr.get("head_branch")
        wr_repo_id = wr.get("repository_id")
        wr_head_repo_id = wr.get("head_repository_id")
        if not isinstance(wr_repo_id, int) or not isinstance(wr_head_repo_id, int) or wr_repo_id != wr_head_repo_id:
            saw_wrong_provenance = True
            continue
        if not isinstance(wr_sha, str) or wr_sha.lower() != commit:
            saw_wrong_provenance = True
            continue
        if expected_branch:
            if not isinstance(wr_branch, str) or wr_branch != expected_branch:
                saw_wrong_provenance = True
                continue
        valid_candidates.append(art)

    if not valid_candidates:
        if saw_wrong_provenance:
            return fail(
                "mismatch",
                f"artifact {artifact_name!r} failed workflow_run provenance check (expected commit={commit}"
                + (f", branch={expected_branch!r}" if expected_branch else "")
                + ")",
            )
        if saw_expired:
            return fail("stale", f"baseline artifact {artifact_name!r} has expired")
        return fail("missing", f"no usable baseline artifact {artifact_name!r} found")

    # Select newest valid artifact matching the exact immutable commit & provenance
    valid_candidates.sort(key=lambda a: str(a.get("created_at", "")), reverse=True)
    chosen = valid_candidates[0]

    # Verify GitHub's server-side artifact timestamp against max_age_days (cannot be spoofed inside zip)
    current_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if max_age_days is not None:
        if not isinstance(chosen.get("created_at"), str):
            return fail("corrupt", "GitHub artifact missing server-side created_at timestamp")
        try:
            srv_created = _parse_iso_utc(chosen["created_at"])
        except BaselineError as exc:
            return fail("corrupt", f"invalid GitHub artifact created_at timestamp: {exc}")
        srv_age = current_dt - srv_created
        if srv_age < -timedelta(seconds=MAX_FUTURE_SKEW_SECONDS):
            return fail("stale", f"GitHub artifact created_at ({chosen['created_at']}) is in the future")
        if srv_age > timedelta(days=max_age_days):
            return fail(
                "stale",
                f"GitHub artifact is stale ({srv_age.total_seconds() / 86400.0:.1f} days old, max_age_days={max_age_days})",
            )

    download_url = chosen.get("archive_download_url")
    if not isinstance(download_url, str) or not download_url:
        return fail("corrupt", "selected artifact is missing archive_download_url")
    dl_parsed = urllib.parse.urlparse(download_url)
    if dl_parsed.scheme not in (("https", "http") if allow_insecure_http else ("https",)):
        return fail("corrupt", f"disallowed artifact download scheme {dl_parsed.scheme!r}")
    dl_headers = dict(headers)
    if dl_parsed.netloc.lower() != parsed_base.netloc.lower():
        dl_headers.pop("Authorization", None)

    try:
        # Recheck before creating any directories or a staging area.
        if _validate_fetch_destination(dest_dir) != target_dir:
            return fail("corrupt", "destination path changed during artifact lookup")
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        if _validate_fetch_destination(dest_dir) != target_dir:
            return fail("corrupt", "destination path changed during staging setup")
        parent_info = target_dir.parent.stat()
        staging = Path(tempfile.mkdtemp(prefix=".coverwhy-baseline-", dir=str(target_dir.parent)))
        staging_info = staging.lstat()
    except BaselineError as exc:
        return fail(exc.status, str(exc))
    except (OSError, RuntimeError) as exc:
        return fail("error", f"cannot prepare artifact staging area: {exc}")
    zip_path = staging / ".artifact.zip"
    extract_dir = staging / "bundle"

    def staging_is_ours() -> bool:
        return (_checked_directory_path(staging) == staging
                and os.path.samestat(parent_info, staging.parent.stat())
                and os.path.samestat(staging_info, staging.lstat()))

    try:
        try:
            if not staging_is_ours():
                return fail("corrupt", "artifact staging directory changed before download")
            dl_req = urllib.request.Request(download_url, headers=dl_headers)
            with open_fn(dl_req, timeout=60) as resp, zip_path.open("xb") as out:
                copied = 0
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    copied += len(chunk)
                    if copied > MAX_ARCHIVE_BYTES:
                        raise BaselineError("corrupt", f"downloaded artifact archive exceeds {MAX_ARCHIVE_BYTES} bytes")
                    out.write(chunk)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                return fail(
                    "permission_denied",
                    f"GitHub API denied artifact download (HTTP {exc.code}); fork PRs or tokens without actions:read cannot download Actions artifacts",
                )
            if exc.code == 410:
                return fail("stale", f"baseline artifact {artifact_name!r} has expired (HTTP 410)")
            return fail("error", f"HTTP {exc.code} downloading baseline artifact {artifact_name!r}")
        except BaselineError as exc:
            return fail(exc.status, str(exc))
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            return fail("error", f"network error downloading baseline artifact: {exc}")

        try:
            if not staging_is_ours():
                return fail("corrupt", "artifact staging directory changed before extraction")
            manifest_path = _safe_extract_bundle_zip(zip_path, extract_dir)
            if not staging_is_ours() or _checked_directory_path(extract_dir) != extract_dir:
                return fail("corrupt", "artifact staging directory changed during extraction")
            bundle_info = extract_dir.lstat()
        except BaselineError as exc:
            return fail(exc.status, str(exc))
        except (OSError, RuntimeError) as exc:
            return fail("error", f"cannot inspect extracted artifact: {exc}")

        result = verify_baseline(
            manifest_path=manifest_path,
            expected_commit=commit,
            expected_repo=repo,
            expected_tree=expected_tree,
            expected_format=expected_format,
            expected_metric=FORMAT_TO_METRIC[expected_format],
            expected_config_hash=expected_config_hash,
            expected_branch=expected_branch,
            expected_workflow=expected_workflow,
            max_age_days=max_age_days,
            now=current_dt,
        )
        result["artifact_name"] = artifact_name
        result["artifact_id"] = chosen.get("id")
        if not result["verified"]:
            return result
        # A valid self-consistent manifest can still have been copied from a
        # different run. Bind it to GitHub's authoritative artifact metadata.
        if result["manifest"].get("run_id") != str(chosen["workflow_run"]["id"]):
            result.update(
                verified=False,
                status="mismatch",
                reasons=["manifest.run_id does not match GitHub artifact workflow_run.id"],
                report_path=None,
            )
            return result

        # Never recursively delete a caller's destination. Recheck after the
        # download and verification, then install only over a new/empty path.
        try:
            if (not staging_is_ours() or _checked_directory_path(extract_dir) != extract_dir
                    or not os.path.samestat(bundle_info, extract_dir.lstat())):
                return fail("corrupt", "verified artifact staging directory changed before installation")
            if (_validate_fetch_destination(dest_dir) != target_dir
                    or not os.path.samestat(parent_info, target_dir.parent.stat())):
                return fail("corrupt", "destination path changed before artifact installation")
            removed_empty = False
            if os.name == "nt" and target_dir.exists():
                # Windows cannot rename a directory over an existing directory.
                # rmdir is nonrecursive and fails if data appeared meanwhile.
                target_dir.rmdir()
                removed_empty = True
            try:
                if os.name == "nt":
                    # Windows os.replace(dir, existing_file) overwrites the file;
                    # os.rename refuses any existing destination path.
                    os.rename(extract_dir, target_dir)
                else:
                    os.replace(extract_dir, target_dir)
            except OSError:
                if removed_empty:
                    try:
                        # Best effort: restore the original empty directory
                        # without overwriting a path created concurrently.
                        if (_validate_fetch_destination(dest_dir) == target_dir
                                and os.path.samestat(parent_info, target_dir.parent.stat())):
                            target_dir.mkdir(exist_ok=True)
                    except (BaselineError, OSError, RuntimeError):
                        pass
                raise
        except BaselineError as exc:
            return fail(exc.status, str(exc))
        except (OSError, RuntimeError) as exc:
            return fail("error", f"cannot install verified artifact: {exc}")
        result["report_path"] = str(dest_dir / result["manifest"]["report_file"])
        return result
    finally:
        # Clean up only the staging directory we created, not a replacement
        # with the same name after a parent path changed.
        try:
            if staging_is_ours():
                shutil.rmtree(staging, ignore_errors=True)
        except (BaselineError, OSError, RuntimeError):
            pass


def _emit_verify_outputs(result: Dict[str, Any]) -> None:
    verified = "true" if result["verified"] else "false"
    needs_fallback = "false" if result["verified"] else "true"
    _write_github_output([
        ("verified", verified),
        ("needs_fallback", needs_fallback),
        ("status", result["status"]),
        ("report_path", result.get("report_path") or ""),
        ("reason", "; ".join(result.get("reasons", []))),
    ])


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # arguments may carry text that the log reader would obey
        super().error(_printable(message))


def _json_text(value: Any) -> str:
    # The JSON escape decodes to the same text, and keeps "##[command]" out of the log.
    return json.dumps(value, indent=2, sort_keys=True).replace("##[", "#\\u0023[")


def _fallback_warning(message: str) -> str:
    # "%" is escaped so that the runner shows "%0A" in a name instead of decoding it.
    return f"::warning title=CoverWhy baseline fallback::{message.replace('%', '%25')}"


def main(argv: Optional[Sequence[str]] = None) -> int:
    _escape_unprintable_output()
    parser = _Parser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    # config-hash
    p_hash = sub.add_parser("config-hash", help="compute deterministic config hash and immutable cache key")
    p_hash.add_argument("--format", dest="fmt", choices=ALLOWED_FORMATS, required=True)
    p_hash.add_argument("--toolchain", required=True)
    p_hash.add_argument("--test-command", required=True)
    p_hash.add_argument("--config-file", action="append", default=[], type=Path)
    p_hash.add_argument("--config-root", type=Path, default=None)
    p_hash.add_argument("--exclude", action="append", default=[])
    p_hash.add_argument("--extra", action="append", default=[], help="KEY=VALUE metadata included in hash")
    p_hash.add_argument("--commit-sha", default=None)
    p_hash.add_argument("--json", action="store_true")

    # create
    p_create = sub.add_parser("create", help="create an immutable baseline manifest for a passing coverage run")
    p_create.add_argument("--report", type=Path, required=True)
    p_create.add_argument("--manifest", type=Path, default=None)
    p_create.add_argument("--bundle-dir", type=Path, default=None, help="copy report + manifest.json into this directory")
    p_create.add_argument("--commit-sha", required=True)
    p_create.add_argument("--tree-sha", default=None)
    p_create.add_argument("--git-dir", type=Path, default=None, help="optional repo dir to resolve tree_sha automatically")
    p_create.add_argument("--repository", required=True)
    p_create.add_argument("--branch", default="")
    p_create.add_argument("--workflow", default="")
    p_create.add_argument("--run-id", default="")
    p_create.add_argument("--run-attempt", default="")
    p_create.add_argument("--format", dest="fmt", choices=("auto",) + ALLOWED_FORMATS, default="auto")
    p_create.add_argument("--toolchain", required=True)
    p_create.add_argument("--test-command", required=True)
    p_create.add_argument("--config-file", action="append", default=[], type=Path)
    p_create.add_argument("--config-root", type=Path, default=None)
    p_create.add_argument("--exclude", action="append", default=[])
    p_create.add_argument("--extra", action="append", default=[])
    p_create.add_argument("--test-status", default="passed", help="must be 'passed' to create a cached baseline")
    p_create.add_argument("--baseline-kind", choices=BASELINE_KINDS, default=None,
                          help="optional baseline selection provenance label")
    p_create.add_argument("--json", action="store_true")

    # verify
    p_ver = sub.add_parser("verify", help="strictly verify a cached baseline manifest and report")
    p_ver.add_argument("--manifest", type=Path, required=True)
    p_ver.add_argument("--report", type=Path, default=None, help="optional override report path")
    p_ver.add_argument("--expected-commit", required=True)
    p_ver.add_argument("--expected-repo", required=True)
    p_ver.add_argument("--expected-tree", default=None)
    p_ver.add_argument("--expected-format", choices=ALLOWED_FORMATS, default=None)
    p_ver.add_argument("--expected-metric", default=None)
    p_ver.add_argument("--expected-config-hash", default=None)
    p_ver.add_argument("--expected-branch", default=None)
    p_ver.add_argument("--expected-workflow", default=None)
    p_ver.add_argument("--expected-baseline-kind", choices=BASELINE_KINDS, default=None,
                       help="require manifest.baseline_kind to match this value")
    p_ver.add_argument("--max-age-days", type=int, default=DEFAULT_MAX_AGE_DAYS)
    p_ver.add_argument("--emit-fallback-output", action="store_true",
                       help="write verified=false/needs_fallback=true and exit 0 so a fallback step can measure base.sha")
    p_ver.add_argument("--json", action="store_true")

    # fetch-artifact
    p_fetch = sub.add_parser("fetch-artifact", help="download and verify an exact baseline artifact from GitHub Actions API")
    p_fetch.add_argument("--repository", required=True)
    p_fetch.add_argument("--expected-commit", required=True)
    p_fetch.add_argument("--expected-format", choices=ALLOWED_FORMATS, required=True)
    p_fetch.add_argument("--expected-config-hash", required=True)
    p_fetch.add_argument("--expected-tree", default=None)
    p_fetch.add_argument("--expected-branch", default=None)
    p_fetch.add_argument("--expected-workflow", default=None)
    p_fetch.add_argument("--dest-dir", type=Path, required=True, help="fresh or empty dedicated directory")
    p_fetch.add_argument("--token-env", default="GITHUB_TOKEN", help="environment variable holding read-only GitHub token")
    p_fetch.add_argument("--max-age-days", type=int, default=DEFAULT_MAX_AGE_DAYS)
    p_fetch.add_argument("--api-base", default="https://api.github.com")
    p_fetch.add_argument("--emit-fallback-output", action="store_true")
    p_fetch.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "config-hash":
            cfg_hash, payload = compute_config_hash(
                fmt=args.fmt,
                toolchain=args.toolchain,
                test_command=args.test_command,
                config_files=args.config_file,
                config_root=args.config_root,
                exclude=args.exclude,
                extra=_parse_kv_pairs(args.extra),
            )
            out: Dict[str, Any] = {"config_hash": cfg_hash, "payload": payload}
            if args.commit_sha:
                out["cache_key"] = build_cache_key(args.fmt, cfg_hash, args.commit_sha)
                out["artifact_name"] = build_artifact_name(args.fmt, cfg_hash, args.commit_sha)
            pairs = [("config_hash", cfg_hash)]
            if "cache_key" in out:
                pairs.append(("cache_key", out["cache_key"]))
                pairs.append(("artifact_name", out["artifact_name"]))
            _write_github_output(pairs)
            if args.json:
                print(_json_text(out))
            else:
                print(out.get("cache_key", cfg_hash))
            return 0

        if args.command == "create":
            manifest_path = args.manifest
            if manifest_path is None:
                if args.bundle_dir is not None:
                    manifest_path = args.bundle_dir / "manifest.json"
                else:
                    raise ValueError("either --manifest or --bundle-dir is required")
            tree_sha = args.tree_sha
            if tree_sha is None and args.git_dir is not None:
                tree_sha = _git_output(["rev-parse", f"{_validate_commit_sha(args.commit_sha)}^{{tree}}"], args.git_dir)
            manifest = create_baseline_manifest(
                report_path=args.report,
                manifest_path=manifest_path,
                commit_sha=args.commit_sha,
                tree_sha=tree_sha,
                repository=args.repository,
                branch=args.branch,
                workflow=args.workflow,
                run_id=args.run_id,
                run_attempt=args.run_attempt,
                fmt=args.fmt,
                toolchain=args.toolchain,
                test_command=args.test_command,
                config_files=args.config_file,
                config_root=args.config_root,
                exclude=args.exclude,
                extra=_parse_kv_pairs(args.extra),
                test_status=args.test_status,
                baseline_kind=args.baseline_kind,
                copy_report_to_dir=args.bundle_dir,
            )
            _write_github_output([
                ("config_hash", manifest["config_hash"]),
                ("cache_key", manifest["cache_key"]),
                ("artifact_name", manifest["artifact_name"]),
                ("report_sha256", manifest["report_sha256"]),
                ("manifest_path", str(manifest_path)),
            ])
            if args.json:
                print(_json_text(manifest))
            else:
                print(_printable(f"Created baseline manifest: {manifest_path}"))
                print(f"Cache key: {manifest['cache_key']}")
                print(f"Report SHA-256: {manifest['report_sha256']}")
            return 0

        if args.command == "verify":
            result = verify_baseline(
                manifest_path=args.manifest,
                expected_commit=args.expected_commit,
                expected_repo=args.expected_repo,
                expected_tree=args.expected_tree,
                expected_format=args.expected_format,
                expected_metric=args.expected_metric,
                expected_config_hash=args.expected_config_hash,
                expected_branch=args.expected_branch,
                expected_workflow=args.expected_workflow,
                expected_baseline_kind=args.expected_baseline_kind,
                report_path_override=args.report,
                max_age_days=args.max_age_days,
            )
            _emit_verify_outputs(result)
            msg = _printable(f"Baseline verification failed ({result['status']}): {'; '.join(result['reasons'])}")
            if args.json:
                if not result["verified"]:
                    print(msg, file=sys.stderr)
                print(_json_text(result))
            elif result["verified"]:
                print(_printable(f"Verified baseline ({result['status']}): {result['report_path']}"))
            else:
                print(msg, file=sys.stderr)
                if args.emit_fallback_output:
                    print(_fallback_warning(msg))
                    return 0
                return 1
            return 0 if result["verified"] else (0 if args.emit_fallback_output else 1)

        if args.command == "fetch-artifact":
            token = os.environ.get(args.token_env, "").strip() or None
            result = fetch_github_artifact(
                repository=args.repository,
                expected_commit=args.expected_commit,
                expected_format=args.expected_format,
                expected_config_hash=args.expected_config_hash,
                dest_dir=args.dest_dir,
                token=token,
                expected_branch=args.expected_branch,
                expected_tree=args.expected_tree,
                expected_workflow=args.expected_workflow,
                max_age_days=args.max_age_days,
                api_base=args.api_base,
            )
            _emit_verify_outputs(result)
            msg = _printable(f"Baseline artifact fetch failed ({result['status']}): {'; '.join(result['reasons'])}")
            if args.json:
                if not result["verified"]:
                    print(msg, file=sys.stderr)
                print(_json_text(result))
            elif result["verified"]:
                print(_printable(f"Fetched and verified baseline ({result['artifact_name']}): {result['report_path']}"))
            else:
                print(msg, file=sys.stderr)
                if args.emit_fallback_output:
                    print(_fallback_warning(msg))
                    return 0
                return 1
            return 0 if result["verified"] else (0 if args.emit_fallback_output else 1)

    except (BaselineError, ValueError, OverflowError, OSError, subprocess.CalledProcessError) as exc:
        print(_printable(f"Error: {exc}"), file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
