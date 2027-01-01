#!/usr/bin/env python3
"""End-to-end local CI journey orchestrator wired to W28's real modules.

Python 3.9+, stdlib-only. Never modifies the source checkout or fixture tree,
never makes network calls, never reads or emits credentials/tokens, and refuses
existing, non-empty, or symlinked output directories.

Invokes W28's real modules without duplicating their logic:
  - examples/selected-job-aggregate/capture.py
  - examples/selected-job-aggregate/review.py
  - coverwhy_test_analytics.py (--group-manifest, --same-scope, --json, --show-shards)
  - coverwhy_policy.py (--config, --json, --save-snapshot, --baseline)

Links (does not duplicate or replace):
  - coverwhy_doctor.py (saved-report inspection without executing tools)
  - examples/local-pr-review/ & docs/pr-local-summary.md (local PR review handoff)
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Optional, Sequence

RECEIPT_SCHEMA = "coverwhy-local-ci-journey-v1"
SCENARIOS = (
    "full_pass",
    "partial_group",
    "duplicate_shard",
    "native_failure",
    "wrong_workspace",
    "missing_tool",
)
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EXAMPLE_DIR = REPO_ROOT / "examples" / "w28-local-ci-journey"
DEFAULT_FIXTURE_DIR = DEFAULT_EXAMPLE_DIR / "fixture"
DEFAULT_INVENTORY = DEFAULT_EXAMPLE_DIR / "expected_inventory.json"

REQUIRED_FIXTURE_FILES = (
    "pyapp/calc.py",
    "tests/test_shard_a.py",
    "tests/test_shard_b.py",
    "go.mod",
    "goapp/ledger.go",
    "goapp/ledger_test.go",
    "coverwhy-policy.json",
    "coverwhy-policy-mixed-check.json",
)
W28_MODULES = (
    "examples/selected-job-aggregate/capture.py",
    "examples/selected-job-aggregate/review.py",
    "coverwhy_test_analytics.py",
    "coverwhy_policy.py",
)
SECRET_KEY_MARKERS = ("TOKEN", "SECRET", "PASSWORD", "KEY", "CREDENTIAL", "AUTH")
VERSION_RE = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


class JourneyError(RuntimeError):
    """Structured error carrying a diagnostic code and remediation hint."""

    def __init__(self, code: str, message: str, hint: str, exit_code: int = 2) -> None:
        super().__init__(message)
        self.code = code
        self.hint = hint
        self.exit_code = exit_code


@dataclass(frozen=True)
class ToolPlan:
    python_exe: str
    python_version: str
    coverage_python: str
    coverage_version: str
    pytest_python: str
    pytest_version: str
    pytest_extra_pythonpath: Optional[str]
    coverage_pytest_mode: str
    go_exe: str
    go_version: str
    git_exe: str
    git_version: str

    def public_dict(self) -> dict[str, Any]:
        return {
            "python": self.python_version,
            "coverage_py": self.coverage_version,
            "pytest": self.pytest_version,
            "coverage_pytest_mode": self.coverage_pytest_mode,
            "go": self.go_version,
            "git": self.git_version,
        }


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_version(text: str) -> tuple[int, ...]:
    match = VERSION_RE.search(text)
    if not match:
        return (0, 0)
    parts = [int(match.group(1)), int(match.group(2))]
    if match.group(3) is not None:
        parts.append(int(match.group(3)))
    return tuple(parts)


def version_at_least(found: str, minimum: str) -> bool:
    actual = parse_version(found)
    req = parse_version(minimum)
    length = max(len(actual), len(req))
    return actual + (0,) * (length - len(actual)) >= req + (0,) * (length - len(req))


def _redaction_pairs(out_dir: Path, repo_root: Path, workspace: Optional[Path]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    if workspace is not None:
        pairs.append((str(workspace), "<WORKSPACE>"))
        pairs.append((str(workspace.resolve()), "<WORKSPACE>"))
    pairs.append((str(out_dir), "<OUT_DIR>"))
    pairs.append((str(out_dir.resolve()), "<OUT_DIR>"))
    pairs.append((str(repo_root), "<REPO_ROOT>"))
    pairs.append((str(repo_root.resolve()), "<REPO_ROOT>"))
    try:
        home = str(Path.home())
        if home and home != "/":
            pairs.append((home, "<HOME>"))
    except RuntimeError:
        pass
    try:
        user = getpass.getuser()
        if user and len(user) >= 3:
            pairs.append((f"/home/{user}", "<HOME>"))
            pairs.append((f"/Users/{user}", "<HOME>"))
    except (OSError, KeyError):
        pass
    # Replace longest paths first so nested paths redact cleanly.
    seen: set[str] = set()
    ordered: list[tuple[str, str]] = []
    for raw, token in sorted(pairs, key=lambda item: len(item[0]), reverse=True):
        if raw and raw not in seen:
            seen.add(raw)
            ordered.append((raw, token))
    return ordered


def redact_text(text: str, pairs: Sequence[tuple[str, str]]) -> str:
    cleaned = text
    for raw, token in pairs:
        cleaned = cleaned.replace(raw, token)
    return cleaned


def clean_env(extra_pythonpath: Optional[Sequence[str]] = None) -> dict[str, str]:
    """Build an offline, deterministic subprocess environment stripped of tokens."""
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        upper = key.upper()
        if key.startswith(("GIT_", "PYTEST_", "COVERAGE_", "CW_JOURNEY_")):
            continue
        if any(marker in upper for marker in SECRET_KEY_MARKERS):
            continue
        env[key] = value
    env.update(
        {
            "GOPROXY": "off",
            "GOSUMDB": "off",
            "GOTOOLCHAIN": "local",
            "GOMAXPROCS": "2",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "",
            "GIT_AUTHOR_NAME": "CoverWhy Journey",
            "GIT_AUTHOR_EMAIL": "journey@example.invalid",
            "GIT_COMMITTER_NAME": "CoverWhy Journey",
            "GIT_COMMITTER_EMAIL": "journey@example.invalid",
        }
    )
    if extra_pythonpath:
        parts = [p for p in extra_pythonpath if p]
        if env.get("PYTHONPATH"):
            parts.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


def run_cmd(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: dict[str, str],
    log_dir: Optional[Path] = None,
    tag: Optional[str] = None,
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        list(argv),
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
    )
    if log_dir is not None and tag is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / f"{tag}.stdout").write_text(proc.stdout, encoding="utf-8")
        (log_dir / f"{tag}.stderr").write_text(proc.stderr, encoding="utf-8")
        (log_dir / f"{tag}.exit").write_text(f"{proc.returncode}\n", encoding="utf-8")
    return proc


def prepare_out_dir(out_dir: Path) -> None:
    """Atomically reserve a brand-new, non-symlink output directory."""
    if os.path.islink(out_dir):
        raise JourneyError(
            "output_dir_symlink",
            f"Refusing symlink output directory: {out_dir.name}",
            "Pass a new, non-symlink directory path to --out-dir.",
            exit_code=2,
        )
    if out_dir.exists():
        raise JourneyError(
            "output_dir_exists",
            f"Refusing existing output directory/file: {out_dir.name}",
            "Choose a fresh directory path; single-use outputs never overwrite.",
            exit_code=2,
        )
    parent = out_dir.parent
    if not parent.is_dir():
        raise JourneyError(
            "output_parent_missing",
            "Output directory parent does not exist.",
            "Create the parent directory first and pass a fresh child path.",
            exit_code=2,
        )
    out_dir.mkdir(mode=0o700, exist_ok=False)


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def _probe_python_module(python_exe: str, module: str, env: dict[str, str]) -> Optional[str]:
    proc = subprocess.run(
        [python_exe, "-c", f"import {module}; print(getattr({module}, '__version__', 'unknown'))"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else "unknown"


def _probe_exe_python(binary_path: str) -> Optional[str]:
    """Read shebang python interpreter for pipx/venv wrapper scripts."""
    try:
        real = Path(binary_path).resolve()
        first = real.read_text(encoding="utf-8", errors="ignore").splitlines()[0]
    except (OSError, IndexError):
        return None
    if first.startswith("#!"):
        candidate = first[2:].strip().split()[0]
        if Path(candidate).is_file():
            return candidate
    return None


def _probe_site_packages(python_exe: str, env: dict[str, str]) -> Optional[str]:
    proc = subprocess.run(
        [
            python_exe,
            "-c",
            "import sysconfig, sys; print(f'{sys.version_info[0]}.{sys.version_info[1]}|' + sysconfig.get_path('purelib'))",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def resolve_tools(
    *,
    inventory: dict[str, Any],
    python_override: Optional[str],
    go_override: Optional[str],
    git_override: Optional[str],
    simulate_missing_tool: bool,
) -> ToolPlan:
    if simulate_missing_tool:
        raise JourneyError(
            "missing_tool",
            "Required native tool 'go' is unavailable (simulated missing_tool scenario).",
            "Install Go >= 1.20 locally and ensure 'go' is on PATH (or pass --go-cmd /path/to/go).",
            exit_code=2,
        )
    minimums = inventory.get("pinned_minimums", {})
    env = clean_env()

    python_exe = python_override or sys.executable
    if not Path(python_exe).is_file() and shutil.which(python_exe) is None:
        raise JourneyError(
            "missing_tool",
            "Selected Python interpreter was not found.",
            "Install Python >= 3.9 and pass a valid path to --python.",
            exit_code=2,
        )
    py_ver_proc = subprocess.run(
        [python_exe, "-c", "import sys; print('.'.join(map(str, sys.version_info[:3])))"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if py_ver_proc.returncode != 0:
        raise JourneyError(
            "missing_tool",
            "Failed to query Python interpreter version.",
            "Verify the selected --python executable runs cleanly.",
            exit_code=2,
        )
    py_ver = py_ver_proc.stdout.strip()
    if not version_at_least(py_ver, str(minimums.get("python", "3.9"))):
        raise JourneyError(
            "tool_version_too_old",
            f"Python {py_ver} is below pinned minimum {minimums.get('python', '3.9')}.",
            "Upgrade Python to 3.9+.",
            exit_code=2,
        )

    cov_py = python_exe
    pytest_py = python_exe
    extra_site: Optional[str] = None
    mode = "unified_python"
    cov_ver = _probe_python_module(python_exe, "coverage", env)
    pytest_ver = _probe_python_module(python_exe, "pytest", env)

    if cov_ver is None or pytest_ver is None:
        # Support isolated pipx installations only when major.minor match and
        # the coverage venv can import pytest cleanly from pytest's site-packages.
        cov_bin = shutil.which("coverage")
        pytest_bin = shutil.which("pytest")
        if cov_bin and pytest_bin:
            cand_cov_py = _probe_exe_python(cov_bin)
            cand_pytest_py = _probe_exe_python(pytest_bin)
            if cand_cov_py and cand_pytest_py:
                cov_info = _probe_site_packages(cand_cov_py, env)
                pytest_info = _probe_site_packages(cand_pytest_py, env)
                if cov_info and pytest_info:
                    cov_mm, _ = cov_info.split("|", 1)
                    pt_mm, pt_site = pytest_info.split("|", 1)
                    if cov_mm == pt_mm:
                        shared_env = clean_env([pt_site])
                        cand_cov_ver = _probe_python_module(cand_cov_py, "coverage", shared_env)
                        cand_pt_ver = _probe_python_module(cand_cov_py, "pytest", shared_env)
                        if cand_cov_ver and cand_pt_ver:
                            cov_py = cand_cov_py
                            pytest_py = cand_cov_py
                            cov_ver = cand_cov_ver
                            pytest_ver = cand_pt_ver
                            extra_site = pt_site
                            mode = "pipx_shared_site_packages"

    if cov_ver is None:
        raise JourneyError(
            "missing_tool",
            "Python package 'coverage' (coverage.py) is not available.",
            "Install coverage.py and pytest in the same environment: python -m pip install coverage pytest",
            exit_code=2,
        )
    if pytest_ver is None:
        raise JourneyError(
            "missing_tool",
            "Python package 'pytest' is not available.",
            "Install coverage.py and pytest in the same environment: python -m pip install coverage pytest",
            exit_code=2,
        )
    if not version_at_least(cov_ver, str(minimums.get("coverage_py", "6.0"))):
        raise JourneyError(
            "tool_version_too_old",
            f"coverage.py {cov_ver} is below pinned minimum {minimums.get('coverage_py', '6.0')}.",
            "Upgrade coverage.py to 6.0+.",
            exit_code=2,
        )
    if not version_at_least(pytest_ver, str(minimums.get("pytest", "7.0"))):
        raise JourneyError(
            "tool_version_too_old",
            f"pytest {pytest_ver} is below pinned minimum {minimums.get('pytest', '7.0')}.",
            "Upgrade pytest to 7.0+.",
            exit_code=2,
        )

    go_exe = go_override or shutil.which("go")
    if not go_exe or (not Path(go_exe).is_file() and shutil.which(go_exe) is None):
        raise JourneyError(
            "missing_tool",
            "Required native tool 'go' was not found on PATH.",
            "Install Go >= 1.20 or pass --go-cmd /path/to/go.",
            exit_code=2,
        )
    go_proc = subprocess.run([go_exe, "version"], env=env, capture_output=True, text=True, check=False, timeout=30)
    if go_proc.returncode != 0 or not go_proc.stdout.startswith("go version go"):
        raise JourneyError(
            "missing_tool",
            "Native 'go version' probe failed or returned an unsupported toolchain.",
            "Verify a genuine Go >= 1.20 toolchain is installed.",
            exit_code=2,
        )
    go_ver = go_proc.stdout.strip().split()[2].lstrip("go")
    if not version_at_least(go_ver, str(minimums.get("go", "1.20"))):
        raise JourneyError(
            "tool_version_too_old",
            f"Go {go_ver} is below pinned minimum {minimums.get('go', '1.20')}.",
            "Upgrade Go to 1.20+.",
            exit_code=2,
        )

    git_exe = git_override or shutil.which("git")
    if not git_exe or (not Path(git_exe).is_file() and shutil.which(git_exe) is None):
        raise JourneyError(
            "missing_tool",
            "Required native tool 'git' was not found on PATH.",
            "Install Git >= 2.25 or pass --git-cmd /path/to/git.",
            exit_code=2,
        )
    git_proc = subprocess.run([git_exe, "--version"], env=env, capture_output=True, text=True, check=False, timeout=30)
    if git_proc.returncode != 0:
        raise JourneyError(
            "missing_tool",
            "Native 'git --version' probe failed.",
            "Verify Git >= 2.25 is installed and runnable.",
            exit_code=2,
        )
    git_ver = git_proc.stdout.strip().split()[-1]
    if not version_at_least(git_ver, str(minimums.get("git", "2.25"))):
        raise JourneyError(
            "tool_version_too_old",
            f"Git {git_ver} is below pinned minimum {minimums.get('git', '2.25')}.",
            "Upgrade Git to 2.25+.",
            exit_code=2,
        )

    return ToolPlan(
        python_exe=python_exe,
        python_version=py_ver,
        coverage_python=cov_py,
        coverage_version=cov_ver,
        pytest_python=pytest_py,
        pytest_version=pytest_ver,
        pytest_extra_pythonpath=extra_site,
        coverage_pytest_mode=mode,
        go_exe=go_exe,
        go_version=go_ver,
        git_exe=git_exe,
        git_version=git_ver,
    )


def validate_inputs(
    *,
    repo_root: Path,
    inventory_path: Path,
    fixture_dir: Path,
    simulate_wrong_workspace: bool,
) -> dict[str, Any]:
    if simulate_wrong_workspace:
        raise JourneyError(
            "wrong_workspace",
            "Selected workspace does not contain the pinned W28 journey fixture files (simulated wrong_workspace scenario).",
            "Point --fixture-dir at examples/w28-local-ci-journey/fixture and --inventory at expected_inventory.json.",
            exit_code=2,
        )
    for rel in W28_MODULES:
        if not (repo_root / rel).is_file():
            raise JourneyError(
                "wrong_workspace",
                f"Missing required W28 module in checkout: {rel}",
                "Run this orchestrator from the matching W28 CoverWhy checkout (--repo-root).",
                exit_code=2,
            )
    if not inventory_path.is_file():
        raise JourneyError(
            "missing_report",
            "Pinned expected inventory config is missing.",
            "Pass --inventory pointing to examples/w28-local-ci-journey/expected_inventory.json.",
            exit_code=2,
        )
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    if not isinstance(inventory, dict) or inventory.get("schema_version") != 1:
        raise JourneyError(
            "invalid_inventory",
            "Expected inventory config must be JSON object with schema_version == 1.",
            "Restore examples/w28-local-ci-journey/expected_inventory.json.",
            exit_code=2,
        )
    missing = [rel for rel in REQUIRED_FIXTURE_FILES if not (fixture_dir / rel).is_file()]
    if missing:
        raise JourneyError(
            "wrong_workspace",
            f"Workspace fixture is missing required files: {', '.join(missing)}",
            "Pass --fixture-dir pointing to a complete copy of examples/w28-local-ci-journey/fixture.",
            exit_code=2,
        )
    return inventory


def copy_workspace_and_init_git(
    *,
    fixture_dir: Path,
    inventory_path: Path,
    workspace: Path,
    git_exe: str,
    log_dir: Path,
) -> str:
    """Copy fixture into an isolated temp workspace and create a local Git commit."""
    shutil.copytree(fixture_dir, workspace)
    settings_src = inventory_path.parent / "settings"
    if settings_src.is_dir():
        shutil.copytree(settings_src, workspace / "settings")
    (workspace / ".gitignore").write_text(
        "artifacts/\n.coverage*\n__pycache__/\n.pytest_cache/\n",
        encoding="utf-8",
    )
    env = clean_env()
    init = run_cmd([git_exe, "-c", f"core.hooksPath={os.devnull}", "init", "-q"], cwd=workspace, env=env, log_dir=log_dir, tag="git-init")
    if init.returncode != 0:
        raise JourneyError("git_init_failed", "Failed to initialize isolated fixture Git repo.", "Check Git permissions.", exit_code=2)
    run_cmd([git_exe, "add", "--all"], cwd=workspace, env=env, log_dir=log_dir, tag="git-add")
    commit = run_cmd(
        [git_exe, "-c", f"core.hooksPath={os.devnull}", "-c", "commit.gpgsign=false", "commit", "-qm", "w28 local ci journey fixture"],
        cwd=workspace,
        env=env,
        log_dir=log_dir,
        tag="git-commit",
    )
    if commit.returncode != 0:
        raise JourneyError("git_commit_failed", "Failed to commit isolated fixture workspace.", "Check Git configuration.", exit_code=2)
    sha_proc = run_cmd([git_exe, "rev-parse", "HEAD"], cwd=workspace, env=env, log_dir=log_dir, tag="git-head")
    head_sha = sha_proc.stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40}", head_sha):
        raise JourneyError("git_head_invalid", "Unexpected Git commit hash in isolated workspace.", "Verify Git version.", exit_code=2)
    return head_sha


def run_python_shard(
    *,
    tools: ToolPlan,
    workspace: Path,
    shard_name: str,
    test_file: str,
    out_dir: Path,
    fail_native: bool,
    log_dir: Path,
    tag_prefix: str,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    data_file = out_dir / ".coverage"
    junit_xml = out_dir / "junit.xml"
    cov_json = out_dir / "coverage.json"
    extra_pp = [str(workspace)]
    if tools.pytest_extra_pythonpath:
        extra_pp.append(tools.pytest_extra_pythonpath)
    env = clean_env(extra_pp)
    if fail_native:
        env["CW_JOURNEY_FAIL_NATIVE"] = "1"
    run_proc = run_cmd(
        [
            tools.coverage_python,
            "-m",
            "coverage",
            "run",
            "--branch",
            f"--data-file={data_file}",
            "--include=pyapp/calc.py",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            f"--junitxml={junit_xml}",
            test_file,
        ],
        cwd=workspace,
        env=env,
        log_dir=log_dir,
        tag=f"{tag_prefix}-run",
    )
    # Retain coverage JSON even when pytest fails!
    export_proc = run_cmd(
        [
            tools.coverage_python,
            "-m",
            "coverage",
            "json",
            f"--data-file={data_file}",
            "-o",
            str(cov_json),
        ],
        cwd=workspace,
        env=env,
        log_dir=log_dir,
        tag=f"{tag_prefix}-export",
    )
    return {
        "job": shard_name,
        "native_exit": run_proc.returncode,
        "export_exit": export_proc.returncode,
        "coverage_json": cov_json,
        "coverage_exists": cov_json.is_file(),
        "junit_xml": junit_xml,
        "junit_exists": junit_xml.is_file(),
    }


def run_go_job(
    *,
    tools: ToolPlan,
    workspace: Path,
    out_dir: Path,
    log_dir: Path,
    tag_prefix: str,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    coverprofile = out_dir / "coverage.out"
    env = clean_env()
    proc = run_cmd(
        [
            tools.go_exe,
            "test",
            "-count=1",
            f"-coverprofile={coverprofile}",
            "./goapp",
        ],
        cwd=workspace,
        env=env,
        log_dir=log_dir,
        tag=f"{tag_prefix}-run",
    )
    return {
        "job": "go-unit",
        "native_exit": proc.returncode,
        "coverprofile": coverprofile,
        "coverage_exists": coverprofile.is_file(),
    }


def execute_journey(
    *,
    scenario: str,
    out_dir: Path,
    repo_root: Path,
    inventory_path: Path,
    fixture_dir: Path,
    python_override: Optional[str] = None,
    go_override: Optional[str] = None,
    git_override: Optional[str] = None,
) -> dict[str, Any]:
    prepare_out_dir(out_dir)
    log_dir = out_dir / "logs"
    reports_dir = out_dir / "reports"
    workspace = out_dir / "workspace"
    log_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)
    redactions = _redaction_pairs(out_dir, repo_root, workspace)

    receipt: dict[str, Any] = {
        "schema": RECEIPT_SCHEMA,
        "scenario": scenario,
        "network_used": False,
        "source_checkout_mutated": False,
        "diagnostics": [],
        "steps": {},
        "exits": {},
        "w28_modules_invoked": list(W28_MODULES),
        "related_w28_contracts": {
            "saved_report_doctor": {
                "module": "coverwhy_doctor",
                "doc": "docs/doctor.md",
                "role": "Saved-report inspection without running native tools (linked, not duplicated).",
            },
            "local_pr_review": {
                "example": "examples/local-pr-review/README.md",
                "reproducer": "examples/local-pr-review/reproduce.py",
                "doc": "docs/pr-local-summary.md",
                "module": "coverwhy_pr_local_summary",
                "role": "Existing local PR review contract (linked, not duplicated; no second publisher).",
            },
        },
        "artifacts": {},
    }

    try:
        # Step 1: Pre-flight checks
        inventory = validate_inputs(
            repo_root=repo_root,
            inventory_path=inventory_path,
            fixture_dir=fixture_dir,
            simulate_wrong_workspace=(scenario == "wrong_workspace"),
        )
        tools = resolve_tools(
            inventory=inventory,
            python_override=python_override,
            go_override=go_override,
            git_override=git_override,
            simulate_missing_tool=(scenario == "missing_tool"),
        )
        receipt["expected_jobs"] = list(inventory["expected_jobs"])
        receipt["expected_junit_shards"] = list(inventory["expected_junit_shards"])
        receipt["tools"] = tools.public_dict()
        receipt["steps"]["preflight"] = {"status": "ok"}

        head_sha = copy_workspace_and_init_git(
            fixture_dir=fixture_dir,
            inventory_path=inventory_path,
            workspace=workspace,
            git_exe=tools.git_exe,
            log_dir=log_dir,
        )
        receipt["workspace_commit"] = head_sha

        # Step 2: Native execution + artifact retention
        # Produce an earlier baseline JUnit run (run_01) for comparable grouped
        # JUnit analytics (coverwhy_test_analytics.py requires 2-32 ordered runs).
        run01_dir = workspace / "junit-runs" / "run_01"
        base_a = run_python_shard(
            tools=tools,
            workspace=workspace,
            shard_name="py-shard-a",
            test_file="tests/test_shard_a.py",
            out_dir=run01_dir / "py-shard-a",
            fail_native=False,
            log_dir=log_dir,
            tag_prefix="run01-py-shard-a",
        )
        base_b = run_python_shard(
            tools=tools,
            workspace=workspace,
            shard_name="py-shard-b",
            test_file="tests/test_shard_b.py",
            out_dir=run01_dir / "py-shard-b",
            fail_native=False,
            log_dir=log_dir,
            tag_prefix="run01-py-shard-b",
        )
        if base_a["native_exit"] != 0 or base_b["native_exit"] != 0:
            raise JourneyError(
                "baseline_native_failure",
                "Baseline JUnit shards failed unexpectedly.",
                "Inspect logs/run01-*.stderr.",
                exit_code=2,
            )

        artifacts_dir = workspace / "artifacts"
        cand_a = run_python_shard(
            tools=tools,
            workspace=workspace,
            shard_name="py-shard-a",
            test_file="tests/test_shard_a.py",
            out_dir=artifacts_dir / "py-shard-a",
            fail_native=(scenario == "native_failure"),
            log_dir=log_dir,
            tag_prefix="cand-py-shard-a",
        )
        cand_b = run_python_shard(
            tools=tools,
            workspace=workspace,
            shard_name="py-shard-b",
            test_file="tests/test_shard_b.py",
            out_dir=artifacts_dir / "py-shard-b",
            fail_native=False,
            log_dir=log_dir,
            tag_prefix="cand-py-shard-b",
        )
        go_res = run_go_job(
            tools=tools,
            workspace=workspace,
            out_dir=artifacts_dir / "go-unit",
            log_dir=log_dir,
            tag_prefix="cand-go-unit",
        )

        # Scenario mutations happen ONLY inside the isolated temp workspace!
        if scenario == "partial_group":
            cand_b["coverage_json"].unlink()
            cand_b["junit_xml"].unlink()
            cand_b["coverage_exists"] = False
            cand_b["junit_exists"] = False
            receipt["diagnostics"].append(
                {
                    "code": "partial_shard_group",
                    "message": "Expected shard 'py-shard-b' report is absent from the candidate run.",
                    "hint": "Locate and retain the missing shard artifact; do not drop it from expected_jobs.",
                }
            )
        elif scenario == "duplicate_shard":
            shutil.copyfile(base_b["junit_xml"], cand_b["junit_xml"])
            shutil.copyfile(base_b["coverage_json"], cand_b["coverage_json"])
            receipt["diagnostics"].append(
                {
                    "code": "duplicate_shard",
                    "message": "Candidate shard 'py-shard-b' reuses exact bytes from run_01.",
                    "hint": "Re-run shard 'py-shard-b' freshly; duplicate report bytes cannot supply a new sample.",
                }
            )
        elif scenario == "native_failure":
            receipt["diagnostics"].append(
                {
                    "code": "native_test_failure",
                    "message": "Native pytest shard 'py-shard-a' failed; artifacts were retained.",
                    "hint": "Fix the failing native test. Passing coverage never overrides a native failure.",
                }
            )

        native_exits = {
            "py-shard-a": cand_a["native_exit"],
            "py-shard-b": cand_b["native_exit"],
            "go-unit": go_res["native_exit"],
        }
        native_test_exit = 0 if all(code == 0 for code in native_exits.values()) else 1
        receipt["steps"]["native_execution"] = {
            "status": "passed" if native_test_exit == 0 else "failed",
            "job_exits": native_exits,
            "artifacts_retained": {
                "py-shard-a": cand_a["coverage_exists"] and cand_a["junit_exists"],
                "py-shard-b": cand_b["coverage_exists"] and cand_b["junit_exists"],
                "go-unit": go_res["coverage_exists"],
            },
        }
        receipt["exits"]["native_test_exit"] = native_test_exit

        # Step 3: W28 selected-job manifest capture & review
        plan_path = reports_dir / "collection-plan.json"
        manifest_path = reports_dir / "selected-jobs.json"
        plan_doc = {
            "schema_version": 1,
            "expected_jobs": inventory["expected_jobs"],
            "jobs": {
                "py-shard-a": {
                    "format": "coverage-py",
                    "report": os.path.relpath(cand_a["coverage_json"], reports_dir),
                    "configuration_file": os.path.relpath(workspace / "settings" / "python-coverage-settings.txt", reports_dir),
                    "sources": ["pyapp/calc.py"],
                },
                "py-shard-b": {
                    "format": "coverage-py",
                    "report": os.path.relpath(cand_b["coverage_json"], reports_dir),
                    "configuration_file": os.path.relpath(workspace / "settings" / "python-coverage-settings.txt", reports_dir),
                    "sources": ["pyapp/calc.py"],
                },
                "go-unit": {
                    "format": "go",
                    "report": os.path.relpath(go_res["coverprofile"], reports_dir),
                    "configuration_file": os.path.relpath(workspace / "settings" / "go-coverage-settings.txt", reports_dir),
                    "sources": ["goapp/ledger.go"],
                },
            },
            "path_fixes": inventory["path_fixes"],
        }
        write_json(plan_path, plan_doc)

        py_env = clean_env([str(repo_root)])
        cap_proc = run_cmd(
            [
                tools.python_exe,
                "-B",
                str(repo_root / "examples/selected-job-aggregate/capture.py"),
                "--plan",
                str(plan_path),
                "--source-root",
                str(workspace),
                "--output",
                str(manifest_path),
            ],
            cwd=repo_root,
            env=py_env,
            log_dir=log_dir,
            tag="selected-job-capture",
        )
        receipt["exits"]["selected_job_capture_exit"] = cap_proc.returncode

        review_json_path = reports_dir / "selected-job-review.json"
        review_exit: Optional[int] = None
        review_summary: dict[str, Any] = {"status": "unavailable"}
        if cap_proc.returncode == 0:
            rev_proc = run_cmd(
                [
                    tools.python_exe,
                    "-B",
                    str(repo_root / "examples/selected-job-aggregate/review.py"),
                    "--manifest",
                    str(manifest_path),
                    "--source-root",
                    str(workspace),
                    "--json",
                ],
                cwd=repo_root,
                env=py_env,
                log_dir=log_dir,
                tag="selected-job-review-json",
            )
            review_exit = rev_proc.returncode
            if rev_proc.returncode == 0:
                review_json_path.write_text(rev_proc.stdout, encoding="utf-8")
                obs = json.loads(rev_proc.stdout)
                by_format = obs["coverage"]["by_format"]
                line_subset = obs["coverage"]["line_subset"]
                review_summary = {
                    "status": "observed",
                    "by_format": {
                        fmt: {
                            "unit": row["unit"],
                            "covered": row["covered"],
                            "measured": row["measured"],
                            "percent": row["percent"],
                        }
                        for fmt, row in sorted(by_format.items())
                    },
                    "line_subset_native": {
                        "covered": line_subset["native"]["covered"],
                        "measured": line_subset["native"]["measured"],
                        "percent": line_subset["native"]["percent"],
                    },
                    "excluded_statement_flags": list(line_subset["excluded_statement_flags"]),
                    "go_branches_available": obs["metrics"]["go"]["branches"] is not None,
                    "python_branches": obs["metrics"]["coverage-py"]["branches"],
                }
                receipt["artifacts"]["selected_jobs_manifest"] = {
                    "path": "reports/selected-jobs.json",
                    "sha256": sha256_file(manifest_path),
                }
                receipt["artifacts"]["selected_job_review"] = {
                    "path": "reports/selected-job-review.json",
                    "sha256": sha256_file(review_json_path),
                }
        else:
            review_summary = {
                "status": "unavailable",
                "reason": redact_text(cap_proc.stderr.strip(), redactions),
            }
        receipt["exits"]["selected_job_review_exit"] = review_exit
        receipt["steps"]["selected_job_aggregate"] = review_summary

        # Step 4: W28 grouped JUnit analytics
        # coverwhy_evidence_io.read_selected_bytes rejects '..' traversal segments,
        # so stage copies under reports/junit-runs/ with forward-only relative paths.
        junit_stage_dir = reports_dir / "junit-runs"
        (junit_stage_dir / "run_01").mkdir(parents=True, exist_ok=True)
        (junit_stage_dir / "run_02").mkdir(parents=True, exist_ok=True)
        r1a_xml = junit_stage_dir / "run_01" / "py-shard-a.xml"
        r1b_xml = junit_stage_dir / "run_01" / "py-shard-b.xml"
        shutil.copyfile(base_a["junit_xml"], r1a_xml)
        shutil.copyfile(base_b["junit_xml"], r1b_xml)
        r2a_xml = junit_stage_dir / "run_02" / "py-shard-a.xml"
        shutil.copyfile(cand_a["junit_xml"], r2a_xml)
        run02_group: dict[str, str] = {
            "py-shard-a": "junit-runs/run_02/py-shard-a.xml",
        }
        if scenario != "partial_group":
            r2b_xml = junit_stage_dir / "run_02" / "py-shard-b.xml"
            shutil.copyfile(cand_b["junit_xml"], r2b_xml)
            run02_group["py-shard-b"] = "junit-runs/run_02/py-shard-b.xml"

        junit_manifest_path = reports_dir / "junit-group-manifest.json"
        junit_manifest_doc = {
            "expected_shards": list(inventory["expected_junit_shards"]),
            "runs": [
                {
                    "py-shard-a": "junit-runs/run_01/py-shard-a.xml",
                    "py-shard-b": "junit-runs/run_01/py-shard-b.xml",
                },
                run02_group,
            ],
        }
        write_json(junit_manifest_path, junit_manifest_doc)

        ta_json_proc = run_cmd(
            [
                tools.python_exe,
                "-B",
                "-m",
                "coverwhy_test_analytics",
                "--same-scope",
                "--group-manifest",
                str(junit_manifest_path),
                "--json",
            ],
            cwd=repo_root,
            env=py_env,
            log_dir=log_dir,
            tag="test-analytics-json",
        )
        ta_text_proc = run_cmd(
            [
                tools.python_exe,
                "-B",
                "-m",
                "coverwhy_test_analytics",
                "--same-scope",
                "--group-manifest",
                str(junit_manifest_path),
                "--show-shards",
            ],
            cwd=repo_root,
            env=py_env,
            log_dir=log_dir,
            tag="test-analytics-shards",
        )
        receipt["exits"]["test_analytics_exit"] = ta_json_proc.returncode
        ta_json_path = reports_dir / "test-analytics.json"
        ta_text_path = reports_dir / "test-analytics-shards.txt"
        ta_summary: dict[str, Any] = {"status": "unavailable"}
        if ta_json_proc.stdout:
            ta_json_path.write_text(ta_json_proc.stdout, encoding="utf-8")
            ta_doc = json.loads(ta_json_proc.stdout)
            shard_states = [
                {
                    "run": row["run"],
                    "state": row["state"],
                    "issues": list(row["issues"]),
                    "shards": {name: info["state"] for name, info in sorted(row["shards"].items())},
                }
                for row in ta_doc["runs"]
            ]
            ta_summary = {
                "schema": ta_doc["schema"],
                "status": ta_doc["status"],
                "run_counts": ta_doc["run_counts"],
                "runs": shard_states,
            }
            receipt["artifacts"]["test_analytics"] = {
                "path": "reports/test-analytics.json",
                "sha256": sha256_file(ta_json_path),
            }
        if ta_text_proc.stdout:
            ta_text_path.write_text(ta_text_proc.stdout, encoding="utf-8")
        receipt["steps"]["grouped_junit_analytics"] = ta_summary

        # Step 5: Native coverage gates (coverwhy_policy.py) + mixed-unit baseline=null verification
        policy_cfg = workspace / "coverwhy-policy.json"
        policy_proc = run_cmd(
            [
                tools.python_exe,
                "-B",
                "-m",
                "coverwhy_policy",
                "--config",
                str(policy_cfg),
                "--root",
                str(workspace),
                "--expect-tested-commit",
                head_sha,
                "--json",
            ],
            cwd=repo_root,
            env=py_env,
            log_dir=log_dir,
            tag="policy-strict",
        )
        policy_out_path = reports_dir / "policy.json"
        policy_summary: dict[str, Any] = {"status": "unavailable", "exit_code": policy_proc.returncode}
        if policy_proc.stdout:
            policy_out_path.write_text(policy_proc.stdout, encoding="utf-8")
            policy_doc = json.loads(policy_proc.stdout)
            total_scope = policy_doc["scopes"]["total"]
            policy_summary = {
                "verdict": policy_doc["verdict"],
                "exit_code": policy_proc.returncode,
                "total_scope": {
                    "status": total_scope["status"],
                    "unit": total_scope["unit"],
                    "covered": total_scope["covered"],
                    "measured": total_scope["measured"],
                    "percent": total_scope["percent"],
                },
                "flag_scopes": {
                    name: {
                        "unit": row["unit"],
                        "covered": row["covered"],
                        "measured": row["measured"],
                        "percent": row["percent"],
                    }
                    for name, row in sorted(policy_doc["scopes"].items())
                    if name.startswith("flag:")
                },
            }
            receipt["artifacts"]["policy_report"] = {
                "path": "reports/policy.json",
                "sha256": sha256_file(policy_out_path),
            }
        receipt["exits"]["coverage_gate_exit"] = policy_proc.returncode
        receipt["steps"]["coverage_policy"] = policy_summary

        # Mixed baseline proof: only meaningful when both languages' reports are present.
        mixed_summary: dict[str, Any] = {"status": "skipped_incomplete_reports"}
        if cand_a["coverage_exists"] and cand_b["coverage_exists"] and go_res["coverage_exists"]:
            mixed_cfg = workspace / "coverwhy-policy-mixed-check.json"
            snap_path = reports_dir / "mixed-baseline.snapshot.json"
            snap_proc = run_cmd(
                [
                    tools.python_exe,
                    "-B",
                    "-m",
                    "coverwhy_policy",
                    "--config",
                    str(mixed_cfg),
                    "--root",
                    str(workspace),
                    "--commit",
                    head_sha,
                    "--advisory",
                    "--save-snapshot",
                    str(snap_path),
                    "--json",
                ],
                cwd=repo_root,
                env=py_env,
                log_dir=log_dir,
                tag="policy-mixed-snapshot",
            )
            if snap_proc.returncode == 0 and snap_path.is_file():
                snap_sha = sha256_file(snap_path)
                mixed_proc = run_cmd(
                    [
                        tools.python_exe,
                        "-B",
                        "-m",
                        "coverwhy_policy",
                        "--config",
                        str(mixed_cfg),
                        "--root",
                        str(workspace),
                        "--baseline",
                        str(snap_path),
                        "--expect-baseline-commit",
                        head_sha,
                        "--expect-baseline-sha256",
                        snap_sha,
                        "--json",
                    ],
                    cwd=repo_root,
                    env=py_env,
                    log_dir=log_dir,
                    tag="policy-mixed-baseline",
                )
                mixed_out_path = reports_dir / "policy-mixed-baseline.json"
                if mixed_proc.stdout:
                    mixed_out_path.write_text(mixed_proc.stdout, encoding="utf-8")
                    mixed_doc = json.loads(mixed_proc.stdout)
                    max_drop = {
                        row["scope"]: {
                            "status": row["status"],
                            "baseline": row["baseline"],
                            "actual": row["actual"],
                        }
                        for row in mixed_doc["checks"]
                        if row["rule"] == "max_drop_pp"
                    }
                    mixed_summary = {
                        "exit_code": mixed_proc.returncode,
                        "total_percent": mixed_doc["scopes"]["total"]["percent"],
                        "total_status": mixed_doc["scopes"]["total"]["status"],
                        "mixed_component_percent": mixed_doc["scopes"]["component:mixed"]["percent"],
                        "max_drop_checks": max_drop,
                    }
                    receipt["artifacts"]["mixed_baseline_policy"] = {
                        "path": "reports/policy-mixed-baseline.json",
                        "sha256": sha256_file(mixed_out_path),
                    }
                receipt["exits"]["mixed_baseline_policy_exit"] = mixed_proc.returncode
        receipt["steps"]["mixed_baseline_check"] = mixed_summary

        # Determine overall exit strictly preserving native failure, missing/duplicate shard, and gate exit.
        has_duplicate_shard = any(
            state == "duplicate"
            for run in ta_summary.get("runs", [])
            for state in run.get("shards", {}).values()
        )
        has_missing_shard = any(
            state == "missing"
            for run in ta_summary.get("runs", [])
            for state in run.get("shards", {}).values()
        )
        has_unavailable_shard = any(
            state == "unavailable"
            for run in ta_summary.get("runs", [])
            for state in run.get("shards", {}).values()
        )
        overall_exit = 0
        if (
            native_test_exit != 0
            or policy_proc.returncode != 0
            or cap_proc.returncode != 0
            or ta_json_proc.returncode != 0
            or has_duplicate_shard
            or has_missing_shard
            or has_unavailable_shard
        ):
            overall_exit = 1
        if scenario == "full_pass" and overall_exit == 0:
            receipt["status"] = "passed"
        elif scenario == "native_failure":
            receipt["status"] = "native_failed"
        elif scenario == "partial_group":
            receipt["status"] = "partial_group"
        elif scenario == "duplicate_shard":
            receipt["status"] = "duplicate_shard"
        else:
            receipt["status"] = "passed" if overall_exit == 0 else "failed"
        receipt["exits"]["overall_exit"] = overall_exit

    except JourneyError as exc:
        receipt["status"] = "preflight_failed"
        receipt["steps"]["preflight"] = {
            "status": "failed",
            "code": exc.code,
            "message": redact_text(str(exc), redactions),
            "hint": redact_text(exc.hint, redactions),
        }
        receipt["diagnostics"].append(
            {
                "code": exc.code,
                "message": redact_text(str(exc), redactions),
                "hint": redact_text(exc.hint, redactions),
            }
        )
        receipt["exits"]["overall_exit"] = exc.exit_code

    write_json(out_dir / "receipt.json", receipt)
    return receipt


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the W28 local CI journey calling real W28 modules without modifying source.",
    )
    parser.add_argument(
        "--scenario",
        choices=SCENARIOS,
        default="full_pass",
        help="journey scenario to execute (default: full_pass)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        required=True,
        help="fresh single-use output directory (refuses existing/symlink)",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="matching W28 CoverWhy checkout root",
    )
    parser.add_argument(
        "--inventory",
        type=Path,
        default=DEFAULT_INVENTORY,
        help="pinned expected job inventory JSON",
    )
    parser.add_argument(
        "--fixture-dir",
        type=Path,
        default=DEFAULT_FIXTURE_DIR,
        help="Python + Go native fixture directory",
    )
    parser.add_argument("--python", dest="python_override", default=None, help="explicit Python executable")
    parser.add_argument("--go-cmd", dest="go_override", default=None, help="explicit Go executable")
    parser.add_argument("--git-cmd", dest="git_override", default=None, help="explicit Git executable")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        receipt = execute_journey(
            scenario=args.scenario,
            out_dir=args.out_dir.absolute(),
            repo_root=args.repo_root.resolve(),
            inventory_path=args.inventory.resolve(),
            fixture_dir=args.fixture_dir.resolve(),
            python_override=args.python_override,
            go_override=args.go_override,
            git_override=args.git_override,
        )
    except JourneyError as exc:
        err = {"schema": RECEIPT_SCHEMA, "status": "refused", "code": exc.code, "message": str(exc), "hint": exc.hint}
        print(json.dumps(err, indent=2, sort_keys=True), file=sys.stderr)
        return exc.exit_code
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return int(receipt["exits"]["overall_exit"])


if __name__ == "__main__":
    raise SystemExit(main())
