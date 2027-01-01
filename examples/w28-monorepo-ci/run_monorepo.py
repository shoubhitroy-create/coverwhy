#!/usr/bin/env python3
"""Portable offline runner for the W28 mixed-language monorepo CI example.

Runs real native tests and coverage producers for Python, Go, Node.js, C/C++
(GCC/gcov), and Java (plain javac/java with honest offline JaCoCo detection),
retains artifacts even when native tests fail, keeps incompatible units
separate, refuses colliding/symlink output directories, and invokes W28's real
coverwhy_gcov.py and examples/selected-job-aggregate/{capture.py,review.py}.

Stdlib-only, Python 3.9+, zero network calls.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCHEMA = "coverwhy-w28-monorepo-run-v1"
DEFAULT_TIMEOUT_SECONDS = 120
NON_SECRET_ENV_ALLOWLIST = (
    "PATH", "HOME", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL", "USER", "LOGNAME",
    # Windows native executables can require SystemRoot when given a
    # replacement environment. Preserve ordinary OS/launcher settings too.
    "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
)
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_SAFE_JOB_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _scrub_text(text: str, extra_roots: Sequence[Path] = ()) -> str:
    """Remove local home directory paths and sensitive token-like strings."""
    cleaned = text
    candidates = []
    home = os.environ.get("HOME", "")
    if home and len(home) > 1:
        candidates.append(home)
    for root in extra_roots:
        s = str(root)
        if len(s) > 1:
            candidates.append(s)
    for prefix in sorted(set(candidates), key=len, reverse=True):
        cleaned = cleaned.replace(prefix, "<local-path>")
    cleaned = re.sub(r"(gh[pousr]_[A-Za-z0-9_]{12,}|sk-[A-Za-z0-9_-]{12,})", "<redacted>", cleaned)
    return cleaned


def _safe_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Build a minimal subprocess env without leaking unrelated secrets."""
    env: Dict[str, str] = {}
    for key in NON_SECRET_ENV_ALLOWLIST:
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # Propagate intentional failure probe for negative regression controls.
    fail_job = os.environ.get("COVERWHY_MONOREPO_FAIL_JOB")
    if fail_job and _SAFE_JOB_RE.match(fail_job):
        env["COVERWHY_MONOREPO_FAIL_JOB"] = fail_job
    if extra:
        env.update(extra)
    return env


def _run_cmd(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: Dict[str, str],
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        list(cmd),
        cwd=str(cwd),
        env=env,
        capture_output=True,
        check=False,
        timeout=timeout,
    )


def _find_tool(name: str, explicit: Optional[str] = None) -> Optional[str]:
    if explicit:
        p = Path(explicit)
        if p.is_file() and os.access(str(p), os.X_OK):
            return str(p)
        return None
    return shutil.which(name)


def _detect_jacoco_runtime_jars(search_dirs: Optional[Sequence[Path]] = None) -> Dict[str, List[str]]:
    """Detect real JaCoCo agent/CLI jars; ignores Gradle's plugin adapter jar."""
    roots: List[Path] = []
    if search_dirs is not None:
        roots.extend(search_dirs)
    else:
        home = Path.home()
        for candidate in (home / ".m2" / "repository", home / ".gradle" / "caches", Path("/usr/share/java")):
            if candidate.is_dir():
                roots.append(candidate)
    agent_jars: List[str] = []
    cli_jars: List[str] = []
    for root in roots:
        for dirpath, _dirnames, filenames in os.walk(str(root)):
            for fname in filenames:
                low = fname.lower()
                if not low.endswith(".jar"):
                    continue
                if low.startswith("gradle-jacoco-"):
                    continue
                if "jacocoagent" in low or low.startswith("org.jacoco.agent"):
                    agent_jars.append(os.path.join(dirpath, fname))
                elif "jacococli" in low or low.startswith("org.jacoco.cli"):
                    cli_jars.append(os.path.join(dirpath, fname))
    return {"agent_jars": sorted(set(agent_jars)), "cli_jars": sorted(set(cli_jars))}


def _create_exclusive_output_dir(output_dir: Path) -> Path:
    """Create output_dir exclusively; refuse existing files, dirs, or symlinks."""
    if os.path.lexists(str(output_dir)):
        raise ValueError("output directory already exists or is a symlink")
    parent = output_dir.parent
    if not parent.exists():
        parent.mkdir(parents=True, exist_ok=True)
    if not parent.is_dir():
        raise ValueError("output parent is not a directory")
    os.mkdir(str(output_dir), 0o700)
    return output_dir


def _write_log(path: Path, proc: subprocess.CompletedProcess[bytes], scrub_roots: Sequence[Path]) -> None:
    content = (
        f"exit_code={proc.returncode}\n"
        f"--- stdout ---\n{proc.stdout.decode('utf-8', errors='replace')}\n"
        f"--- stderr ---\n{proc.stderr.decode('utf-8', errors='replace')}\n"
    )
    path.write_text(_scrub_text(content, scrub_roots), encoding="utf-8")


def _rel(path: Optional[Path], base: Path) -> Optional[str]:
    if path is None:
        return None
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return path.name


def _run_python_job(
    workdir: Path,
    out_dir: Path,
    coverage_bin: Optional[str],
    pytest_bin: Optional[str],
) -> Dict[str, Any]:
    svc = workdir / "services" / "py-pricing"
    art = out_dir / "artifacts" / "py-pricing"
    art.mkdir(parents=True, exist_ok=False)
    cov_exe = _find_tool("coverage", coverage_bin)
    if not cov_exe:
        return {
            "job": "py-pricing",
            "language": "python",
            "format": "coverage-py",
            "unit": "lines",
            "status": "unavailable_offline_coverage_tool",
            "native_test_exit": None,
            "coverage_export_exit": None,
            "coverage_report": None,
            "junit_report": None,
            "error": "coverage.py executable not found",
        }
    cov_data = art / ".coverage"
    env = _safe_env({"COVERAGE_FILE": str(cov_data)})
    test_proc = _run_cmd(
        [cov_exe, "run", "--branch", "--include=pricing.py", "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"],
        cwd=svc,
        env=env,
    )
    _write_log(art / "test.log", test_proc, (workdir, out_dir))

    cov_json = art / "coverage.json"
    export_proc = _run_cmd([cov_exe, "json", "-o", str(cov_json)], cwd=svc, env=env)
    _write_log(art / "coverage-export.log", export_proc, (workdir, out_dir))
    report_ready = export_proc.returncode == 0 and cov_json.is_file() and cov_json.stat().st_size > 0

    junit_path: Optional[Path] = None
    pytest_exe = _find_tool("pytest", pytest_bin)
    junit_status = "skipped_tool_missing"
    if pytest_exe:
        candidate_junit = art / "junit.xml"
        # Run pytest only to produce JUnit XML without changing unittest exit authority.
        p_proc = _run_cmd(
            [pytest_exe, "-q", "-o", "cache_dir=" + str(art / ".pytest_cache"), "--junitxml=" + str(candidate_junit)],
            cwd=svc,
            env=_safe_env(),
        )
        _write_log(art / "pytest-junit.log", p_proc, (workdir, out_dir))
        if candidate_junit.is_file() and candidate_junit.stat().st_size > 0:
            junit_path = candidate_junit
            junit_status = "generated"
        else:
            junit_status = "export_failed"

    return {
        "job": "py-pricing",
        "language": "python",
        "format": "coverage-py",
        "unit": "lines",
        "status": "collected" if report_ready else "report_missing",
        "native_test_exit": test_proc.returncode,
        "coverage_export_exit": export_proc.returncode,
        "coverage_report": _rel(cov_json if report_ready else None, out_dir),
        "coverage_report_sha256": _sha256_file(cov_json) if report_ready else None,
        "junit_report": _rel(junit_path, out_dir),
        "junit_status": junit_status,
        "_abs_report": str(cov_json) if report_ready else None,
    }


def _run_go_job(workdir: Path, out_dir: Path, go_bin: Optional[str]) -> Dict[str, Any]:
    svc = workdir / "services" / "go-ledger"
    art = out_dir / "artifacts" / "go-ledger"
    art.mkdir(parents=True, exist_ok=False)
    go_exe = _find_tool("go", go_bin)
    if not go_exe:
        return {
            "job": "go-ledger",
            "language": "go",
            "format": "go",
            "unit": "statements",
            "status": "unavailable_offline_coverage_tool",
            "native_test_exit": None,
            "coverage_export_exit": None,
            "coverage_report": None,
            "error": "go executable not found",
        }
    cov_out = art / "coverage.out"
    gocache = art / ".gocache"
    gocache.mkdir(parents=True, exist_ok=True)
    env = _safe_env({
        "GOPROXY": "off",
        "GOSUMDB": "off",
        "GOTOOLCHAIN": "local",
        "GOCACHE": str(gocache),
    })
    proc = _run_cmd(
        [go_exe, "test", "-count=1", f"-coverprofile={cov_out}", "-json", "."],
        cwd=svc,
        env=env,
    )
    events_path = art / "go-test.jsonl"
    events_path.write_text(_scrub_text(proc.stdout.decode("utf-8", errors="replace"), (workdir, out_dir)), encoding="utf-8")
    _write_log(art / "test.log", proc, (workdir, out_dir))
    report_ready = cov_out.is_file() and cov_out.stat().st_size > 0
    return {
        "job": "go-ledger",
        "language": "go",
        "format": "go",
        "unit": "statements",
        "status": "collected" if report_ready else "report_missing",
        "native_test_exit": proc.returncode,
        "coverage_export_exit": 0 if report_ready else 2,
        "coverage_report": _rel(cov_out if report_ready else None, out_dir),
        "coverage_report_sha256": _sha256_file(cov_out) if report_ready else None,
        "test_events_report": _rel(events_path, out_dir),
        "_abs_report": str(cov_out) if report_ready else None,
    }


def _normalize_node_lcov_sf(lcov_path: Path, service_rel_prefix: str) -> None:
    """Keep Node v22 LCOV SF paths normalized relative to monorepo root."""
    lines = lcov_path.read_text(encoding="utf-8").splitlines(keepends=True)
    normalized: List[str] = []
    for line in lines:
        if line.startswith("SF:"):
            raw = line[3:].strip().replace("\\", "/")
            basename = raw.rsplit("/", 1)[-1]
            normalized.append(f"SF:{service_rel_prefix}/{basename}\n")
        else:
            normalized.append(line)
    lcov_path.write_text("".join(normalized), encoding="utf-8")


def _run_node_job(workdir: Path, out_dir: Path, node_bin: Optional[str]) -> Dict[str, Any]:
    svc = workdir / "services" / "node-billing"
    art = out_dir / "artifacts" / "node-billing"
    art.mkdir(parents=True, exist_ok=False)
    node_exe = _find_tool("node", node_bin)
    if not node_exe:
        return {
            "job": "node-billing",
            "language": "javascript",
            "format": "lcov",
            "unit": "lines",
            "status": "unavailable_offline_coverage_tool",
            "native_test_exit": None,
            "coverage_export_exit": None,
            "coverage_report": None,
            "junit_report": None,
            "error": "node executable not found",
        }
    lcov_raw = art / "lcov.raw.info"
    lcov_path = art / "lcov.info"
    junit_path = art / "junit.xml"
    proc = _run_cmd(
        [
            node_exe,
            "--test",
            "--experimental-test-coverage",
            "--test-coverage-exclude=*.test.js",
            "--test-reporter=lcov",
            f"--test-reporter-destination={lcov_raw}",
            "--test-reporter=junit",
            f"--test-reporter-destination={junit_path}",
            "billing.test.js",
        ],
        cwd=svc,
        env=_safe_env(),
    )
    _write_log(art / "test.log", proc, (workdir, out_dir))
    report_ready = False
    if lcov_raw.is_file() and lcov_raw.stat().st_size > 0:
        shutil.copyfile(str(lcov_raw), str(lcov_path))
        _normalize_node_lcov_sf(lcov_path, "services/node-billing")
        report_ready = lcov_path.stat().st_size > 0
    junit_ready = junit_path.is_file() and junit_path.stat().st_size > 0
    return {
        "job": "node-billing",
        "language": "javascript",
        "format": "lcov",
        "unit": "lines",
        "status": "collected" if report_ready else "report_missing",
        "native_test_exit": proc.returncode,
        "coverage_export_exit": 0 if report_ready else 2,
        "coverage_report": _rel(lcov_path if report_ready else None, out_dir),
        "coverage_report_sha256": _sha256_file(lcov_path) if report_ready else None,
        "junit_report": _rel(junit_path if junit_ready else None, out_dir),
        "_abs_report": str(lcov_path) if report_ready else None,
    }


def _run_native_c_job(
    workdir: Path,
    out_dir: Path,
    repo_root: Path,
    gcc_bin: Optional[str],
    gcov_bin: Optional[str],
    gcov_base_report: Optional[Path] = None,
) -> Dict[str, Any]:
    svc = workdir / "services" / "native-calc"
    art = out_dir / "artifacts" / "native-calc"
    build = art / "build-c"
    build.mkdir(parents=True, exist_ok=False)
    gcc_exe = _find_tool("gcc", gcc_bin)
    gcov_exe = _find_tool("gcov", gcov_bin)
    if not gcc_exe or not gcov_exe:
        return {
            "job": "native-calc",
            "language": "c",
            "format": "gcov-text",
            "unit": "observed physical source-line rows",
            "status": "unavailable_offline_coverage_tool",
            "native_test_exit": None,
            "coverage_export_exit": None,
            "coverage_report": None,
            "error": "gcc or gcov executable not found",
        }

    env = _safe_env()
    compile_c = _run_cmd(
        [gcc_exe, "--coverage", "-O0", "-Wall", "-Wextra", "-c", str(svc / "calc.c"), "-o", str(build / "calc.o")],
        cwd=build,
        env=env,
    )
    compile_t = _run_cmd(
        [gcc_exe, "--coverage", "-O0", "-Wall", "-Wextra", "-c", str(svc / "test_calc.c"), "-o", str(build / "test_calc.o")],
        cwd=build,
        env=env,
    )
    link = _run_cmd(
        [gcc_exe, "--coverage", str(build / "calc.o"), str(build / "test_calc.o"), "-o", str(build / "test_calc")],
        cwd=build,
        env=env,
    )
    _write_log(art / "compile.log", link, (workdir, out_dir))
    if compile_c.returncode != 0 or compile_t.returncode != 0 or link.returncode != 0:
        return {
            "job": "native-calc",
            "language": "c",
            "format": "gcov-text",
            "unit": "observed physical source-line rows",
            "status": "build_failed",
            "native_test_exit": compile_c.returncode or compile_t.returncode or link.returncode,
            "coverage_export_exit": 2,
            "coverage_report": None,
        }

    test_proc = _run_cmd([str(build / "test_calc")], cwd=build, env=env)
    _write_log(art / "test.log", test_proc, (workdir, out_dir))

    gcov_proc = _run_cmd([gcov_exe, "calc.o"], cwd=build, env=env)
    _write_log(art / "gcov.log", gcov_proc, (workdir, out_dir))
    gcov_text_path = build / "calc.c.gcov"
    report_ready = gcov_proc.returncode == 0 and gcov_text_path.is_file() and gcov_text_path.stat().st_size > 0

    # Probe native gcov JSON format version honestly (GCC 13 emits v1; W28 requires v2).
    json_probe = _run_cmd([gcov_exe, "-j", "-b", "-c", "-t", "calc.o"], cwd=build, env=env)
    gcov_json_version: Optional[str] = None
    gcov_json_compat = "unavailable"
    if json_probe.returncode == 0 and json_probe.stdout:
        try:
            payload = json.loads(json_probe.stdout.decode("utf-8"))
            ver = payload.get("format_version")
            gcov_json_version = str(ver) if ver is not None else None
            gcov_json_compat = "compatible_json_v2" if gcov_json_version == "2" else f"unsupported_json_v{gcov_json_version}_requires_v2"
            (art / "calc.gcov.json").write_bytes(json_probe.stdout)
        except (ValueError, UnicodeDecodeError):
            gcov_json_compat = "invalid_json_output"

    coverwhy_gcov_py = repo_root / "coverwhy_gcov.py"
    gcov_adapter_exit: Optional[int] = None
    gcov_adapter_out: Optional[Path] = None
    gcov_summary: Optional[Dict[str, Any]] = None
    baseline_mode = "external_base" if gcov_base_report else "self_observation_no_external_base"
    if report_ready and coverwhy_gcov_py.is_file():
        base_file = gcov_base_report if gcov_base_report else gcov_text_path
        adapter_proc = _run_cmd(
            [sys.executable, str(coverwhy_gcov_py), "--format", "text", "--base", str(base_file), "--head", str(gcov_text_path)],
            cwd=repo_root,
            env=_safe_env(),
        )
        gcov_adapter_exit = adapter_proc.returncode
        if adapter_proc.returncode == 0:
            gcov_adapter_out = art / "coverwhy-gcov-text.json"
            gcov_adapter_out.write_bytes(adapter_proc.stdout)
            try:
                parsed = json.loads(adapter_proc.stdout.decode("utf-8"))
                gcov_summary = {
                    "schema": parsed.get("schema"),
                    "status": parsed.get("status"),
                    "unit": parsed.get("unit"),
                    "before": parsed.get("before"),
                    "after": parsed.get("after"),
                    "native_summary_parity_established": parsed.get("native_summary_parity_established"),
                }
            except ValueError:
                gcov_summary = None

    return {
        "job": "native-calc",
        "language": "c",
        "format": "gcov-text",
        "unit": "observed physical source-line rows",
        "status": "collected" if report_ready else "report_missing",
        "native_test_exit": test_proc.returncode,
        "coverage_export_exit": 0 if (report_ready and gcov_adapter_exit == 0) else 2,
        "coverage_report": _rel(gcov_text_path if report_ready else None, out_dir),
        "coverage_report_sha256": _sha256_file(gcov_text_path) if report_ready else None,
        "gcno_present": (build / "calc.gcno").is_file(),
        "gcda_present": (build / "calc.gcda").is_file(),
        "gcov_json_format_version": gcov_json_version,
        "gcov_json_w28_compat": gcov_json_compat,
        "coverwhy_gcov_exit": gcov_adapter_exit,
        "coverwhy_gcov_report": _rel(gcov_adapter_out, out_dir),
        "coverwhy_gcov_baseline_mode": baseline_mode,
        "coverwhy_gcov_summary": gcov_summary,
    }


def _run_native_cpp_job(workdir: Path, out_dir: Path, repo_root: Path) -> Dict[str, Any]:
    svc = workdir / "services" / "native-calc"
    art = out_dir / "artifacts" / "native-calc-cpp"
    build = art / "build-cpp"
    build.mkdir(parents=True, exist_ok=False)
    gxx_exe = _find_tool("g++")
    gcov_exe = _find_tool("gcov")
    if not gxx_exe or not gcov_exe:
        return {
            "job": "native-calc-cpp",
            "language": "cpp",
            "format": "gcov-text",
            "unit": "observed physical source-line rows",
            "status": "unavailable_offline_coverage_tool",
            "native_test_exit": None,
            "coverage_export_exit": None,
            "coverage_report": None,
        }
    env = _safe_env()
    c1 = _run_cmd([gxx_exe, "--coverage", "-O0", "-Wall", "-Wextra", "-c", str(svc / "cpp_bonus.cpp"), "-o", str(build / "cpp_bonus.o")], cwd=build, env=env)
    c2 = _run_cmd([gxx_exe, "--coverage", "-O0", "-Wall", "-Wextra", "-c", str(svc / "test_cpp_bonus.cpp"), "-o", str(build / "test_cpp_bonus.o")], cwd=build, env=env)
    lk = _run_cmd([gxx_exe, "--coverage", str(build / "cpp_bonus.o"), str(build / "test_cpp_bonus.o"), "-o", str(build / "test_cpp_bonus")], cwd=build, env=env)
    if c1.returncode != 0 or c2.returncode != 0 or lk.returncode != 0:
        return {
            "job": "native-calc-cpp",
            "language": "cpp",
            "format": "gcov-text",
            "unit": "observed physical source-line rows",
            "status": "build_failed",
            "native_test_exit": c1.returncode or c2.returncode or lk.returncode,
            "coverage_export_exit": 2,
            "coverage_report": None,
        }
    test_proc = _run_cmd([str(build / "test_cpp_bonus")], cwd=build, env=env)
    _write_log(art / "test.log", test_proc, (workdir, out_dir))
    gcov_proc = _run_cmd([gcov_exe, "cpp_bonus.o"], cwd=build, env=env)
    _write_log(art / "gcov.log", gcov_proc, (workdir, out_dir))
    gcov_file = build / "cpp_bonus.cpp.gcov"
    report_ready = gcov_proc.returncode == 0 and gcov_file.is_file() and gcov_file.stat().st_size > 0
    adapter_exit: Optional[int] = None
    if report_ready and (repo_root / "coverwhy_gcov.py").is_file():
        ad = _run_cmd(
            [sys.executable, str(repo_root / "coverwhy_gcov.py"), "--format", "text", "--base", str(gcov_file), "--head", str(gcov_file)],
            cwd=repo_root,
            env=_safe_env(),
        )
        adapter_exit = ad.returncode
        if ad.returncode == 0:
            (art / "coverwhy-gcov-text.json").write_bytes(ad.stdout)
    return {
        "job": "native-calc-cpp",
        "language": "cpp",
        "format": "gcov-text",
        "unit": "observed physical source-line rows",
        "status": "collected" if report_ready else "report_missing",
        "native_test_exit": test_proc.returncode,
        "coverage_export_exit": 0 if (report_ready and adapter_exit == 0) else 2,
        "coverage_report": _rel(gcov_file if report_ready else None, out_dir),
        "coverwhy_gcov_exit": adapter_exit,
    }


def _run_java_job(workdir: Path, out_dir: Path) -> Dict[str, Any]:
    svc = workdir / "services" / "java-tax"
    art = out_dir / "artifacts" / "java-tax"
    classes = art / "classes"
    classes.mkdir(parents=True, exist_ok=False)
    javac_exe = _find_tool("javac")
    java_exe = _find_tool("java")
    jacoco_jars = _detect_jacoco_runtime_jars()
    has_jacoco = bool(jacoco_jars["agent_jars"] and jacoco_jars["cli_jars"])
    native_exit: Optional[int] = None
    if javac_exe and java_exe:
        env = _safe_env()
        src_main = svc / "src" / "main" / "java" / "tax" / "TaxCalc.java"
        src_test = svc / "src" / "test" / "java" / "tax" / "TaxCalcTest.java"
        c_proc = _run_cmd([javac_exe, "-d", str(classes), str(src_main), str(src_test)], cwd=svc, env=env)
        _write_log(art / "javac.log", c_proc, (workdir, out_dir))
        if c_proc.returncode != 0:
            native_exit = c_proc.returncode
        else:
            t_proc = _run_cmd([java_exe, "-cp", str(classes), "tax.TaxCalcTest"], cwd=svc, env=env)
            _write_log(art / "test.log", t_proc, (workdir, out_dir))
            native_exit = t_proc.returncode
    # Never fabricate a JaCoCo XML report when runtime jars are missing offline.
    status = "jacoco_runtime_available_unwired" if has_jacoco else "unavailable_offline_coverage_tool"
    return {
        "job": "java-tax",
        "language": "java",
        "format": "jacoco",
        "unit": "lines",
        "status": status,
        "native_test_exit": native_exit,
        "coverage_export_exit": None if not has_jacoco else 2,
        "coverage_report": None,
        "jacoco_agent_jars_found": len(jacoco_jars["agent_jars"]),
        "jacoco_cli_jars_found": len(jacoco_jars["cli_jars"]),
        "note": (
            "JaCoCo runtime jars (org.jacoco.agent, org.jacoco.cli) are unavailable offline; "
            "no JaCoCo XML report was generated. See services/java-tax/README.md and existing "
            "fixtures under tests/fixtures/branch-evidence/jacoco.jacocoxml."
        ),
    }


def _handoff_selected_job_aggregate(
    plan: Dict[str, Any],
    expected_jobs: Sequence[str],
    job_results: Dict[str, Dict[str, Any]],
    workdir: Path,
    out_dir: Path,
    repo_root: Path,
) -> Dict[str, Any]:
    """Invoke W28's real examples/selected-job-aggregate/{capture.py,review.py}."""
    capture_py = repo_root / "examples" / "selected-job-aggregate" / "capture.py"
    review_py = repo_root / "examples" / "selected-job-aggregate" / "review.py"
    if not capture_py.is_file() or not review_py.is_file():
        return {"status": "unavailable", "reason": "selected-job-aggregate example scripts not found"}

    compatible_expected: List[str] = []
    compatible_jobs: Dict[str, Any] = {}
    path_fixes: List[Dict[str, str]] = []

    for name in expected_jobs:
        spec = plan.get("jobs", {}).get(name, {})
        if not spec.get("selected_aggregate_compatible"):
            continue
        res = job_results.get(name)
        if not res or not res.get("_abs_report"):
            return {
                "status": "incomplete_inventory",
                "missing_compatible_job": name,
                "capture_exit": None,
                "review_exit": None,
                "mixed_combined_percent": None,
            }
        compatible_expected.append(name)
        compatible_jobs[name] = {
            "report": res["_abs_report"],
            "format": spec["format"],
            "configuration_file": str((workdir / spec["configuration_file"]).resolve()),
            "sources": spec["sources"],
        }
        if "path_fix" in spec:
            path_fixes.append(spec["path_fix"])

    if not compatible_expected:
        return {"status": "skipped_no_compatible_jobs", "mixed_combined_percent": None}

    collection_plan_path = out_dir / "collection-plan.json"
    manifest_out = out_dir / "selected-jobs.json"
    review_out = out_dir / "selected-jobs-review.json"
    collection_doc: Dict[str, Any] = {
        "schema_version": 1,
        "expected_jobs": compatible_expected,
        "jobs": compatible_jobs,
    }
    if path_fixes:
        collection_doc["path_fixes"] = path_fixes
    collection_plan_path.write_text(json.dumps(collection_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    cap_proc = _run_cmd(
        [sys.executable, str(capture_py), "--plan", str(collection_plan_path), "--source-root", str(workdir), "--output", str(manifest_out)],
        cwd=repo_root,
        env=_safe_env(),
    )
    _write_log(out_dir / "selected-job-capture.log", cap_proc, (workdir, out_dir))
    if cap_proc.returncode != 0:
        return {
            "status": "capture_failed",
            "capture_exit": cap_proc.returncode,
            "review_exit": None,
            "mixed_combined_percent": None,
        }

    rev_proc = _run_cmd(
        [sys.executable, str(review_py), "--manifest", str(manifest_out), "--source-root", str(workdir), "--json"],
        cwd=repo_root,
        env=_safe_env(),
    )
    _write_log(out_dir / "selected-job-review.log", rev_proc, (workdir, out_dir))
    if rev_proc.returncode != 0:
        return {
            "status": "review_failed",
            "capture_exit": cap_proc.returncode,
            "review_exit": rev_proc.returncode,
            "mixed_combined_percent": None,
        }

    review_out.write_bytes(rev_proc.stdout)
    observation = json.loads(rev_proc.stdout.decode("utf-8"))
    by_format = observation.get("coverage", {}).get("by_format", {})
    line_subset = observation.get("coverage", {}).get("line_subset", {})
    return {
        "status": "observed",
        "capture_exit": cap_proc.returncode,
        "review_exit": rev_proc.returncode,
        "schema": observation.get("schema"),
        "manifest": manifest_out.name,
        "review_json": review_out.name,
        "units_by_format": {fmt: row.get("unit") for fmt, row in sorted(by_format.items())},
        "by_format_summary": {
            fmt: {
                "unit": row.get("unit"),
                "covered": row.get("covered"),
                "measured": row.get("measured"),
                "percent": row.get("percent"),
                "status": row.get("status"),
            }
            for fmt, row in sorted(by_format.items())
        },
        "line_subset_native": line_subset.get("native"),
        "excluded_statement_flags": line_subset.get("excluded_statement_flags", []),
        "all_selected_flags_are_line_formats": line_subset.get("all_selected_flags_are_line_formats"),
        "mixed_combined_percent": None,
    }


def _render_markdown(summary: Dict[str, Any]) -> str:
    lines = [
        "# W28 Mixed-Language Monorepo CI Summary",
        "",
        f"- Schema: `{summary['schema']}`",
        f"- Commit: `{summary['commit_sha']}` (base: `{summary['base_ref']}`)",
        f"- Native test exit: `{summary['native_test_exit']}`",
        f"- Coverage gate exit: `{summary['coverage_gate_exit']}`",
        f"- Effective exit: `{summary['effective_exit']}`",
        f"- Missing required jobs: `{', '.join(summary['missing_required_jobs']) or 'none'}`",
        "- Mixed blended percentage: `null` (incompatible units kept separate)",
        "",
        "| Job | Lang | Format | Unit | Native Exit | Cov Export | Status |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name in sorted(summary["jobs"]):
        j = summary["jobs"][name]
        lines.append(
            f"| {name} | {j.get('language')} | {j.get('format')} | {j.get('unit')} | "
            f"{j.get('native_test_exit')} | {j.get('coverage_export_exit')} | {j.get('status')} |"
        )
    agg = summary.get("selected_job_aggregate", {})
    if agg.get("by_format_summary"):
        lines.extend(["", "## W28 Selected-Job Aggregate (Separate Units)", ""])
        for fmt, row in sorted(agg["by_format_summary"].items()):
            lines.append(f"- `{fmt}` ({row['unit']}): {row['covered']}/{row['measured']} ({row['percent']}%)")
        excluded = agg.get("excluded_statement_flags") or []
        lines.append(f"- Excluded statement flags from line subset: `{', '.join(excluded) or 'none'}`")
        lines.append("- Note: `gcov-text` is observed separately via `coverwhy_gcov.py`; `java-tax` is not fabricated offline.")
    return "\n".join(lines) + "\n"


def _strip_internal(result: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in result.items() if not k.startswith("_")}


def run_monorepo(
    *,
    workdir: Path,
    output_dir: Path,
    plan_path: Optional[Path] = None,
    repo_root: Optional[Path] = None,
    expected_jobs_override: Optional[List[str]] = None,
    omit_jobs: Optional[List[str]] = None,
    include_optional: bool = True,
    commit_sha: str = "unrecorded",
    base_ref: str = "unrecorded",
    gcov_base_report: Optional[Path] = None,
    coverage_bin: Optional[str] = None,
    pytest_bin: Optional[str] = None,
    go_bin: Optional[str] = None,
    node_bin: Optional[str] = None,
    gcc_bin: Optional[str] = None,
    gcov_bin: Optional[str] = None,
) -> Tuple[int, Dict[str, Any]]:
    workdir = workdir.resolve(strict=True)
    if not workdir.is_dir():
        raise ValueError("workdir must be an existing directory")
    resolved_plan_path = (plan_path or (workdir / "monorepo-plan.json")).resolve(strict=True)
    plan = json.loads(resolved_plan_path.read_text(encoding="utf-8"))
    if not isinstance(plan, dict) or plan.get("schema_version") != 1:
        raise ValueError("expected monorepo plan schema_version 1")
    if commit_sha != "unrecorded" and not _SHA_RE.match(commit_sha):
        raise ValueError("commit_sha must be 7-64 hex characters or 'unrecorded'")

    resolved_repo_root = (repo_root or Path(__file__).resolve().parents[2]).resolve(strict=True)
    _create_exclusive_output_dir(output_dir)

    expected_jobs = list(expected_jobs_override) if expected_jobs_override else list(plan["expected_jobs"])
    if not expected_jobs or len(set(expected_jobs)) != len(expected_jobs):
        raise ValueError("expected_jobs must be a nonempty distinct list")
    omit = set(omit_jobs or [])

    jobs_to_run = list(expected_jobs)
    if include_optional:
        for opt in plan.get("optional_jobs", []):
            if opt not in jobs_to_run:
                jobs_to_run.append(opt)

    runners = {
        "py-pricing": lambda: _run_python_job(workdir, output_dir, coverage_bin, pytest_bin),
        "go-ledger": lambda: _run_go_job(workdir, output_dir, go_bin),
        "node-billing": lambda: _run_node_job(workdir, output_dir, node_bin),
        "native-calc": lambda: _run_native_c_job(workdir, output_dir, resolved_repo_root, gcc_bin, gcov_bin, gcov_base_report),
        "native-calc-cpp": lambda: _run_native_cpp_job(workdir, output_dir, resolved_repo_root),
        "java-tax": lambda: _run_java_job(workdir, output_dir),
    }

    job_results: Dict[str, Dict[str, Any]] = {}
    for name in jobs_to_run:
        if name in omit or name not in runners:
            continue
        job_results[name] = runners[name]()

    missing_required: List[str] = []
    unavailable_required: List[str] = []
    native_nonzero_exits: List[int] = []
    cov_failures: List[str] = []

    for name in expected_jobs:
        res = job_results.get(name)
        if res is None:
            missing_required.append(name)
            continue
        if res.get("status") == "unavailable_offline_coverage_tool":
            unavailable_required.append(name)
            cov_failures.append(name)
        elif res.get("status") != "collected" or res.get("coverage_report") is None:
            cov_failures.append(name)
        n_exit = res.get("native_test_exit")
        if isinstance(n_exit, int) and n_exit != 0:
            native_nonzero_exits.append(n_exit)

    aggregate = _handoff_selected_job_aggregate(plan, expected_jobs, job_results, workdir, output_dir, resolved_repo_root)

    native_test_exit = native_nonzero_exits[0] if native_nonzero_exits else 0
    if missing_required or unavailable_required or cov_failures:
        coverage_gate_exit = 2
    elif aggregate.get("status") not in ("observed", "skipped_no_compatible_jobs"):
        coverage_gate_exit = 2
    else:
        coverage_gate_exit = 0

    # Critical invariant: a passing coverage gate NEVER masks a native test failure.
    effective_exit = native_test_exit if native_test_exit != 0 else coverage_gate_exit

    summary: Dict[str, Any] = {
        "schema": SCHEMA,
        "commit_sha": commit_sha,
        "base_ref": base_ref,
        "expected_jobs": expected_jobs,
        "omitted_jobs": sorted(omit),
        "missing_required_jobs": sorted(missing_required),
        "unavailable_required_jobs": sorted(unavailable_required),
        "coverage_incomplete_jobs": sorted(cov_failures),
        "native_test_exit": native_test_exit,
        "coverage_gate_exit": coverage_gate_exit,
        "effective_exit": effective_exit,
        "mixed_combined_percent": None,
        "jobs": {name: _strip_internal(res) for name, res in sorted(job_results.items())},
        "selected_job_aggregate": aggregate,
        "limits": [
            "Observed local artifacts only; no hosted CI provenance or upload attestation.",
            "Incompatible units (Python lines, Go statements, Node LCOV lines, gcov physical rows, JaCoCo lines) are never blended into one percentage.",
            "Missing or unavailable required jobs are reported distinctly (exit 2), never counted as 0%.",
            "A passing coverage observation never masks a non-zero native test exit code.",
        ],
    }

    (output_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    (output_dir / "summary.md").write_text(_render_markdown(summary), encoding="utf-8")
    return effective_exit, summary


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True, help="monorepo working directory containing services/ and monorepo-plan.json")
    parser.add_argument("--output-dir", type=Path, required=True, help="new single-use output directory (must not exist or be a symlink)")
    parser.add_argument("--plan", type=Path, default=None, help="explicit plan JSON path (defaults to <workdir>/monorepo-plan.json)")
    parser.add_argument("--repo-root", type=Path, default=None, help="CoverWhy W28 checkout root containing coverwhy_gcov.py and examples/selected-job-aggregate/")
    parser.add_argument("--expect-job", action="append", default=None, help="override required expected job list (repeatable)")
    parser.add_argument("--omit-job", action="append", default=None, help="simulate missing shard/job during collection (repeatable)")
    parser.add_argument("--skip-optional", action="store_true", help="skip optional jobs (native-calc-cpp, java-tax)")
    parser.add_argument("--commit", default="unrecorded", help="source commit SHA (hex) for provenance record")
    parser.add_argument("--base-ref", default="unrecorded", help="baseline reference label")
    parser.add_argument("--gcov-base-report", type=Path, default=None, help="optional baseline .gcov text report for coverwhy_gcov.py")
    parser.add_argument("--coverage-bin", default=None)
    parser.add_argument("--pytest-bin", default=None)
    parser.add_argument("--go-bin", default=None)
    parser.add_argument("--node-bin", default=None)
    parser.add_argument("--gcc-bin", default=None)
    parser.add_argument("--gcov-bin", default=None)
    args = parser.parse_args(argv)
    try:
        exit_code, summary = run_monorepo(
            workdir=args.workdir,
            output_dir=args.output_dir,
            plan_path=args.plan,
            repo_root=args.repo_root,
            expected_jobs_override=args.expect_job,
            omit_jobs=args.omit_job,
            include_optional=not args.skip_optional,
            commit_sha=args.commit,
            base_ref=args.base_ref,
            gcov_base_report=args.gcov_base_report,
            coverage_bin=args.coverage_bin,
            pytest_bin=args.pytest_bin,
            go_bin=args.go_bin,
            node_bin=args.node_bin,
            gcc_bin=args.gcc_bin,
            gcov_bin=args.gcov_bin,
        )
    except (ValueError, OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"w28-monorepo-runner: {exc}", file=sys.stderr)
        return 2
    print(
        f"w28-monorepo-runner: native_test_exit={summary['native_test_exit']} "
        f"coverage_gate_exit={summary['coverage_gate_exit']} effective_exit={exit_code}"
    )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
