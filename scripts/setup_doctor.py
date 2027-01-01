#!/usr/bin/env python3
"""Pre-flight setup doctor and error guidance for CoverWhy (W16 integration layer).

Standalone, stdlib-only, Python 3.9+ compatible diagnostic adapter that inspects
ONLY explicitly passed paths, toolchains on PATH, read-only Git metadata, report
format/freshness/path-mapping heuristics, and CoverWhy CLI syntax.

It does NOT modify files, run project test suites, scan private home directories
or credentials, make network requests, or replace CoverWhy's saved-report parser
or policy logic (it reuses existing repo modules read-only where available).

Exit codes:
  0  No blocking setup error (advisory warnings may still be present; never a
     guarantee that tests or reports are semantically complete).
  1  Blocking setup or pre-flight failure (error finding or nonzero
     --native-exit-code).
  2  Invalid doctor CLI arguments or usage error.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import difflib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
from typing import Any, Callable, Dict, List, NoReturn, Optional, Sequence, Set, Tuple
from xml.parsers import expat

SCHEMA = "coverwhy-preflight-doctor-v1"
REPO_ROOT = Path(__file__).resolve().parent.parent
MAX_REPORT_BYTES = 32 * 1024 * 1024
MAX_CONFIG_BYTES = 128 * 1024
MAX_SOURCE_SCAN_FILES = 2000
MAX_SOURCE_SCAN_DEPTH = 6
MAX_PATH_SAMPLES = 5
TOOL_TIMEOUT_SECONDS = 5
CLI_TIMEOUT_SECONDS = 15
MTIME_GRACE_SECONDS = 1.0

TOOLCHAIN_ORDER = (
    "python",
    "pip",
    "uv",
    "pytest",
    "coverage",
    "node",
    "go",
    "javac",
    "dotnet",
    "gcc",
    "git",
    "coverwhy_cli",
)

SOURCE_EXTENSIONS = frozenset({
    ".py",
    ".pyi",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".mts",
    ".cts",
    ".jsx",
    ".tsx",
    ".go",
    ".java",
    ".kt",
    ".cs",
    ".fs",
    ".c",
    ".h",
    ".cc",
    ".cpp",
    ".hpp",
    ".rs",
    ".php",
    ".rb",
    ".dart",
})

SKIP_DIRS = frozenset({
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".venv",
    "venv",
    "dist",
    "build",
    "target",
})

WINDOWS_DEVICE_NAMES = frozenset({
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
})

# Flags that write files and must never be executed during --validate-commands.
MUTATING_CLI_FLAGS = frozenset({"--html"})

LIMITATIONS = [
    "Pre-flight checks verify setup signals only; a well-formed report does NOT prove all tests or CI shards ran.",
    "Staleness checks (mtime vs HEAD commit or source files) are heuristic inferences and can be affected by git checkout, archive extraction, caching, or clock skew.",
    "No network calls, credential reads, home-directory scans, or project test executions were performed.",
    "This doctor never modifies project files or overrides a nonzero native test exit code.",
]

_TOKEN_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"), "<REDACTED_TOKEN>"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "<REDACTED_TOKEN>"),
    (re.compile(r"\bgh[ousr]_[A-Za-z0-9]{20,}\b"), "<REDACTED_TOKEN>"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "<REDACTED_TOKEN>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"), "<REDACTED_TOKEN>"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "<REDACTED_TOKEN>"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"), "Bearer <REDACTED_TOKEN>"),
    (
        re.compile(r"(?i)\b(token|secret|password|api[_-]?key)=([^\s&\"';,]+)"),
        r"\1=<REDACTED_TOKEN>",
    ),
)
_GENERIC_HOME_POSIX = re.compile(r"(?:/home|/Users)/[^/\s'\";:]+")
_GENERIC_HOME_WIN = re.compile(r"[A-Za-z]:\\Users\\[^\\\s'\";:]+")


@dataclass(frozen=True)
class Finding:
    id: str
    severity: str  # "error" | "warning" | "info"
    basis: str  # "observed_fact" | "heuristic_inference"
    subject: str
    message: str
    remediation: str

    def to_dict(self) -> Dict[str, str]:
        return {
            "basis": self.basis,
            "id": self.id,
            "message": self.message,
            "remediation": self.remediation,
            "severity": self.severity,
            "subject": self.subject,
        }


def _ensure_repo_on_syspath() -> None:
    root_str = str(REPO_ROOT)
    if root_str not in sys.path:
        sys.path.insert(0, root_str)


def _safe_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env: Dict[str, str] = {
        "PATH": os.environ.get("PATH", ""),
        "LC_ALL": "C",
        "LANG": "C",
        "NO_COLOR": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if os.name == "nt" and "SystemRoot" in os.environ:
        env["SystemRoot"] = os.environ["SystemRoot"]
    if extra:
        env.update(extra)
    return env


def _redact_text(text: str, home_dir: Optional[str] = None) -> str:
    result = text
    candidates: List[str] = []
    if home_dir:
        cleaned = home_dir.rstrip("/\\")
        if cleaned and len(cleaned) > 1:
            candidates.append(cleaned)
            candidates.append(cleaned.replace("\\", "/"))
            candidates.append(cleaned.replace("/", "\\"))
    for cand in sorted(set(candidates), key=len, reverse=True):
        result = result.replace(cand, "<HOME>")
    result = _GENERIC_HOME_POSIX.sub("<HOME>", result)
    result = _GENERIC_HOME_WIN.sub("<HOME>", result)
    for pattern, repl in _TOKEN_PATTERNS:
        result = pattern.sub(repl, result)
    return result


def _redact_obj(obj: Any, home_dir: Optional[str]) -> Any:
    if isinstance(obj, str):
        return _redact_text(obj, home_dir)
    if isinstance(obj, list):
        return [_redact_obj(item, home_dir) for item in obj]
    if isinstance(obj, dict):
        return {k: _redact_obj(v, home_dir) for k, v in obj.items()}
    return obj


def _validate_raw_path(raw: str, label: str) -> Optional[Finding]:
    if not raw or not raw.strip():
        return Finding(
            id=f"malformed_path_{label}",
            severity="error",
            basis="observed_fact",
            subject="path",
            message=f"Explicit --{label} path is empty or whitespace-only.",
            remediation=f"Pass a valid path to --{label}.",
        )
    if "\x00" in raw:
        return Finding(
            id=f"null_byte_path_{label}",
            severity="error",
            basis="observed_fact",
            subject="path",
            message=f"Explicit --{label} path contains a NUL byte.",
            remediation="Remove control/NUL characters from the path argument.",
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return Finding(
            id=f"control_char_path_{label}",
            severity="error",
            basis="observed_fact",
            subject="path",
            message=f"Explicit --{label} path contains control characters.",
            remediation="Remove control characters from the path argument.",
        )
    if raw.startswith(("\\\\?\\", "\\\\.\\")) or (raw.startswith("\\\\") and not raw.startswith("\\/")):
        return Finding(
            id=f"unsafe_device_path_{label}",
            severity="error",
            basis="observed_fact",
            subject="path",
            message=f"Explicit --{label} uses a Windows device or UNC namespace path.",
            remediation="Pass a normal local file or directory path.",
        )
    parts = re.split(r"[\\/]+", raw)
    if ".." in parts:
        return Finding(
            id=f"traversal_path_{label}",
            severity="error",
            basis="observed_fact",
            subject="path",
            message=f"Explicit --{label} path contains parent-directory traversal ('..').",
            remediation="Pass a canonical path without '..' segments.",
        )
    # Reject alternate data streams like file.xml:stream (ignoring drive letter C:).
    tail = raw[2:] if len(raw) >= 2 and raw[0].isalpha() and raw[1] == ":" else raw
    if ":" in tail:
        return Finding(
            id=f"unsafe_stream_path_{label}",
            severity="error",
            basis="observed_fact",
            subject="path",
            message=f"Explicit --{label} path contains an unexpected ':' (alternate data stream or URI).",
            remediation="Pass a local filesystem path rather than a URI or stream syntax.",
        )
    for part in parts:
        stem = part.split(".", 1)[0].upper()
        if stem in WINDOWS_DEVICE_NAMES and part:
            return Finding(
                id=f"reserved_device_name_{label}",
                severity="error",
                basis="observed_fact",
                subject="path",
                message=f"Explicit --{label} path contains reserved Windows device name '{part}'.",
                remediation="Rename the file or directory to a portable non-reserved name.",
            )
    return None


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve(strict=False).relative_to(parent.resolve(strict=False))
        return True
    except ValueError:
        return False


def _check_path_against_project(
    path: Path,
    label: str,
    project_root: Optional[Path],
) -> List[Finding]:
    findings: List[Finding] = []
    if project_root is None or not project_root.exists():
        return findings
    # Check if the path itself or any existing parent inside raw path is a symlink escaping project.
    is_sym = False
    try:
        is_sym = path.is_symlink()
    except OSError:
        is_sym = False
    if is_sym:
        try:
            resolved = path.resolve(strict=False)
        except OSError:
            resolved = path
        if not _is_within(resolved, project_root):
            findings.append(Finding(
                id=f"symlink_outside_project_{label}",
                severity="error",
                basis="observed_fact",
                subject="path",
                message=f"Explicit --{label} is a symlink resolving outside --project root.",
                remediation="Point --{0} to a regular file inside the project or pass the intended --project root.".format(label),
            ))
            return findings
    try:
        abs_path = Path(os.path.abspath(str(path)))
        abs_root = Path(os.path.abspath(str(project_root)))
        resolved_path = path.resolve(strict=False)
        resolved_root = project_root.resolve(strict=False)
    except OSError:
        return findings
    if not _is_within(resolved_path, resolved_root):
        if _is_within(abs_path, abs_root):
            findings.append(Finding(
                id=f"symlink_outside_project_{label}",
                severity="error",
                basis="observed_fact",
                subject="path",
                message=f"Explicit --{label} traverses a symlink escaping --project root.",
                remediation="Use a regular path stored inside --project rather than a symlink escaping it.",
            ))
        else:
            findings.append(Finding(
                id=f"report_outside_project_{label}",
                severity="warning",
                basis="observed_fact",
                subject="path",
                message=f"Explicit --{label} path is outside the --project root (possible wrong checkout or external artifact dir).",
                remediation="Confirm this report belongs to the selected checkout, or pass the matching --project directory.",
            ))
    return findings


def _run_probe(cmd: Sequence[str], timeout: int = TOOL_TIMEOUT_SECONDS) -> Tuple[Optional[int], str, str, Optional[str]]:
    """Run a read-only subprocess with safe env and timeout."""
    try:
        proc = subprocess.run(
            list(cmd),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_safe_env(),
            timeout=timeout,
            shell=False,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr, None
    except subprocess.TimeoutExpired:
        return None, "", "", "timeout"
    except FileNotFoundError:
        return None, "", "", "not_found"
    except OSError as exc:
        return None, "", "", f"os_error:{exc.errno}"


def _first_version_line(stdout: str, stderr: str) -> str:
    for stream in (stdout, stderr):
        for line in stream.splitlines():
            stripped = line.strip()
            if stripped:
                return stripped[:120]
    return ""


def _detect_single_tool(
    name: str,
    binary_names: Sequence[str],
    version_args: Sequence[str],
) -> Dict[str, Any]:
    found: Optional[str] = None
    for candidate in binary_names:
        path = shutil.which(candidate)
        if path:
            found = path
            break
    if not found:
        return {
            "available": False,
            "executable": None,
            "on_path": False,
            "version": None,
        }
    rc, out, err, run_err = _run_probe([found, *version_args])
    ver = _first_version_line(out, err) if run_err is None else None
    return {
        "available": run_err is None and rc == 0,
        "executable": found,
        "on_path": True,
        "probe_error": run_err,
        "version": ver or None,
    }


def _detect_coverwhy_cli(explicit_cli: Optional[str]) -> Tuple[Dict[str, Any], Optional[Path], List[Finding]]:
    findings: List[Finding] = []
    if explicit_cli is not None:
        raw_err = _validate_raw_path(explicit_cli, "cli")
        if raw_err:
            findings.append(raw_err)
            return {
                "available": False,
                "executable": None,
                "kind": "invalid",
                "on_path": False,
                "version": None,
            }, None, findings
        cli_path = Path(explicit_cli)
        if not cli_path.exists():
            which_hit = shutil.which(explicit_cli)
            if which_hit:
                cli_path = Path(which_hit)
            else:
                findings.append(Finding(
                    id="missing_coverwhy_cli",
                    severity="error",
                    basis="observed_fact",
                    subject="cli",
                    message=f"Selected CoverWhy CLI '{explicit_cli}' was not found.",
                    remediation="Pass an existing coverwhy executable or path to coverwhy.py.",
                ))
                return {
                    "available": False,
                    "executable": explicit_cli,
                    "kind": "missing",
                    "on_path": False,
                    "version": None,
                }, None, findings
        if cli_path.is_dir():
            findings.append(Finding(
                id="invalid_coverwhy_cli_dir",
                severity="error",
                basis="observed_fact",
                subject="cli",
                message=f"Selected CoverWhy CLI '{explicit_cli}' is a directory, not an executable or script.",
                remediation="Point --cli to the coverwhy executable or coverwhy.py script.",
            ))
            return {
                "available": False,
                "executable": str(cli_path),
                "kind": "directory",
                "on_path": False,
                "version": None,
            }, None, findings
        kind = "coverwhy-script" if cli_path.suffix == ".py" else "coverwhy-binary"
        cmd = [sys.executable, "-B", str(cli_path), "--version"] if kind == "coverwhy-script" else [str(cli_path), "--version"]
        rc, out, err, run_err = _run_probe(cmd)
        ver = _first_version_line(out, err) if run_err is None else None
        avail = run_err is None and rc == 0
        if not avail:
            findings.append(Finding(
                id="coverwhy_cli_unrunnable",
                severity="error",
                basis="observed_fact",
                subject="cli",
                message=f"Selected CoverWhy CLI failed --version probe (error={run_err or f'exit {rc}'}).",
                remediation="Ensure the file is executable or a valid CoverWhy script runnable with the active Python.",
            ))
        return {
            "available": avail,
            "executable": str(cli_path),
            "kind": kind,
            "on_path": False,
            "probe_error": run_err,
            "version": ver or None,
        }, cli_path, findings

    on_path = shutil.which("coverwhy")
    if on_path:
        rc, out, err, run_err = _run_probe([on_path, "--version"])
        ver = _first_version_line(out, err) if run_err is None else None
        return {
            "available": run_err is None and rc == 0,
            "executable": on_path,
            "kind": "coverwhy-binary",
            "on_path": True,
            "probe_error": run_err,
            "version": ver or None,
        }, Path(on_path), findings

    repo_script = REPO_ROOT / "coverwhy.py"
    if repo_script.is_file():
        rc, out, err, run_err = _run_probe([sys.executable, "-B", str(repo_script), "--version"])
        ver = _first_version_line(out, err) if run_err is None else None
        return {
            "available": run_err is None and rc == 0,
            "executable": str(repo_script),
            "kind": "coverwhy-script",
            "on_path": False,
            "probe_error": run_err,
            "version": ver or None,
        }, repo_script, findings

    return {
        "available": False,
        "executable": None,
        "kind": "missing",
        "on_path": False,
        "version": None,
    }, None, findings


def detect_toolchains(explicit_cli: Optional[str]) -> Tuple[Dict[str, Dict[str, Any]], Optional[Path], List[Finding]]:
    specs: Tuple[Tuple[str, Sequence[str], Sequence[str]], ...] = (
        ("python", ("python3", "python"), ("--version",)),
        ("pip", ("pip3", "pip"), ("--version",)),
        ("uv", ("uv",), ("--version",)),
        ("pytest", ("pytest",), ("--version",)),
        ("coverage", ("coverage", "coverage3"), ("--version",)),
        ("node", ("node",), ("--version",)),
        ("go", ("go",), ("version",)),
        ("javac", ("javac",), ("-version",)),
        ("dotnet", ("dotnet",), ("--version",)),
        ("gcc", ("gcc",), ("--version",)),
        ("git", ("git",), ("--version",)),
    )
    tools: Dict[str, Dict[str, Any]] = {}
    for name, bins, vargs in specs:
        tools[name] = _detect_single_tool(name, bins, vargs)
    cli_info, cli_path, cli_findings = _detect_coverwhy_cli(explicit_cli)
    tools["coverwhy_cli"] = cli_info
    return tools, cli_path, cli_findings


def inspect_git(project_root: Optional[Path], git_available: bool) -> Tuple[Dict[str, Any], List[Finding]]:
    info: Dict[str, Any] = {
        "available": git_available,
        "branch": None,
        "cwd_matches_git_root": None,
        "dirty": None,
        "dirty_count": None,
        "git_root": None,
        "head_commit_timestamp": None,
        "head_sha": None,
        "in_repo": False,
        "project_matches_git_root": None,
        "shallow": None,
    }
    findings: List[Finding] = []
    if not git_available or project_root is None or not project_root.is_dir():
        return info, findings

    rc, out, _, err = _run_probe(["git", "-C", str(project_root), "rev-parse", "--show-toplevel"])
    if err is not None or rc != 0 or not out.strip():
        return info, findings

    git_root_str = out.strip()
    git_root = Path(git_root_str)
    info["in_repo"] = True
    info["git_root"] = git_root_str

    try:
        proj_res = project_root.resolve(strict=False)
        git_res = git_root.resolve(strict=False)
        cwd_res = Path.cwd().resolve(strict=False)
        info["project_matches_git_root"] = proj_res == git_res
        info["cwd_matches_git_root"] = cwd_res == git_res
    except OSError:
        pass

    if info["project_matches_git_root"] is False:
        findings.append(Finding(
            id="project_not_git_root",
            severity="warning",
            basis="observed_fact",
            subject="git",
            message="Selected --project directory is inside a Git repository but is not the Git root.",
            remediation="Pass the Git root as --project (or be explicit with --base-report-root/--head-report-root for subdirectory runs).",
        ))
    if info["cwd_matches_git_root"] is False:
        findings.append(Finding(
            id="cwd_not_git_root",
            severity="info",
            basis="observed_fact",
            subject="git",
            message="Current working directory differs from the target project's Git root.",
            remediation="Use explicit paths or run CoverWhy from the target repository root.",
        ))

    rc, out, _, err = _run_probe(["git", "-C", str(project_root), "rev-parse", "--abbrev-ref", "HEAD"])
    if err is None and rc == 0 and out.strip():
        info["branch"] = out.strip()

    rc, out, _, err = _run_probe(["git", "-C", str(project_root), "rev-parse", "HEAD"])
    if err is None and rc == 0 and out.strip():
        info["head_sha"] = out.strip()

    rc, out, _, err = _run_probe(["git", "-C", str(project_root), "log", "-1", "--format=%ct", "HEAD"])
    if err is None and rc == 0 and out.strip().isdigit():
        info["head_commit_timestamp"] = int(out.strip())

    rc, out, _, err = _run_probe(["git", "-C", str(project_root), "status", "--porcelain"])
    if err is None and rc == 0:
        lines = [line for line in out.splitlines() if line.strip()]
        info["dirty"] = bool(lines)
        info["dirty_count"] = len(lines)

    rc, out, _, err = _run_probe(["git", "-C", str(project_root), "rev-parse", "--is-shallow-repository"])
    if err is None and rc == 0:
        val = out.strip().lower()
        if val in ("true", "false"):
            info["shallow"] = val == "true"
            if info["shallow"]:
                findings.append(Finding(
                    id="shallow_git_clone",
                    severity="warning",
                    basis="observed_fact",
                    subject="git",
                    message="Repository is a shallow Git clone; merge-base and history comparisons may fail.",
                    remediation="Fetch sufficient history (e.g., git fetch --unshallow) before running Git merge-base comparisons.",
                ))
    return info, findings


def _read_bounded_bytes(path: Path, max_bytes: int) -> Tuple[Optional[bytes], Optional[str]]:
    try:
        st = path.stat()
    except OSError as exc:
        return None, f"stat_failed:{exc.errno}"
    if st.st_size > max_bytes:
        return None, f"too_large:{st.st_size}"
    try:
        with path.open("rb") as fh:
            data = fh.read(max_bytes + 1)
    except OSError as exc:
        return None, f"read_failed:{exc.errno}"
    if len(data) > max_bytes:
        return None, f"too_large:>{max_bytes}"
    return data, None


def _is_v8_raw_json(obj: Any) -> bool:
    if not isinstance(obj, dict) or not isinstance(obj.get("result"), list) or not obj["result"]:
        return False
    first = obj["result"][0]
    return (
        isinstance(first, dict)
        and "scriptId" in first
        and "functions" in first
        and isinstance(first.get("functions"), list)
    )


def _is_istanbul_summary_json(obj: Any) -> bool:
    if not isinstance(obj, dict) or not isinstance(obj.get("total"), dict):
        return False
    total = obj["total"]
    line_stats = total.get("lines")
    if not isinstance(line_stats, dict):
        return False
    return {"total", "covered", "pct"}.issubset(line_stats.keys())


def _is_jacoco_xml(text: str) -> bool:
    head = text[:8192]
    if "JACOCO" in head.upper() and "<report" in head:
        return True
    if re.search(r"<report\b[^>]*>", head) and ("<package " in head or "<counter " in head or "<sourcefile " in head):
        return True
    return False


def _is_clover_xml(text: str) -> bool:
    head = text[:8192]
    return bool(re.search(r"<coverage\b[^>]*>", head) and "<project " in head and "<metrics " in head)


def _is_opencover_xml(text: str) -> bool:
    head = text[:4096]
    return bool(re.search(r"<CoverageSession\b", head))


def _is_html_doc(text: str) -> bool:
    head = text.lstrip("\ufeff \t\r\n")[:1024].lower()
    return head.startswith(("<!doctype html", "<html"))


def _classify_unsupported(path: Path, data: bytes, label: str) -> Finding:
    _ensure_repo_on_syspath()
    if not data:
        return Finding(
            id=f"empty_report_{label}",
            severity="error",
            basis="observed_fact",
            subject="report",
            message=f"Selected --{label} report file is empty (0 bytes).",
            remediation="Re-run the test producer so it finishes writing a non-empty coverage or JUnit report.",
        )

    if data.startswith(b"SQLite format 3\x00"):
        return Finding(
            id=f"unsupported_coverage_sqlite_{label}",
            severity="error",
            basis="observed_fact",
            subject="report",
            message=f"Selected --{label} appears to be a binary coverage.py SQLite database (.coverage), not an exported report.",
            remediation="Export JSON or XML first with `coverage json` (or `coverage xml`) and pass that exported file.",
        )

    # Try NuGet helper from repo first for matching XML/JSON manifests.
    try:
        import coverwhy
        nuget_kind = coverwhy._nuget_input_kind(str(path), data)
        if nuget_kind is not None:
            return Finding(
                id=f"unsupported_nuget_input_{label}",
                severity="error",
                basis="observed_fact",
                subject="report",
                message=f"Selected --{label} looks like {nuget_kind}, not a coverage or JUnit report.",
                remediation=coverwhy._nuget_package_guidance(nuget_kind),
            )
    except Exception:
        pass

    # Detect binary garbage (NUL bytes in non-UTF-16 data or invalid UTF-8).
    is_utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    if not is_utf16 and b"\x00" in data[:4096]:
        return Finding(
            id=f"binary_garbage_{label}",
            severity="error",
            basis="observed_fact",
            subject="report",
            message=f"Selected --{label} contains binary data that is not a supported coverage or JUnit report format.",
            remediation="Pass a text report exported as Go coverprofile, coverage.py JSON, LCOV, Cobertura XML, or JUnit XML.",
        )

    encoding = "utf-16" if is_utf16 else "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        return Finding(
            id=f"binary_or_invalid_encoding_{label}",
            severity="error",
            basis="observed_fact",
            subject="report",
            message=f"Selected --{label} is not valid UTF-8/UTF-16 text.",
            remediation="Re-export the report as UTF-8 text in a supported format.",
        )

    stripped = text.lstrip()
    if stripped.startswith("{"):
        try:
            obj = json.loads(text)
        except ValueError:
            return Finding(
                id=f"malformed_json_{label}",
                severity="error",
                basis="observed_fact",
                subject="report",
                message=f"Selected --{label} starts like JSON but could not be parsed as valid JSON.",
                remediation="Check whether the producer stopped early or wrote truncated JSON, then regenerate the report.",
            )
        if _is_v8_raw_json(obj):
            return Finding(
                id=f"unsupported_v8_json_{label}",
                severity="error",
                basis="observed_fact",
                subject="report",
                message=f"Selected --{label} looks like raw V8 JSON coverage, which CoverWhy does not parse directly.",
                remediation="Export LCOV format (for example via c8/Vitest/Jest lcov reporter) and pass lcov.info.",
            )
        if _is_istanbul_summary_json(obj):
            return Finding(
                id=f"unsupported_istanbul_summary_{label}",
                severity="error",
                basis="observed_fact",
                subject="report",
                message=f"Selected --{label} looks like an Istanbul summary-only JSON file (missing per-line records).",
                remediation="Export full LCOV (`lcov.info`) or Cobertura XML instead of coverage-summary.json.",
            )
        try:
            import coverwhy
            hint = coverwhy._unsupported_coverage_json_hint(obj)
            if hint:
                return Finding(
                    id=f"unsupported_json_producer_{label}",
                    severity="error",
                    basis="observed_fact",
                    subject="report",
                    message=f"Selected --{label}: {hint}.",
                    remediation="Re-export using a supported CoverWhy format (coverage.py JSON, LCOV, Cobertura XML, or Go coverprofile).",
                )
        except Exception:
            pass
        return Finding(
            id=f"unrecognized_json_format_{label}",
            severity="error",
            basis="observed_fact",
            subject="report",
            message=f"Selected --{label} is valid JSON but does not match supported coverage.py JSON format.",
            remediation="Export coverage.py JSON (`coverage json`) or another supported format.",
        )

    if stripped.startswith("<"):
        if _is_html_doc(text):
            return Finding(
                id=f"wrong_format_html_{label}",
                severity="error",
                basis="observed_fact",
                subject="report",
                message=f"Selected --{label} is an HTML document, not a machine-readable coverage or JUnit report.",
                remediation="Pass the raw XML/JSON/LCOV/coverprofile report rather than an HTML coverage page.",
            )
        if _is_jacoco_xml(text):
            return Finding(
                id=f"jacoco_requires_diff_{label}",
                severity="error",
                basis="observed_fact",
                subject="report",
                message=f"Selected --{label} looks like JaCoCo XML; CoverWhy supports JaCoCo only in explicit --diff mode.",
                remediation="Invoke CoverWhy with `--format jacoco --diff PATCH --source-root DIR`, or export Cobertura/LCOV for baseline comparisons.",
            )
        if _is_clover_xml(text):
            return Finding(
                id=f"clover_requires_diff_{label}",
                severity="error",
                basis="observed_fact",
                subject="report",
                message=f"Selected --{label} looks like OpenClover/Clover XML; CoverWhy supports Clover only in explicit --diff mode.",
                remediation="Invoke CoverWhy with `--format clover --diff PATCH --source-root DIR`, or export Cobertura/LCOV.",
            )
        if _is_opencover_xml(text):
            return Finding(
                id=f"unsupported_opencover_xml_{label}",
                severity="error",
                basis="observed_fact",
                subject="report",
                message=f"Selected --{label} looks like OpenCover XML, which is not supported directly.",
                remediation="Export Cobertura XML or LCOV instead.",
            )
        try:
            expat.ParserCreate().Parse(data, True)
        except expat.ExpatError:
            return Finding(
                id=f"malformed_xml_{label}",
                severity="error",
                basis="observed_fact",
                subject="report",
                message=f"Selected --{label} starts like XML but is malformed or truncated.",
                remediation="Check whether the test runner exited early before finishing the XML report.",
            )
        return Finding(
            id=f"unrecognized_xml_format_{label}",
            severity="error",
            basis="observed_fact",
            subject="report",
            message=f"Selected --{label} is valid XML but not a recognized Cobertura or JUnit report.",
            remediation="Export Cobertura XML for coverage or JUnit XML for test results.",
        )

    return Finding(
        id=f"wrong_report_format_{label}",
        severity="error",
        basis="observed_fact",
        subject="report",
        message=f"Selected --{label} is not a recognized Go coverprofile, coverage.py JSON, LCOV, Cobertura XML, or JUnit XML report.",
        remediation="Verify the producer command and pass a supported saved report file.",
    )


def _check_extension_mismatch(path: Path, fmt: str, label: str) -> Optional[Finding]:
    ext = path.suffix.lower()
    expected: Dict[str, Set[str]] = {
        "coverage-py": {".json"},
        "cobertura": {".xml"},
        "junit": {".xml"},
        "lcov": {".info", ".lcov", ".dat", ".txt", ""},
        "go": {".out", ".coverprofile", ".cov", ".txt", ""},
    }
    allowed = expected.get(fmt)
    if allowed is None or ext in allowed:
        return None
    return Finding(
        id=f"misnamed_extension_{label}",
        severity="warning",
        basis="observed_fact",
        subject="report",
        message=f"Selected --{label} has extension '{ext}' even though its content parses as '{fmt}'.",
        remediation="Rename the file to match its actual format so tools and teammates are not misled.",
    )


def _extract_coverage_paths(data: bytes, fmt: str) -> List[str]:
    """Read-only reuse of existing CoverWhy parsers to obtain reported file keys."""
    _ensure_repo_on_syspath()
    try:
        if fmt == "cobertura":
            import cobertura
            profile = cobertura.parse_cobertura(data)
            return sorted(profile.files.keys())
        if fmt in ("go", "coverage-py", "lcov"):
            import coverwhy
            text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
            profile = coverwhy.parse_profile(text, fmt=fmt)
            return sorted(profile.files.keys())
    except Exception:
        return []
    return []


def inspect_report(
    raw_path: Optional[str],
    label: str,
    project_root: Optional[Path],
    *,
    optional: bool = False,
) -> Tuple[Dict[str, Any], List[str], List[Finding]]:
    findings: List[Finding] = []
    if raw_path is None:
        if optional and label == "junit":
            findings.append(Finding(
                id="junit_optional_omitted",
                severity="info",
                basis="observed_fact",
                subject="junit",
                message="JUnit XML was not supplied (--junit is optional; coverage-only checks still work).",
                remediation="Pass --junit PATH if you want test outcome diagnostics alongside coverage.",
            ))
            return {"present": False, "optional": True, "status": "omitted"}, [], findings
        return {"present": False, "optional": optional, "status": "not_provided"}, [], findings

    bad = _validate_raw_path(raw_path, label)
    if bad:
        findings.append(bad)
        return {"present": False, "path": raw_path, "status": "invalid_path"}, [], findings

    path = Path(raw_path)
    findings.extend(_check_path_against_project(path, label, project_root))

    if not path.exists():
        findings.append(Finding(
            id=f"missing_{label}_file",
            severity="error",
            basis="observed_fact",
            subject="junit" if label == "junit" else "report",
            message=f"Explicit --{label} file does not exist.",
            remediation=f"Generate the report or fix the path passed to --{label}.",
        ))
        return {"present": False, "path": raw_path, "status": "missing"}, [], findings

    if path.is_dir():
        findings.append(Finding(
            id=f"{label}_is_directory",
            severity="error",
            basis="observed_fact",
            subject="junit" if label == "junit" else "report",
            message=f"Explicit --{label} path is a directory; pass a single report file.",
            remediation="Select an explicit report file (for discovery over directories, use `python -B -m coverwhy_doctor DIR`).",
        ))
        return {"present": False, "path": raw_path, "status": "is_directory"}, [], findings

    try:
        st = path.stat()
        mtime = int(st.st_mtime)
        size = int(st.st_size)
    except OSError:
        mtime = None
        size = None

    data, read_err = _read_bounded_bytes(path, MAX_REPORT_BYTES)
    if read_err is not None or data is None:
        findings.append(Finding(
            id=f"unreadable_report_{label}",
            severity="error",
            basis="observed_fact",
            subject="report",
            message=f"Could not read --{label} report ({read_err}).",
            remediation="Ensure the file is readable and within the 32 MiB pre-flight limit.",
        ))
        return {"present": True, "path": raw_path, "status": "unreadable", "size": size}, [], findings

    _ensure_repo_on_syspath()
    try:
        from coverwhy_workspace import formats as ws_formats
        fmt, unit, mode = ws_formats.identify(data)
    except ValueError:
        err_finding = _classify_unsupported(path, data, label)
        findings.append(err_finding)
        return {
            "format": None,
            "mode": None,
            "mtime": mtime,
            "path": raw_path,
            "present": True,
            "size": size,
            "status": "unsupported_or_invalid",
            "unit": None,
        }, [], findings

    ext_finding = _check_extension_mismatch(path, fmt, label)
    if ext_finding:
        findings.append(ext_finding)

    if label == "junit" and fmt != "junit":
        findings.append(Finding(
            id="junit_wrong_format",
            severity="error",
            basis="observed_fact",
            subject="junit",
            message=f"Explicit --junit file parsed as '{fmt}', not 'junit'.",
            remediation="Pass a JUnit XML test report to --junit (or pass coverage reports to --base/--head).",
        ))
    if label in ("base", "head") and fmt == "junit":
        findings.append(Finding(
            id=f"{label}_is_junit_not_coverage",
            severity="warning",
            basis="observed_fact",
            subject="report",
            message=f"Explicit --{label} parsed as JUnit XML test results rather than a coverage report.",
            remediation="Use --junit for JUnit XML, or keep both --base and --head as JUnit XML for test-outcome comparison.",
        ))

    paths = _extract_coverage_paths(data, fmt) if fmt != "junit" else []
    info: Dict[str, Any] = {
        "file_count": len(paths) if fmt != "junit" else None,
        "format": fmt,
        "mode": mode or None,
        "mtime": mtime,
        "path": raw_path,
        "present": True,
        "size": size,
        "status": "readable",
        "unit": unit,
    }
    return info, paths, findings


def _newest_source_mtime(
    project_root: Path,
    exclude_paths: Set[Path],
) -> Tuple[Optional[int], int]:
    """Bounded shallow scan of source file mtimes (never reads file contents)."""
    newest: Optional[int] = None
    scanned = 0
    try:
        root_resolved = project_root.resolve(strict=False)
    except OSError:
        return None, 0
    excluded_resolved: Set[Path] = set()
    for p in exclude_paths:
        try:
            excluded_resolved.add(p.resolve(strict=False))
        except OSError:
            pass

    stack: List[Tuple[Path, int]] = [(project_root, 0)]
    while stack and scanned < MAX_SOURCE_SCAN_FILES:
        current, depth = stack.pop()
        if depth > MAX_SOURCE_SCAN_DEPTH:
            continue
        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            if scanned >= MAX_SOURCE_SCAN_FILES:
                break
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name in SKIP_DIRS:
                        continue
                    stack.append((Path(entry.path), depth + 1))
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue
            except OSError:
                continue
            ep = Path(entry.path)
            if ep.suffix.lower() not in SOURCE_EXTENSIONS:
                continue
            try:
                ep_res = ep.resolve(strict=False)
                if not _is_within(ep_res, root_resolved) or ep_res in excluded_resolved:
                    continue
                mtime = int(entry.stat(follow_symlinks=False).st_mtime)
            except OSError:
                continue
            scanned += 1
            if newest is None or mtime > newest:
                newest = mtime
    return newest, scanned


def check_freshness(
    reports: Dict[str, Dict[str, Any]],
    git_info: Dict[str, Any],
    project_root: Optional[Path],
    report_paths: Sequence[Path],
) -> List[Finding]:
    findings: List[Finding] = []
    head_ts = git_info.get("head_commit_timestamp")
    newest_src: Optional[int] = None
    if project_root is not None and project_root.is_dir():
        newest_src, _ = _newest_source_mtime(project_root, set(report_paths))

    for label in ("head", "base", "junit"):
        info = reports.get(label) or {}
        if not info.get("present") or info.get("status") != "readable":
            continue
        mtime = info.get("mtime")
        if not isinstance(mtime, int):
            continue
        # HEAD freshness check applies primarily to candidate/head & junit reports.
        if label in ("head", "junit") and isinstance(head_ts, int):
            if mtime < head_ts - MTIME_GRACE_SECONDS:
                findings.append(Finding(
                    id=f"stale_report_vs_head_{label}",
                    severity="warning",
                    basis="heuristic_inference",
                    subject="freshness",
                    message=(
                        f"Report --{label} mtime ({mtime}) is older than Git HEAD commit timestamp ({head_ts}); "
                        "it may be stale."
                    ),
                    remediation="Regenerate the report from HEAD (note: git checkout or cache restore can shift mtimes).",
                ))
        if label in ("head", "junit") and isinstance(newest_src, int):
            if mtime < newest_src - MTIME_GRACE_SECONDS:
                findings.append(Finding(
                    id=f"stale_report_vs_source_{label}",
                    severity="warning",
                    basis="heuristic_inference",
                    subject="freshness",
                    message=(
                        f"Report --{label} mtime ({mtime}) is older than the newest scanned source file ({newest_src}); "
                        "it may predate local edits."
                    ),
                    remediation="Re-run your tests and regenerate the report after source changes.",
                ))
    return findings


def _norm_sep(p: str) -> str:
    return p.replace("\\", "/")


def _common_dir_prefix(paths: Sequence[str]) -> Optional[str]:
    normed = [_norm_sep(p) for p in paths if "/" in _norm_sep(p)]
    if not normed:
        return None
    split_parts = [PurePosixPath(p).parts[:-1] for p in normed]
    if not split_parts or any(not parts for parts in split_parts):
        return None
    common = list(split_parts[0])
    for parts in split_parts[1:]:
        i = 0
        while i < len(common) and i < len(parts) and common[i] == parts[i]:
            i += 1
        common = common[:i]
        if not common:
            return None
    prefix = str(PurePosixPath(*common))
    return prefix if prefix not in ("", ".") else None


def _prefix_match_count(paths: Sequence[str], prefix: str) -> int:
    norm_prefix = _norm_sep(prefix).rstrip("/")
    if not norm_prefix:
        return len(paths)
    with_slash = norm_prefix + "/"
    count = 0
    for p in paths:
        np = _norm_sep(p)
        if np == norm_prefix or np.startswith(with_slash):
            count += 1
    return count


def _collect_project_relpaths(project_root: Optional[Path]) -> Set[str]:
    if project_root is None or not project_root.is_dir():
        return set()
    rels: Set[str] = set()
    stack: List[Tuple[Path, int]] = [(project_root, 0)]
    while stack and len(rels) < MAX_SOURCE_SCAN_FILES:
        current, depth = stack.pop()
        if depth > MAX_SOURCE_SCAN_DEPTH:
            continue
        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            if len(rels) >= MAX_SOURCE_SCAN_FILES:
                break
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in SKIP_DIRS:
                        stack.append((Path(entry.path), depth + 1))
                    continue
                if entry.is_file(follow_symlinks=False):
                    rel = Path(entry.path).relative_to(project_root).as_posix()
                    rels.add(rel)
            except (OSError, ValueError):
                continue
    return rels


def diagnose_path_mapping(
    base_paths: Sequence[str],
    head_paths: Sequence[str],
    project_root: Optional[Path],
    base_report_root: Optional[str],
    head_report_root: Optional[str],
) -> Tuple[Dict[str, Any], List[Finding]]:
    findings: List[Finding] = []
    base_set = set(base_paths)
    head_set = set(head_paths)
    all_paths = list(base_paths) + list(head_paths)

    backslashes = sorted({p for p in all_paths if "\\" in p})
    if backslashes:
        findings.append(Finding(
            id="path_mapping_backslash",
            severity="warning",
            basis="observed_fact",
            subject="mapping",
            message=f"Found {len(backslashes)} report path(s) using Windows backslashes (e.g. '{backslashes[0]}').",
            remediation="Pass `--normalize-separators` when comparing reports produced on Windows and POSIX.",
        ))

    overlap = sorted(base_set & head_set)
    # Case-only mismatch between base and head (relevant on case-sensitive FS like Linux).
    case_mismatches: List[str] = []
    if base_paths and head_paths:
        head_by_lower: Dict[str, List[str]] = {}
        for hp in head_paths:
            key = _norm_sep(hp).lower()
            head_by_lower.setdefault(key, []).append(hp)
        for bp in base_paths:
            if bp in head_set:
                continue
            key = _norm_sep(bp).lower()
            for hp in head_by_lower.get(key, ()):
                if _norm_sep(bp) != _norm_sep(hp):
                    case_mismatches.append(f"{bp} <-> {hp}")
        case_mismatches = sorted(set(case_mismatches))

    # Also check head report paths against project files for case-only mismatches on Linux.
    project_rels = _collect_project_relpaths(project_root) if (base_paths or head_paths) else set()
    if project_rels and not case_mismatches:
        proj_by_lower: Dict[str, str] = {r.lower(): r for r in project_rels}
        for hp in head_paths:
            nhp = _norm_sep(hp).lstrip("./")
            actual = proj_by_lower.get(nhp.lower())
            if actual and actual != nhp:
                case_mismatches.append(f"{nhp} <-> {actual}")
        case_mismatches = sorted(set(case_mismatches))

    if case_mismatches:
        findings.append(Finding(
            id="path_mapping_case_mismatch",
            severity="warning",
            basis="observed_fact",
            subject="mapping",
            message=(
                f"Found {len(case_mismatches)} case-only path mismatch(es) "
                f"(e.g. '{case_mismatches[0]}')."
            ),
            remediation="Ensure report paths match the repository's exact casing on case-sensitive filesystems.",
        ))

    base_prefix_matches: Optional[int] = None
    head_prefix_matches: Optional[int] = None
    if base_report_root is not None and base_paths:
        base_prefix_matches = _prefix_match_count(base_paths, base_report_root)
        if base_prefix_matches == 0:
            findings.append(Finding(
                id="bad_base_report_root",
                severity="error",
                basis="observed_fact",
                subject="mapping",
                message=f"Supplied --base-report-root '{base_report_root}' matches 0 paths in the baseline report.",
                remediation="Update --base-report-root to match the actual path prefix inside the baseline report.",
            ))
    if head_report_root is not None and head_paths:
        head_prefix_matches = _prefix_match_count(head_paths, head_report_root)
        if head_prefix_matches == 0:
            findings.append(Finding(
                id="bad_head_report_root",
                severity="error",
                basis="observed_fact",
                subject="mapping",
                message=f"Supplied --head-report-root '{head_report_root}' matches 0 paths in the candidate report.",
                remediation="Update --head-report-root to match the actual path prefix inside the candidate report.",
            ))

    base_prefix = _common_dir_prefix(base_paths) if base_paths else None
    head_prefix = _common_dir_prefix(head_paths) if head_paths else None
    prefix_hint: Optional[str] = None
    if base_paths and head_paths and not overlap:
        findings.append(Finding(
            id="zero_path_overlap",
            severity="warning",
            basis="observed_fact",
            subject="mapping",
            message="Baseline and candidate reports share 0 exact file paths.",
            remediation="Check source roots, `--normalize-separators`, `--base-report-root`, and `--head-report-root`.",
        ))
        if base_prefix != head_prefix and (base_prefix or head_prefix):
            prefix_hint = f"base prefix='{base_prefix or ''}', head prefix='{head_prefix or ''}'"
            findings.append(Finding(
                id="path_mapping_prefix_mismatch",
                severity="warning",
                basis="heuristic_inference",
                subject="mapping",
                message=(
                    f"Common directory prefixes differ between baseline ('{base_prefix or ''}') "
                    f"and candidate ('{head_prefix or ''}')."
                ),
                remediation="Pass matching `--base-report-root` and `--head-report-root` prefixes (or align producer working directories).",
            ))
    elif project_rels and head_paths:
        # Check if head report paths appear to have a nested prefix not matching project root.
        # Test each ancestor of head_prefix (e.g. "nested/src" then "nested") so single-dir
        # reports still detect a wrapper prefix like "nested/" over "src/app.py".
        norm_head = {_norm_sep(p).lstrip("./") for p in head_paths}
        if norm_head.isdisjoint(project_rels) and head_prefix and head_prefix != ".":
            prefix_parts = PurePosixPath(head_prefix).parts
            for depth in range(len(prefix_parts), 0, -1):
                cand = str(PurePosixPath(*prefix_parts[:depth]))
                if cand in ("", "."):
                    continue
                hp_slash = cand.rstrip("/") + "/"
                stripped_matches = 0
                for p in head_paths:
                    np = _norm_sep(p).lstrip("./")
                    if np.startswith(hp_slash) and np[len(hp_slash):] in project_rels:
                        stripped_matches += 1
                if stripped_matches > 0:
                    prefix_hint = f"head prefix='{cand}' ({stripped_matches}/{len(head_paths)} match project after stripping)"
                    findings.append(Finding(
                        id="nested_repo_prefix_mismatch",
                        severity="warning",
                        basis="heuristic_inference",
                        subject="mapping",
                        message=(
                            f"Report paths appear prefixed with '{cand}/' relative to --project "
                            f"({stripped_matches} file(s) match after stripping)."
                        ),
                        remediation=f"Consider passing `--head-report-root {cand}` when running diff-scoped CoverWhy commands.",
                    ))
                    break

    summary: Dict[str, Any] = {
        "backslashes_count": len(backslashes),
        "backslashes_sample": backslashes[:MAX_PATH_SAMPLES],
        "base_count": len(base_paths),
        "base_prefix_matches": base_prefix_matches,
        "case_mismatches_count": len(case_mismatches),
        "case_mismatches_sample": case_mismatches[:MAX_PATH_SAMPLES],
        "head_count": len(head_paths),
        "head_prefix_matches": head_prefix_matches,
        "overlap_count": len(overlap),
        "prefix_hint": prefix_hint,
    }
    return summary, findings


def inspect_config(raw_path: Optional[str], project_root: Optional[Path]) -> Tuple[Optional[Dict[str, Any]], List[Finding]]:
    findings: List[Finding] = []
    if raw_path is None:
        return None, findings
    bad = _validate_raw_path(raw_path, "config")
    if bad:
        findings.append(bad)
        return {"path": raw_path, "status": "invalid_path"}, findings
    path = Path(raw_path)
    findings.extend(_check_path_against_project(path, "config", project_root))
    if not path.exists() or not path.is_file():
        findings.append(Finding(
            id="missing_config_file",
            severity="error",
            basis="observed_fact",
            subject="config",
            message=f"Explicit --config file '{raw_path}' does not exist or is not a regular file.",
            remediation="Fix the path passed to --config.",
        ))
        return {"path": raw_path, "status": "missing"}, findings

    data, read_err = _read_bounded_bytes(path, MAX_CONFIG_BYTES)
    if read_err is not None or data is None:
        findings.append(Finding(
            id="unreadable_config_file",
            severity="error",
            basis="observed_fact",
            subject="config",
            message=f"Could not read --config file ({read_err}).",
            remediation="Ensure the configuration file is readable and under 128 KiB.",
        ))
        return {"path": raw_path, "status": "unreadable"}, findings

    _ensure_repo_on_syspath()
    try:
        from coverwhy_workspace import preflight as ws_preflight
        rel_name = path.name
        if project_root is not None and _is_within(path, project_root):
            try:
                rel_name = path.resolve(strict=False).relative_to(project_root.resolve(strict=False)).as_posix()
            except ValueError:
                rel_name = path.name
        if ws_preflight.supported(rel_name):
            hint = ws_preflight.analyze(rel_name, data)
            return {
                "commands": hint.get("commands", []),
                "guidance": hint.get("guidance", []),
                "outputs": hint.get("outputs", []),
                "path": raw_path,
                "retention": hint.get("retention", "unknown"),
                "status": "analyzed_static",
            }, findings
    except Exception:
        pass

    if path.suffix.lower() == ".json":
        try:
            json.loads(data.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            findings.append(Finding(
                id="invalid_config_json",
                severity="error",
                basis="observed_fact",
                subject="config",
                message=f"Config file '{raw_path}' is not valid JSON.",
                remediation="Fix JSON syntax errors in the configuration file.",
            ))
            return {"path": raw_path, "status": "invalid_json"}, findings
        return {"path": raw_path, "status": "valid_json_unclassified"}, findings

    return {"path": raw_path, "status": "unrecognized_config_type"}, findings


def _cli_base_argv(cli_info: Dict[str, Any], cli_path: Optional[Path]) -> Optional[List[str]]:
    if not cli_info.get("available") or cli_path is None:
        return None
    if cli_info.get("kind") == "coverwhy-script":
        return [sys.executable, "-B", str(cli_path)]
    return [str(cli_path)]


def _extract_cli_flags(help_text: str) -> Set[str]:
    return set(re.findall(r"(?<![A-Za-z0-9-])(--[a-z][a-z0-9-]*)(?=[\s=,]|$)", help_text))


def _check_command_syntax(
    command_str: str,
    known_flags: Set[str],
    base_argv: Optional[List[str]],
    execute: bool,
) -> Tuple[Dict[str, Any], List[Finding]]:
    findings: List[Finding] = []
    record: Dict[str, Any] = {
        "command": command_str,
        "executed": False,
        "exit_code": None,
        "mode": "static",
        "status": "unknown",
    }
    try:
        tokens = shlex.split(command_str)
    except ValueError as exc:
        findings.append(Finding(
            id="malformed_command_syntax",
            severity="error",
            basis="observed_fact",
            subject="cli",
            message=f"Could not parse command string '{command_str}': {exc}.",
            remediation="Fix unmatched quotes or escaping in the CoverWhy command.",
        ))
        record["status"] = "parse_error"
        return record, findings

    if not tokens:
        findings.append(Finding(
            id="empty_command_syntax",
            severity="error",
            basis="observed_fact",
            subject="cli",
            message="Empty command supplied to --check-command.",
            remediation="Pass a CoverWhy CLI command string such as `coverwhy.py base.json head.json --json`.",
        ))
        record["status"] = "empty"
        return record, findings

    # Strip leading executable / `python coverwhy.py` prefix to inspect CoverWhy args.
    cli_args = list(tokens)
    first_name = Path(cli_args[0]).name.lower()
    if first_name.startswith("python") and len(cli_args) >= 2:
        idx = 1
        while idx < len(cli_args) and cli_args[idx] in ("-B", "-I", "-S", "-u"):
            idx += 1
        if idx < len(cli_args) and Path(cli_args[idx]).name.lower() in ("coverwhy.py", "coverwhy"):
            cli_args = cli_args[idx + 1:]
        elif idx + 1 < len(cli_args) and cli_args[idx] == "-m" and cli_args[idx + 1] == "coverwhy":
            cli_args = cli_args[idx + 2:]
    elif first_name in ("coverwhy", "coverwhy.py", "coverwhy.exe"):
        cli_args = cli_args[1:]

    long_flags = [tok.split("=", 1)[0] for tok in cli_args if tok.startswith("--") and tok != "--"]
    unknown_flags = [fl for fl in long_flags if known_flags and fl not in known_flags]
    if unknown_flags:
        bad_flag = unknown_flags[0]
        suggestion = difflib.get_close_matches(bad_flag, sorted(known_flags), n=1, cutoff=0.5)
        hint = f" Did you mean `{suggestion[0]}`?" if suggestion else ""
        findings.append(Finding(
            id="unknown_cli_flag",
            severity="error",
            basis="observed_fact",
            subject="cli",
            message=f"Unknown CoverWhy CLI flag `{bad_flag}` in command.{hint}",
            remediation="Run the CoverWhy CLI with `--help` to confirm supported flags.",
        ))

    flag_set = set(long_flags)
    if "--head-report-root" in flag_set and "--diff" not in flag_set:
        findings.append(Finding(
            id="invalid_cli_flag_combo",
            severity="error",
            basis="observed_fact",
            subject="cli",
            message="`--head-report-root` requires `--diff` in CoverWhy.",
            remediation="Add `--diff PATCH` (and `--source-root DIR` if needed) or remove `--head-report-root`.",
        ))
    if "--min-changed-coverage" in flag_set and not ({"--diff", "--git-root"} & flag_set):
        findings.append(Finding(
            id="invalid_cli_flag_combo",
            severity="error",
            basis="observed_fact",
            subject="cli",
            message="`--min-changed-coverage` requires `--diff` or `--git-root`.",
            remediation="Pass `--diff PATCH` or `--git-root DIR` alongside `--min-changed-coverage`.",
        ))
    for i, tok in enumerate(cli_args):
        fmt_val: Optional[str] = None
        if tok == "--format" and i + 1 < len(cli_args):
            fmt_val = cli_args[i + 1]
        elif tok.startswith("--format="):
            fmt_val = tok.split("=", 1)[1]
        if fmt_val in ("jacoco", "clover") and not ({"--diff", "--git-root"} & flag_set):
            findings.append(Finding(
                id="invalid_cli_format_combo",
                severity="error",
                basis="observed_fact",
                subject="cli",
                message=f"`--format {fmt_val}` requires explicit `--diff` (or `--git-root`) mode.",
                remediation="Supply `--diff PATCH --source-root DIR` or use Cobertura/LCOV.",
            ))

    has_mutating = bool(MUTATING_CLI_FLAGS & flag_set)
    if execute and base_argv is not None and not has_mutating:
        record["mode"] = "subprocess"
        record["executed"] = True
        rc, out, err, run_err = _run_probe([*base_argv, *cli_args], timeout=CLI_TIMEOUT_SECONDS)
        record["exit_code"] = rc
        if run_err is not None:
            record["status"] = f"probe_error:{run_err}"
            findings.append(Finding(
                id="cli_validation_error",
                severity="error",
                basis="observed_fact",
                subject="cli",
                message=f"CoverWhy subprocess validation failed ({run_err}).",
                remediation="Check the CLI installation and report paths.",
            ))
        elif rc == 2:
            record["status"] = "invalid_syntax_or_input"
            first_err = _first_version_line(err, out)
            if not unknown_flags:
                findings.append(Finding(
                    id="cli_subprocess_rejected",
                    severity="error",
                    basis="observed_fact",
                    subject="cli",
                    message=f"CoverWhy rejected the command with exit code 2: {first_err or 'invalid arguments or input'}.",
                    remediation="Fix the CLI flags or input report paths reported by CoverWhy.",
                ))
        elif rc in (0, 1):
            # Exit 1 from coverwhy.py means a threshold/scope gate failed, NOT bad syntax.
            record["status"] = "ok" if rc == 0 else "executed_gate_nonzero"
        else:
            record["status"] = f"unexpected_exit:{rc}"
            findings.append(Finding(
                id="cli_unexpected_exit",
                severity="error",
                basis="observed_fact",
                subject="cli",
                message=f"CoverWhy exited unexpectedly with code {rc}.",
                remediation="Run the command manually to inspect full error output.",
            ))
    else:
        if has_mutating and execute:
            record["status"] = "skipped_mutating_flag"
        elif unknown_flags or any(f.severity == "error" for f in findings):
            record["status"] = "static_invalid"
        else:
            record["status"] = "static_ok"
    return record, findings


def validate_cli_and_commands(
    cli_info: Dict[str, Any],
    cli_path: Optional[Path],
    check_commands: Sequence[str],
    validate_commands: bool,
    base_info: Dict[str, Any],
    head_info: Dict[str, Any],
    junit_info: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Finding]]:
    records: List[Dict[str, Any]] = []
    findings: List[Finding] = []
    base_argv = _cli_base_argv(cli_info, cli_path)

    known_flags: Set[str] = set()
    if base_argv is not None and (validate_commands or check_commands):
        rc, out, err, run_err = _run_probe([*base_argv, "--help"], timeout=CLI_TIMEOUT_SECONDS)
        if run_err is None and rc == 0:
            known_flags = _extract_cli_flags(out + "\n" + err)
            if validate_commands:
                records.append({
                    "command": "coverwhy --help",
                    "executed": True,
                    "exit_code": rc,
                    "mode": "subprocess",
                    "status": "ok",
                })
        elif validate_commands:
            records.append({
                "command": "coverwhy --help",
                "executed": True,
                "exit_code": rc,
                "mode": "subprocess",
                "status": f"failed:{run_err or rc}",
            })
            findings.append(Finding(
                id="cli_help_failed",
                severity="error",
                basis="observed_fact",
                subject="cli",
                message="Selected CoverWhy CLI failed `--help` execution.",
                remediation="Verify the selected CoverWhy CLI installation and Python runtime.",
            ))
    elif validate_commands and base_argv is None:
        findings.append(Finding(
            id="cli_unavailable_for_validation",
            severity="error",
            basis="observed_fact",
            subject="cli",
            message="--validate-commands was requested, but no runnable CoverWhy CLI was found.",
            remediation="Pass `--cli /path/to/coverwhy.py` or ensure `coverwhy` is on PATH.",
        ))

    for cmd_str in check_commands:
        rec, cmd_findings = _check_command_syntax(cmd_str, known_flags, base_argv, validate_commands)
        records.append(rec)
        findings.extend(cmd_findings)

    # When --validate-commands is requested without --check-command and compatible
    # coverage reports are present, run a real read-only CoverWhy comparison.
    if (
        validate_commands
        and not check_commands
        and base_argv is not None
        and base_info.get("status") == "readable"
        and head_info.get("status") == "readable"
        and base_info.get("format") == head_info.get("format")
        and base_info.get("mode") == head_info.get("mode")
        and base_info.get("format") not in ("junit", None)
    ):
        argv = [*base_argv, "--json", "--explain", str(base_info["path"]), str(head_info["path"])]
        display = f"coverwhy --json --explain {base_info['path']} {head_info['path']}"
        rc, out, err, run_err = _run_probe(argv, timeout=CLI_TIMEOUT_SECONDS)
        if run_err is None and rc in (0, 1):
            records.append({
                "command": display,
                "executed": True,
                "exit_code": rc,
                "mode": "subprocess",
                "status": "ok" if rc == 0 else "executed_gate_nonzero",
            })
        else:
            detail = run_err or _first_version_line(err, out) or f"exit {rc}"
            records.append({
                "command": display,
                "executed": True,
                "exit_code": rc,
                "mode": "subprocess",
                "status": "failed",
            })
            findings.append(Finding(
                id="cli_compare_validation_failed",
                severity="error",
                basis="observed_fact",
                subject="cli",
                message=f"Real CoverWhy subprocess check failed: {detail}.",
                remediation="Inspect the report compatibility and CoverWhy CLI stderr output.",
            ))
    elif (
        validate_commands
        and not check_commands
        and base_argv is not None
        and junit_info.get("status") == "readable"
    ):
        # Record explicitly that junit-only validation was not run through coverage compare.
        records.append({
            "command": "coverwhy --tests (skipped: requires paired base/head coverage reports)",
            "executed": False,
            "exit_code": None,
            "mode": "skipped",
            "status": "skipped",
        })
    return records, findings


def _check_baseline_and_pair(
    base_info: Dict[str, Any],
    head_info: Dict[str, Any],
    explicit_base: Optional[str],
    explicit_head: Optional[str],
) -> List[Finding]:
    findings: List[Finding] = []
    if explicit_head is not None and explicit_base is None:
        findings.append(Finding(
            id="missing_baseline",
            severity="warning",
            basis="observed_fact",
            subject="report",
            message="No --base baseline report was provided; only single-report inspection is possible.",
            remediation="Save a baseline report from the base revision and pass `--base BASE_PATH` to detect regressions.",
        ))
    if (
        base_info.get("status") == "readable"
        and head_info.get("status") == "readable"
    ):
        base_sig = (base_info.get("format"), base_info.get("unit"), base_info.get("mode"))
        head_sig = (head_info.get("format"), head_info.get("unit"), head_info.get("mode"))
        if base_sig != head_sig:
            findings.append(Finding(
                id="incompatible_report_formats",
                severity="error",
                basis="observed_fact",
                subject="report",
                message=(
                    f"Baseline signature {base_sig} does not match candidate signature {head_sig}."
                ),
                remediation="Export both baseline and candidate reports with the same format, unit, and mode.",
            ))
    return findings


def _sort_findings(findings: Sequence[Finding]) -> List[Finding]:
    order = {"error": 0, "warning": 1, "info": 2}
    seen: Set[Tuple[str, str, str, str]] = set()
    unique: List[Finding] = []
    for f in findings:
        key = (f.id, f.severity, f.basis, f.message)
        if key not in seen:
            seen.add(key)
            unique.append(f)
    return sorted(unique, key=lambda f: (order.get(f.severity, 9), f.subject, f.id, f.message))


def run_doctor(
    *,
    project: Optional[str] = None,
    config: Optional[str] = None,
    base: Optional[str] = None,
    head: Optional[str] = None,
    junit: Optional[str] = None,
    cli: Optional[str] = None,
    validate_commands: bool = False,
    check_commands: Sequence[str] = (),
    native_exit_code: Optional[int] = None,
    base_report_root: Optional[str] = None,
    head_report_root: Optional[str] = None,
    redact: bool = False,
) -> Dict[str, Any]:
    findings: List[Finding] = []

    project_root: Optional[Path] = None
    project_state: Dict[str, Any] = {"exists": None, "is_empty": None, "path": project}
    if project is not None:
        bad_proj = _validate_raw_path(project, "project")
        if bad_proj:
            findings.append(bad_proj)
            project_state["exists"] = False
        else:
            cand = Path(project)
            if not cand.exists():
                findings.append(Finding(
                    id="missing_project_dir",
                    severity="error",
                    basis="observed_fact",
                    subject="path",
                    message=f"Explicit --project directory '{project}' does not exist.",
                    remediation="Pass an existing project directory to --project.",
                ))
                project_state["exists"] = False
            elif not cand.is_dir():
                findings.append(Finding(
                    id="project_not_directory",
                    severity="error",
                    basis="observed_fact",
                    subject="path",
                    message=f"Explicit --project path '{project}' is not a directory.",
                    remediation="Pass a directory path to --project.",
                ))
                project_state["exists"] = True
            else:
                project_root = cand
                project_state["exists"] = True
                try:
                    is_empty = not any(os.scandir(cand))
                except OSError:
                    is_empty = None
                project_state["is_empty"] = is_empty
                if is_empty:
                    findings.append(Finding(
                        id="empty_project_dir",
                        severity="warning",
                        basis="observed_fact",
                        subject="path",
                        message="Selected --project directory is empty.",
                        remediation="Point --project at your repository or directory containing source files and reports.",
                    ))

    toolchains, cli_path, cli_findings = detect_toolchains(cli)
    findings.extend(cli_findings)

    git_info, git_findings = inspect_git(project_root, bool(toolchains["git"]["available"]))
    findings.extend(git_findings)

    config_info, config_findings = inspect_config(config, project_root)
    findings.extend(config_findings)

    base_info, base_paths, base_findings = inspect_report(base, "base", project_root)
    head_info, head_paths, head_findings = inspect_report(head, "head", project_root)
    junit_info, _, junit_findings = inspect_report(junit, "junit", project_root, optional=True)
    findings.extend(base_findings)
    findings.extend(head_findings)
    findings.extend(junit_findings)

    findings.extend(_check_baseline_and_pair(base_info, head_info, base, head))

    report_path_objs: List[Path] = []
    for raw_r in (base, head, junit):
        if raw_r and not _validate_raw_path(raw_r, "tmp"):
            report_path_objs.append(Path(raw_r))
    findings.extend(check_freshness({"base": base_info, "head": head_info, "junit": junit_info}, git_info, project_root, report_path_objs))

    mapping_info, mapping_findings = diagnose_path_mapping(
        base_paths, head_paths, project_root, base_report_root, head_report_root
    )
    findings.extend(mapping_findings)

    cmd_records, cmd_findings = validate_cli_and_commands(
        toolchains["coverwhy_cli"],
        cli_path,
        check_commands,
        validate_commands,
        base_info,
        head_info,
        junit_info,
    )
    findings.extend(cmd_findings)

    if native_exit_code is not None and native_exit_code != 0:
        findings.append(Finding(
            id="native_test_failed",
            severity="error",
            basis="observed_fact",
            subject="native_exit",
            message=(
                f"Native test command exited nonzero (exit code {native_exit_code}); "
                "setup readiness or readable reports do NOT mask a failed test run."
            ),
            remediation="Fix or inspect the failing native test run before trusting coverage deltas.",
        ))

    ordered = _sort_findings(findings)
    errors = sum(1 for f in ordered if f.severity == "error")
    warnings = sum(1 for f in ordered if f.severity == "warning")
    info_count = sum(1 for f in ordered if f.severity == "info")
    observed = sum(1 for f in ordered if f.basis == "observed_fact")
    heuristics = sum(1 for f in ordered if f.basis == "heuristic_inference")

    blocking = errors > 0
    exit_code = 1 if blocking else 0
    status = "blocked" if blocking else ("warning" if warnings > 0 else "ok")

    result: Dict[str, Any] = {
        "advisory_only": True,
        "blocking": blocking,
        "command_validations": cmd_records,
        "completeness_guaranteed": False,
        "config": config_info,
        "exit_code": exit_code,
        "findings": [f.to_dict() for f in ordered],
        "git": git_info,
        "inputs": {
            "base": base,
            "base_report_root": base_report_root,
            "check_commands": list(check_commands),
            "cli": cli,
            "config": config,
            "head": head,
            "head_report_root": head_report_root,
            "junit": junit,
            "native_exit_code": native_exit_code,
            "project": project,
            "validate_commands": validate_commands,
        },
        "limitations": list(LIMITATIONS),
        "native_exit_code": native_exit_code,
        "path_mapping": mapping_info,
        "project": project_state,
        "redacted": redact,
        "reports": {
            "base": base_info,
            "head": head_info,
            "junit": junit_info,
        },
        "schema": SCHEMA,
        "status": status,
        "summary": {
            "errors": errors,
            "heuristic_inferences": heuristics,
            "info": info_count,
            "observed_facts": observed,
            "warnings": warnings,
        },
        "toolchains": toolchains,
    }
    if redact:
        home_dir = os.environ.get("HOME") or os.environ.get("USERPROFILE")
        result = _redact_obj(result, home_dir)
    return result


def render_human(result: Dict[str, Any]) -> str:
    lines: List[str] = []
    status = result["status"].upper()
    s = result["summary"]
    lines.append(
        f"CoverWhy Pre-flight Setup Doctor: {status} "
        f"(exit={result['exit_code']}; {s['errors']} error(s), {s['warnings']} warning(s), {s['info']} info)"
    )
    lines.append(
        f"Evidence breakdown: {s['observed_facts']} observed fact(s), "
        f"{s['heuristic_inferences']} heuristic inference(s). Completeness guaranteed: no."
    )

    tools = result["toolchains"]
    avail = [name for name in TOOLCHAIN_ORDER if tools.get(name, {}).get("available")]
    missing = [name for name in TOOLCHAIN_ORDER if not tools.get(name, {}).get("available")]
    lines.append(f"Toolchains available: {', '.join(avail) if avail else 'none'}")
    if missing:
        lines.append(f"Toolchains missing: {', '.join(missing)}")

    git_info = result["git"]
    if git_info.get("in_repo"):
        dirty_label = "dirty" if git_info.get("dirty") else "clean"
        sha = (git_info.get("head_sha") or "unknown")[:12]
        lines.append(
            f"Git: branch={git_info.get('branch') or 'unknown'} head={sha} "
            f"status={dirty_label} shallow={git_info.get('shallow')}"
        )

    findings = result["findings"]
    if findings:
        lines.append("Findings:")
        tag_map = {"error": "ERROR", "warning": "WARN", "info": "INFO"}
        basis_map = {"observed_fact": "observed", "heuristic_inference": "heuristic"}
        for item in findings:
            tag = tag_map.get(item["severity"], item["severity"].upper())
            basis = basis_map.get(item["basis"], item["basis"])
            lines.append(f"  [{tag}] [{basis}] {item['id']}: {item['message']}")
            lines.append(f"    Fix: {item['remediation']}")

    if result["command_validations"]:
        lines.append("Command validations:")
        for rec in result["command_validations"]:
            lines.append(
                f"  - [{rec['mode']}] {rec['command']} -> {rec['status']} (exit={rec['exit_code']})"
            )

    lines.append("Limits: " + result["limitations"][0])
    return "\n".join(lines)


class _DoctorParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"setup_doctor: error: {message}", file=sys.stderr)
        raise SystemExit(2)


def _parse_int(value: str) -> int:
    if not re.fullmatch(r"-?[0-9]{1,5}", value):
        raise argparse.ArgumentTypeError("expected an integer exit code")
    return int(value)


def build_parser() -> _DoctorParser:
    parser = _DoctorParser(
        prog="setup_doctor.py",
        description="CoverWhy W16 pre-flight setup doctor (read-only, offline, explicit inputs only).",
        allow_abbrev=False,
    )
    parser.add_argument("--project", help="Explicit project directory to inspect")
    parser.add_argument("--config", help="Explicit configuration file to inspect statically")
    parser.add_argument("--base", help="Explicit baseline coverage or JUnit report file")
    parser.add_argument("--head", help="Explicit candidate coverage or JUnit report file")
    parser.add_argument("--junit", help="Explicit optional JUnit XML report file")
    parser.add_argument("--cli", help="Explicit path or name of CoverWhy CLI (coverwhy or coverwhy.py)")
    parser.add_argument(
        "--check-command",
        dest="check_commands",
        action="append",
        default=[],
        help="CoverWhy CLI command string to validate for flag/syntax issues (repeatable; never executed via shell)",
    )
    parser.add_argument(
        "--validate-commands",
        action="store_true",
        help="Run read-only subprocess validation against the selected CoverWhy CLI",
    )
    parser.add_argument(
        "--native-exit-code",
        type=_parse_int,
        default=None,
        help="Exit code of the native test execution (nonzero is always reported as blocking)",
    )
    parser.add_argument("--base-report-root", help="Expected baseline report path prefix to check")
    parser.add_argument("--head-report-root", help="Expected candidate report path prefix to check")
    parser.add_argument("--json", action="store_true", help="Emit deterministic JSON (schema coverwhy-preflight-doctor-v1)")
    parser.add_argument("--redact", action="store_true", help="Redact home directory paths and common token patterns")
    return parser


def main(
    argv: Optional[Sequence[str]] = None,
    *,
    stdout_writer: Optional[Callable[[str], None]] = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    result = run_doctor(
        project=args.project,
        config=args.config,
        base=args.base,
        head=args.head,
        junit=args.junit,
        cli=args.cli,
        validate_commands=args.validate_commands,
        check_commands=args.check_commands,
        native_exit_code=args.native_exit_code,
        base_report_root=args.base_report_root,
        head_report_root=args.head_report_root,
        redact=args.redact,
    )
    if args.json:
        output = json.dumps(result, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False)
    else:
        output = render_human(result)
    if stdout_writer is not None:
        stdout_writer(output)
    else:
        print(output, flush=True)
    return int(result["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
