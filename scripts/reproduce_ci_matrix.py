#!/usr/bin/env python3
"""Offline reproduction harness for CoverWhy CI scenarios (stdlib only + native runners when available).

Runs completely inside a temporary directory with zero network calls, zero Codecov
accounts, and zero mutations to the repository.

Native toolchains invoked when present:
  - Go (`go test -coverprofile`) -> real base/head Go coverprofiles (source: "native")
  - Python `coverage` + `pytest --junitxml` -> real base/head coverage.py JSON & JUnit XML (source: "native")

Formats whose native runner is not invoked here (e.g., JS/TS LCOV, JVM/.NET Cobertura)
are explicitly labeled `source: "fixture"` whenever used or reported.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


@dataclass
class ToolchainInfo:
    python_bin: str
    python_version: str
    git_bin: Optional[str] = None
    git_version: Optional[str] = None
    go_bin: Optional[str] = None
    go_version: Optional[str] = None
    coverage_cmd: Optional[List[str]] = None
    coverage_version: Optional[str] = None
    pytest_cmd: Optional[List[str]] = None
    pytest_version: Optional[str] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "python": {"bin": self.python_bin, "version": self.python_version},
            "git": {"bin": self.git_bin, "version": self.git_version} if self.git_bin else None,
            "go": {"bin": self.go_bin, "version": self.go_version} if self.go_bin else None,
            "coverage": (
                {"cmd": self.coverage_cmd, "version": self.coverage_version}
                if self.coverage_cmd
                else None
            ),
            "pytest": (
                {"cmd": self.pytest_cmd, "version": self.pytest_version}
                if self.pytest_cmd
                else None
            ),
        }


@dataclass
class ScenarioResult:
    id: int
    name: str
    status: str  # "pass" | "fail" | "skip"
    source: str  # "native" | "fixture" | "mixed" | "n/a"
    duration_ms: float
    summary: str
    details: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "status": self.status,
            "source": self.source,
            "duration_ms": round(self.duration_ms, 2),
            "summary": self.summary,
            "details": self.details,
        }


def _run_cmd(
    cmd: List[str],
    *,
    cwd: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
    timeout: int = 60,
) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=merged_env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _first_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return ""


def _probe_cmd(candidates: List[List[str]], version_flag: str = "--version") -> Tuple[Optional[List[str]], Optional[str]]:
    for cmd in candidates:
        if not cmd:
            continue
        exe = cmd[0]
        if "/" in exe and not Path(exe).is_file():
            continue
        if "/" not in exe and shutil.which(exe) is None:
            continue
        try:
            proc = _run_cmd(cmd + [version_flag], timeout=10)
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode == 0:
            return cmd, _first_line(proc.stdout or proc.stderr)
    return None, None


def detect_toolchains() -> ToolchainInfo:
    py_ver = _first_line(_run_cmd([sys.executable, "--version"]).stdout) or sys.version.split()[0]
    git_cmd, git_ver = _probe_cmd([["git"]], "--version")
    go_cmd, go_ver = _probe_cmd([["go"]], "version")
    cov_cmd, cov_ver = _probe_cmd(
        [
            ["/opt/pipx/bin/coverage"],
            ["coverage"],
            [sys.executable, "-m", "coverage"],
        ],
        "--version",
    )
    pytest_cmd, pytest_ver = _probe_cmd(
        [
            ["/opt/pipx/bin/pytest"],
            ["pytest"],
            [sys.executable, "-m", "pytest"],
        ],
        "--version",
    )
    return ToolchainInfo(
        python_bin=sys.executable,
        python_version=py_ver,
        git_bin=git_cmd[0] if git_cmd else None,
        git_version=git_ver,
        go_bin=go_cmd[0] if go_cmd else None,
        go_version=go_ver,
        coverage_cmd=cov_cmd,
        coverage_version=cov_ver,
        pytest_cmd=pytest_cmd,
        pytest_version=pytest_ver,
    )


def _coverwhy_cmd(*args: str) -> List[str]:
    return [sys.executable, str(REPO_ROOT / "coverwhy.py"), *args]


def _baseline_cmd(*args: str) -> List[str]:
    return [sys.executable, str(REPO_ROOT / "baseline.py"), *args]


def _testhealth_cmd(*args: str) -> List[str]:
    return [sys.executable, str(REPO_ROOT / "testhealth.py"), *args]


def _summary_cmd() -> List[str]:
    return [sys.executable, "-I", str(REPO_ROOT / "summary.py")]


def _workspace_cmd(*args: str) -> List[str]:
    return [sys.executable, "-m", "coverwhy_workspace", *args]


def _write_text(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _generate_go_profiles(tmp: Path, tc: ToolchainInfo) -> Tuple[Path, Path, str]:
    """Generate base & head Go coverprofiles via `go test -coverprofile` when available."""
    base_dir = tmp / "go_base"
    head_dir = tmp / "go_head"
    base_out = tmp / "go_base.out"
    head_out = tmp / "go_head.out"

    if tc.go_bin:
        go_mod = "module example.com/demo\n\ngo 1.21\n"
        calc_go = (
            "package demo\n\n"
            "func Add(a, b int) int {\n"
            "\treturn a + b\n"
            "}\n\n"
            "func Sub(a, b int) int {\n"
            "\treturn a - b\n"
            "}\n"
        )
        test_base = (
            "package demo\n\n"
            'import "testing"\n\n'
            "func TestAdd(t *testing.T) {\n"
            "\tif Add(2, 3) != 5 { t.Fatal(\"bad\") }\n"
            "}\n"
        )
        test_head = (
            "package demo\n\n"
            'import "testing"\n\n'
            "func TestAdd(t *testing.T) {\n"
            "\tif Add(2, 3) != 5 { t.Fatal(\"bad\") }\n"
            "}\n\n"
            "func TestSub(t *testing.T) {\n"
            "\tif Sub(5, 3) != 2 { t.Fatal(\"bad\") }\n"
            "}\n"
        )
        _write_text(base_dir / "go.mod", go_mod)
        _write_text(base_dir / "calc.go", calc_go)
        _write_text(base_dir / "calc_test.go", test_base)
        _write_text(head_dir / "go.mod", go_mod)
        _write_text(head_dir / "calc.go", calc_go)
        _write_text(head_dir / "calc_test.go", test_head)

        p1 = _run_cmd([tc.go_bin, "test", f"-coverprofile={base_out}", "./..."], cwd=base_dir, env={"GOWORK": "off"})
        p2 = _run_cmd([tc.go_bin, "test", f"-coverprofile={head_out}", "./..."], cwd=head_dir, env={"GOWORK": "off"})
        if p1.returncode == 0 and p2.returncode == 0 and base_out.is_file() and head_out.is_file():
            return base_out, head_out, "native"

    # Honest fallback fixture if Go toolchain is unavailable.
    _write_text(
        base_out,
        "mode: set\n"
        "example.com/demo/calc.go:3.24,5.2 1 1\n"
        "example.com/demo/calc.go:7.24,9.2 1 0\n",
    )
    _write_text(
        head_out,
        "mode: set\n"
        "example.com/demo/calc.go:3.24,5.2 1 1\n"
        "example.com/demo/calc.go:7.24,9.2 1 1\n",
    )
    return base_out, head_out, "fixture"


def _generate_python_reports(tmp: Path, tc: ToolchainInfo) -> Tuple[Path, Path, Path, Path, str]:
    """Generate base & head coverage.py JSON + JUnit XML via native runners when available."""
    base_dir = tmp / "py_base"
    head_dir = tmp / "py_head"
    base_cov = tmp / "py_base.json"
    head_cov = tmp / "py_head.json"
    base_xml = tmp / "py_base.xml"
    head_xml = tmp / "py_head.xml"

    if tc.coverage_cmd and tc.pytest_cmd:
        mod_src = (
            "def add(a, b):\n"
            "    return a + b\n\n"
            "def sub(a, b):\n"
            "    return a - b\n"
        )
        test_base = (
            "import unittest\n"
            "from calc import add\n\n"
            "class CalcTests(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n"
        )
        test_head = (
            "import unittest\n"
            "from calc import add, sub\n\n"
            "class CalcTests(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n\n"
            "    def test_sub(self):\n"
            "        self.assertEqual(sub(5, 3), 2)\n"
        )
        for d, tsrc in ((base_dir, test_base), (head_dir, test_head)):
            _write_text(d / "calc.py", mod_src)
            _write_text(d / "test_calc.py", tsrc)

        r1 = _run_cmd(
            tc.coverage_cmd + ["run", "--source=calc", "-m", "unittest", "test_calc.py"],
            cwd=base_dir,
            env={"PYTHONPATH": str(base_dir)},
        )
        r2 = _run_cmd(tc.coverage_cmd + ["json", "-o", str(base_cov)], cwd=base_dir)
        r3 = _run_cmd(
            tc.pytest_cmd + [f"--junitxml={base_xml}", "test_calc.py"],
            cwd=base_dir,
        )
        r4 = _run_cmd(
            tc.coverage_cmd + ["run", "--source=calc", "-m", "unittest", "test_calc.py"],
            cwd=head_dir,
            env={"PYTHONPATH": str(head_dir)},
        )
        r5 = _run_cmd(tc.coverage_cmd + ["json", "-o", str(head_cov)], cwd=head_dir)
        r6 = _run_cmd(
            tc.pytest_cmd + [f"--junitxml={head_xml}", "test_calc.py"],
            cwd=head_dir,
        )
        if all(p.returncode == 0 for p in (r1, r2, r3, r4, r5, r6)) and all(
            f.is_file() for f in (base_cov, head_cov, base_xml, head_xml)
        ):
            return base_cov, head_cov, base_xml, head_xml, "native"

    # Honest fallback fixture if coverage/pytest is unavailable.
    _write_text(
        base_cov,
        json.dumps(
            {
                "meta": {"format": 3, "version": "7.0.0", "branch_coverage": False},
                "files": {
                    "calc.py": {
                        "executed_lines": [1, 2],
                        "summary": {"covered_lines": 2, "num_statements": 4},
                        "missing_lines": [4, 5],
                        "excluded_lines": [],
                    }
                },
            }
        ),
    )
    _write_text(
        head_cov,
        json.dumps(
            {
                "meta": {"format": 3, "version": "7.0.0", "branch_coverage": False},
                "files": {
                    "calc.py": {
                        "executed_lines": [1, 2, 4, 5],
                        "summary": {"covered_lines": 4, "num_statements": 4},
                        "missing_lines": [],
                        "excluded_lines": [],
                    }
                },
            }
        ),
    )
    _write_text(
        base_xml,
        '<?xml version="1.0" encoding="utf-8"?>'
        '<testsuite name="pytest" tests="1" failures="0" errors="0" skipped="0">'
        '<testcase classname="test_calc" name="test_add" file="test_calc.py" time="0.001"/>'
        "</testsuite>\n",
    )
    _write_text(
        head_xml,
        '<?xml version="1.0" encoding="utf-8"?>'
        '<testsuite name="pytest" tests="2" failures="0" errors="0" skipped="0">'
        '<testcase classname="test_calc" name="test_add" file="test_calc.py" time="0.001"/>'
        '<testcase classname="test_calc" name="test_sub" file="test_calc.py" time="0.001"/>'
        "</testsuite>\n",
    )
    return base_cov, head_cov, base_xml, head_xml, "fixture"


def _make_sample_baseline(
    tmp: Path,
    report: Path,
    *,
    commit_sha: str = "a" * 40,
    repo: str = "example/demo",
    toolchain: str = "go1.24.3",
    test_command: str = "go test -coverprofile=base.out ./...",
    bundle_name: str = "bundle",
) -> Tuple[Path, Path, str]:
    bundle_dir = tmp / bundle_name
    manifest_path = bundle_dir / "manifest.json"
    proc = _run_cmd(
        _baseline_cmd(
            "create",
            "--report",
            str(report),
            "--bundle-dir",
            str(bundle_dir),
            "--commit-sha",
            commit_sha,
            "--repository",
            repo,
            "--branch",
            "main",
            "--workflow",
            "ci.yml",
            "--toolchain",
            toolchain,
            "--test-command",
            test_command,
            "--json",
        )
    )
    if proc.returncode != 0:
        raise RuntimeError(f"baseline create failed ({proc.returncode}): {proc.stderr or proc.stdout}")
    manifest = json.loads(proc.stdout)
    return manifest_path, bundle_dir, manifest["config_hash"]


def scenario_1_go_native_and_baseline(tmp: Path, tc: ToolchainInfo) -> ScenarioResult:
    base_out, head_out, source = _generate_go_profiles(tmp, tc)
    diff = _run_cmd(_coverwhy_cmd(str(base_out), str(head_out), "--json", "--explain", "--strict-scope"))
    if diff.returncode != 0:
        return ScenarioResult(1, "go_native_compare_and_baseline", "fail", source, 0.0, f"coverwhy exited {diff.returncode}: {diff.stderr}")
    data = json.loads(diff.stdout)
    if data.get("delta_pp", 0) <= 0 or data.get("scope_changed") is not False:
        return ScenarioResult(1, "go_native_compare_and_baseline", "fail", source, 0.0, f"unexpected delta/scope: {data}")

    commit = "1" * 40
    manifest_path, _, cfg_hash = _make_sample_baseline(
        tmp,
        base_out,
        commit_sha=commit,
        toolchain=tc.go_version or "go-fixture",
        bundle_name="s1_bundle",
    )
    ver = _run_cmd(
        _baseline_cmd(
            "verify",
            "--manifest",
            str(manifest_path),
            "--expected-commit",
            commit,
            "--expected-repo",
            "example/demo",
            "--expected-format",
            "go",
            "--expected-config-hash",
            cfg_hash,
            "--expected-branch",
            "main",
            "--expected-workflow",
            "ci.yml",
            "--json",
        )
    )
    if ver.returncode != 0:
        return ScenarioResult(1, "go_native_compare_and_baseline", "fail", source, 0.0, f"baseline verify exited {ver.returncode}: {ver.stderr}")
    ver_data = json.loads(ver.stdout)
    if ver_data.get("verified") is not True or ver_data.get("status") != "ok":
        return ScenarioResult(1, "go_native_compare_and_baseline", "fail", source, 0.0, f"unexpected verify payload: {ver_data}")

    return ScenarioResult(
        1,
        "go_native_compare_and_baseline",
        "pass",
        source,
        0.0,
        f"before={data['before']} after={data['after']} delta_pp={data['delta_pp']:+.3f}; baseline verify=ok",
        details={"toolchain": tc.go_version or "fixture", "before": data["before"], "after": data["after"], "delta_pp": data["delta_pp"]},
    )


def scenario_2_python_native_cov_and_junit(tmp: Path, tc: ToolchainInfo) -> ScenarioResult:
    base_cov, head_cov, base_xml, head_xml, source = _generate_python_reports(tmp, tc)
    cov_proc = _run_cmd(_coverwhy_cmd(str(base_cov), str(head_cov), "--json", "--explain", "--strict-scope"))
    if cov_proc.returncode != 0:
        return ScenarioResult(2, "python_native_cov_and_junit", "fail", source, 0.0, f"coverwhy exited {cov_proc.returncode}: {cov_proc.stderr}")
    cov_data = json.loads(cov_proc.stdout)
    if cov_data.get("format") != "coverage-py" or cov_data.get("delta_pp", 0) <= 0:
        return ScenarioResult(2, "python_native_cov_and_junit", "fail", source, 0.0, f"unexpected coverage result: {cov_data}")

    th_proc = _run_cmd(_testhealth_cmd(str(base_xml), str(head_xml), "--json"))
    if th_proc.returncode != 0:
        return ScenarioResult(2, "python_native_cov_and_junit", "fail", source, 0.0, f"testhealth exited {th_proc.returncode}: {th_proc.stderr}")
    th_data = json.loads(th_proc.stdout)
    added = th_data.get("change_counts", {}).get("candidate_only", 0)
    if added < 1:
        return ScenarioResult(2, "python_native_cov_and_junit", "fail", source, 0.0, f"expected added test in JUnit diff, got: {th_data.get('change_counts')}")

    return ScenarioResult(
        2,
        "python_native_cov_and_junit",
        "pass",
        source,
        0.0,
        f"before={cov_data['before']} after={cov_data['after']} delta_pp={cov_data['delta_pp']:+.3f}; junit added={added}",
        details={
            "coverage_version": tc.coverage_version,
            "pytest_version": tc.pytest_version,
            "before": cov_data["before"],
            "after": cov_data["after"],
            "junit_change_counts": th_data.get("change_counts"),
        },
    )


def scenario_3_missing_shard(tmp: Path, tc: ToolchainInfo) -> ScenarioResult:
    # Coverage percentage rises from 40% (8/20) to 80% (8/10) while an entire uncovered shard disappears,
    # and the JUnit suite drops from 2 tests to 1 test.
    base_cov = _write_text(
        tmp / "s3_base.json",
        json.dumps(
            {
                "meta": {"format": 3, "version": "7.17.3"},
                "files": {
                    "pkg/api.py": {
                        "executed_lines": [1, 2, 3, 4, 5, 6, 7, 8],
                        "summary": {"covered_lines": 8, "num_statements": 10},
                        "missing_lines": [9, 10],
                        "excluded_lines": [],
                    },
                    "pkg/shard_b.py": {
                        "executed_lines": [],
                        "summary": {"covered_lines": 0, "num_statements": 10},
                        "missing_lines": list(range(1, 11)),
                        "excluded_lines": [],
                    },
                },
            }
        ),
    )
    head_cov = _write_text(
        tmp / "s3_head.json",
        json.dumps(
            {
                "meta": {"format": 3, "version": "7.17.3"},
                "files": {
                    "pkg/api.py": {
                        "executed_lines": [1, 2, 3, 4, 5, 6, 7, 8],
                        "summary": {"covered_lines": 8, "num_statements": 10},
                        "missing_lines": [9, 10],
                        "excluded_lines": [],
                    }
                },
            }
        ),
    )
    base_xml = _write_text(
        tmp / "s3_base.xml",
        '<?xml version="1.0" encoding="utf-8"?>'
        '<testsuite name="pytest" tests="2" failures="0" errors="0" skipped="0">'
        '<testcase classname="pkg.test_api" name="test_api" file="pkg/test_api.py" time="0.01"/>'
        '<testcase classname="pkg.test_shard_b" name="test_shard_b" file="pkg/test_shard_b.py" time="0.02"/>'
        "</testsuite>\n",
    )
    head_xml = _write_text(
        tmp / "s3_head.xml",
        '<?xml version="1.0" encoding="utf-8"?>'
        '<testsuite name="pytest" tests="1" failures="0" errors="0" skipped="0">'
        '<testcase classname="pkg.test_api" name="test_api" file="pkg/test_api.py" time="0.01"/>'
        "</testsuite>\n",
    )

    cov_proc = _run_cmd(_coverwhy_cmd(str(base_cov), str(head_cov), "--strict-scope", "--json", "--explain"))
    if cov_proc.returncode != 1:
        return ScenarioResult(3, "missing_shard_detection", "fail", "fixture", 0.0, f"expected coverwhy --strict-scope exit 1, got {cov_proc.returncode}")
    cov_data = json.loads(cov_proc.stdout)
    if not cov_data.get("scope_changed") or cov_data.get("delta_pp", 0) <= 0:
        return ScenarioResult(3, "missing_shard_detection", "fail", "fixture", 0.0, f"expected rising % with scope_changed=true, got {cov_data}")

    th_proc = _run_cmd(_testhealth_cmd(str(base_xml), str(head_xml), "--json"))
    if th_proc.returncode != 0:
        return ScenarioResult(3, "missing_shard_detection", "fail", "fixture", 0.0, f"testhealth exited {th_proc.returncode}: {th_proc.stderr}")
    th_data = json.loads(th_proc.stdout)
    missing = th_data.get("change_counts", {}).get("baseline_only", 0)
    if missing != 1:
        return ScenarioResult(3, "missing_shard_detection", "fail", "fixture", 0.0, f"expected 1 missing test, got {th_data.get('change_counts')}")

    return ScenarioResult(
        3,
        "missing_shard_detection",
        "pass",
        "fixture",
        0.0,
        f"strict-scope exit=1; delta_pp={cov_data['delta_pp']:+.3f} (8/20 -> 8/10); missing_tests={missing}",
        details={"before": cov_data["before"], "after": cov_data["after"], "delta_pp": cov_data["delta_pp"], "missing_tests": missing},
    )


def scenario_4_native_failure_preserved(tmp: Path, tc: ToolchainInfo) -> ScenarioResult:
    ci_mod = REPO_ROOT / "coverwhy_ci.py"
    if not ci_mod.is_file():
        return ScenarioResult(
            4,
            "native_failure_preserved_under_passing_coverage",
            "skip",
            "n/a",
            0.0,
            "skipped: awaits ci-core integration (coverwhy_ci.py not present in this branch)",
        )

    cov_base = _write_text(
        tmp / "s4_base.out",
        "mode: set\nexample.com/demo/calc.go:3.1,4.2 1 1\n",
    )
    cov_head = _write_text(
        tmp / "s4_head.out",
        "mode: set\nexample.com/demo/calc.go:3.1,4.2 1 1\n",
    )
    proc = _run_cmd(
        [
            sys.executable,
            str(ci_mod),
            "--coverage-base",
            str(cov_base),
            "--coverage-head",
            str(cov_head),
            "--mode",
            "strict",
            "--native-exit-code",
            "1",
            "--native-test-status",
            "failed",
            "--json",
        ]
    )
    if proc.returncode == 0:
        return ScenarioResult(4, "native_failure_preserved_under_passing_coverage", "fail", "fixture", 0.0, "coverwhy_ci.py returned 0 despite native-exit-code=1")
    return ScenarioResult(
        4,
        "native_failure_preserved_under_passing_coverage",
        "pass",
        "fixture",
        0.0,
        f"coverwhy_ci.py preserved non-zero exit ({proc.returncode}) under passing coverage",
        details={"exit_code": proc.returncode},
    )


def scenario_5_duplicate_and_identical_reports(tmp: Path, tc: ToolchainInfo) -> ScenarioResult:
    base_dir = tmp / "s5_base"
    head_dir = tmp / "s5_head"
    same_content = "mode: set\nexample.com/demo/a.go:1.1,2.2 1 1\n"
    _write_text(base_dir / "coverage" / "unit.out", same_content)
    _write_text(head_dir / "coverage" / "unit.out", same_content)

    # Identical bytes across base and head snapshots.
    pair_identical = _run_cmd(_workspace_cmd("pair", str(base_dir), str(head_dir), "--json"))
    if pair_identical.returncode != 0:
        return ScenarioResult(5, "duplicate_and_identical_reports", "fail", "fixture", 0.0, f"workspace pair exited {pair_identical.returncode}: {pair_identical.stderr}")
    ident_data = json.loads(pair_identical.stdout)
    reasons = [m.get("reason", "") for m in ident_data.get("matches", [])]
    if not any("identical bytes" in r for r in reasons):
        return ScenarioResult(5, "duplicate_and_identical_reports", "fail", "fixture", 0.0, f"did not flag identical bytes: {ident_data}")

    # Duplicate bytes within a single snapshot.
    _write_text(head_dir / "coverage" / "unit_copy.out", same_content)
    pair_dup = _run_cmd(_workspace_cmd("pair", str(base_dir), str(head_dir), "--json"))
    if pair_dup.returncode != 0:
        return ScenarioResult(5, "duplicate_and_identical_reports", "fail", "fixture", 0.0, f"workspace pair (dup) exited {pair_dup.returncode}: {pair_dup.stderr}")
    dup_data = json.loads(pair_dup.stdout)
    dup_matches = dup_data.get("matches", [])
    if not any(m.get("status") == "ambiguous" and "duplicate bytes" in m.get("reason", "") for m in dup_matches):
        return ScenarioResult(5, "duplicate_and_identical_reports", "fail", "fixture", 0.0, f"did not flag duplicate bytes within snapshot: {dup_data}")

    return ScenarioResult(
        5,
        "duplicate_and_identical_reports",
        "pass",
        "fixture",
        0.0,
        "flagged identical bytes across snapshots and ambiguous duplicate bytes within snapshot",
        details={"identical_reasons": reasons, "duplicate_statuses": [m.get("status") for m in dup_matches]},
    )


def scenario_6_wrong_source_sha(tmp: Path, tc: ToolchainInfo) -> ScenarioResult:
    report = _write_text(tmp / "s6_base.out", "mode: set\nexample.com/demo/a.go:1.1,2.2 1 1\n")
    manifest_path, _, cfg_hash = _make_sample_baseline(tmp, report, commit_sha="a" * 40, bundle_name="s6_bundle")
    ver = _run_cmd(
        _baseline_cmd(
            "verify",
            "--manifest",
            str(manifest_path),
            "--expected-commit",
            "b" * 40,
            "--expected-repo",
            "example/demo",
            "--expected-config-hash",
            cfg_hash,
            "--json",
        )
    )
    if ver.returncode != 1:
        return ScenarioResult(6, "wrong_source_sha_rejected", "fail", "fixture", 0.0, f"expected exit 1 for mismatched SHA, got {ver.returncode}")
    data = json.loads(ver.stdout)
    if data.get("verified") is not False or data.get("status") != "mismatch":
        return ScenarioResult(6, "wrong_source_sha_rejected", "fail", "fixture", 0.0, f"unexpected verify output: {data}")
    return ScenarioResult(
        6,
        "wrong_source_sha_rejected",
        "pass",
        "fixture",
        0.0,
        f"exit=1 status={data['status']} reasons={data['reasons']}",
        details={"status": data["status"], "reasons": data["reasons"]},
    )


def scenario_7_stale_baseline(tmp: Path, tc: ToolchainInfo) -> ScenarioResult:
    import baseline

    report = _write_text(tmp / "s7_base.out", "mode: set\nexample.com/demo/a.go:1.1,2.2 1 1\n")
    commit = "c" * 40
    manifest_path, _, cfg_hash = _make_sample_baseline(tmp, report, commit_sha=commit, bundle_name="s7_bundle")
    future_now = datetime.now(timezone.utc) + timedelta(days=30)
    result = baseline.verify_baseline(
        manifest_path=manifest_path,
        expected_commit=commit,
        expected_repo="example/demo",
        expected_config_hash=cfg_hash,
        max_age_days=14,
        now=future_now,
    )
    if result.get("verified") is not False or result.get("status") != "stale":
        return ScenarioResult(7, "stale_baseline_rejected", "fail", "fixture", 0.0, f"expected stale rejection, got {result}")
    return ScenarioResult(
        7,
        "stale_baseline_rejected",
        "pass",
        "fixture",
        0.0,
        f"verified=False status={result['status']} reasons={result['reasons']}",
        details={"status": result["status"], "reasons": result["reasons"]},
    )


def scenario_8_zip_path_traversal(tmp: Path, tc: ToolchainInfo) -> ScenarioResult:
    import baseline

    evil_zip = tmp / "s8_traversal.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escape.txt", "pwned")
        zf.writestr("manifest.json", "{}")
    dest = tmp / "s8_extracted"
    try:
        baseline._safe_extract_bundle_zip(evil_zip, dest)
    except baseline.BaselineError as exc:
        if (tmp / "escape.txt").exists() or dest.exists():
            return ScenarioResult(8, "zip_path_traversal_rejected", "fail", "fixture", 0.0, "rejected error raised, but file/dest materialized")
        return ScenarioResult(
            8,
            "zip_path_traversal_rejected",
            "pass",
            "fixture",
            0.0,
            f"BaselineError({exc.status}): {exc}",
            details={"status": exc.status, "message": str(exc)},
        )
    return ScenarioResult(8, "zip_path_traversal_rejected", "fail", "fixture", 0.0, "expected BaselineError for ../escape.txt")


def scenario_9_shallow_clone_detection(tmp: Path, tc: ToolchainInfo) -> ScenarioResult:
    if not tc.git_bin:
        return ScenarioResult(9, "shallow_clone_detection", "skip", "n/a", 0.0, "skipped: git not installed")
    origin = tmp / "s9_origin"
    shallow = tmp / "s9_shallow"
    origin.mkdir()
    git_env = {
        "GIT_AUTHOR_NAME": "CoverWhy",
        "GIT_AUTHOR_EMAIL": "dev@example.com",
        "GIT_COMMITTER_NAME": "CoverWhy",
        "GIT_COMMITTER_EMAIL": "dev@example.com",
    }
    for cmd in (
        [tc.git_bin, "init", "-b", "main"],
    ):
        p = _run_cmd(cmd, cwd=origin, env=git_env)
        if p.returncode != 0:
            return ScenarioResult(9, "shallow_clone_detection", "fail", "native", 0.0, f"git init failed: {p.stderr}")
    _write_text(origin / "f.txt", "one\n")
    _run_cmd([tc.git_bin, "add", "f.txt"], cwd=origin, env=git_env)
    _run_cmd([tc.git_bin, "commit", "-m", "c1"], cwd=origin, env=git_env)
    _write_text(origin / "f.txt", "one\ntwo\n")
    _run_cmd([tc.git_bin, "add", "f.txt"], cwd=origin, env=git_env)
    _run_cmd([tc.git_bin, "commit", "-m", "c2"], cwd=origin, env=git_env)

    # `file://` forces git to perform a real shallow clone locally.
    clone = _run_cmd([tc.git_bin, "clone", "--depth=1", origin.as_uri(), str(shallow)], env=git_env)
    if clone.returncode != 0:
        return ScenarioResult(9, "shallow_clone_detection", "fail", "native", 0.0, f"git clone --depth=1 failed: {clone.stderr}")
    is_shallow = _run_cmd([tc.git_bin, "rev-parse", "--is-shallow-repository"], cwd=shallow)
    if is_shallow.returncode != 0 or is_shallow.stdout.strip() != "true":
        return ScenarioResult(9, "shallow_clone_detection", "fail", "native", 0.0, f"expected is-shallow-repository=true, got {is_shallow.stdout!r}")

    return ScenarioResult(
        9,
        "shallow_clone_detection",
        "pass",
        "native",
        0.0,
        f"git rev-parse --is-shallow-repository returned 'true' ({tc.git_version})",
        details={"git_version": tc.git_version, "is_shallow": is_shallow.stdout.strip()},
    )


def scenario_10_renamed_scope_and_summary_sanitization(tmp: Path, tc: ToolchainInfo) -> ScenarioResult:
    # Part A: Renamed file + excluded line shift.
    base_cov = _write_text(
        tmp / "s10_base.json",
        json.dumps(
            {
                "meta": {"format": 3, "version": "7.17.3"},
                "files": {
                    "src/old_name.py": {
                        "executed_lines": [1, 2],
                        "summary": {"covered_lines": 2, "num_statements": 4},
                        "missing_lines": [3, 4],
                        "excluded_lines": [],
                    }
                },
            }
        ),
    )
    head_cov = _write_text(
        tmp / "s10_head.json",
        json.dumps(
            {
                "meta": {"format": 3, "version": "7.17.3"},
                "files": {
                    "src/new_name.py": {
                        "executed_lines": [1, 2],
                        "summary": {"covered_lines": 2, "num_statements": 2},
                        "missing_lines": [],
                        "excluded_lines": [3, 4],
                    }
                },
            }
        ),
    )
    diff_proc = _run_cmd(_coverwhy_cmd(str(base_cov), str(head_cov), "--strict-scope", "--json", "--explain"))
    if diff_proc.returncode != 1:
        return ScenarioResult(10, "renamed_scope_and_summary_sanitization", "fail", "fixture", 0.0, f"expected --strict-scope exit 1 on rename, got {diff_proc.returncode}")
    diff_data = json.loads(diff_proc.stdout)
    if not diff_data.get("scope_changed") or diff_data.get("excluded_after", 0) <= diff_data.get("excluded_before", 0):
        return ScenarioResult(10, "renamed_scope_and_summary_sanitization", "fail", "fixture", 0.0, f"unexpected rename/excluded result: {diff_data}")

    # Part B: summary.py workflow-command / HTML / bare-URL sanitization.
    tricky_name = "src/a]b##[command]evil<img src=x>http://example.com.py"
    san_cov = _write_text(
        tmp / "s10_san.json",
        json.dumps(
            {
                "meta": {"format": 3, "version": "7.17.3"},
                "files": {
                    tricky_name: {
                        "executed_lines": [1],
                        "summary": {"covered_lines": 1, "num_statements": 2},
                        "missing_lines": [2],
                        "excluded_lines": [],
                    }
                },
            }
        ),
    )
    summary_file = tmp / "s10_summary.md"
    output_file = tmp / "s10_output.txt"
    sum_proc = _run_cmd(
        _summary_cmd(),
        env={
            "COVER_HEAD": str(san_cov),
            "COVER_BASE": "",
            "COVER_FORMAT": "coverage-py",
            "GITHUB_STEP_SUMMARY": str(summary_file),
            "GITHUB_OUTPUT": str(output_file),
        },
    )
    if sum_proc.returncode != 0:
        return ScenarioResult(10, "renamed_scope_and_summary_sanitization", "fail", "fixture", 0.0, f"summary.py exited {sum_proc.returncode}: {sum_proc.stderr}")
    md = summary_file.read_text(encoding="utf-8")
    for raw_bad in ("##[command]", "<img src=x>", "http://example.com"):
        if raw_bad in md:
            return ScenarioResult(10, "renamed_scope_and_summary_sanitization", "fail", "fixture", 0.0, f"unsanitized token {raw_bad!r} leaked into summary")

    return ScenarioResult(
        10,
        "renamed_scope_and_summary_sanitization",
        "pass",
        "fixture",
        0.0,
        f"rename strict-scope=1 excluded={diff_data['excluded_before']}->{diff_data['excluded_after']}; summary.py escaped ##[, HTML, bare URL",
        details={
            "excluded_before": diff_data["excluded_before"],
            "excluded_after": diff_data["excluded_after"],
            "summary_bytes": len(md),
        },
    )


SCENARIOS: List[Callable[[Path, ToolchainInfo], ScenarioResult]] = [
    scenario_1_go_native_and_baseline,
    scenario_2_python_native_cov_and_junit,
    scenario_3_missing_shard,
    scenario_4_native_failure_preserved,
    scenario_5_duplicate_and_identical_reports,
    scenario_6_wrong_source_sha,
    scenario_7_stale_baseline,
    scenario_8_zip_path_traversal,
    scenario_9_shallow_clone_detection,
    scenario_10_renamed_scope_and_summary_sanitization,
]


def run_matrix() -> Dict[str, Any]:
    tc = detect_toolchains()
    results: List[ScenarioResult] = []
    t_all = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="coverwhy-repro-") as tmp_str:
        tmp = Path(tmp_str)
        for fn in SCENARIOS:
            t0 = time.monotonic()
            try:
                res = fn(tmp, tc)
            except Exception as exc:  # pragma: no cover - defensive reporting
                res = ScenarioResult(
                    0,
                    fn.__name__,
                    "fail",
                    "n/a",
                    (time.monotonic() - t0) * 1000.0,
                    f"unexpected exception: {type(exc).__name__}: {exc}",
                )
            res.duration_ms = (time.monotonic() - t0) * 1000.0
            results.append(res)
    total_ms = (time.monotonic() - t_all) * 1000.0

    counts = {
        "pass": sum(1 for r in results if r.status == "pass"),
        "fail": sum(1 for r in results if r.status == "fail"),
        "skip": sum(1 for r in results if r.status == "skip"),
    }
    format_sources = {
        "go": "native" if tc.go_bin else "fixture",
        "coverage-py": "native" if (tc.coverage_cmd and tc.pytest_cmd) else "fixture",
        "junit": "native" if (tc.coverage_cmd and tc.pytest_cmd) else "fixture",
        "lcov": "fixture",
        "cobertura": "fixture",
    }
    return {
        "schema": "coverwhy-repro-matrix-v1",
        "repo_root": str(REPO_ROOT),
        "network_used": False,
        "toolchains": tc.as_dict(),
        "format_sources": format_sources,
        "counts": counts,
        "total_duration_ms": round(total_ms, 2),
        "scenarios": [r.as_dict() for r in results],
    }


def render_human(report: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append("CoverWhy Offline CI Reproduction Matrix")
    lines.append("Toolchains:")
    tc = report["toolchains"]
    lines.append(f"  - python: {tc['python']['version']}")
    lines.append(f"  - git: {tc['git']['version'] if tc['git'] else 'unavailable'}")
    lines.append(f"  - go: {tc['go']['version'] if tc['go'] else 'unavailable'}")
    lines.append(f"  - coverage: {tc['coverage']['version'] if tc['coverage'] else 'unavailable'}")
    lines.append(f"  - pytest: {tc['pytest']['version'] if tc['pytest'] else 'unavailable'}")
    lines.append(
        "Format sources: "
        + ", ".join(f"{k}={v}" for k, v in report["format_sources"].items())
    )
    lines.append("")
    for s in report["scenarios"]:
        lines.append(
            f"[{s['status'].upper():4s}] #{s['id']:02d} {s['name']} "
            f"(source={s['source']}, {s['duration_ms']:.1f}ms) - {s['summary']}"
        )
    c = report["counts"]
    lines.append("")
    lines.append(
        f"Summary: pass={c['pass']} fail={c['fail']} skip={c['skip']} "
        f"total_ms={report['total_duration_ms']:.1f}"
    )
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="emit structured JSON report")
    args = parser.parse_args(argv)
    report = run_matrix()
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=True))
    else:
        print(render_human(report))
    return 0 if report["counts"]["fail"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
