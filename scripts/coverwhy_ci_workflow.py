#!/usr/bin/env python3
"""Provider-independent local CI workflow orchestrator for CoverWhy.

Pure Python 3.9+ stdlib CLI (zero network calls, zero credentials).
Coordinates explicit layout discovery, content-addressed cache reuse, and a
6-stage CI workflow around CoverWhy's real existing parsers and CLIs:

  Stage 1: Read-only Git identity check (explicit --base-sha/--head-sha overrides)
  Stage 2: Report collection against an explicit expected job inventory
  Stage 3: Multi-job aggregation preserving measurement units (never blends units)
  Stage 4: Quality gate via coverwhy_policy.py (distinct native vs coverage exit)
  Stage 5: Local PR summary receipt (ANSI / ##[ escaped, redacted paths)
  Stage 6: Historical endpoint compare via coverwhy_history.py (or honest skip)

Exit codes:
  0  all required native jobs succeeded AND coverage/policy gate passed
  1  workflow completed, but a required job failed/canceled/skipped/unavailable
     or the coverage policy gate failed/was inconclusive
  2  unusable input, ambiguous layout, path/symlink escape, or output collision
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

WORKFLOW_SCHEMA = "coverwhy-ci-workflow-receipt-v1"
DISCOVERY_SCHEMA = "coverwhy-ci-workflow-discovery-v1"
CACHE_SCHEMA = "coverwhy-ci-workflow-cache-v1"
POLICY_SUMMARY_SCHEMA = "coverwhy-ci-workflow-policy-summary-v1"
PROVENANCE_SCHEMA = "coverwhy-ci-workflow-cache-provenance-v1"
CONFIG_SCHEMA_VERSION = 1

VALID_JOB_STATUSES = ("succeeded", "failed", "skipped", "canceled", "unavailable")
CONFIG_CANDIDATES = (
    "coverwhy-workflow.json",
    "workflow-config.json",
    ".coverwhy-workflow.json",
)
FORMAT_DEFAULT_UNITS: Dict[str, str] = {
    "coverage-py": "lines",
    "go": "statements",
    "lcov": "lines",
    "cobertura": "lines",
    "jacoco": "lines",
    "jacoco-grouped": "lines",
    "gcov-text": "physical_lines",
    "gcov-json": "physical_lines",
}
_SHA_RE = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")
_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WORKFLOW_CMD_RE = re.compile(r"(##\[|::(?:error|warning|notice|debug|group|endgroup|add-mask|stop-commands|set-output|save-state))", re.IGNORECASE)
_CACHE_KEY_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_DIRS_SKIP = frozenset({".git", "__pycache__", "node_modules", ".venv", "venv", ".pytest_cache", ".mypy_cache"})
MAX_DISCOVER_DEPTH = 4
MAX_REPORT_BYTES = 32 * 1024 * 1024
MAX_CONFIG_BYTES = 256 * 1024
MAX_CACHE_BYTES = 16 * 1024 * 1024
_CACHE_POINTER_FILE = "last-input-fingerprint.json"


class WorkflowError(ValueError):
    """Unusable input, ambiguous layout, escape, or collision (exit 2)."""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _pretty_json(obj: Any) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode("utf-8")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _script_digest() -> str:
    """Digest CoverWhy scripts/modules that determine evaluation semantics."""
    names = (
        Path(__file__).resolve(),
        REPO_ROOT / "coverwhy_policy.py",
        REPO_ROOT / "coverwhy_history.py",
        REPO_ROOT / "coverwhy_gcov.py",
        REPO_ROOT / "coverwhy_line_aggregate.py",
    )
    parts: List[Dict[str, str]] = []
    for p in names:
        if p.is_file():
            parts.append({"file": p.name, "sha256": _sha256_file(p)})
        else:
            parts.append({"file": p.name, "sha256": "absent"})
    return _sha256_bytes(_canonical_json(parts).encode("utf-8"))


def sanitize_text(value: str) -> str:
    """Escape ANSI sequences, control chars, and CI workflow command markers."""
    cleaned = _ANSI_RE.sub("", value)
    cleaned = _CTRL_RE.sub("", cleaned)
    cleaned = cleaned.replace("\r", " ").replace("\n", " ")
    cleaned = cleaned.replace("##[", "#\\#[")
    cleaned = _WORKFLOW_CMD_RE.sub(lambda m: m.group(0).replace("::", ":\u200b:"), cleaned)
    return cleaned


def redact_path(raw: Optional[str], roots: Sequence[Tuple[str, Path]]) -> Optional[str]:
    """Replace host-specific absolute directory prefixes with symbolic tokens."""
    if raw is None:
        return None
    text = raw
    for token, path in roots:
        for candidate in (str(path.resolve()), str(path)):
            if candidate and candidate != "/" and candidate in text:
                text = text.replace(candidate, token)
    home = str(Path.home())
    if home and home != "/" and home in text:
        text = text.replace(home, "<home>")
    return sanitize_text(text)


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _ensure_safe_dir(raw_path: str, label: str) -> Path:
    path = Path(raw_path)
    if not path.exists():
        raise WorkflowError(f"{label} does not exist: {raw_path}")
    if path.is_symlink():
        raise WorkflowError(f"{label} must not be a symlink: {raw_path}")
    resolved = path.resolve(strict=True)
    if not resolved.is_dir():
        raise WorkflowError(f"{label} is not a directory: {raw_path}")
    return resolved


def _ensure_single_use_out_dir(raw_path: str) -> Path:
    path = Path(raw_path)
    if path.is_symlink() or path.exists():
        raise WorkflowError(f"--out-dir already exists (single-use refusal): {raw_path}")
    parent = path.parent
    if not parent.exists():
        raise WorkflowError(f"parent directory of --out-dir does not exist: {parent}")
    if parent.is_symlink():
        raise WorkflowError(f"parent directory of --out-dir must not be a symlink: {parent}")
    return parent.resolve(strict=True) / path.name


def _ensure_within_root(base: Path, rel_or_abs: str, label: str, *, must_exist: bool = True) -> Path:
    if not rel_or_abs or not isinstance(rel_or_abs, str):
        raise WorkflowError(f"{label} must be a non-empty path string")
    if "\x00" in rel_or_abs:
        raise WorkflowError(f"{label} contains NUL byte")
    candidate = Path(rel_or_abs)
    if candidate.is_absolute():
        joined = candidate
    else:
        if ".." in candidate.parts:
            raise WorkflowError(f"{label} escapes root via '..': {rel_or_abs}")
        joined = base / candidate
    # Walk components up to root to detect intermediate symlink escapes.
    if not candidate.is_absolute():
        cur = base
        for part in candidate.parts:
            cur = cur / part
            if cur.is_symlink():
                target = cur.resolve(strict=False)
                if not _is_within(target, base):
                    raise WorkflowError(f"{label} symlink escapes root: {rel_or_abs}")
    try:
        resolved = joined.resolve(strict=must_exist) if must_exist else joined.resolve(strict=False)
    except FileNotFoundError as exc:
        raise WorkflowError(f"{label} does not exist: {rel_or_abs}") from exc
    if not _is_within(resolved, base):
        raise WorkflowError(f"{label} resolves outside root: {rel_or_abs}")
    return resolved


def _read_bounded_bytes(path: Path, limit: int, label: str) -> bytes:
    if path.is_symlink():
        raise WorkflowError(f"{label} must not be a symlink")
    if not path.is_file():
        raise WorkflowError(f"{label} is not a regular file: {path.name}")
    size = path.stat().st_size
    if size > limit:
        raise WorkflowError(f"{label} exceeds size limit ({limit} bytes)")
    return path.read_bytes()


# ------------------------------------------------------------------ Discovery

def _detect_packages(root: Path) -> List[Dict[str, Any]]:
    """Detect language manifests up to MAX_DISCOVER_DEPTH below root."""
    packages: List[Dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = Path(dirpath).resolve().relative_to(root)
        depth = len(rel_dir.parts)
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in _SAFE_DIRS_SKIP and not (Path(dirpath) / d).is_symlink()
        )
        if depth > MAX_DISCOVER_DEPTH:
            dirnames[:] = []
            continue
        files_set = set(filenames)
        rel_posix = "." if not rel_dir.parts else rel_dir.as_posix()
        manifests: List[Tuple[str, str]] = []
        if "pyproject.toml" in files_set:
            manifests.append(("python", "pyproject.toml"))
        if ".coveragerc" in files_set:
            manifests.append(("python", ".coveragerc"))
        if "package.json" in files_set:
            manifests.append(("javascript", "package.json"))
        if "go.mod" in files_set:
            manifests.append(("go", "go.mod"))
        if "Makefile" in files_set:
            manifests.append(("c_cpp", "Makefile"))
        c_files = sorted(f for f in filenames if f.endswith((".c", ".cc", ".cpp")))
        if c_files and "Makefile" not in files_set:
            manifests.append(("c_cpp", c_files[0]))
        if "pom.xml" in files_set:
            manifests.append(("java", "pom.xml"))
        if "build.gradle" in files_set or "build.gradle.kts" in files_set:
            manifests.append(("java", "build.gradle" if "build.gradle" in files_set else "build.gradle.kts"))
        for csproj in sorted(f for f in filenames if f.endswith(".csproj")):
            manifests.append(("dotnet", csproj))

        if manifests:
            # Skip symlinked manifest files.
            real_manifests = []
            for lang, fname in manifests:
                fpath = Path(dirpath) / fname
                if fpath.is_symlink():
                    continue
                real_manifests.append({"language": lang, "manifest": fname})
            if real_manifests:
                languages = sorted({m["language"] for m in real_manifests})
                packages.append({
                    "path": rel_posix,
                    "languages": languages,
                    "manifests": real_manifests,
                })
    packages.sort(key=lambda p: p["path"])
    return packages


def _find_candidate_configs(root: Path) -> List[Path]:
    found: List[Path] = []
    for name in CONFIG_CANDIDATES:
        candidate = root / name
        if candidate.exists() or candidate.is_symlink():
            if candidate.is_symlink():
                target = candidate.resolve(strict=False)
                if not _is_within(target, root):
                    raise WorkflowError(f"candidate config symlink escapes root: {name}")
            if candidate.is_file():
                found.append(candidate.resolve(strict=True))
    return sorted(found)


def _discover_reports_in_dirs(root: Path, artifact_dirs: Sequence[str]) -> List[Dict[str, str]]:
    """Deterministically discover report files under explicit artifact dirs."""
    discovered: List[Dict[str, str]] = []
    report_suffixes = (".out", ".info", ".xml", ".json", ".gcov", ".gcov.json.gz")
    for raw_dir in artifact_dirs:
        adir = _ensure_within_root(root, raw_dir, f"artifact dir {raw_dir}", must_exist=True)
        if not adir.is_dir():
            raise WorkflowError(f"artifact dir is not a directory: {raw_dir}")
        dir_found = 0
        for dirpath, dirnames, filenames in os.walk(adir, followlinks=False):
            dirnames[:] = sorted(d for d in dirnames if d not in _SAFE_DIRS_SKIP)
            for d in list(dirnames):
                child = Path(dirpath) / d
                if child.is_symlink():
                    target = child.resolve(strict=False)
                    if not _is_within(target, root):
                        raise WorkflowError(f"symlink inside artifact dir escapes root: {child.name}")
                    dirnames.remove(d)
            for fname in sorted(filenames):
                fpath = Path(dirpath) / fname
                if fpath.is_symlink():
                    target = fpath.resolve(strict=False)
                    if not _is_within(target, root):
                        raise WorkflowError(f"report symlink escapes root: {fname}")
                    continue
                if fname.endswith(report_suffixes) and fpath.is_file():
                    rel = fpath.resolve(strict=True).relative_to(root).as_posix()
                    discovered.append({
                        "path": rel,
                        "sha256": _sha256_file(fpath),
                    })
                    dir_found += 1
        if dir_found == 0:
            raise WorkflowError(f"artifact dir contains no coverage reports: {raw_dir}")
    # Deduplicate in case overlapping artifact dirs were supplied explicitly.
    unique = {r["path"]: r for r in discovered}
    return [unique[k] for k in sorted(unique)]


def discover_layout(
    raw_root: str,
    raw_config: Optional[str] = None,
    artifact_dirs: Sequence[str] = (),
) -> Dict[str, Any]:
    """Explicit layout discovery with refusal on ambiguity or escape."""
    root = _ensure_safe_dir(raw_root, "--root")
    packages = _detect_packages(root)
    distinct_dirs = {p["path"] for p in packages}
    distinct_langs = sorted({lang for p in packages for lang in p["languages"]})
    if not packages:
        layout_kind = "unknown"
    elif len(distinct_dirs) == 1 and "." in distinct_dirs and len(distinct_langs) == 1:
        layout_kind = "single-package"
    else:
        layout_kind = "monorepo"

    candidates = _find_candidate_configs(root)
    if raw_config is not None:
        cfg_path = _ensure_within_root(root, raw_config, "--config", must_exist=True)
        selected_config: Optional[str] = cfg_path.relative_to(root).as_posix()
        config_selection = "explicit"
    elif len(candidates) == 1:
        selected_config = candidates[0].relative_to(root).as_posix()
        config_selection = "unique_candidate"
    elif len(candidates) > 1:
        names = ", ".join(c.relative_to(root).as_posix() for c in candidates)
        raise WorkflowError(f"ambiguous layout: multiple candidate configs found ({names}); pass --config explicitly")
    else:
        selected_config = None
        config_selection = "none"

    reports = _discover_reports_in_dirs(root, artifact_dirs) if artifact_dirs else []
    return {
        "schema": DISCOVERY_SCHEMA,
        "root": "<root>",
        "root_name": sanitize_text(root.name),
        "layout_kind": layout_kind,
        "languages": distinct_langs,
        "packages": packages,
        "candidate_configs": [c.relative_to(root).as_posix() for c in candidates],
        "selected_config": selected_config,
        "config_selection": config_selection,
        "discovered_reports": reports,
    }


# ------------------------------------------------------------------ Config & Jobs

def _load_workflow_config(root: Path, cfg_path: Path) -> Tuple[Dict[str, Any], bytes]:
    raw_bytes = _read_bounded_bytes(cfg_path, MAX_CONFIG_BYTES, "workflow config")
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WorkflowError(f"invalid JSON in workflow config: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema_version") != CONFIG_SCHEMA_VERSION:
        raise WorkflowError(f"workflow config must be a JSON object with schema_version={CONFIG_SCHEMA_VERSION}")
    allowed = {
        "schema_version",
        "source_root",
        "policy_config",
        "artifact_dirs",
        "expected_jobs",
        "selected_job_manifest",
        "history",
        "thresholds",
        "notes",
    }
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise WorkflowError(f"unknown key(s) in workflow config: {', '.join(unknown)}")
    jobs = data.get("expected_jobs")
    if not isinstance(jobs, list) or not jobs:
        raise WorkflowError("workflow config must define a non-empty expected_jobs list")
    seen_ids = set()
    for idx, job in enumerate(jobs):
        if not isinstance(job, dict):
            raise WorkflowError(f"expected_jobs[{idx}] must be an object")
        jid = job.get("id")
        if not isinstance(jid, str) or not jid:
            raise WorkflowError(f"expected_jobs[{idx}].id must be a non-empty string")
        if jid in seen_ids:
            raise WorkflowError(f"duplicate job id in expected_jobs: {jid}")
        seen_ids.add(jid)
        fmt = job.get("format")
        if fmt not in FORMAT_DEFAULT_UNITS:
            raise WorkflowError(f"job {jid}: unsupported format {fmt!r}")
        unit = job.get("unit", FORMAT_DEFAULT_UNITS[fmt])
        if unit != FORMAT_DEFAULT_UNITS[fmt]:
            raise WorkflowError(f"job {jid}: unit {unit!r} does not match format {fmt!r} ({FORMAT_DEFAULT_UNITS[fmt]!r})")
        status = job.get("status", "unavailable")
        if status not in VALID_JOB_STATUSES:
            raise WorkflowError(f"job {jid}: invalid status {status!r}")
        native_exit = job.get("native_exit")
        if native_exit is not None and (type(native_exit) is not int or native_exit < 0 or native_exit > 255):
            raise WorkflowError(f"job {jid}: native_exit must be an int 0..255 or null")
        if "required" in job and type(job["required"]) is not bool:
            raise WorkflowError(f"job {jid}: required must be a boolean")
    # Ensure source_root does not escape root.
    source_root_rel = data.get("source_root", ".")
    _ensure_within_root(root, source_root_rel, "config.source_root", must_exist=True)
    return data, raw_bytes


def _load_jobs_manifest_override(manifest_path: Path) -> Tuple[Dict[str, Dict[str, Any]], bytes]:
    raw_bytes = _read_bounded_bytes(manifest_path, MAX_CONFIG_BYTES, "--jobs-manifest")
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WorkflowError(f"invalid JSON in --jobs-manifest: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), dict):
        raise WorkflowError("--jobs-manifest must be a JSON object with a 'jobs' mapping")
    out: Dict[str, Dict[str, Any]] = {}
    for jid, entry in data["jobs"].items():
        if not isinstance(jid, str) or not isinstance(entry, dict):
            raise WorkflowError(f"--jobs-manifest invalid entry for {jid!r}")
        if "status" in entry and entry["status"] not in VALID_JOB_STATUSES:
            raise WorkflowError(f"--jobs-manifest job {jid}: invalid status {entry['status']!r}")
        if "native_exit" in entry and entry["native_exit"] is not None:
            ne = entry["native_exit"]
            if type(ne) is not int or ne < 0 or ne > 255:
                raise WorkflowError(f"--jobs-manifest job {jid}: invalid native_exit {ne!r}")
        out[jid] = entry
    return out, raw_bytes


# ------------------------------------------------------------------ Stage 1: Git

def _stage1_git_identity(root: Path, base_sha: Optional[str], head_sha: Optional[str]) -> Dict[str, Any]:
    for label, val in (("--base-sha", base_sha), ("--head-sha", head_sha)):
        if val is not None and not _SHA_RE.fullmatch(val):
            raise WorkflowError(f"{label} must be a 40- or 64-character hex SHA")

    git_available = False
    detected_head: Optional[str] = None
    dirty: Optional[bool] = None
    branch: Optional[str] = None
    try:
        probe = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=False, timeout=15,
        )
        if probe.returncode == 0 and _SHA_RE.fullmatch(probe.stdout.strip()):
            git_available = True
            detected_head = probe.stdout.strip().lower()
            st = subprocess.run(
                ["git", "-C", str(root), "status", "--porcelain"],
                capture_output=True, text=True, check=False, timeout=15,
            )
            if st.returncode == 0:
                dirty = bool(st.stdout.strip())
            br = subprocess.run(
                ["git", "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"],
                capture_output=True, text=True, check=False, timeout=15,
            )
            if br.returncode == 0:
                branch = sanitize_text(br.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        git_available = False

    effective_head = head_sha.lower() if head_sha is not None else detected_head
    head_source = "explicit_flag" if head_sha is not None else ("git_rev_parse" if detected_head is not None else "unavailable")
    return {
        "stage": "git_identity",
        "git_available": git_available,
        "base_sha": base_sha.lower() if base_sha is not None else None,
        "head_sha": effective_head,
        "head_sha_source": head_source,
        "branch": branch,
        "worktree_dirty": dirty,
        "invented_sha": False,
    }


# ------------------------------------------------------------------ Stage 2: Collect

def _stage2_collect_jobs(
    root: Path,
    cfg: Dict[str, Any],
    manifest_overrides: Dict[str, Dict[str, Any]],
    artifact_dirs: Sequence[str],
    cli_baselines: Sequence[str],
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, str]]]:
    effective_artifact_dirs = list(artifact_dirs) if artifact_dirs else list(cfg.get("artifact_dirs", []))
    discovered = _discover_reports_in_dirs(root, effective_artifact_dirs) if effective_artifact_dirs else []
    expected_ids = {j["id"] for j in cfg["expected_jobs"]}
    unexpected_override_ids = sorted(set(manifest_overrides) - expected_ids)

    collected_jobs: List[Dict[str, Any]] = []
    inventory_for_cache: List[Dict[str, Any]] = []
    extra_baselines: List[Dict[str, str]] = []
    for raw_b in cli_baselines:
        bp = _ensure_within_root(root, raw_b, f"--baseline-report {raw_b}", must_exist=True)
        b_bytes = _read_bounded_bytes(bp, MAX_REPORT_BYTES, f"baseline report {bp.name}")
        extra_baselines.append({
            "path": bp.relative_to(root).as_posix(),
            "sha256": _sha256_bytes(b_bytes),
        })
    extra_baselines.sort(key=lambda x: x["path"])

    for raw_job in sorted(cfg["expected_jobs"], key=lambda j: j["id"]):
        jid = raw_job["id"]
        ov = manifest_overrides.get(jid, {})
        fmt = raw_job["format"]
        unit = raw_job.get("unit", FORMAT_DEFAULT_UNITS[fmt])
        required = raw_job.get("required", True)
        status = ov.get("status", raw_job.get("status", "unavailable"))
        native_exit = ov.get("native_exit", raw_job.get("native_exit"))
        report_rel = ov.get("report", raw_job.get("report"))
        baseline_rel = ov.get("baseline_report", raw_job.get("baseline_report"))

        report_sha: Optional[str] = None
        report_size: Optional[int] = None
        report_state = "absent"
        report_path_resolved: Optional[Path] = None
        if report_rel is not None:
            rp = _ensure_within_root(root, report_rel, f"job {jid} report", must_exist=False)
            if rp.exists():
                raw_data = _read_bounded_bytes(rp, MAX_REPORT_BYTES, f"job {jid} report")
                report_sha = _sha256_bytes(raw_data)
                report_size = len(raw_data)
                report_state = "present"
                report_path_resolved = rp
            else:
                report_state = "missing_file"

        baseline_sha: Optional[str] = None
        baseline_path_resolved: Optional[Path] = None
        if baseline_rel is not None:
            bp = _ensure_within_root(root, baseline_rel, f"job {jid} baseline_report", must_exist=False)
            if bp.exists():
                b_data = _read_bounded_bytes(bp, MAX_REPORT_BYTES, f"job {jid} baseline_report")
                baseline_sha = _sha256_bytes(b_data)
                baseline_path_resolved = bp

        collected_jobs.append({
            "id": sanitize_text(jid),
            "language": sanitize_text(raw_job.get("language", fmt)),
            "format": fmt,
            "unit": unit,
            "required": required,
            "status": status,
            "native_exit": native_exit,
            "report": report_rel,
            "report_state": report_state,
            "report_sha256": report_sha,
            "report_bytes": report_size,
            "baseline_report": baseline_rel,
            "baseline_report_sha256": baseline_sha,
            "_report_path": report_path_resolved,
            "_baseline_path": baseline_path_resolved,
        })
        inventory_for_cache.append({
            "id": jid,
            "required": required,
            "status": status,
            "native_exit": native_exit,
            "format": fmt,
            "unit": unit,
            "report_sha256": report_sha,
            "baseline_report_sha256": baseline_sha,
        })

    stage2_public = {
        "stage": "report_collection",
        "expected_job_ids": sorted(expected_ids),
        "unexpected_job_ids": unexpected_override_ids,
        "artifact_dirs": effective_artifact_dirs,
        "discovered_reports": discovered,
        "extra_baseline_reports": extra_baselines,
        "jobs": [
            {k: v for k, v in j.items() if not k.startswith("_")}
            for j in collected_jobs
        ],
    }
    return stage2_public, collected_jobs, extra_baselines


# ------------------------------------------------------------------ Stage 3: Aggregate

def _ratio_pct(covered: int, measured: int) -> Optional[str]:
    if measured <= 0:
        return None
    hundredths = (covered * 10000) // measured
    return f"{hundredths // 100}.{hundredths % 100:02d}"


def _parse_single_report(fmt: str, raw: bytes) -> Dict[str, Any]:
    """Parse one report using CoverWhy's real existing parsers (never invents metrics)."""
    import coverwhy_gcov

    if fmt == "gcov-text":
        obs = coverwhy_gcov.parse_gcov(raw)
        return {
            "parser": "coverwhy_gcov.parse_gcov",
            "unit": "physical_lines",
            "covered": obs.executed,
            "measured": obs.measured,
            "percent": _ratio_pct(obs.executed, obs.measured),
            "status": "parsed",
        }
    if fmt == "gcov-json":
        # The native -j artifact is ordinarily gzip. The strict v2 parser
        # already reads one bounded gzip member or raw JSON; do not decode
        # compressed bytes as UTF-8 before invoking it. Keep the explicit
        # version diagnostic for ordinary uncompressed exports.
        if not raw.startswith(b"\x1f\x8b"):
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                return {"parser": "coverwhy_gcov.parse_gcov_json_lines", "unit": "physical_lines",
                        "covered": None, "measured": None, "percent": None,
                        "status": "parse_error", "error": sanitize_text(str(exc))}
            fv = str(payload.get("format_version", "")) if isinstance(payload, dict) else ""
            if fv != "2":
                return {
                    "parser": "coverwhy_gcov.parse_gcov_json_lines",
                    "unit": "physical_lines",
                    "covered": None,
                    "measured": None,
                    "percent": None,
                    "status": "unsupported_gcov_json_version",
                    "detected_format_version": sanitize_text(fv or "unknown"),
                    "note": "coverwhy_gcov JSON mode requires format_version '2'; use gcov-text for GCC 13 v1 exports",
                }
        files = coverwhy_gcov.parse_gcov_json_lines(raw)
        covered = sum(1 for lines in files.values() for hit in lines.values() if hit)
        measured = sum(len(lines) for lines in files.values())
        return {
            "parser": "coverwhy_gcov.parse_gcov_json_lines",
            "unit": "physical_lines",
            "covered": covered,
            "measured": measured,
            "percent": _ratio_pct(covered, measured),
            "status": "parsed",
        }
    import coverwhy_policy

    if fmt in ("go", "coverage-py", "lcov", "cobertura", "jacoco", "jacoco-grouped"):
        parsed, problems = coverwhy_policy._parse_report(raw, fmt)
        covered = 0
        measured = 0
        if fmt == "go":
            for blocks in parsed.values():
                if isinstance(blocks, dict):
                    for size, hit in blocks.values():
                        measured += int(size)
                        if hit:
                            covered += int(size)
        else:
            for cells in parsed.values():
                if isinstance(cells, dict):
                    for hit in cells.values():
                        measured += 1
                        if hit:
                            covered += 1
        return {
            "parser": f"coverwhy_policy._parse_report({fmt})",
            "unit": FORMAT_DEFAULT_UNITS[fmt],
            "covered": covered,
            "measured": measured,
            "percent": _ratio_pct(covered, measured),
            "status": "parsed" if not problems else "parsed_with_problems",
            "problems": [sanitize_text(str(p)) for p in problems.values()][:5],
        }
    return {
        "parser": "none",
        "unit": FORMAT_DEFAULT_UNITS.get(fmt, "unknown"),
        "covered": None,
        "measured": None,
        "percent": None,
        "status": "unsupported_format",
    }


def _stage3_aggregate(
    root: Path,
    collected_jobs: List[Dict[str, Any]],
    selected_job_manifest: Optional[Path],
) -> Dict[str, Any]:
    per_job: Dict[str, Any] = {}
    by_unit: Dict[str, Dict[str, Any]] = {}
    for job in collected_jobs:
        jid = job["id"]
        status = job["status"]
        fmt = job["format"]
        unit = job["unit"]
        rp: Optional[Path] = job["_report_path"]
        if status in ("skipped", "unavailable"):
            per_job[jid] = {
                "format": fmt,
                "unit": unit,
                "job_status": status,
                "coverage_status": f"job_{status}",
                "covered": None,
                "measured": None,
                "percent": None,
            }
            continue
        if rp is None or not rp.is_file():
            per_job[jid] = {
                "format": fmt,
                "unit": unit,
                "job_status": status,
                "coverage_status": "missing_report",
                "covered": None,
                "measured": None,
                "percent": None,
            }
            continue
        raw = rp.read_bytes()
        try:
            parsed = _parse_single_report(fmt, raw)
        except (ValueError, UnicodeError, OSError, KeyError, TypeError) as exc:
            parsed = {
                "parser": fmt,
                "unit": unit,
                "covered": None,
                "measured": None,
                "percent": None,
                "status": "parse_error",
                "error": sanitize_text(str(exc)),
            }
        per_job[jid] = {
            "format": fmt,
            "unit": unit,
            "job_status": status,
            "coverage_status": parsed["status"],
            "parser": parsed.get("parser"),
            "covered": parsed["covered"],
            "measured": parsed["measured"],
            "percent": parsed["percent"],
        }
        if "note" in parsed:
            per_job[jid]["note"] = parsed["note"]
        if "error" in parsed:
            per_job[jid]["error"] = parsed["error"]
    # Reports from different jobs can contain the same source lines.
    # A shared unit or format is not proof of disjoint measurements.
    # Keep per-job observations and supply a by-unit count only when
    # exactly one selected job exists for that unit and its report was
    # parsed without problems. The explicit selected-job aggregate below
    # is a separate, validated source-union workflow.
    units_present = sorted({j["unit"] for j in collected_jobs})
    for unit in units_present:
        jobs = sorted(j["id"] for j in collected_jobs if j["unit"] == unit)
        formats = sorted({j["format"] for j in collected_jobs if j["unit"] == unit})
        bucket = {
            "unit": unit, "formats": formats, "jobs": jobs,
            "covered": None, "measured": None, "percent": None,
            "status": "multiple_jobs_without_source_union",
        }
        if len(jobs) == 1:
            observation = per_job[jobs[0]]
            bucket["status"] = "no_complete_job_observation"
            if (observation["coverage_status"] == "parsed"
                    and observation["measured"] is not None and observation["measured"] > 0):
                bucket.update(covered=observation["covered"], measured=observation["measured"],
                              percent=observation["percent"], status="single_job_observation")
        by_unit[unit] = bucket

    mixed_units = len(units_present) > 1
    combined_baseline: Optional[str] = None
    combined_percent: Optional[str] = None
    if mixed_units:
        mixed_unit_status = "incompatible_units_kept_separate"
    elif len(by_unit) == 1:
        only_bucket = next(iter(by_unit.values()))
        if only_bucket["status"] == "single_job_observation":
            combined_percent = only_bucket["percent"]
            mixed_unit_status = "single_unit"
        else:
            mixed_unit_status = only_bucket["status"]
    else:
        mixed_unit_status = "no_parsed_coverage"

    # Optionally run W28's real examples/selected-job-aggregate/review.py
    selected_aggregate: Dict[str, Any] = {"status": "not_configured"}
    if selected_job_manifest is not None:
        review_script = REPO_ROOT / "examples" / "selected-job-aggregate" / "review.py"
        if not review_script.is_file():
            selected_aggregate = {"status": "script_unavailable"}
        else:
            proc = subprocess.run(
                [sys.executable, "-B", str(review_script),
                 "--manifest", str(selected_job_manifest),
                 "--source-root", str(root),
                 "--json"],
                capture_output=True, text=True, check=False, timeout=60,
            )
            if proc.returncode == 0:
                try:
                    selected_aggregate = {
                        "status": "ok",
                        "source_tool": "examples/selected-job-aggregate/review.py",
                        "result": json.loads(proc.stdout),
                    }
                except json.JSONDecodeError:
                    selected_aggregate = {"status": "invalid_json_output"}
            else:
                selected_aggregate = {
                    "status": "unavailable",
                    "exit_code": proc.returncode,
                    "detail": sanitize_text(proc.stderr.strip()[:400]),
                }

    return {
        "stage": "multi_job_aggregation",
        "units_present": units_present,
        "mixed_units_detected": mixed_units,
        "mixed_unit_status": mixed_unit_status,
        "combined_percent": combined_percent,
        "combined_mixed_baseline": combined_baseline,
        "by_unit": by_unit,
        "by_job": per_job,
        "selected_job_aggregate": selected_aggregate,
    }


# ------------------------------------------------------------------ Stage 4: Gate

def _stage4_quality_gate(
    root: Path,
    collected_jobs: List[Dict[str, Any]],
    policy_config: Optional[Path],
    baseline_snapshot: Optional[Path],
    diff_path: Optional[Path],
    git_base: Optional[str],
    head_sha: Optional[str],
) -> Dict[str, Any]:
    required_jobs = [j for j in collected_jobs if j["required"]]
    failed_jobs = sorted(j["id"] for j in required_jobs if j["status"] == "failed" or (j["native_exit"] not in (None, 0) and j["status"] != "canceled"))
    canceled_jobs = sorted(j["id"] for j in required_jobs if j["status"] == "canceled")
    skipped_jobs = sorted(j["id"] for j in required_jobs if j["status"] == "skipped")
    unavailable_jobs = sorted(j["id"] for j in required_jobs if j["status"] == "unavailable")
    missing_report_jobs = sorted(
        j["id"] for j in required_jobs
        if j["status"] == "succeeded" and j["report_state"] != "present"
    )

    if failed_jobs or canceled_jobs:
        native_exit = 1
    else:
        native_exit = 0

    policy_result: Dict[str, Any] = {"status": "not_configured", "exit_code": None}
    coverage_gate_exit = 0
    if policy_config is not None:
        cmd = [
            sys.executable, "-B", "-m", "coverwhy_policy",
            "--config", str(policy_config),
            "--root", str(root),
            "--json",
        ]
        if baseline_snapshot is not None:
            cmd.extend(["--baseline", str(baseline_snapshot)])
        if diff_path is not None:
            cmd.extend(["--diff", str(diff_path)])
        elif git_base is not None:
            cmd.extend(["--git-base", git_base])
        if head_sha is not None:
            cmd.extend(["--commit", head_sha])
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        proc = subprocess.run(cmd, cwd=str(root), env=env, capture_output=True, text=True, check=False, timeout=90)
        coverage_gate_exit = proc.returncode
        parsed_policy: Optional[Dict[str, Any]] = None
        if proc.stdout.strip():
            try:
                parsed_policy = json.loads(proc.stdout)
            except json.JSONDecodeError:
                parsed_policy = None
        policy_result = {
            "status": "evaluated" if proc.returncode in (0, 1) else "error",
            "exit_code": proc.returncode,
            "summary": None,
            "scopes_mixed_units": [],
            "checks": [],
        }
        if isinstance(parsed_policy, dict):
            scopes = parsed_policy.get("scopes", {})
            mixed_scopes = sorted(
                name for name, info in scopes.items()
                if isinstance(info, dict) and info.get("status") == "mixed_units"
            )
            checks_out = []
            for chk in parsed_policy.get("checks", []):
                if isinstance(chk, dict):
                    checks_out.append({
                        "scope": sanitize_text(str(chk.get("scope", ""))),
                        "rule": sanitize_text(str(chk.get("rule", ""))),
                        "status": sanitize_text(str(chk.get("status", ""))),
                        "actual": chk.get("actual"),
                        "baseline": chk.get("baseline"),
                    })
            policy_result["scopes_mixed_units"] = mixed_scopes
            policy_result["checks"] = checks_out
            policy_result["overall_policy_status"] = parsed_policy.get("status")
        elif proc.stderr.strip():
            policy_result["error"] = sanitize_text(proc.stderr.strip()[:400])

    # Determine overall workflow exit without EVER letting passing coverage mask
    # native failure/cancelation or letting skipped/unavailable pass green.
    reasons: List[str] = []
    if failed_jobs:
        reasons.append(f"required_native_failed:{','.join(failed_jobs)}")
    if canceled_jobs:
        reasons.append(f"required_native_canceled:{','.join(canceled_jobs)}")
    if skipped_jobs:
        reasons.append(f"required_job_skipped:{','.join(skipped_jobs)}")
    if unavailable_jobs:
        reasons.append(f"required_job_unavailable:{','.join(unavailable_jobs)}")
    if missing_report_jobs:
        reasons.append(f"required_report_missing:{','.join(missing_report_jobs)}")
    if policy_config is not None and coverage_gate_exit != 0:
        reasons.append(f"coverage_policy_exit_{coverage_gate_exit}")

    if native_exit != 0:
        workflow_exit = 1
        verdict = "native_failed" if failed_jobs else "native_canceled"
    elif skipped_jobs or unavailable_jobs or missing_report_jobs:
        workflow_exit = 1
        verdict = "inconclusive_incomplete_jobs"
    elif policy_config is not None and coverage_gate_exit == 2:
        workflow_exit = 2
        verdict = "policy_input_error"
    elif policy_config is not None and coverage_gate_exit != 0:
        workflow_exit = 1
        verdict = "coverage_gate_failed"
    else:
        workflow_exit = 0
        verdict = "passed"

    return {
        "stage": "quality_gate",
        "verdict": verdict,
        "native_exit": native_exit,
        "coverage_gate_exit": coverage_gate_exit,
        "workflow_exit": workflow_exit,
        "reasons": reasons,
        "required_job_counts": {
            "total": len(required_jobs),
            "succeeded": sum(1 for j in required_jobs if j["status"] == "succeeded" and j["native_exit"] in (None, 0) and j["report_state"] == "present"),
            "failed": len(failed_jobs),
            "canceled": len(canceled_jobs),
            "skipped": len(skipped_jobs),
            "unavailable": len(unavailable_jobs),
            "missing_report": len(missing_report_jobs),
        },
        "failed_jobs": failed_jobs,
        "canceled_jobs": canceled_jobs,
        "skipped_jobs": skipped_jobs,
        "unavailable_jobs": unavailable_jobs,
        "missing_report_jobs": missing_report_jobs,
        "policy": policy_result,
    }


# ------------------------------------------------------------------ Stage 6: History

def _stage6_history(
    history_db: Optional[Path],
    project: Optional[str],
    branch: Optional[str],
    scope: Optional[str],
    base_run_id: Optional[str],
    head_run_id: Optional[str],
    flag: Optional[str],
) -> Dict[str, Any]:
    if history_db is None:
        return {"stage": "historical_comparison", "status": "history_not_configured"}
    missing = [
        name for name, val in (
            ("project", project),
            ("branch", branch),
            ("scope", scope),
            ("base_run_id", base_run_id),
            ("head_run_id", head_run_id),
        ) if not val
    ]
    if missing:
        raise WorkflowError(f"history comparison missing required field(s): {', '.join(missing)}")
    if not history_db.is_file():
        raise WorkflowError(f"--history-db does not exist or is not a file: {history_db.name}")
    cmd = [
        sys.executable, "-B", "-m", "coverwhy_history", "compare",
        "--db", str(history_db),
        "--project", str(project),
        "--branch", str(branch),
        "--scope", str(scope),
        "--base-run-id", str(base_run_id),
        "--head-run-id", str(head_run_id),
    ]
    if flag:
        cmd.extend(["--flag", flag])
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False, timeout=30)
    if proc.returncode != 0:
        return {
            "stage": "historical_comparison",
            "status": "history_compare_error",
            "exit_code": proc.returncode,
            "detail": sanitize_text(proc.stderr.strip()[:400]),
        }
    try:
        comparison = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {
            "stage": "historical_comparison",
            "status": "history_invalid_json",
            "detail": sanitize_text(str(exc)),
        }
    compare_status = comparison.get("status") if isinstance(comparison, dict) else None
    deltas = comparison.get("deltas") if isinstance(comparison, dict) else None
    cov_delta_status = (
        deltas.get("coverage", {}).get("status")
        if isinstance(deltas, dict) and isinstance(deltas.get("coverage"), dict)
        else None
    )
    tests_delta_status = (
        deltas.get("tests", {}).get("status")
        if isinstance(deltas, dict) and isinstance(deltas.get("tests"), dict)
        else None
    )
    # Keep history advisory (not a CI gate), but distinguish endpoint selection
    # from comparable metric evidence. Never let a JUnit delta stand in for
    # coverage. The underlying default CLI still returns 0 for valid queries
    # with unavailable deltas; --require-comparable is an optional stricter mode.
    comparable_families = [
        family for family, status in (("coverage", cov_delta_status), ("tests", tests_delta_status))
        if status == "observed_delta"
    ] if compare_status == "selected_endpoints" else []
    if compare_status == "selected_endpoints":
        effective_status = (
            "compared" if comparable_families else "history_selected_endpoints_without_comparable_delta"
        )
    else:
        effective_status = f"history_{sanitize_text(str(compare_status or 'unknown_status'))}"
    # Read the local history producer's reviewed supported formats rather than
    # advertising the stale provider adapter's hard-coded four-format list.
    from coverwhy_history import FORMATS as history_formats
    return {
        "stage": "historical_comparison",
        "status": effective_status,
        "compare_status": sanitize_text(str(compare_status)) if compare_status is not None else None,
        "coverage_delta_status": sanitize_text(str(cov_delta_status)) if cov_delta_status is not None else None,
        "tests_delta_status": sanitize_text(str(tests_delta_status)) if tests_delta_status is not None else None,
        "comparable_families": comparable_families,
        "source_tool": "coverwhy_history.py compare",
        "supported_history_formats": ["auto", *history_formats],
        "comparison": comparison,
    }


# ------------------------------------------------------------------ Stage 5: Summary

def _render_summary_markdown(policy_summary: Dict[str, Any]) -> str:
    gate = policy_summary["stages"]["quality_gate"]
    agg = policy_summary["stages"]["multi_job_aggregation"]
    git_info = policy_summary["stages"]["git_identity"]
    hist = policy_summary["stages"]["historical_comparison"]
    lines = [
        "# CoverWhy Local CI Workflow Summary",
        "",
        f"- **Verdict**: `{gate['verdict']}`",
        f"- **Workflow Exit**: `{gate['workflow_exit']}` (native_exit=`{gate['native_exit']}`, coverage_gate_exit=`{gate['coverage_gate_exit']}`)",
        f"- **Head SHA**: `{git_info['head_sha'] or 'unavailable'}` ({git_info['head_sha_source']})",
        f"- **Mixed Units**: `{agg['mixed_units_detected']}` (`{agg['mixed_unit_status']}`)",
        f"- **Combined Percent**: `{agg['combined_percent'] if agg['combined_percent'] is not None else 'null (not blended)'}`",
        f"- **History Stage**: `{hist['status']}`",
        *([f"- **History comparable families**: `{', '.join(hist['comparable_families']) or 'none'}`"]
          if "comparable_families" in hist else []),
        "- **PR Publisher Contract**: `examples/local-pr-review/README.md` (local receipt only; no remote publishing)",
        "",
    ]
    if gate["reasons"]:
        lines.append("## Gate Reasons")
        for r in gate["reasons"]:
            lines.append(f"- `{sanitize_text(r)}`")
        lines.append("")
    lines.append("## Jobs")
    lines.append("| Job | Format | Unit | Status | Native Exit | Coverage |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for job in policy_summary["stages"]["report_collection"]["jobs"]:
        jid = sanitize_text(job["id"])
        agg_job = agg["by_job"].get(job["id"], {})
        pct = agg_job.get("percent")
        cov_str = (f"{pct}% ({agg_job.get('covered')}/{agg_job.get('measured')})"
                   if pct is not None and agg_job.get("coverage_status") == "parsed"
                   else agg_job.get("coverage_status", "n/a"))
        ne = str(job["native_exit"]) if job["native_exit"] is not None else "n/a"
        lines.append(f"| `{jid}` | `{job['format']}` | `{job['unit']}` | `{job['status']}` | `{ne}` | {sanitize_text(cov_str)} |")
    lines.append("")
    lines.append("## Coverage By Unit (Never Blended)")
    if agg["by_unit"]:
        for unit, info in sorted(agg["by_unit"].items()):
            if info["percent"] is None:
                lines.append(f"- `{unit}`: unavailable ({info['status']}); selected jobs {', '.join(info['jobs'])}")
            else:
                lines.append(f"- `{unit}`: {info['percent']}% ({info['covered']}/{info['measured']}) from job {', '.join(info['jobs'])}")
    else:
        lines.append("- No parsed coverage metrics.")
    lines.append("")
    return "\n".join(lines)


# ------------------------------------------------------------------ Cache

def _compute_invalidation_reasons(prev: Optional[Dict[str, Any]], curr: Dict[str, Any], *, corrupted: bool = False) -> List[str]:
    reasons: List[str] = []
    if corrupted:
        reasons.append("corrupted_cache_entry")
    if prev is None:
        if not corrupted:
            reasons.append("no_prior_cache_entry")
        return reasons
    for key in (
        "cache_schema_version",
        "coverwhy_script_digest",
        "config_sha256",
        "policy_config_sha256",
        "baseline_snapshot_sha256",
        "jobs_manifest_sha256",
        "selected_job_manifest_sha256",
        "selected_format_units",
        "git_identity",
        "history_query",
    ):
        if prev.get(key) != curr.get(key):
            reasons.append(f"{key}_changed")
    # Fine-grained diffs for reports, baselines, and expected jobs
    prev_jobs = {j["id"]: j for j in prev.get("expected_job_inventory", [])}
    curr_jobs = {j["id"]: j for j in curr.get("expected_job_inventory", [])}
    if set(prev_jobs) != set(curr_jobs):
        reasons.append("expected_job_inventory_changed")
    else:
        for jid in sorted(curr_jobs):
            pj, cj = prev_jobs[jid], curr_jobs[jid]
            if pj.get("report_sha256") != cj.get("report_sha256"):
                reasons.append(f"report_bytes_changed:{jid}")
            if pj.get("baseline_report_sha256") != cj.get("baseline_report_sha256"):
                reasons.append(f"baseline_report_bytes_changed:{jid}")
            if (pj.get("status"), pj.get("native_exit"), pj.get("required"), pj.get("format"), pj.get("unit")) != (
                cj.get("status"), cj.get("native_exit"), cj.get("required"), cj.get("format"), cj.get("unit")
            ):
                reasons.append(f"expected_job_metadata_changed:{jid}")
    if prev.get("extra_baseline_reports") != curr.get("extra_baseline_reports"):
        reasons.append("baseline_report_bytes_changed")
    return reasons or ["cache_key_changed"]


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_cache_entry(cache_dir: Path, cache_key: str) -> Tuple[Optional[Dict[str, Any]], bool, Optional[str]]:
    """Return (entry_dict_or_None, was_corrupted, warning_msg)."""
    if not _CACHE_KEY_RE.fullmatch(cache_key):
        return None, True, "invalid cache key format"
    entry_path = cache_dir / f"{cache_key}.json"
    if not entry_path.exists() and not entry_path.is_symlink():
        return None, False, None
    if entry_path.is_symlink() or not entry_path.is_file():
        return None, True, f"cache entry {cache_key} is not a regular file"
    try:
        raw = entry_path.read_bytes()
        if len(raw) > MAX_CACHE_BYTES:
            return None, True, f"cache entry {cache_key} exceeds size limit"
        obj = json.loads(raw.decode("utf-8"))
        if not isinstance(obj, dict):
            return None, True, f"cache entry {cache_key} is not a JSON object"
        if obj.get("cache_schema_version") != CACHE_SCHEMA or obj.get("cache_key") != cache_key:
            return None, True, f"cache entry {cache_key} schema or key mismatch"
        policy_bytes_b64 = obj.get("policy_summary_json")
        summary_md = obj.get("summary_md")
        stored_digest = obj.get("entry_digest")
        if not isinstance(policy_bytes_b64, str) or not isinstance(summary_md, str) or not isinstance(stored_digest, str):
            return None, True, f"cache entry {cache_key} missing required payload fields"
        recomputed = _sha256_bytes(_canonical_json({
            "cache_schema_version": obj["cache_schema_version"],
            "cache_key": obj["cache_key"],
            "fingerprint": obj.get("fingerprint"),
            "policy_summary_json": policy_bytes_b64,
            "summary_md": summary_md,
        }).encode("utf-8"))
        if recomputed != stored_digest:
            return None, True, f"cache entry {cache_key} integrity digest mismatch (tampered/corrupted)"
        # Validate inner policy JSON parses cleanly
        json.loads(policy_bytes_b64)
        return obj, False, None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, True, f"cache entry {cache_key} unreadable: {sanitize_text(str(exc))}"


def _write_cache_entry(
    cache_dir: Path,
    cache_key: str,
    fingerprint: Dict[str, Any],
    policy_summary_bytes: bytes,
    summary_md_bytes: bytes,
) -> str:
    policy_text = policy_summary_bytes.decode("utf-8")
    summary_text = summary_md_bytes.decode("utf-8")
    entry_digest = _sha256_bytes(_canonical_json({
        "cache_schema_version": CACHE_SCHEMA,
        "cache_key": cache_key,
        "fingerprint": fingerprint,
        "policy_summary_json": policy_text,
        "summary_md": summary_text,
    }).encode("utf-8"))
    payload = {
        "cache_schema_version": CACHE_SCHEMA,
        "cache_key": cache_key,
        "fingerprint": fingerprint,
        "policy_summary_json": policy_text,
        "summary_md": summary_text,
        "entry_digest": entry_digest,
    }
    _atomic_write_bytes(cache_dir / f"{cache_key}.json", _pretty_json(payload))
    _atomic_write_bytes(cache_dir / _CACHE_POINTER_FILE, _pretty_json(fingerprint))
    return entry_digest


def _read_prev_fingerprint(cache_dir: Path) -> Optional[Dict[str, Any]]:
    ptr = cache_dir / _CACHE_POINTER_FILE
    if not ptr.is_file() or ptr.is_symlink():
        return None
    try:
        data = json.loads(ptr.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


# ------------------------------------------------------------------ Orchestrator

def run_workflow(args: argparse.Namespace) -> Tuple[int, Dict[str, Any]]:
    root = _ensure_safe_dir(args.root, "--root")
    out_dir = _ensure_single_use_out_dir(args.out_dir)

    cache_dir: Optional[Path] = None
    if args.cache_dir is not None:
        raw_c = Path(args.cache_dir)
        if raw_c.is_symlink():
            raise WorkflowError(f"--cache-dir must not be a symlink: {args.cache_dir}")
        if raw_c.exists() and not raw_c.is_dir():
            raise WorkflowError(f"--cache-dir exists and is not a directory: {args.cache_dir}")
        raw_c.mkdir(parents=True, exist_ok=True)
        cache_dir = raw_c.resolve(strict=True)

    # Resolve config explicitly (refuses ambiguity).
    discovery = discover_layout(str(root), raw_config=args.config, artifact_dirs=args.artifacts_dir or ())
    if discovery["selected_config"] is None:
        raise WorkflowError("no workflow config found; pass --config explicitly")
    cfg_path = _ensure_within_root(root, discovery["selected_config"], "selected config", must_exist=True)
    cfg, cfg_bytes = _load_workflow_config(root, cfg_path)

    manifest_overrides: Dict[str, Dict[str, Any]] = {}
    manifest_bytes: Optional[bytes] = None
    if args.jobs_manifest is not None:
        mp = Path(args.jobs_manifest)
        if not mp.exists() or mp.is_symlink():
            raise WorkflowError(f"--jobs-manifest must be an existing regular file: {args.jobs_manifest}")
        manifest_overrides, manifest_bytes = _load_jobs_manifest_override(mp.resolve(strict=True))

    # Optional policy config
    policy_config_path: Optional[Path] = None
    policy_config_sha: Optional[str] = None
    raw_policy_cfg = args.policy_config if args.policy_config is not None else cfg.get("policy_config")
    if raw_policy_cfg is not None:
        policy_config_path = _ensure_within_root(root, raw_policy_cfg, "policy_config", must_exist=True)
        policy_config_sha = _sha256_bytes(_read_bounded_bytes(policy_config_path, MAX_CONFIG_BYTES, "policy_config"))

    baseline_snapshot_path: Optional[Path] = None
    baseline_snapshot_sha: Optional[str] = None
    if args.baseline_snapshot is not None:
        bsp = Path(args.baseline_snapshot)
        if not bsp.exists() or bsp.is_symlink():
            raise WorkflowError(f"--baseline-snapshot must be a regular file: {args.baseline_snapshot}")
        baseline_snapshot_path = bsp.resolve(strict=True)
        baseline_snapshot_sha = _sha256_bytes(_read_bounded_bytes(baseline_snapshot_path, MAX_REPORT_BYTES, "baseline_snapshot"))

    diff_path: Optional[Path] = None
    if args.diff is not None:
        dp = Path(args.diff)
        if not dp.exists() or dp.is_symlink():
            raise WorkflowError(f"--diff must be a regular file: {args.diff}")
        diff_path = dp.resolve(strict=True)

    selected_job_manifest_path: Optional[Path] = None
    selected_job_manifest_sha: Optional[str] = None
    raw_sjm = args.selected_job_manifest if args.selected_job_manifest is not None else cfg.get("selected_job_manifest")
    if raw_sjm is not None:
        selected_job_manifest_path = _ensure_within_root(root, raw_sjm, "selected_job_manifest", must_exist=True)
        selected_job_manifest_sha = _sha256_bytes(_read_bounded_bytes(selected_job_manifest_path, MAX_CONFIG_BYTES, "selected_job_manifest"))

    raw_hist = cfg.get("history")
    hist_cfg: Dict[str, Any] = raw_hist if isinstance(raw_hist, dict) else {}
    history_db_path: Optional[Path] = None
    history_db_sha: Optional[str] = None
    if args.history_db is not None:
        hdb = Path(args.history_db)
        if not hdb.exists() or hdb.is_symlink():
            raise WorkflowError(f"--history-db must be an existing regular file: {args.history_db}")
        history_db_path = hdb.resolve(strict=True)
        history_db_sha = _sha256_file(history_db_path)

    hist_project = args.history_project or hist_cfg.get("project")
    hist_branch = args.history_branch or hist_cfg.get("branch")
    hist_scope = args.history_scope or hist_cfg.get("scope")
    hist_base_run = args.history_base_run_id or hist_cfg.get("base_run_id")
    hist_head_run = args.history_head_run_id or hist_cfg.get("head_run_id")
    hist_flag = args.history_flag or hist_cfg.get("flag")

    # Stage 1 & Stage 2 run first (read-only) to build exact content-addressed cache key.
    stage1 = _stage1_git_identity(root, args.base_sha, args.head_sha)
    stage2, collected_jobs, extra_baselines = _stage2_collect_jobs(
        root, cfg, manifest_overrides, args.artifacts_dir or (), args.baseline_report or (),
    )

    expected_inventory = [
        {
            "id": j["id"],
            "required": j["required"],
            "status": j["status"],
            "native_exit": j["native_exit"],
            "format": j["format"],
            "unit": j["unit"],
            "report_sha256": j["report_sha256"],
            "baseline_report_sha256": j["baseline_report_sha256"],
        }
        for j in collected_jobs
    ]
    selected_format_units = sorted({(j["format"], j["unit"]) for j in collected_jobs})
    history_query = (
        {
            "db_sha256": history_db_sha,
            "project": hist_project,
            "branch": hist_branch,
            "scope": hist_scope,
            "base_run_id": hist_base_run,
            "head_run_id": hist_head_run,
            "flag": hist_flag,
        }
        if history_db_path is not None else None
    )
    fingerprint: Dict[str, Any] = {
        "cache_schema_version": CACHE_SCHEMA,
        "coverwhy_script_digest": _script_digest(),
        "config_sha256": _sha256_bytes(cfg_bytes),
        "policy_config_sha256": policy_config_sha,
        "baseline_snapshot_sha256": baseline_snapshot_sha,
        "jobs_manifest_sha256": _sha256_bytes(manifest_bytes) if manifest_bytes is not None else None,
        "selected_job_manifest_sha256": selected_job_manifest_sha,
        "expected_job_inventory": expected_inventory,
        "extra_baseline_reports": extra_baselines,
        "selected_format_units": [list(x) for x in selected_format_units],
        "git_identity": {"base_sha": stage1["base_sha"], "head_sha": stage1["head_sha"]},
        "history_query": history_query,
    }
    cache_key = _sha256_bytes(_canonical_json(fingerprint).encode("utf-8"))

    # Cache lookup
    cache_status = "disabled"
    invalidation_reasons: List[str] = []
    cache_warning: Optional[str] = None
    cached_entry: Optional[Dict[str, Any]] = None
    corrupted = False
    if cache_dir is not None:
        cached_entry, corrupted, cache_warning = _read_cache_entry(cache_dir, cache_key)
        if cached_entry is not None:
            cache_status = "hit"
        else:
            cache_status = "miss"
            prev_fp = _read_prev_fingerprint(cache_dir)
            invalidation_reasons = _compute_invalidation_reasons(prev_fp, fingerprint, corrupted=corrupted)

    if cache_status == "hit" and cached_entry is not None:
        policy_summary_bytes = cached_entry["policy_summary_json"].encode("utf-8")
        summary_md_bytes = cached_entry["summary_md"].encode("utf-8")
        policy_summary = json.loads(cached_entry["policy_summary_json"])
        entry_digest = cached_entry["entry_digest"]
    else:
        stage3 = _stage3_aggregate(root, collected_jobs, selected_job_manifest_path)
        stage4 = _stage4_quality_gate(
            root, collected_jobs, policy_config_path, baseline_snapshot_path,
            diff_path, args.git_base, stage1["head_sha"],
        )
        stage6 = _stage6_history(
            history_db_path, hist_project, hist_branch, hist_scope,
            hist_base_run, hist_head_run, hist_flag,
        )
        policy_summary = {
            "schema": POLICY_SUMMARY_SCHEMA,
            "layout": {
                "layout_kind": discovery["layout_kind"],
                "languages": discovery["languages"],
                "selected_config": discovery["selected_config"],
                "config_selection": discovery["config_selection"],
            },
            "pr_review_contract": {
                "related_contract": "examples/local-pr-review/README.md",
                "pr_publishing": "none_local_receipt_only",
            },
            "stages": {
                "git_identity": stage1,
                "report_collection": stage2,
                "multi_job_aggregation": stage3,
                "quality_gate": stage4,
                "historical_comparison": stage6,
            },
        }
        # Redact any accidental host path leakage inside policy summary leaves.
        redact_roots = [("<root>", root), ("<out>", out_dir)]
        if cache_dir is not None:
            redact_roots.append(("<cache>", cache_dir))

        def _redact_obj(val: Any) -> Any:
            if isinstance(val, str):
                return redact_path(val, redact_roots)
            if isinstance(val, list):
                return [_redact_obj(x) for x in val]
            if isinstance(val, dict):
                return {k: _redact_obj(v) for k, v in val.items()}
            return val

        policy_summary = _redact_obj(policy_summary)
        policy_summary_bytes = _pretty_json(policy_summary)
        summary_md_bytes = _render_summary_markdown(policy_summary).encode("utf-8")
        entry_digest = None
        if cache_dir is not None:
            entry_digest = _write_cache_entry(
                cache_dir, cache_key, fingerprint, policy_summary_bytes, summary_md_bytes,
            )

    provenance = {
        "schema": PROVENANCE_SCHEMA,
        "cache_status": cache_status,
        "cache_key": cache_key,
        "cached_entry_sha256": entry_digest,
        "reused_from_cache": cache_status == "hit",
        "invalidation_reasons": invalidation_reasons,
        "tests_executed_in_this_invocation": False,
        "warning": sanitize_text(cache_warning) if cache_warning else None,
        "policy_summary_sha256": _sha256_bytes(policy_summary_bytes),
        "summary_md_sha256": _sha256_bytes(summary_md_bytes),
    }

    receipt = {
        "schema": WORKFLOW_SCHEMA,
        "layout": policy_summary["layout"],
        "cache": provenance,
        "pr_review_contract": policy_summary["pr_review_contract"],
        "policy_summary_sha256": provenance["policy_summary_sha256"],
        "summary_md_sha256": provenance["summary_md_sha256"],
        "stages": {
            **policy_summary["stages"],
            "pr_summary_receipt": {
                "stage": "pr_summary_receipt",
                "summary_file": "summary.md",
                "policy_summary_file": "policy-summary.json",
                "related_contract": "examples/local-pr-review/README.md",
                "sanitization": "ansi_and_workflow_commands_escaped",
                "path_redaction": "applied",
            },
        },
        "workflow_exit": policy_summary["stages"]["quality_gate"]["workflow_exit"],
        "native_exit": policy_summary["stages"]["quality_gate"]["native_exit"],
        "coverage_gate_exit": policy_summary["stages"]["quality_gate"]["coverage_gate_exit"],
    }

    # Single-use output directory creation (atomic create).
    out_dir.mkdir(parents=False, exist_ok=False)
    (out_dir / "policy-summary.json").write_bytes(policy_summary_bytes)
    (out_dir / "summary.md").write_bytes(summary_md_bytes)
    (out_dir / "cache-provenance.json").write_bytes(_pretty_json(provenance))
    (out_dir / "receipt.json").write_bytes(_pretty_json(receipt))

    return int(receipt["workflow_exit"]), receipt


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p_disc = sub.add_parser("discover", help="Explicit source-layout and config discovery")
    p_disc.add_argument("--root", required=True, help="Explicit project root directory")
    p_disc.add_argument("--config", help="Explicit workflow config path relative to root")
    p_disc.add_argument("--artifacts-dir", action="append", default=[], help="Explicit artifact dir relative to root")
    p_disc.add_argument("--json", action="store_true", help="Emit JSON output")

    p_run = sub.add_parser("run", help="Run the 6-stage provider-independent workflow")
    p_run.add_argument("--root", required=True, help="Explicit project root directory")
    p_run.add_argument("--out-dir", required=True, help="New single-use output directory (refuses overwrite)")
    p_run.add_argument("--config", help="Explicit workflow config path relative to root")
    p_run.add_argument("--policy-config", help="Optional coverwhy.json path relative to root")
    p_run.add_argument("--artifacts-dir", action="append", default=[], help="Explicit artifact dir relative to root")
    p_run.add_argument("--jobs-manifest", help="Optional runtime job status/exit manifest JSON")
    p_run.add_argument("--cache-dir", help="Optional content-addressed local cache directory")
    p_run.add_argument("--base-sha", help="Explicit base commit SHA (40 or 64 hex chars)")
    p_run.add_argument("--head-sha", help="Explicit head commit SHA (40 or 64 hex chars)")
    p_run.add_argument("--baseline-report", action="append", default=[], help="Optional baseline report path relative to root")
    p_run.add_argument("--baseline-snapshot", help="Optional baseline snapshot JSON for coverwhy_policy.py")
    p_run.add_argument("--diff", help="Optional unified diff file for coverwhy_policy.py")
    p_run.add_argument("--git-base", help="Optional git base ref for coverwhy_policy.py")
    p_run.add_argument("--selected-job-manifest", help="Optional W28 selected-job-aggregate manifest relative to root")
    p_run.add_argument("--history-db", help="Optional SQLite history DB path for Stage 6 endpoint compare")
    p_run.add_argument("--history-project")
    p_run.add_argument("--history-branch")
    p_run.add_argument("--history-scope")
    p_run.add_argument("--history-base-run-id")
    p_run.add_argument("--history-head-run-id")
    p_run.add_argument("--history-flag")
    p_run.add_argument("--json", action="store_true", help="Emit JSON receipt to stdout")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "discover":
            result = discover_layout(args.root, raw_config=args.config, artifact_dirs=args.artifacts_dir)
            if args.json:
                sys.stdout.write(_pretty_json(result).decode("utf-8"))
            else:
                sys.stdout.write(
                    f"layout_kind={result['layout_kind']} "
                    f"languages={','.join(result['languages']) or 'none'} "
                    f"selected_config={result['selected_config'] or 'none'} "
                    f"selection={result['config_selection']}\n"
                )
            return 0
        exit_code, receipt = run_workflow(args)
        if args.json:
            sys.stdout.write(_pretty_json(receipt).decode("utf-8"))
        else:
            gate = receipt["stages"]["quality_gate"]
            sys.stdout.write(
                f"verdict={gate['verdict']} workflow_exit={exit_code} "
                f"native_exit={gate['native_exit']} coverage_gate_exit={gate['coverage_gate_exit']} "
                f"cache_status={receipt['cache']['cache_status']}\n"
            )
        if receipt["cache"].get("warning"):
            sys.stderr.write(f"warning: {receipt['cache']['warning']}\n")
        return exit_code
    except WorkflowError as exc:
        sys.stderr.write(f"error: {sanitize_text(str(exc))}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
