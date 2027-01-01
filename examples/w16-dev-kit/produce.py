#!/usr/bin/env python3
"""Reproducible offline baseline/head report pair producer for CoverWhy W16 dev-kit.

Stdlib-only, Python 3.9+ compatible. Never downloads packages, never writes into
the kit source tree, and never overwrites an existing output directory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCHEMA_VERSION = "coverwhy-w16-dev-kit-manifest-v1"
ALL_RUNNABLE_LANGUAGES = ("python", "node", "go")
UNAVAILABLE_LANGUAGES: Dict[str, str] = {
    "java": (
        "unavailable_offline_coverage_tool: OpenJDK 21 is installed, but no "
        "JaCoCo agent/CLI jars or JUnit runtime jars are cached offline."
    ),
    "dotnet": (
        "unavailable_offline_coverage_tool: .NET SDK 10 is installed, but no "
        "offline NuGet cache exists for Microsoft.NET.Test.Sdk, test frameworks, "
        "or coverlet."
    ),
}
ALL_SCENARIOS = (
    "missing_scope",
    "changed_lines",
    "test_skip_failure",
    "absent_shard",
    "baseline_update",
    "safe_comparison",
)

KIT_DIR = Path(__file__).resolve().parent
PROJECTS_DIR = KIT_DIR / "projects"

SYNTH_COMMIT_PREV = "1111111111111111111111111111111111111111"
SYNTH_COMMIT_PROMOTED = "2222222222222222222222222222222222222222"
SYNTH_COMMIT_HEAD = "3333333333333333333333333333333333333333"
SYNTH_REPO = "example/w16-dev-kit"

_HOSTNAME_RE = re.compile(r'hostname="[^"]*"')
_SECRET_PATTERNS = (
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY"),
)


class KitError(RuntimeError):
    """Expected user/environment/integrity error with an explicit message."""

    def __init__(self, message: str, exit_code: int = 2) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def _offline_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PIP_NO_INDEX"] = "1"
    env["GOPROXY"] = "off"
    env["GOSUMDB"] = "off"
    env["GOTELEMETRY"] = "off"
    env["NO_COLOR"] = "1"
    if extra:
        env.update(extra)
    return env


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _read_shebang_python(script_path: str) -> Optional[str]:
    try:
        with open(script_path, "r", encoding="utf-8", errors="replace") as fh:
            first = fh.readline().strip()
    except OSError:
        return None
    if not first.startswith("#!"):
        return None
    parts = first[2:].strip().split()
    if not parts:
        return None
    exe = parts[0]
    if os.path.basename(exe) == "env" and len(parts) > 1:
        return shutil.which(parts[1])
    if os.path.isfile(exe) and os.access(exe, os.X_OK):
        return exe
    return None


def _python_can_import(python_exe: str, module: str, extra_pp: Optional[str] = None) -> bool:
    env = _offline_env({"PYTHONPATH": extra_pp} if extra_pp else None)
    try:
        proc = subprocess.run(
            [python_exe, "-c", f"import {module}"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            check=False,
        )
        return proc.returncode == 0
    except OSError:
        return False


def _site_packages_for(python_exe: str) -> Optional[str]:
    try:
        proc = subprocess.run(
            [python_exe, "-c", "import site; print(site.getsitepackages()[0])"],
            env=_offline_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=15,
            check=False,
        )
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    path = proc.stdout.strip()
    return path if path and os.path.isdir(path) else None


def resolve_python_toolchain(
    python_override: Optional[str],
    coverage_override: Optional[str],
    pytest_override: Optional[str],
) -> Dict[str, Any]:
    """Resolve python/coverage/pytest offline, handling separate pipx venvs."""
    base_py = python_override or sys.executable
    if not (os.path.isfile(base_py) and os.access(base_py, os.X_OK)):
        found = shutil.which(base_py)
        if not found:
            raise KitError(f"missing required tool: python interpreter '{base_py}'")
        base_py = found

    if not coverage_override and not pytest_override:
        if _python_can_import(base_py, "coverage") and _python_can_import(base_py, "pytest"):
            cov_py = base_py
            pyt_py = base_py
            extra_pp: Optional[str] = None
        else:
            cov_bin = shutil.which("coverage")
            pyt_bin = shutil.which("pytest")
            if not cov_bin or not pyt_bin:
                missing = []
                if not cov_bin:
                    missing.append("coverage")
                if not pyt_bin:
                    missing.append("pytest")
                raise KitError(
                    "missing required Python coverage/test tools: "
                    + ", ".join(missing)
                    + " (no network installs performed)"
                )
            cov_py = _read_shebang_python(cov_bin) or base_py
            pyt_py = _read_shebang_python(pyt_bin) or base_py
            if not _python_can_import(cov_py, "coverage"):
                raise KitError(f"coverage executable '{cov_bin}' cannot import coverage")
            if not _python_can_import(pyt_py, "pytest"):
                raise KitError(f"pytest executable '{pyt_bin}' cannot import pytest")
            extra_pp = None if cov_py == pyt_py else _site_packages_for(cov_py)
    else:
        cov_bin = coverage_override or shutil.which("coverage")
        pyt_bin = pytest_override or shutil.which("pytest")
        if not cov_bin or not (os.path.isfile(cov_bin) and os.access(cov_bin, os.X_OK)):
            raise KitError(f"missing required tool: coverage '{coverage_override or 'coverage'}'")
        if not pyt_bin or not (os.path.isfile(pyt_bin) and os.access(pyt_bin, os.X_OK)):
            raise KitError(f"missing required tool: pytest '{pytest_override or 'pytest'}'")
        cov_py = _read_shebang_python(cov_bin) or base_py
        pyt_py = _read_shebang_python(pyt_bin) or base_py
        if not _python_can_import(cov_py, "coverage"):
            raise KitError(f"coverage executable '{cov_bin}' cannot import coverage")
        if not _python_can_import(pyt_py, "pytest"):
            raise KitError(f"pytest executable '{pyt_bin}' cannot import pytest")
        extra_pp = None if cov_py == pyt_py else _site_packages_for(cov_py)

    env = _offline_env({"PYTHONPATH": extra_pp} if extra_pp else None)
    cov_ver = _run_version([pyt_py, "-m", "coverage", "--version"], env, "coverage")
    pyt_ver = _run_version([pyt_py, "-m", "pytest", "--version"], env, "pytest")
    py_ver = _run_version([pyt_py, "--version"], env, "python")
    return {
        "runner_python": pyt_py,
        "extra_pythonpath": extra_pp,
        "versions": {
            "python": py_ver.splitlines()[0].strip(),
            "coverage_py": cov_ver.splitlines()[0].strip(),
            "pytest": pyt_ver.splitlines()[0].strip(),
        },
    }


def _run_version(cmd: Sequence[str], env: Dict[str, str], label: str) -> str:
    try:
        proc = subprocess.run(
            list(cmd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=15,
            check=False,
        )
    except OSError as exc:
        raise KitError(f"failed to execute {label}: {exc}") from exc
    if proc.returncode != 0:
        raise KitError(f"{label} --version exited {proc.returncode}: {proc.stdout.strip()}")
    return proc.stdout.strip()


def resolve_binary(override: Optional[str], default_name: str, label: str) -> Tuple[str, str]:
    target = override or default_name
    exe = target if os.path.isfile(target) and os.access(target, os.X_OK) else shutil.which(target)
    if not exe:
        raise KitError(f"missing required tool: {label} '{target}'")
    flag = "version" if default_name == "go" else "--version"
    ver = _run_version([exe, flag], _offline_env(), label)
    return exe, ver.splitlines()[0].strip()


def _sanitize_junit(xml_text: str, sandbox_root: str) -> Tuple[str, List[str]]:
    sanitized: List[str] = []
    out = xml_text
    if _HOSTNAME_RE.search(out):
        new_out = _HOSTNAME_RE.sub('hostname="redacted-local"', out)
        if new_out != out:
            out = new_out
            sanitized.append("junit_hostname")
    if sandbox_root and sandbox_root in out:
        out = out.replace(sandbox_root, "redacted-sandbox")
        sanitized.append("sandbox_path")
    home = str(Path.home())
    if home and home in out:
        out = out.replace(home, "redacted-home")
        sanitized.append("home_path")
    return out, sanitized


def _sanitize_text(text: str, sandbox_root: str) -> Tuple[str, List[str]]:
    sanitized: List[str] = []
    out = text
    if sandbox_root and sandbox_root in out:
        out = out.replace(sandbox_root, "redacted-sandbox")
        sanitized.append("sandbox_path")
    home = str(Path.home())
    if home and home in out:
        out = out.replace(home, "redacted-home")
        sanitized.append("home_path")
    return out, sanitized


def _build_git_diff(old_file: Path, new_file: Path, rel_path: str) -> str:
    git_bin = shutil.which("git")
    if not git_bin:
        raise KitError("missing required tool: git (needed to generate unified diff)")
    with tempfile.TemporaryDirectory(prefix="w16-diff-") as td:
        tmp = Path(td)
        old_copy = tmp / "old"
        new_copy = tmp / "new"
        (old_copy / rel_path).parent.mkdir(parents=True, exist_ok=True)
        (new_copy / rel_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(old_file, old_copy / rel_path)
        shutil.copy2(new_file, new_copy / rel_path)
        proc = subprocess.run(
            [
                git_bin,
                "-c",
                "core.autocrlf=false",
                "diff",
                "--no-index",
                "--no-ext-diff",
                "--no-color",
                f"old/{rel_path}",
                f"new/{rel_path}",
            ],
            cwd=tmp,
            env=_offline_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode not in (0, 1):
            raise KitError(f"git diff --no-index failed ({proc.returncode}): {proc.stderr.strip()}")
        patch = proc.stdout
        patch = patch.replace(f"diff --git a/old/{rel_path} b/new/{rel_path}", f"diff --git a/{rel_path} b/{rel_path}")
        patch = patch.replace(f"--- a/old/{rel_path}", f"--- a/{rel_path}")
        patch = patch.replace(f"+++ b/new/{rel_path}", f"+++ b/{rel_path}")
        return patch


def _summarize_coverage_py_json(path: Path) -> Dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    files = data.get("files", {})
    covered = 0
    measured = 0
    file_names = sorted(files.keys())
    for info in files.values():
        summary = info.get("summary", {})
        covered += int(summary.get("covered_lines", 0))
        measured += int(summary.get("num_statements", 0))
    return {"files": file_names, "covered_lines": covered, "measured_lines": measured}


def _summarize_lcov(path: Path) -> Dict[str, Any]:
    files: List[str] = []
    covered = 0
    measured = 0
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.startswith("SF:"):
            files.append(raw[3:].strip().replace("\\", "/"))
        elif raw.startswith("LH:"):
            covered += int(raw[3:].strip())
        elif raw.startswith("LF:"):
            measured += int(raw[3:].strip())
    return {"files": sorted(files), "covered_lines": covered, "measured_lines": measured}


def _summarize_go_cover(path: Path) -> Dict[str, Any]:
    files = set()
    covered = 0
    measured = 0
    for raw in path.read_text(encoding="utf-8").splitlines():
        if not raw or raw.startswith("mode:"):
            continue
        parts = raw.split()
        if len(parts) != 3:
            continue
        file_part = parts[0].split(":", 1)[0]
        files.add(file_part)
        num_stmts = int(parts[1])
        count = int(parts[2])
        measured += num_stmts
        if count > 0:
            covered += num_stmts
    return {"files": sorted(files), "covered_statements": covered, "measured_statements": measured}


def _summarize_junit(path: Path) -> Dict[str, int]:
    root = ET.parse(path).getroot()
    counts = {"tests": 0, "passed": 0, "failure": 0, "error": 0, "skipped": 0}
    for tc in root.iter("testcase"):
        counts["tests"] += 1
        if tc.find("failure") is not None:
            counts["failure"] += 1
        elif tc.find("error") is not None:
            counts["error"] += 1
        elif tc.find("skipped") is not None:
            counts["skipped"] += 1
        else:
            counts["passed"] += 1
    return counts


def _summarize_go_test_json(path: Path) -> Dict[str, int]:
    counts = {"tests": 0, "passed": 0, "fail": 0, "skip": 0}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        ev = json.loads(line)
        if not ev.get("Test"):
            continue
        action = ev.get("Action")
        if action == "pass":
            counts["tests"] += 1
            counts["passed"] += 1
        elif action == "fail":
            counts["tests"] += 1
            counts["fail"] += 1
        elif action == "skip":
            counts["tests"] += 1
            counts["skip"] += 1
    return counts


def _run_python_snapshot(
    tc: Dict[str, Any],
    out_dir: Path,
    *,
    source_files: Dict[str, Path],
    test_files: Dict[str, Path],
    omit_extra: Sequence[str] = (),
    cov_name: str = "coverage.json",
    xml_name: Optional[str] = "coverage.xml",
    junit_name: Optional[str] = "junit.xml",
) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    extra_pp = tc["extra_pythonpath"]
    env = _offline_env({"PYTHONPATH": extra_pp} if extra_pp else None)
    py = tc["runner_python"]
    with tempfile.TemporaryDirectory(prefix="w16-py-") as td:
        work = Path(td)
        shutil.copy2(PROJECTS_DIR / "python" / "pyproject.toml", work / "pyproject.toml")
        for dest, src in source_files.items():
            (work / dest).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, work / dest)
        for dest, src in test_files.items():
            (work / dest).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, work / dest)

        omit_list = ["*_test.py", "test_*.py"] + list(omit_extra)
        omit_arg = ",".join(omit_list)
        test_args = sorted(test_files.keys())
        cmd = [py, "-m", "coverage", "run", f"--omit={omit_arg}", "-m", "pytest", "-q"]
        if junit_name:
            cmd.append(f"--junitxml={junit_name}")
        cmd.extend(test_args)
        proc = subprocess.run(
            cmd,
            cwd=work,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
            check=False,
        )
        native_exit = proc.returncode
        sanitized: List[str] = []

        cov_json_proc = subprocess.run(
            [py, "-m", "coverage", "json", "-o", cov_name],
            cwd=work,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
            check=False,
        )
        if cov_json_proc.returncode != 0 or not (work / cov_name).is_file():
            raise KitError(f"coverage json failed: {cov_json_proc.stderr.strip()}")
        raw_json, s1 = _sanitize_text((work / cov_name).read_text(encoding="utf-8"), str(work))
        sanitized.extend(s1)
        (out_dir / cov_name).write_text(raw_json, encoding="utf-8")

        result: Dict[str, Any] = {
            "native_exit_code": native_exit,
            "coverage": _summarize_coverage_py_json(out_dir / cov_name),
            "coverage_file": cov_name,
        }
        if xml_name:
            cov_xml_proc = subprocess.run(
                [py, "-m", "coverage", "xml", "-o", xml_name],
                cwd=work,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=30,
                check=False,
            )
            if cov_xml_proc.returncode != 0 or not (work / xml_name).is_file():
                raise KitError(f"coverage xml failed: {cov_xml_proc.stderr.strip()}")
            raw_xml, s2 = _sanitize_text((work / xml_name).read_text(encoding="utf-8"), str(work))
            sanitized.extend(s2)
            (out_dir / xml_name).write_text(raw_xml, encoding="utf-8")
            result["cobertura_file"] = xml_name
        if junit_name:
            junit_src = work / junit_name
            if not junit_src.is_file():
                raise KitError("pytest did not produce expected JUnit XML")
            raw_junit, s3 = _sanitize_junit(junit_src.read_text(encoding="utf-8"), str(work))
            sanitized.extend(s3)
            (out_dir / junit_name).write_text(raw_junit, encoding="utf-8")
            result["junit_file"] = junit_name
            result["tests"] = _summarize_junit(out_dir / junit_name)

        result["sanitized_fields"] = sorted(set(sanitized))
        return result


def _run_node_snapshot(
    node_bin: str,
    out_dir: Path,
    *,
    source_files: Dict[str, Path],
    test_files: Dict[str, Path],
    include_globs: Sequence[str],
    lcov_name: str = "lcov.info",
    junit_name: Optional[str] = "junit.xml",
) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="w16-node-") as td:
        work = Path(td)
        shutil.copy2(PROJECTS_DIR / "node" / "package.json", work / "package.json")
        for dest, src in source_files.items():
            (work / dest).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, work / dest)
        for dest, src in test_files.items():
            (work / dest).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, work / dest)

        cmd = [node_bin, "--test", "--experimental-test-coverage"]
        for glob_pat in include_globs:
            cmd.append(f"--test-coverage-include={glob_pat}")
        cmd.extend(["--test-reporter=lcov", f"--test-reporter-destination={work / lcov_name}"])
        if junit_name:
            cmd.extend(["--test-reporter=junit", f"--test-reporter-destination={work / junit_name}"])
        cmd.extend(sorted(test_files.keys()))

        proc = subprocess.run(
            cmd,
            cwd=work,
            env=_offline_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
            check=False,
        )
        if not (work / lcov_name).is_file():
            raise KitError(f"node did not produce {lcov_name}: {proc.stderr.strip()}")
        sanitized: List[str] = []
        raw_lcov, s1 = _sanitize_text((work / lcov_name).read_text(encoding="utf-8"), str(work))
        sanitized.extend(s1)
        (out_dir / lcov_name).write_text(raw_lcov, encoding="utf-8")

        result: Dict[str, Any] = {
            "native_exit_code": proc.returncode,
            "coverage": _summarize_lcov(out_dir / lcov_name),
            "coverage_file": lcov_name,
        }
        if junit_name:
            if not (work / junit_name).is_file():
                raise KitError(f"node did not produce {junit_name}: {proc.stderr.strip()}")
            raw_junit, s2 = _sanitize_junit((work / junit_name).read_text(encoding="utf-8"), str(work))
            sanitized.extend(s2)
            (out_dir / junit_name).write_text(raw_junit, encoding="utf-8")
            result["junit_file"] = junit_name
            result["tests"] = _summarize_junit(out_dir / junit_name)

        result["sanitized_fields"] = sorted(set(sanitized))
        return result


def _run_go_snapshot(
    go_bin: str,
    out_dir: Path,
    *,
    files: Dict[str, Path],
    packages: Sequence[str],
    cover_name: str = "coverage.out",
    json_log_name: Optional[str] = "go-test.json",
) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="w16-go-") as td:
        work = Path(td)
        shutil.copy2(PROJECTS_DIR / "go" / "go.mod", work / "go.mod")
        for dest, src in files.items():
            (work / dest).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, work / dest)

        cmd = [go_bin, "test", "-count=1", f"-coverprofile={cover_name}"]
        if json_log_name:
            cmd.append("-json")
        cmd.extend(packages)
        proc = subprocess.run(
            cmd,
            cwd=work,
            env=_offline_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=60,
            check=False,
        )
        if not (work / cover_name).is_file():
            raise KitError(f"go test did not produce {cover_name}: {proc.stderr.strip() or proc.stdout.strip()}")
        sanitized: List[str] = []
        raw_cov, s1 = _sanitize_text((work / cover_name).read_text(encoding="utf-8"), str(work))
        sanitized.extend(s1)
        (out_dir / cover_name).write_text(raw_cov, encoding="utf-8")

        result: Dict[str, Any] = {
            "native_exit_code": proc.returncode,
            "coverage": _summarize_go_cover(out_dir / cover_name),
            "coverage_file": cover_name,
        }
        if json_log_name:
            raw_json, s2 = _sanitize_text(proc.stdout, str(work))
            sanitized.extend(s2)
            (out_dir / json_log_name).write_text(raw_json, encoding="utf-8")
            result["test_log_file"] = json_log_name
            result["tests"] = _summarize_go_test_json(out_dir / json_log_name)
        result["sanitized_fields"] = sorted(set(sanitized))
        return result


def _maybe_create_baseline_manifest(
    coverwhy_root: Optional[Path],
    report_path: Path,
    bundle_dir: Path,
    fmt: str,
    commit_sha: str,
    toolchain: str,
    test_command: str,
    baseline_kind: str,
) -> Optional[str]:
    if not coverwhy_root:
        return None
    baseline_py = coverwhy_root / "baseline.py"
    if not baseline_py.is_file():
        return None
    cmd = [
        sys.executable,
        str(baseline_py),
        "create",
        "--report",
        str(report_path),
        "--bundle-dir",
        str(bundle_dir),
        "--commit-sha",
        commit_sha,
        "--repository",
        SYNTH_REPO,
        "--branch",
        "main",
        "--workflow",
        "w16-dev-kit-local",
        "--run-id",
        commit_sha[:8],
        "--format",
        fmt,
        "--toolchain",
        toolchain,
        "--test-command",
        test_command,
        "--test-status",
        "passed",
        "--baseline-kind",
        baseline_kind,
        "--json",
    ]
    proc = subprocess.run(
        cmd,
        env=_offline_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise KitError(f"baseline.py create failed ({proc.returncode}): {proc.stderr.strip()}")
    return (bundle_dir / "manifest.json").name


def _produce_python_scenario(
    tc: Dict[str, Any],
    scenario: str,
    dest: Path,
    coverwhy_root: Optional[Path],
) -> Dict[str, Any]:
    py_dir = PROJECTS_DIR / "python"
    src_both = {"billing.py": py_dir / "billing.py", "ledger.py": py_dir / "ledger.py"}
    tests_partial = {"billing_test.py": py_dir / "billing_test.py", "ledger_test.py": py_dir / "variants" / "ledger_partial_test.py"}
    tests_full = {"billing_test.py": py_dir / "billing_test.py", "ledger_test.py": py_dir / "ledger_test.py"}
    p = scenario
    if scenario == "missing_scope":
        base = _run_python_snapshot(tc, dest / "base", source_files=src_both, test_files=tests_partial)
        head = _run_python_snapshot(
            tc,
            dest / "head",
            source_files=src_both,
            test_files={"billing_test.py": py_dir / "billing_test.py"},
            omit_extra=("ledger.py",),
        )
        return {
            "runs": {"base": base, "head": head},
            "coverwhy_commands": {
                "published_0_8_0": [
                    "coverwhy missing_scope/python/base/coverage.json missing_scope/python/head/coverage.json --format coverage-py --strict-scope --explain"
                ],
                "private_w16_preview": [
                    "coverwhy-ci --coverage-base missing_scope/python/base/coverage.json --coverage-head missing_scope/python/head/coverage.json --strict-scope --mode strict"
                ],
            },
        }
    if scenario == "changed_lines":
        dest.mkdir(parents=True, exist_ok=True)
        patch = _build_git_diff(py_dir / "billing.py", py_dir / "variants" / "billing_cap_patch.py", "billing.py")
        (dest / "change.patch").write_text(patch, encoding="utf-8")
        src_root_dir = dest / "head-src"
        src_root_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(py_dir / "variants" / "billing_cap_patch.py", src_root_dir / "billing.py")
        base = _run_python_snapshot(
            tc, dest / "base", source_files={"billing.py": py_dir / "billing.py"}, test_files={"billing_test.py": py_dir / "billing_test.py"}
        )
        head_pass = _run_python_snapshot(
            tc,
            dest / "head-pass",
            source_files={"billing.py": py_dir / "variants" / "billing_cap_patch.py"},
            test_files={
                "billing_test.py": py_dir / "billing_test.py",
                "billing_cap_pass_test.py": py_dir / "variants" / "billing_cap_pass_test.py",
            },
        )
        head_fail = _run_python_snapshot(
            tc,
            dest / "head-fail",
            source_files={"billing.py": py_dir / "variants" / "billing_cap_patch.py"},
            test_files={
                "billing_test.py": py_dir / "billing_test.py",
                "billing_cap_fail_test.py": py_dir / "variants" / "billing_cap_fail_test.py",
            },
        )
        return {
            "patch_file": "change.patch",
            "source_root": "head-src",
            "runs": {"base": base, "head-pass": head_pass, "head-fail": head_fail},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy {p}/python/base/coverage.json {p}/python/head-pass/coverage.json --format coverage-py --diff {p}/python/change.patch --source-root {p}/python/head-src --min-changed-coverage 100",
                    f"coverwhy {p}/python/base/coverage.json {p}/python/head-fail/coverage.json --format coverage-py --diff {p}/python/change.patch --source-root {p}/python/head-src --min-changed-coverage 100",
                ],
                "private_w16_preview": [],
            },
        }
    if scenario == "test_skip_failure":
        base = _run_python_snapshot(tc, dest / "base", source_files={"billing.py": py_dir / "billing.py"}, test_files={"billing_test.py": py_dir / "billing_test.py"})
        head = _run_python_snapshot(
            tc,
            dest / "head",
            source_files={"billing.py": py_dir / "variants" / "billing_regression.py"},
            test_files={
                "billing_test.py": py_dir / "billing_test.py",
                "billing_skip_fail_test.py": py_dir / "variants" / "billing_skip_fail_test.py",
            },
        )
        return {
            "runs": {"base": base, "head": head},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy-tests {p}/python/base/junit.xml {p}/python/head/junit.xml --comparable --fail-on-regression"
                ],
                "private_w16_preview": [
                    f"coverwhy-ci --coverage-base {p}/python/base/coverage.json --junit-base {p}/python/base/junit.xml --coverage-head {p}/python/head/coverage.json --junit-head {p}/python/head/junit.xml --mode strict --native-exit-code 1 --native-test-status failed --min-coverage 80"
                ],
            },
        }
    if scenario == "absent_shard":
        dest.mkdir(parents=True, exist_ok=True)
        expected = {"expected_shards": ["shard-billing.json", "shard-ledger.json"], "missing_in_head": ["shard-ledger.json"]}
        _write_json(dest / "expected_shards.json", expected)
        base_billing = _run_python_snapshot(
            tc, dest / "base" / "shards", source_files={"billing.py": py_dir / "billing.py"}, test_files={"billing_test.py": py_dir / "billing_test.py"}, cov_name="shard-billing.json", xml_name=None, junit_name=None
        )
        base_ledger = _run_python_snapshot(
            tc, dest / "base" / "shards", source_files={"ledger.py": py_dir / "ledger.py"}, test_files={"ledger_test.py": py_dir / "variants" / "ledger_partial_test.py"}, cov_name="shard-ledger.json", xml_name=None, junit_name=None
        )
        head_billing = _run_python_snapshot(
            tc, dest / "head" / "shards", source_files={"billing.py": py_dir / "billing.py"}, test_files={"billing_test.py": py_dir / "billing_test.py"}, cov_name="shard-billing.json", xml_name=None, junit_name=None
        )
        return {
            "expected_shards_file": "expected_shards.json",
            "runs": {"base_shard_billing": base_billing, "base_shard_ledger": base_ledger, "head_shard_billing": head_billing},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy {p}/python/base/shards {p}/python/head/shards --format coverage-py --strict-scope"
                ],
                "private_w16_preview": [
                    f"coverwhy-ci --base {p}/python/base/shards --head {p}/python/head/shards --expect shard-billing.json --expect shard-ledger.json --mode strict"
                ],
            },
        }
    if scenario == "baseline_update":
        prev = _run_python_snapshot(tc, dest / "previous-base", source_files=src_both, test_files=tests_partial)
        promoted = _run_python_snapshot(tc, dest / "promoted-base", source_files=src_both, test_files=tests_full)
        head = _run_python_snapshot(tc, dest / "head", source_files=src_both, test_files=tests_full)
        prev_m = _maybe_create_baseline_manifest(
            coverwhy_root, dest / "previous-base" / "coverage.json", dest / "baseline-previous", "coverage-py", SYNTH_COMMIT_PREV, tc["versions"]["coverage_py"], "pytest -q", "previous-successful-run"
        )
        prom_m = _maybe_create_baseline_manifest(
            coverwhy_root, dest / "promoted-base" / "coverage.json", dest / "baseline-promoted", "coverage-py", SYNTH_COMMIT_PROMOTED, tc["versions"]["coverage_py"], "pytest -q", "base-tip"
        )
        return {
            "baseline_manifests_created": bool(prev_m and prom_m),
            "runs": {"previous_base": prev, "promoted_base": promoted, "head": head},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy-baseline verify --manifest {p}/python/baseline-previous/manifest.json --expected-commit {SYNTH_COMMIT_PROMOTED} --expected-repo {SYNTH_REPO}",
                    f"coverwhy-baseline verify --manifest {p}/python/baseline-promoted/manifest.json --expected-commit {SYNTH_COMMIT_PROMOTED} --expected-repo {SYNTH_REPO}",
                ],
                "private_w16_preview": [
                    f"coverwhy-baseline verify --manifest {p}/python/baseline-promoted/manifest.json --expected-commit {SYNTH_COMMIT_PROMOTED} --expected-repo {SYNTH_REPO} --expected-baseline-kind base-tip"
                ],
            },
        }
    if scenario == "safe_comparison":
        base = _run_python_snapshot(tc, dest / "base", source_files=src_both, test_files=tests_partial)
        head = _run_python_snapshot(tc, dest / "head", source_files=src_both, test_files=tests_full)
        return {
            "runs": {"base": base, "head": head},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy {p}/python/base/coverage.json {p}/python/head/coverage.json --format coverage-py --strict-scope --max-drop-pp 0 --explain --tests {p}/python/base/junit.xml {p}/python/head/junit.xml"
                ],
                "private_w16_preview": [],
            },
        }
    raise KitError(f"unknown scenario: {scenario}")


def _produce_node_scenario(
    node_bin: str,
    node_ver: str,
    scenario: str,
    dest: Path,
    coverwhy_root: Optional[Path],
) -> Dict[str, Any]:
    nd_dir = PROJECTS_DIR / "node"
    src_both = {"billing.js": nd_dir / "billing.js", "ledger.js": nd_dir / "ledger.js"}
    tests_partial = {"billing.test.js": nd_dir / "billing.test.js", "ledger.test.js": nd_dir / "variants" / "ledger_partial.test.js"}
    tests_full = {"billing.test.js": nd_dir / "billing.test.js", "ledger.test.js": nd_dir / "ledger.test.js"}
    p = scenario
    if scenario == "missing_scope":
        base = _run_node_snapshot(node_bin, dest / "base", source_files=src_both, test_files=tests_partial, include_globs=("billing.js", "ledger.js"))
        head = _run_node_snapshot(node_bin, dest / "head", source_files=src_both, test_files={"billing.test.js": nd_dir / "billing.test.js"}, include_globs=("billing.js",))
        return {
            "runs": {"base": base, "head": head},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy {p}/node/base/lcov.info {p}/node/head/lcov.info --format lcov --strict-scope --explain"
                ],
                "private_w16_preview": [],
            },
        }
    if scenario == "changed_lines":
        dest.mkdir(parents=True, exist_ok=True)
        patch = _build_git_diff(nd_dir / "billing.js", nd_dir / "variants" / "billing_cap_patch.js", "billing.js")
        (dest / "change.patch").write_text(patch, encoding="utf-8")
        src_root_dir = dest / "head-src"
        src_root_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(nd_dir / "variants" / "billing_cap_patch.js", src_root_dir / "billing.js")
        base = _run_node_snapshot(node_bin, dest / "base", source_files={"billing.js": nd_dir / "billing.js"}, test_files={"billing.test.js": nd_dir / "billing.test.js"}, include_globs=("billing.js",))
        head_pass = _run_node_snapshot(
            node_bin,
            dest / "head-pass",
            source_files={"billing.js": nd_dir / "variants" / "billing_cap_patch.js"},
            test_files={"billing.test.js": nd_dir / "billing.test.js", "billing_cap_pass.test.js": nd_dir / "variants" / "billing_cap_pass.test.js"},
            include_globs=("billing.js",),
        )
        head_fail = _run_node_snapshot(
            node_bin,
            dest / "head-fail",
            source_files={"billing.js": nd_dir / "variants" / "billing_cap_patch.js"},
            test_files={"billing.test.js": nd_dir / "billing.test.js", "billing_cap_fail.test.js": nd_dir / "variants" / "billing_cap_fail.test.js"},
            include_globs=("billing.js",),
        )
        return {
            "patch_file": "change.patch",
            "source_root": "head-src",
            "runs": {"base": base, "head-pass": head_pass, "head-fail": head_fail},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy {p}/node/base/lcov.info {p}/node/head-pass/lcov.info --format lcov --diff {p}/node/change.patch --source-root {p}/node/head-src --min-changed-coverage 100",
                    f"coverwhy {p}/node/base/lcov.info {p}/node/head-fail/lcov.info --format lcov --diff {p}/node/change.patch --source-root {p}/node/head-src --min-changed-coverage 100",
                ],
                "private_w16_preview": [],
            },
        }
    if scenario == "test_skip_failure":
        base = _run_node_snapshot(node_bin, dest / "base", source_files={"billing.js": nd_dir / "billing.js"}, test_files={"billing.test.js": nd_dir / "billing.test.js"}, include_globs=("billing.js",))
        head = _run_node_snapshot(
            node_bin,
            dest / "head",
            source_files={"billing.js": nd_dir / "variants" / "billing_regression.js"},
            test_files={"billing.test.js": nd_dir / "billing.test.js", "billing_skip_fail.test.js": nd_dir / "variants" / "billing_skip_fail.test.js"},
            include_globs=("billing.js",),
        )
        return {
            "runs": {"base": base, "head": head},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy-tests {p}/node/base/junit.xml {p}/node/head/junit.xml --comparable --fail-on-regression"
                ],
                "private_w16_preview": [
                    f"coverwhy-ci --coverage-base {p}/node/base/lcov.info --junit-base {p}/node/base/junit.xml --coverage-head {p}/node/head/lcov.info --junit-head {p}/node/head/junit.xml --mode strict --native-exit-code 1 --native-test-status failed --min-coverage 80"
                ],
            },
        }
    if scenario == "absent_shard":
        dest.mkdir(parents=True, exist_ok=True)
        expected = {"expected_shards": ["shard-billing.info", "shard-ledger.info"], "missing_in_head": ["shard-ledger.info"]}
        _write_json(dest / "expected_shards.json", expected)
        base_b = _run_node_snapshot(node_bin, dest / "base" / "shards", source_files={"billing.js": nd_dir / "billing.js"}, test_files={"billing.test.js": nd_dir / "billing.test.js"}, include_globs=("billing.js",), lcov_name="shard-billing.info", junit_name=None)
        base_l = _run_node_snapshot(node_bin, dest / "base" / "shards", source_files={"ledger.js": nd_dir / "ledger.js"}, test_files={"ledger.test.js": nd_dir / "variants" / "ledger_partial.test.js"}, include_globs=("ledger.js",), lcov_name="shard-ledger.info", junit_name=None)
        head_b = _run_node_snapshot(node_bin, dest / "head" / "shards", source_files={"billing.js": nd_dir / "billing.js"}, test_files={"billing.test.js": nd_dir / "billing.test.js"}, include_globs=("billing.js",), lcov_name="shard-billing.info", junit_name=None)
        return {
            "expected_shards_file": "expected_shards.json",
            "runs": {"base_shard_billing": base_b, "base_shard_ledger": base_l, "head_shard_billing": head_b},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy {p}/node/base/shards {p}/node/head/shards --format lcov --strict-scope"
                ],
                "private_w16_preview": [
                    f"coverwhy-ci --base {p}/node/base/shards --head {p}/node/head/shards --expect shard-billing.info --expect shard-ledger.info --mode strict"
                ],
            },
        }
    if scenario == "baseline_update":
        prev = _run_node_snapshot(node_bin, dest / "previous-base", source_files=src_both, test_files=tests_partial, include_globs=("billing.js", "ledger.js"))
        promoted = _run_node_snapshot(node_bin, dest / "promoted-base", source_files=src_both, test_files=tests_full, include_globs=("billing.js", "ledger.js"))
        head = _run_node_snapshot(node_bin, dest / "head", source_files=src_both, test_files=tests_full, include_globs=("billing.js", "ledger.js"))
        prev_m = _maybe_create_baseline_manifest(coverwhy_root, dest / "previous-base" / "lcov.info", dest / "baseline-previous", "lcov", SYNTH_COMMIT_PREV, node_ver, "node --test --experimental-test-coverage", "previous-successful-run")
        prom_m = _maybe_create_baseline_manifest(coverwhy_root, dest / "promoted-base" / "lcov.info", dest / "baseline-promoted", "lcov", SYNTH_COMMIT_PROMOTED, node_ver, "node --test --experimental-test-coverage", "base-tip")
        return {
            "baseline_manifests_created": bool(prev_m and prom_m),
            "runs": {"previous_base": prev, "promoted_base": promoted, "head": head},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy-baseline verify --manifest {p}/node/baseline-previous/manifest.json --expected-commit {SYNTH_COMMIT_PROMOTED} --expected-repo {SYNTH_REPO}",
                    f"coverwhy-baseline verify --manifest {p}/node/baseline-promoted/manifest.json --expected-commit {SYNTH_COMMIT_PROMOTED} --expected-repo {SYNTH_REPO}",
                ],
                "private_w16_preview": [],
            },
        }
    if scenario == "safe_comparison":
        base = _run_node_snapshot(node_bin, dest / "base", source_files=src_both, test_files=tests_partial, include_globs=("billing.js", "ledger.js"))
        head = _run_node_snapshot(node_bin, dest / "head", source_files=src_both, test_files=tests_full, include_globs=("billing.js", "ledger.js"))
        return {
            "runs": {"base": base, "head": head},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy {p}/node/base/lcov.info {p}/node/head/lcov.info --format lcov --strict-scope --max-drop-pp 0 --explain --tests {p}/node/base/junit.xml {p}/node/head/junit.xml"
                ],
                "private_w16_preview": [],
            },
        }
    raise KitError(f"unknown scenario: {scenario}")


def _produce_go_scenario(
    go_bin: str,
    go_ver: str,
    scenario: str,
    dest: Path,
    coverwhy_root: Optional[Path],
) -> Dict[str, Any]:
    go_dir = PROJECTS_DIR / "go"
    partial_files = {
        "billing/billing.go": go_dir / "billing" / "billing.go",
        "billing/billing_test.go": go_dir / "billing" / "billing_test.go",
        "ledger/ledger.go": go_dir / "ledger" / "ledger.go",
        "ledger/ledger_test.go": go_dir / "variants" / "ledger_partial_test.go",
    }
    full_files = {
        "billing/billing.go": go_dir / "billing" / "billing.go",
        "billing/billing_test.go": go_dir / "billing" / "billing_test.go",
        "ledger/ledger.go": go_dir / "ledger" / "ledger.go",
        "ledger/ledger_test.go": go_dir / "ledger" / "ledger_test.go",
    }
    billing_only = {
        "billing/billing.go": go_dir / "billing" / "billing.go",
        "billing/billing_test.go": go_dir / "billing" / "billing_test.go",
    }
    ledger_partial = {
        "ledger/ledger.go": go_dir / "ledger" / "ledger.go",
        "ledger/ledger_test.go": go_dir / "variants" / "ledger_partial_test.go",
    }
    p = scenario
    if scenario == "missing_scope":
        base = _run_go_snapshot(go_bin, dest / "base", files=partial_files, packages=("./...",))
        head = _run_go_snapshot(go_bin, dest / "head", files=billing_only, packages=("./billing",))
        return {
            "runs": {"base": base, "head": head},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy {p}/go/base/coverage.out {p}/go/head/coverage.out --format go --strict-scope --explain"
                ],
                "private_w16_preview": [],
            },
        }
    if scenario == "changed_lines":
        dest.mkdir(parents=True, exist_ok=True)
        patch = _build_git_diff(go_dir / "billing" / "billing.go", go_dir / "variants" / "billing_cap_patch.go", "billing/billing.go")
        (dest / "change.patch").write_text(patch, encoding="utf-8")
        base = _run_go_snapshot(go_bin, dest / "base", files=billing_only, packages=("./billing",))
        head_pass = _run_go_snapshot(
            go_bin,
            dest / "head-pass",
            files={
                "billing/billing.go": go_dir / "variants" / "billing_cap_patch.go",
                "billing/billing_test.go": go_dir / "billing" / "billing_test.go",
                "billing/billing_cap_pass_test.go": go_dir / "variants" / "billing_cap_pass_test.go",
            },
            packages=("./billing",),
        )
        head_fail = _run_go_snapshot(
            go_bin,
            dest / "head-fail",
            files={
                "billing/billing.go": go_dir / "variants" / "billing_cap_patch.go",
                "billing/billing_test.go": go_dir / "billing" / "billing_test.go",
                "billing/billing_cap_fail_test.go": go_dir / "variants" / "billing_cap_fail_test.go",
            },
            packages=("./billing",),
        )
        return {
            "patch_file": "change.patch",
            "changed_lines_mode": "unsupported_statement_format_refused",
            "runs": {"base": base, "head-pass": head_pass, "head-fail": head_fail},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy {p}/go/base/coverage.out {p}/go/head-fail/coverage.out --format go --diff {p}/go/change.patch --min-changed-coverage 100"
                ],
                "private_w16_preview": [],
            },
        }
    if scenario == "test_skip_failure":
        base = _run_go_snapshot(go_bin, dest / "base", files=billing_only, packages=("./billing",))
        head = _run_go_snapshot(
            go_bin,
            dest / "head",
            files={
                "billing/billing.go": go_dir / "variants" / "billing_regression.go",
                "billing/billing_test.go": go_dir / "billing" / "billing_test.go",
                "billing/billing_skip_fail_test.go": go_dir / "variants" / "billing_skip_fail_test.go",
            },
            packages=("./billing",),
        )
        return {
            "junit_xml": "unavailable_native_without_third_party",
            "runs": {"base": base, "head": head},
            "coverwhy_commands": {
                "published_0_8_0": [],
                "private_w16_preview": [
                    f"coverwhy-ci --coverage-base {p}/go/base/coverage.out --coverage-head {p}/go/head/coverage.out --mode strict --native-exit-code 1 --native-test-status failed --min-coverage 80"
                ],
            },
        }
    if scenario == "absent_shard":
        dest.mkdir(parents=True, exist_ok=True)
        expected = {"expected_shards": ["shard-billing.out", "shard-ledger.out"], "missing_in_head": ["shard-ledger.out"]}
        _write_json(dest / "expected_shards.json", expected)
        base_b = _run_go_snapshot(go_bin, dest / "base" / "shards", files=billing_only, packages=("./billing",), cover_name="shard-billing.out", json_log_name=None)
        base_l = _run_go_snapshot(go_bin, dest / "base" / "shards", files=ledger_partial, packages=("./ledger",), cover_name="shard-ledger.out", json_log_name=None)
        head_b = _run_go_snapshot(go_bin, dest / "head" / "shards", files=billing_only, packages=("./billing",), cover_name="shard-billing.out", json_log_name=None)
        return {
            "expected_shards_file": "expected_shards.json",
            "runs": {"base_shard_billing": base_b, "base_shard_ledger": base_l, "head_shard_billing": head_b},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy {p}/go/base/shards {p}/go/head/shards --format go --strict-scope"
                ],
                "private_w16_preview": [
                    f"coverwhy-ci --base {p}/go/base/shards --head {p}/go/head/shards --expect shard-billing.out --expect shard-ledger.out --mode strict"
                ],
            },
        }
    if scenario == "baseline_update":
        prev = _run_go_snapshot(go_bin, dest / "previous-base", files=partial_files, packages=("./...",))
        promoted = _run_go_snapshot(go_bin, dest / "promoted-base", files=full_files, packages=("./...",))
        head = _run_go_snapshot(go_bin, dest / "head", files=full_files, packages=("./...",))
        prev_m = _maybe_create_baseline_manifest(coverwhy_root, dest / "previous-base" / "coverage.out", dest / "baseline-previous", "go", SYNTH_COMMIT_PREV, go_ver, "go test -count=1 -coverprofile=coverage.out ./...", "previous-successful-run")
        prom_m = _maybe_create_baseline_manifest(coverwhy_root, dest / "promoted-base" / "coverage.out", dest / "baseline-promoted", "go", SYNTH_COMMIT_PROMOTED, go_ver, "go test -count=1 -coverprofile=coverage.out ./...", "base-tip")
        return {
            "baseline_manifests_created": bool(prev_m and prom_m),
            "runs": {"previous_base": prev, "promoted_base": promoted, "head": head},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy-baseline verify --manifest {p}/go/baseline-previous/manifest.json --expected-commit {SYNTH_COMMIT_PROMOTED} --expected-repo {SYNTH_REPO}",
                    f"coverwhy-baseline verify --manifest {p}/go/baseline-promoted/manifest.json --expected-commit {SYNTH_COMMIT_PROMOTED} --expected-repo {SYNTH_REPO}",
                ],
                "private_w16_preview": [],
            },
        }
    if scenario == "safe_comparison":
        base = _run_go_snapshot(go_bin, dest / "base", files=partial_files, packages=("./...",))
        head = _run_go_snapshot(go_bin, dest / "head", files=full_files, packages=("./...",))
        return {
            "runs": {"base": base, "head": head},
            "coverwhy_commands": {
                "published_0_8_0": [
                    f"coverwhy {p}/go/base/coverage.out {p}/go/head/coverage.out --format go --strict-scope --max-drop-pp 0 --explain"
                ],
                "private_w16_preview": [],
            },
        }
    raise KitError(f"unknown scenario: {scenario}")


def _validate_output_dir(raw: str) -> Path:
    candidate = Path(raw)
    if candidate.is_symlink() or os.path.lexists(candidate):
        raise KitError(f"output directory already exists (refusing to overwrite): {raw}", exit_code=2)
    parent = candidate.parent
    if not parent.exists():
        raise KitError(f"output parent directory does not exist: {parent}", exit_code=2)
    if parent.is_symlink():
        raise KitError(f"output parent directory must not be a symlink: {parent}", exit_code=2)
    resolved_parent = parent.resolve()
    resolved_target = resolved_parent / candidate.name
    try:
        resolved_target.relative_to(KIT_DIR)
        raise KitError(f"output directory must not be inside dev-kit source tree: {raw}", exit_code=2)
    except ValueError:
        pass
    return resolved_target


def _collect_artifacts(out_dir: Path) -> Dict[str, Dict[str, Any]]:
    artifacts: Dict[str, Dict[str, Any]] = {}
    home = str(Path.home())
    for item in sorted(out_dir.rglob("*")):
        if item.is_symlink():
            raise KitError(f"unexpected symlink inside output directory: {item}")
        if not item.is_file():
            continue
        rel = item.relative_to(out_dir).as_posix()
        if rel == "MANIFEST.json":
            continue
        raw = item.read_text(encoding="utf-8", errors="replace")
        if home and home in raw:
            raise KitError(f"refusing to emit leaked home path in artifact: {rel}")
        for pat in _SECRET_PATTERNS:
            if pat.search(raw):
                raise KitError(f"refusing to emit secret-like pattern in artifact: {rel}")
        artifacts[rel] = {
            "sha256": _sha256_file(item),
            "bytes": item.stat().st_size,
        }
    return artifacts


def verify_output_dir(raw_dir: str) -> Dict[str, Any]:
    root = Path(raw_dir)
    if not root.is_dir() or root.is_symlink():
        raise KitError(f"cannot verify non-directory or symlink: {raw_dir}", exit_code=1)
    manifest_path = root / "MANIFEST.json"
    if not manifest_path.is_file() or manifest_path.is_symlink():
        raise KitError(f"missing MANIFEST.json in {raw_dir}", exit_code=1)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise KitError(f"unreadable MANIFEST.json: {exc}", exit_code=1) from exc
    if manifest.get("schema") != SCHEMA_VERSION:
        raise KitError(f"unexpected manifest schema: {manifest.get('schema')}", exit_code=1)
    expected = manifest.get("artifacts")
    if not isinstance(expected, dict) or not expected:
        raise KitError("MANIFEST.json has no recorded artifacts", exit_code=1)

    actual = _collect_artifacts(root)
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    mismatched = sorted(
        k for k in (set(expected) & set(actual))
        if expected[k].get("sha256") != actual[k]["sha256"]
        or expected[k].get("bytes") != actual[k]["bytes"]
    )
    if missing or extra or mismatched:
        raise KitError(
            f"manifest verification failed: missing={missing} extra={extra} mismatched={mismatched}",
            exit_code=1,
        )
    return {
        "verified": True,
        "artifact_count": len(actual),
        "schema": SCHEMA_VERSION,
    }


def _find_coverwhy_root(override: Optional[str]) -> Optional[Path]:
    if override:
        p = Path(override).resolve()
        if not (p / "baseline.py").is_file():
            raise KitError(f"--coverwhy-root does not contain baseline.py: {override}", exit_code=2)
        return p
    candidate = KIT_DIR.parent.parent
    if (candidate / "baseline.py").is_file() and (candidate / "coverwhy.py").is_file():
        return candidate
    return None


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Produce reproducible offline multi-language baseline/head report pairs for CoverWhy."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out-dir", help="New output directory to create (must not exist).")
    mode.add_argument("--verify", help="Verify SHA-256 digests in an existing output directory's MANIFEST.json.")

    parser.add_argument(
        "--language",
        choices=("all", "python", "node", "go", "java", "dotnet"),
        default="all",
        help="Language to generate (default: all runnable offline languages).",
    )
    parser.add_argument(
        "--scenario",
        choices=("all",) + ALL_SCENARIOS,
        default="all",
        help="Scenario to generate (default: all).",
    )
    parser.add_argument("--coverwhy-root", help="Optional CoverWhy checkout root for baseline.py manifests.")
    parser.add_argument("--python-bin", help="Override Python interpreter path.")
    parser.add_argument("--coverage-bin", help="Override coverage executable path.")
    parser.add_argument("--pytest-bin", help="Override pytest executable path.")
    parser.add_argument("--node-bin", help="Override node executable path.")
    parser.add_argument("--go-bin", help="Override go executable path.")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary on stdout.")
    args = parser.parse_args(argv)

    try:
        if args.verify:
            result = verify_output_dir(args.verify)
            if args.json:
                print(json.dumps(result, indent=2, sort_keys=True))
            else:
                print(f"Verified {result['artifact_count']} artifacts against MANIFEST.json.")
            return 0

        if args.language in UNAVAILABLE_LANGUAGES:
            raise KitError(UNAVAILABLE_LANGUAGES[args.language], exit_code=3)

        out_dir = _validate_output_dir(args.out_dir)
        coverwhy_root = _find_coverwhy_root(args.coverwhy_root)
        languages = list(ALL_RUNNABLE_LANGUAGES) if args.language == "all" else [args.language]
        scenarios = list(ALL_SCENARIOS) if args.scenario == "all" else [args.scenario]

        tool_versions: Dict[str, Any] = {}
        py_tc: Optional[Dict[str, Any]] = None
        node_bin: Optional[str] = None
        node_ver: Optional[str] = None
        go_bin: Optional[str] = None
        go_ver: Optional[str] = None

        if "python" in languages:
            py_tc = resolve_python_toolchain(args.python_bin, args.coverage_bin, args.pytest_bin)
            tool_versions["python"] = py_tc["versions"]
        if "node" in languages:
            node_bin, node_ver = resolve_binary(args.node_bin, "node", "node")
            tool_versions["node"] = {"node": node_ver}
        if "go" in languages:
            go_bin, go_ver = resolve_binary(args.go_bin, "go", "go")
            tool_versions["go"] = {"go": go_ver}

        out_dir.mkdir(parents=True, exist_ok=False)
        scenario_results: Dict[str, Dict[str, Any]] = {}
        for scenario in scenarios:
            scenario_results[scenario] = {}
            for lang in languages:
                dest = out_dir / scenario / lang
                if lang == "python":
                    assert py_tc is not None
                    scenario_results[scenario][lang] = _produce_python_scenario(py_tc, scenario, dest, coverwhy_root)
                elif lang == "node":
                    assert node_bin is not None and node_ver is not None
                    scenario_results[scenario][lang] = _produce_node_scenario(node_bin, node_ver, scenario, dest, coverwhy_root)
                elif lang == "go":
                    assert go_bin is not None and go_ver is not None
                    scenario_results[scenario][lang] = _produce_go_scenario(go_bin, go_ver, scenario, dest, coverwhy_root)

        artifacts = _collect_artifacts(out_dir)
        manifest = {
            "schema": SCHEMA_VERSION,
            "network_required": False,
            "languages_executed": languages,
            "languages_unavailable_offline": UNAVAILABLE_LANGUAGES,
            "scenarios_executed": scenarios,
            "tool_versions": tool_versions,
            "baseline_manifests_available": coverwhy_root is not None,
            "results": scenario_results,
            "artifacts": artifacts,
        }
        _write_json(out_dir / "MANIFEST.json", manifest)

        summary = {
            "status": "ok",
            "languages": languages,
            "scenarios": scenarios,
            "artifact_count": len(artifacts),
            "unavailable_offline": sorted(UNAVAILABLE_LANGUAGES.keys()),
        }
        if args.json:
            print(json.dumps(summary, indent=2, sort_keys=True))
        else:
            print(
                f"Generated {len(artifacts)} hash-verified artifacts across "
                f"{len(languages)} language(s) x {len(scenarios)} scenario(s) in {out_dir}"
            )
        return 0
    except KitError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
