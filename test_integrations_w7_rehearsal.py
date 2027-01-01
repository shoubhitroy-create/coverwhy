#!/usr/bin/env python3
"""W7 local Git fixture CI rehearsal suite across all 6 non-GitHub provider recipes.

Covers CircleCI (extracted inline orb script), Buildkite, GitLab CI, Jenkins
(.sh runtime; .ps1 static checks only without pwsh), Azure DevOps, and
Bitbucket Pipelines inside real temporary local Git repositories using:
- Authentic Go coverage profiles produced by `go test -coverprofile`
- Authentic Python coverage.py JSON produced by `coverage run` + `coverage json`
- Authentic JUnit XML produced by `pytest --junitxml` (including real test failure)
- Clearly labeled synthetic fixtures for LCOV, malformed XML/LCOV, and shards
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from test_integrations import (
    _bash_executable, _fixture_process_env, _shell_fixture_path, _write_fixture_runner,
    _ordinary_shell_report_path,
)

REPO_ROOT = Path(__file__).resolve().parent
INTEGRATIONS_DIR = REPO_ROOT / "integrations"
# Provider status reports its public wheel pin, not the version of a source-tree test wrapper.
EXPECTED_PINNED_VERSION = "0.8.0"
EXPECTED_WHEEL_SHA256 = "e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b"

COVERAGE_BIN = Path("/opt/pipx/bin/coverage") if Path("/opt/pipx/bin/coverage").is_file() else shutil.which("coverage")
PYTEST_BIN = Path("/opt/pipx/bin/pytest") if Path("/opt/pipx/bin/pytest").is_file() else shutil.which("pytest")
GO_BIN = shutil.which("go")
RUBY_BIN = shutil.which("ruby")
YQ_BIN = shutil.which("yq")

# Clearly labeled synthetic fixtures (no native producer installed for LCOV).
FIXTURE_LCOV_BASE = textwrap.dedent(
    """\
    TN:
    SF:src/calc.js
    DA:1,1
    DA:2,1
    DA:3,0
    DA:4,0
    LF:4
    LH:2
    end_of_record
    """
)
FIXTURE_LCOV_HEAD = textwrap.dedent(
    """\
    TN:
    SF:src/calc.js
    DA:1,1
    DA:2,1
    DA:3,1
    DA:4,0
    LF:4
    LH:3
    end_of_record
    """
)
FIXTURE_LCOV_SHARD2 = textwrap.dedent(
    """\
    TN:
    SF:src/util.js
    DA:1,0
    DA:2,0
    LF:2
    LH:0
    end_of_record
    """
)
FIXTURE_MALFORMED_LCOV = "NOT_AN_LCOV_FILE\ngarbage:123\n"
FIXTURE_MALFORMED_XML = "<testsuite name=\"broken\"><testcase name=\"unclosed\">"
FIXTURE_JUNIT_SHARD1 = textwrap.dedent(
    """\
    <?xml version="1.0" encoding="utf-8"?>
    <testsuite name="shard1" tests="1" failures="0" errors="0" skipped="0">
      <testcase classname="pkg.Shard1" name="test_alpha" time="0.01"/>
    </testsuite>
    """
)
FIXTURE_JUNIT_SHARD2 = textwrap.dedent(
    """\
    <?xml version="1.0" encoding="utf-8"?>
    <testsuite name="shard2" tests="1" failures="0" errors="0" skipped="0">
      <testcase classname="pkg.Shard2" name="test_beta" time="0.02"/>
    </testsuite>
    """
)
FIXTURE_JUNIT_SHARD1_DUP = textwrap.dedent(
    """\
    <?xml version="1.0" encoding="utf-8"?>
    <testsuite name="shard1-dup" tests="1" failures="0" errors="0" skipped="0">
      <testcase classname="pkg.Shard1" name="test_alpha" time="0.01"/>
    </testsuite>
    """
)

YAML_FILES = {
    "circleci": INTEGRATIONS_DIR / "circleci" / "config.yml",
    "buildkite": INTEGRATIONS_DIR / "buildkite" / "plugin.yml",
    "gitlab": INTEGRATIONS_DIR / "gitlab" / "templates" / "coverwhy" / "template.yml",
    "azure-devops": INTEGRATIONS_DIR / "azure-devops" / "azure-pipelines-template.yml",
    "bitbucket": INTEGRATIONS_DIR / "bitbucket" / "bitbucket-pipelines.yml",
}

SHELL_SCRIPTS = {
    "buildkite": INTEGRATIONS_DIR / "buildkite" / "hooks" / "post-command",
    "gitlab": INTEGRATIONS_DIR / "gitlab" / "scripts" / "run-coverwhy.sh",
    "jenkins": INTEGRATIONS_DIR / "jenkins" / "scripts" / "run-coverwhy.sh",
    "azure-devops": INTEGRATIONS_DIR / "azure-devops" / "scripts" / "run-coverwhy.sh",
    "bitbucket": INTEGRATIONS_DIR / "bitbucket" / "scripts" / "run-coverwhy.sh",
}

FILE_EXIT_PROVIDERS = ("circleci", "gitlab", "azure-devops", "bitbucket")
SECRET_CANARIES = {
    "CODECOV_TOKEN": "CANARY_CODECOV_TOKEN_7f3a91",
    "GITHUB_TOKEN": "CANARY_GITHUB_TOKEN_8b2c44",
    "CI_JOB_TOKEN": "CANARY_CI_JOB_TOKEN_9d1e55",
}


def extract_circleci_command(config_path: Path) -> str:
    """Extract the embedded `command: |` shell script from CircleCI inline orb."""
    lines = config_path.read_text(encoding="utf-8").splitlines()
    start_idx = None
    marker_indent = 0
    for idx, line in enumerate(lines):
        if line.strip() == "command: |" and "CW_PROVIDER" in "\n".join(lines[max(0, idx - 20) : idx]):
            start_idx = idx + 1
            marker_indent = len(line) - len(line.lstrip(" "))
            break
    if start_idx is None:
        raise AssertionError("Could not locate embedded CircleCI orb command block")
    body: list[str] = []
    block_indent: int | None = None
    for line in lines[start_idx:]:
        if line.strip() == "":
            body.append("")
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent <= marker_indent:
            break
        if block_indent is None:
            block_indent = indent
        body.append(line[block_indent:])
    return "\n".join(body) + "\n"


def _make_local_bins(bin_dir: Path) -> tuple[Path, Path]:
    bin_dir.mkdir(parents=True, exist_ok=True)
    cw_bin = bin_dir / "coverwhy"
    tests_bin = bin_dir / "coverwhy-tests"
    _write_fixture_runner(cw_bin, REPO_ROOT / "coverwhy.py")
    _write_fixture_runner(tests_bin, REPO_ROOT / "testhealth.py")
    return cw_bin, tests_bin


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)
    if proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr}")
    return proc


def _provider_env(
    provider: str,
    params: dict[str, str],
    cw_bin: Path,
    tests_bin: Path,
    extra_env: dict[str, str] | None = None,
) -> dict[str, str]:
    env = {
        **_fixture_process_env(),
        "COVERWHY_BIN": _shell_fixture_path(cw_bin),
        "COVERWHY_TESTS_BIN": _shell_fixture_path(tests_bin),
        "COVERWHY_PYTHON": _shell_fixture_path(sys.executable),
    }
    if provider == "buildkite":
        key_map = {
            "report_kind": "BUILDKITE_PLUGIN_COVERWHY_REPORT_KIND",
            "base_report": "BUILDKITE_PLUGIN_COVERWHY_BASE_REPORT",
            "head_report": "BUILDKITE_PLUGIN_COVERWHY_HEAD_REPORT",
            "junit_base": "BUILDKITE_PLUGIN_COVERWHY_JUNIT_BASE",
            "junit_head": "BUILDKITE_PLUGIN_COVERWHY_JUNIT_HEAD",
            "format": "BUILDKITE_PLUGIN_COVERWHY_FORMAT",
            "mode": "BUILDKITE_PLUGIN_COVERWHY_MODE",
            "strict_scope": "BUILDKITE_PLUGIN_COVERWHY_STRICT_SCOPE",
            "min_coverage": "BUILDKITE_PLUGIN_COVERWHY_MIN_COVERAGE",
            "max_drop_pp": "BUILDKITE_PLUGIN_COVERWHY_MAX_DROP_PP",
            "fail_on_test_regression": "BUILDKITE_PLUGIN_COVERWHY_FAIL_ON_TEST_REGRESSION",
            "out_dir": "BUILDKITE_PLUGIN_COVERWHY_OUT_DIR",
            "baseline_ref": "BUILDKITE_PLUGIN_COVERWHY_BASELINE_REF",
            "native_exit_code": "BUILDKITE_COMMAND_EXIT_STATUS",
        }
        for k, v in params.items():
            if k in key_map and v != "":
                env[key_map[k]] = v
            elif k.startswith("BUILDKITE_"):
                env[k] = v
    else:
        key_map = {
            "report_kind": "CW_REPORT_KIND",
            "base_report": "CW_BASE_REPORT",
            "head_report": "CW_HEAD_REPORT",
            "junit_base": "CW_JUNIT_BASE",
            "junit_head": "CW_JUNIT_HEAD",
            "format": "CW_FORMAT",
            "mode": "CW_MODE",
            "strict_scope": "CW_STRICT_SCOPE",
            "min_coverage": "CW_MIN_COVERAGE",
            "max_drop_pp": "CW_MAX_DROP_PP",
            "fail_on_test_regression": "CW_FAIL_ON_TEST_REGRESSION",
            "out_dir": "CW_OUT_DIR",
            "baseline_ref": "CW_BASELINE_REF",
            "native_exit_file": "CW_NATIVE_EXIT_FILE",
            "native_exit_code": "NATIVE_EXIT_CODE",
        }
        for k, v in params.items():
            if k in key_map:
                env[key_map[k]] = v
            else:
                env[k] = v
    if extra_env:
        env.update(extra_env)
    return env


def _assert_clean_output(testcase: unittest.TestCase, proc: subprocess.CompletedProcess[str], out_dir: Path) -> None:
    blobs = [proc.stdout, proc.stderr]
    if out_dir.is_dir():
        for child in sorted(out_dir.iterdir()):
            if child.is_file():
                blobs.append(child.read_text(encoding="utf-8", errors="replace"))
    combined = "\n".join(blobs)
    testcase.assertNotIn("Traceback (most recent call last):", combined)
    testcase.assertNotIn("::error::", combined)
    testcase.assertNotIn("::warning::", combined)
    testcase.assertNotIn("##vso[", combined)
    for name, value in SECRET_CANARIES.items():
        testcase.assertNotIn(value, combined, f"Secret {name} leaked into output/artifacts")


class W7LocalGitFixtureRehearsalTests(unittest.TestCase):
    """End-to-end local Git fixture rehearsal of all 6 CI provider recipes."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="coverwhy-w7-rehearsal-")
        cls.root = Path(cls._tmp.name)
        cls.cw_bin, cls.tests_bin = _make_local_bins(cls.root / "bin")
        cls.circleci_script = cls.root / "circleci-run.sh"
        cls.circleci_script.write_bytes(extract_circleci_command(YAML_FILES["circleci"]).encode("utf-8"))
        cls.circleci_script.chmod(0o755)
        cls.runners = {"circleci": cls.circleci_script, **SHELL_SCRIPTS}

        # Build a real local Git repository with authentic base and head commits.
        cls.git_repo = cls.root / "fixture-repo"
        cls.git_repo.mkdir()
        _git(cls.git_repo, "init", "-b", "main")
        _git(cls.git_repo, "config", "user.name", "W7 Rehearsal")
        _git(cls.git_repo, "config", "user.email", "w7-rehearsal@example.invalid")

        cls.reports = cls.git_repo / "reports"
        cls.reports.mkdir()

        # Authentic Python source + unittest (for coverage.py) + pytest (for JUnit XML).
        (cls.git_repo / "calc.py").write_text(
            textwrap.dedent(
                """\
                def add(a, b):
                    if a < 0:
                        return b
                    if b < 0:
                        return a
                    return a + b
                """
            ),
            encoding="utf-8",
        )
        (cls.git_repo / "test_calc.py").write_text(
            textwrap.dedent(
                """\
                import unittest
                from calc import add

                class CalcTest(unittest.TestCase):
                    def test_positive(self):
                        self.assertEqual(add(1, 2), 3)
                """
            ),
            encoding="utf-8",
        )
        # Authentic Go source + test; elementary arithmetic and standard-library
        # testing need no Go 1.24 language features or toolchain download.
        (cls.git_repo / "go.mod").write_text("module example.com/w7demo\n\ngo 1.20\n", encoding="utf-8")
        (cls.git_repo / "math.go").write_text(
            textwrap.dedent(
                """\
                package w7demo

                func Add(a, b int) int {
                    if a < 0 {
                        return b
                    }
                    if b < 0 {
                        return a
                    }
                    return a + b
                }
                """
            ),
            encoding="utf-8",
        )
        (cls.git_repo / "math_test.go").write_text(
            textwrap.dedent(
                """\
                package w7demo

                import "testing"

                func TestAddPositive(t *testing.T) {
                    if Add(1, 2) != 3 {
                        t.Fatalf("unexpected sum")
                    }
                }
                """
            ),
            encoding="utf-8",
        )
        _git(cls.git_repo, "add", ".")
        _git(cls.git_repo, "commit", "-m", "base: initial Go and Python fixtures")
        cls.base_sha = _git(cls.git_repo, "rev-parse", "HEAD").stdout.strip()

        # Generate authentic baseline reports.
        cls.py_cov_base = cls.reports / "py-base.cov.json"
        cls.py_junit_base = cls.reports / "py-base.junit.xml"
        cls.go_cov_base = cls.reports / "go-base.out"
        if COVERAGE_BIN:
            subprocess.run(
                [str(COVERAGE_BIN), "run", "--source=.", "-m", "unittest", "discover", "-p", "test_calc.py"],
                cwd=str(cls.git_repo),
                check=True,
                capture_output=True,
                text=True,
            )
            subprocess.run(
                [str(COVERAGE_BIN), "json", "-o", str(cls.py_cov_base)],
                cwd=str(cls.git_repo),
                check=True,
                capture_output=True,
                text=True,
            )
        if PYTEST_BIN:
            subprocess.run(
                [str(PYTEST_BIN), f"--junitxml={cls.py_junit_base}", "test_calc.py"],
                cwd=str(cls.git_repo),
                check=True,
                capture_output=True,
                text=True,
            )
        if GO_BIN:
            subprocess.run(
                [str(GO_BIN), "test", f"-coverprofile={cls.go_cov_base}", "./..."],
                cwd=str(cls.git_repo),
                check=True,
                capture_output=True,
                text=True,
            )

        # Create head commit expanding coverage (both Go and Python) + passing JUnit.
        _git(cls.git_repo, "checkout", "-b", "feature/head")
        (cls.git_repo / "test_calc.py").write_text(
            textwrap.dedent(
                """\
                import unittest
                from calc import add

                class CalcTest(unittest.TestCase):
                    def test_positive(self):
                        self.assertEqual(add(1, 2), 3)

                    def test_negative_a(self):
                        self.assertEqual(add(-1, 2), 2)
                """
            ),
            encoding="utf-8",
        )
        (cls.git_repo / "math_test.go").write_text(
            textwrap.dedent(
                """\
                package w7demo

                import "testing"

                func TestAddPositive(t *testing.T) {
                    if Add(1, 2) != 3 {
                        t.Fatalf("unexpected sum")
                    }
                }

                func TestAddNegativeA(t *testing.T) {
                    if Add(-1, 2) != 2 {
                        t.Fatalf("unexpected sum")
                    }
                }
                """
            ),
            encoding="utf-8",
        )
        _git(cls.git_repo, "add", "test_calc.py", "math_test.go")
        _git(cls.git_repo, "commit", "-m", "head: cover negative a branch")
        cls.head_sha = _git(cls.git_repo, "rev-parse", "HEAD").stdout.strip()

        cls.py_cov_head = cls.reports / "py-head.cov.json"
        cls.py_junit_head_pass = cls.reports / "py-head-pass.junit.xml"
        cls.go_cov_head = cls.reports / "go-head.out"
        if COVERAGE_BIN:
            subprocess.run(
                [str(COVERAGE_BIN), "run", "--source=.", "-m", "unittest", "discover", "-p", "test_calc.py"],
                cwd=str(cls.git_repo),
                check=True,
                capture_output=True,
                text=True,
            )
            subprocess.run(
                [str(COVERAGE_BIN), "json", "-o", str(cls.py_cov_head)],
                cwd=str(cls.git_repo),
                check=True,
                capture_output=True,
                text=True,
            )
        if PYTEST_BIN:
            subprocess.run(
                [str(PYTEST_BIN), f"--junitxml={cls.py_junit_head_pass}", "test_calc.py"],
                cwd=str(cls.git_repo),
                check=True,
                capture_output=True,
                text=True,
            )
        if GO_BIN:
            subprocess.run(
                [str(GO_BIN), "test", f"-coverprofile={cls.go_cov_head}", "./..."],
                cwd=str(cls.git_repo),
                check=True,
                capture_output=True,
                text=True,
            )

        # Authentic failing pytest JUnit XML (does not alter committed head files).
        cls.py_junit_head_fail = cls.reports / "py-head-fail.junit.xml"
        cls.py_junit_fail_rc = 0
        fail_test = cls.git_repo / "test_fail_tmp.py"
        if PYTEST_BIN:
            fail_test.write_text("def test_boom():\n    assert 1 == 2\n", encoding="utf-8")
            try:
                proc_fail = subprocess.run(
                    [str(PYTEST_BIN), f"--junitxml={cls.py_junit_head_fail}", "test_calc.py", "test_fail_tmp.py"],
                    cwd=str(cls.git_repo),
                    capture_output=True,
                    text=True,
                )
                cls.py_junit_fail_rc = proc_fail.returncode
            finally:
                fail_test.unlink(missing_ok=True)

        # Clean up coverage data file so git working tree only has expected fixture reports.
        (cls.git_repo / ".coverage").unlink(missing_ok=True)

        # Clearly labeled synthetic fixtures.
        cls.lcov_base = cls.reports / "fixture-base.info"
        cls.lcov_head = cls.reports / "fixture-head.info"
        cls.lcov_bad = cls.reports / "fixture-malformed.info"
        cls.xml_bad = cls.reports / "fixture-malformed.xml"
        cls.lcov_base.write_text(FIXTURE_LCOV_BASE, encoding="utf-8")
        cls.lcov_head.write_text(FIXTURE_LCOV_HEAD, encoding="utf-8")
        cls.lcov_bad.write_text(FIXTURE_MALFORMED_LCOV, encoding="utf-8")
        cls.xml_bad.write_text(FIXTURE_MALFORMED_XML, encoding="utf-8")

        # Unicode + space fixture paths.
        cls.unicode_dir = cls.git_repo / "reports" / "日本語 dir"
        cls.unicode_dir.mkdir(parents=True)
        cls.unicode_lcov_base = cls.unicode_dir / "coverage report base.info"
        cls.unicode_lcov_head = cls.unicode_dir / "coverage report.info"
        cls.unicode_junit_base = cls.unicode_dir / "suite résumé base.xml"
        cls.unicode_junit_head = cls.unicode_dir / "suite résumé.xml"
        cls.unicode_lcov_base.write_text(FIXTURE_LCOV_BASE, encoding="utf-8")
        cls.unicode_lcov_head.write_text(FIXTURE_LCOV_HEAD, encoding="utf-8")
        cls.unicode_junit_base.write_text(FIXTURE_JUNIT_SHARD1, encoding="utf-8")
        cls.unicode_junit_head.write_text(FIXTURE_JUNIT_SHARD1, encoding="utf-8")

        # Multi-shard directories (coverage & JUnit).
        cls.cov_shards_base = cls.reports / "cov-shards-base"
        cls.cov_shards_head = cls.reports / "cov-shards-head"
        cls.cov_shards_base.mkdir()
        cls.cov_shards_head.mkdir()
        (cls.cov_shards_base / "shard1.info").write_text(FIXTURE_LCOV_BASE, encoding="utf-8")
        (cls.cov_shards_head / "shard1.info").write_text(FIXTURE_LCOV_HEAD, encoding="utf-8")
        (cls.cov_shards_head / "shard2.info").write_text(FIXTURE_LCOV_SHARD2, encoding="utf-8")

        cls.junit_shards_base = cls.reports / "junit-shards-base"
        cls.junit_shards_head = cls.reports / "junit-shards-head"
        cls.junit_shards_base.mkdir()
        cls.junit_shards_head.mkdir()
        (cls.junit_shards_base / "shard1.xml").write_text(FIXTURE_JUNIT_SHARD1, encoding="utf-8")
        (cls.junit_shards_base / "shard2.xml").write_text(FIXTURE_JUNIT_SHARD2, encoding="utf-8")
        (cls.junit_shards_head / "shard1.xml").write_text(FIXTURE_JUNIT_SHARD1, encoding="utf-8")
        (cls.junit_shards_head / "shard1-dup.xml").write_text(FIXTURE_JUNIT_SHARD1_DUP, encoding="utf-8")

        cls.empty_dir = cls.reports / "empty-shards"
        cls.empty_dir.mkdir()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def _run(
        self,
        provider: str,
        params: dict[str, str],
        cwd: Path | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], dict | None, Path]:
        script = self.runners[provider]
        run_cwd = cwd or self.git_repo
        env = _provider_env(provider, params, self.cw_bin, self.tests_bin, extra_env=extra_env)
        proc = subprocess.run(
            [_bash_executable(), _shell_fixture_path(script)],
            cwd=str(run_cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        out_dir = Path(params.get("out_dir", "coverwhy-artifacts"))
        if not out_dir.is_absolute():
            out_dir = run_cwd / out_dir
        status_path = out_dir / "status.json"
        status = json.loads(status_path.read_text(encoding="utf-8")) if status_path.is_file() else None
        return proc, status, out_dir

    def test_01_yaml_validation_with_ruby_psych(self) -> None:
        if not RUBY_BIN:
            self.skipTest("ruby-psych is not installed; native YAML validation unavailable")
        for provider, path in YAML_FILES.items():
            with self.subTest(provider=provider):
                if provider == "gitlab":
                    ruby_code = (
                        "require 'yaml'; "
                        "docs = YAML.load_stream(File.read(ARGV[0])); "
                        "raise 'expected 2 docs' unless docs.size == 2"
                    )
                elif provider == "bitbucket":
                    ruby_code = "require 'yaml'; YAML.safe_load(File.read(ARGV[0]), aliases: true)"
                else:
                    ruby_code = "require 'yaml'; YAML.safe_load(File.read(ARGV[0]))"
                pr = subprocess.run([str(RUBY_BIN), "-e", ruby_code, str(path)], capture_output=True, text=True)
                self.assertEqual(pr.returncode, 0, f"ruby YAML failed for {provider}: {pr.stderr}")

    def test_01_yaml_validation_with_yq(self) -> None:
        if not YQ_BIN:
            self.skipTest("yq is not installed; native YAML validation unavailable")
        for provider, path in YAML_FILES.items():
            with self.subTest(provider=provider):
                yq_args = [str(YQ_BIN), "-s", ".", str(path)] if provider == "gitlab" else [str(YQ_BIN), ".", str(path)]
                py = subprocess.run(yq_args, capture_output=True, text=True)
                self.assertEqual(py.returncode, 0, f"yq failed for {provider}: {py.stderr}")

    def test_01_shell_validation_with_bash(self) -> None:
        for provider, script in self.runners.items():
            with self.subTest(provider=provider, check="bash-n"):
                pb = subprocess.run([_bash_executable(), "-n", _shell_fixture_path(script)], capture_output=True, text=True)
                self.assertEqual(pb.returncode, 0, f"bash -n failed for {provider}: {pb.stderr}")

    def test_02_authentic_go_coverage_and_secret_nondisclosure_all_providers(self) -> None:
        if not GO_BIN:
            self.skipTest("go not installed")
        for provider in self.runners:
            with self.subTest(provider=provider):
                out_dir = self.root / f"w7-go-{provider}"
                proc, status, out_dir = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": str(self.go_cov_base),
                        "head_report": str(self.go_cov_head),
                        "format": "go",
                        "mode": "advisory",
                        "baseline_ref": self.base_sha,
                        "out_dir": str(out_dir),
                    },
                    extra_env=SECRET_CANARIES,
                )
                self.assertEqual(proc.returncode, 0, f"{provider} stderr: {proc.stderr}")
                assert status is not None
                self.assertEqual(status["schema"], "coverwhy-provider-status-v1")
                self.assertEqual(status["coverwhy_version"], EXPECTED_PINNED_VERSION)
                self.assertEqual(status["wheel_sha256"], EXPECTED_WHEEL_SHA256)
                self.assertEqual(status["diagnostic_status"], "ok")
                self.assertEqual(status["coverage_exit_code"], 0)
                self.assertIsNone(status["junit_exit_code"])
                self.assertEqual(status["baseline_ref"], self.base_sha)
                self.assertFalse((out_dir / "junit.md").exists())
                cov = json.loads((out_dir / "coverage.json").read_text(encoding="utf-8"))
                self.assertGreater(cov["after"][0], cov["before"][0])
                _assert_clean_output(self, proc, out_dir)

    def test_03_authentic_python_coverage_and_pytest_junit_native_failure_propagation(self) -> None:
        if not (COVERAGE_BIN and PYTEST_BIN):
            self.skipTest("coverage or pytest not installed")
        self.assertNotEqual(self.py_junit_fail_rc, 0, "Expected authentic failing pytest run")
        for provider in self.runners:
            expected_rc = 1 if provider == "buildkite" else self.py_junit_fail_rc
            with self.subTest(provider=provider):
                out_dir = self.root / f"w7-py-native-fail-{provider}"
                proc, status, out_dir = self._run(
                    provider,
                    {
                        "report_kind": "both",
                        "base_report": _shell_fixture_path(self.py_cov_base),
                        "head_report": _shell_fixture_path(self.py_cov_head),
                        "junit_base": _shell_fixture_path(self.py_junit_base),
                        "junit_head": _shell_fixture_path(self.py_junit_head_fail),
                        "format": "coverage-py",
                        "mode": "advisory",
                        "native_exit_code": str(expected_rc),
                        "out_dir": _shell_fixture_path(out_dir),
                    },
                    extra_env=SECRET_CANARIES,
                )
                self.assertEqual(proc.returncode, expected_rc, f"{provider} stderr: {proc.stderr}")
                assert status is not None
                self.assertEqual(status["native_exit_code"], expected_rc)
                self.assertEqual(status["coverage_exit_code"], 0)
                self.assertEqual(status["effective_exit_code"], expected_rc)
                self.assertTrue((out_dir / "coverage.json").is_file())
                self.assertTrue((out_dir / "junit.md").is_file())
                self.assertTrue((out_dir / "junit.json").is_file())
                _assert_clean_output(self, proc, out_dir)

    def test_04_missing_base_and_missing_head_fail_closed_with_recorded_errors(self) -> None:
        for provider in self.runners:
            for label, base, head in (
                ("missing_base", self.root / "no-base.info", self.lcov_head),
                ("missing_head", self.lcov_base, self.root / "no-head.info"),
            ):
                with self.subTest(provider=provider, case=label):
                    out_dir = self.root / f"w7-miss-{label}-{provider}"
                    proc, status, out_dir = self._run(
                        provider,
                        {
                            "report_kind": "coverage",
                            "base_report": _shell_fixture_path(base),
                            "head_report": _shell_fixture_path(head),
                            "format": "lcov",
                            "mode": "advisory",
                            "out_dir": _shell_fixture_path(out_dir),
                        },
                        extra_env=SECRET_CANARIES,
                    )
                    self.assertEqual(proc.returncode, 2, f"{provider} {label} stderr: {proc.stderr}")
                    assert status is not None
                    self.assertEqual(status["diagnostic_status"], "missing_artifact")
                    self.assertEqual(status["effective_exit_code"], 2)
                    # Regression check: subshell check_artifact previously dropped errors from status.json.
                    self.assertTrue(
                        status["errors"],
                        f"{provider} {label} dropped error message from status.json['errors']",
                    )
                    _assert_clean_output(self, proc, out_dir)

    def test_05_malformed_lcov_and_malformed_xml_exit_2_without_leaks(self) -> None:
        for provider in self.runners:
            with self.subTest(provider=provider, case="malformed_lcov"):
                out_dir = self.root / f"w7-bad-lcov-{provider}"
                proc, status, out_dir = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": str(self.lcov_base),
                        "head_report": str(self.lcov_bad),
                        "format": "lcov",
                        "mode": "advisory",
                        "out_dir": str(out_dir),
                    },
                    extra_env=SECRET_CANARIES,
                )
                self.assertEqual(proc.returncode, 2, f"{provider} stderr: {proc.stderr}")
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "coverage_error")
                self.assertEqual(status["coverage_exit_code"], 2)
                self.assertEqual(status["effective_exit_code"], 2)
                _assert_clean_output(self, proc, out_dir)

            with self.subTest(provider=provider, case="malformed_xml"):
                out_dir = self.root / f"w7-bad-xml-{provider}"
                proc, status, out_dir = self._run(
                    provider,
                    {
                        "report_kind": "both",
                        "base_report": str(self.lcov_base),
                        "head_report": str(self.lcov_head),
                        "junit_base": str(self.unicode_junit_base),
                        "junit_head": str(self.xml_bad),
                        "format": "lcov",
                        "mode": "advisory",
                        "out_dir": str(out_dir),
                    },
                    extra_env=SECRET_CANARIES,
                )
                self.assertEqual(proc.returncode, 2, f"{provider} stderr: {proc.stderr}")
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "junit_error")
                self.assertEqual(status["junit_exit_code"], 2)
                self.assertEqual(status["effective_exit_code"], 2)
                _assert_clean_output(self, proc, out_dir)

    def test_06_multi_shard_directories_and_mixed_format_rejection(self) -> None:
        # Coverage shard mismatch: advisory reports scope_changed=true; strict_scope exits 1.
        for provider in self.runners:
            with self.subTest(provider=provider, case="cov_shard_mismatch_advisory"):
                out_dir = self.root / f"w7-cov-shard-adv-{provider}"
                proc, status, out_dir = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": str(self.cov_shards_base),
                        "head_report": str(self.cov_shards_head),
                        "format": "lcov",
                        "mode": "advisory",
                        "strict_scope": "true",
                        "out_dir": str(out_dir),
                    },
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "coverage_failed")
                self.assertEqual(status["coverage_exit_code"], 1)
                cov = json.loads((out_dir / "coverage.json").read_text(encoding="utf-8"))
                self.assertTrue(cov["scope_changed"])
                self.assertEqual(cov["missing_in_base"], ["shard2.info"])

            with self.subTest(provider=provider, case="cov_shard_mismatch_strict"):
                out_dir = self.root / f"w7-cov-shard-strict-{provider}"
                proc, status, out_dir = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": str(self.cov_shards_base),
                        "head_report": str(self.cov_shards_head),
                        "format": "lcov",
                        "mode": "strict",
                        "strict_scope": "true",
                        "out_dir": str(out_dir),
                    },
                )
                self.assertEqual(proc.returncode, 1, proc.stderr)
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "coverage_failed")

        # Incompatible formats (Go base vs LCOV head) must fail closed with exit 2.
        if GO_BIN:
            out_mix = self.root / "w7-mixed-formats"
            proc_m, status_m, out_mix = self._run(
                "gitlab",
                {
                    "report_kind": "coverage",
                    "base_report": str(self.go_cov_base),
                    "head_report": str(self.lcov_head),
                    "format": "auto",
                    "mode": "advisory",
                    "out_dir": str(out_mix),
                },
            )
            self.assertEqual(proc_m.returncode, 2)
            assert status_m is not None
            self.assertEqual(status_m["diagnostic_status"], "coverage_error")
            _assert_clean_output(self, proc_m, out_mix)

        # JUnit shards: compare flags missing/duplicate caution; fail_on_test_regression fails closed (exit 2).
        out_jsh = self.root / "w7-junit-shards"
        proc_j, status_j, out_jsh = self._run(
            "gitlab",
            {
                "report_kind": "junit",
                "junit_base": str(self.junit_shards_base),
                "junit_head": str(self.junit_shards_head),
                "mode": "advisory",
                "fail_on_test_regression": "true",
                "out_dir": str(out_jsh),
            },
        )
        self.assertEqual(proc_j.returncode, 2)
        assert status_j is not None
        self.assertEqual(status_j["diagnostic_status"], "junit_error")
        junit_json = json.loads((out_jsh / "junit.json").read_text(encoding="utf-8"))
        self.assertEqual(junit_json["status"], "caution")
        _assert_clean_output(self, proc_j, out_jsh)

        # Empty directory must fail closed with exit 2.
        out_empty = self.root / "w7-empty-shards"
        proc_e, status_e, out_empty = self._run(
            "azure-devops",
            {
                "report_kind": "coverage",
                "base_report": str(self.empty_dir),
                "head_report": str(self.cov_shards_head),
                "format": "lcov",
                "mode": "advisory",
                "out_dir": str(out_empty),
            },
        )
        self.assertEqual(proc_e.returncode, 2)
        assert status_e is not None
        self.assertEqual(status_e["diagnostic_status"], "missing_artifact")
        self.assertTrue(status_e["errors"])

    def test_07_spaces_and_unicode_paths_including_c_locale(self) -> None:
        rel_cov_base = _shell_fixture_path(self.unicode_lcov_base.relative_to(self.git_repo))
        rel_cov_head = _shell_fixture_path(self.unicode_lcov_head.relative_to(self.git_repo))
        rel_j_base = _shell_fixture_path(self.unicode_junit_base.relative_to(self.git_repo))
        rel_j_head = _shell_fixture_path(self.unicode_junit_head.relative_to(self.git_repo))

        for provider in self.runners:
            with self.subTest(provider=provider):
                out_dir = self.unicode_dir / f"out {provider}"
                proc, status, out_dir = self._run(
                    provider,
                    {
                        "report_kind": "both",
                        "base_report": rel_cov_base,
                        "head_report": rel_cov_head,
                        "junit_base": rel_j_base,
                        "junit_head": rel_j_head,
                        "format": "lcov",
                        "mode": "advisory",
                        "out_dir": _ordinary_shell_report_path(out_dir, self.git_repo),
                    },
                    cwd=self.git_repo,
                    extra_env={"LC_ALL": "C"},
                )
                self.assertEqual(proc.returncode, 0, f"{provider} stderr: {proc.stderr}")
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "ok")
                cov = json.loads((out_dir / "coverage.json").read_text(encoding="utf-8"))
                self.assertEqual(cov["before"], [2, 4])
                self.assertEqual(cov["after"], [3, 4])
                self.assertTrue((out_dir / "junit.json").is_file())
                _assert_clean_output(self, proc, out_dir)

    def test_08_advisory_does_not_claim_pass_and_absent_optional_junit(self) -> None:
        for provider in self.runners:
            with self.subTest(provider=provider, case="advisory_threshold_fail"):
                out_dir = self.git_repo / f"w7-adv-fail-{provider}"
                proc, status, out_dir = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": _ordinary_shell_report_path(self.lcov_base, self.git_repo),
                        "head_report": _ordinary_shell_report_path(self.lcov_head, self.git_repo),
                        "format": "lcov",
                        "mode": "advisory",
                        "min_coverage": "99",
                        "out_dir": _ordinary_shell_report_path(out_dir, self.git_repo),
                    },
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "coverage_failed")
                self.assertEqual(status["coverage_exit_code"], 1)
                self.assertEqual(status["effective_exit_code"], 0)

            with self.subTest(provider=provider, case="strict_threshold_fail"):
                out_dir = self.git_repo / f"w7-strict-fail-{provider}"
                proc, status, out_dir = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": _ordinary_shell_report_path(self.lcov_base, self.git_repo),
                        "head_report": _ordinary_shell_report_path(self.lcov_head, self.git_repo),
                        "format": "lcov",
                        "mode": "strict",
                        "min_coverage": "99",
                        "out_dir": _ordinary_shell_report_path(out_dir, self.git_repo),
                    },
                )
                self.assertEqual(proc.returncode, 1, proc.stderr)
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "coverage_failed")
                self.assertEqual(status["effective_exit_code"], 1)

            with self.subTest(provider=provider, case="both_missing_junit_fails_closed"):
                out_dir = self.git_repo / f"w7-both-no-junit-{provider}"
                proc, status, out_dir = self._run(
                    provider,
                    {
                        "report_kind": "both",
                        "base_report": _ordinary_shell_report_path(self.lcov_base, self.git_repo),
                        "head_report": _ordinary_shell_report_path(self.lcov_head, self.git_repo),
                        "format": "lcov",
                        "mode": "advisory",
                        "out_dir": _ordinary_shell_report_path(out_dir, self.git_repo),
                    },
                )
                self.assertEqual(proc.returncode, 2, proc.stderr)
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "missing_artifact")
                self.assertTrue(status["errors"], f"{provider} missing junit dropped errors")

    def test_09_regression_circleci_no_traversal_write_on_invalid_native_exit(self) -> None:
        sandbox = self.root / "circleci-trav-sandbox"
        sub = sandbox / "work"
        sub.mkdir(parents=True)
        escaped = sandbox / "escaped-out"
        proc, _, _ = self._run(
            "circleci",
            {
                "report_kind": "coverage",
                "base_report": str(self.lcov_base),
                "head_report": str(self.lcov_head),
                "native_exit_code": "abc",
                "out_dir": "../escaped-out",
            },
            cwd=sub,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(escaped.exists(), "CircleCI wrote status.json outside workspace on invalid NATIVE_EXIT_CODE")

    def test_10_regression_buildkite_ignores_multiline_env_spoofing(self) -> None:
        out_dir = self.root / "w7-bk-multiline"
        proc, status, out_dir = self._run(
            "buildkite",
            {
                "report_kind": "coverage",
                "base_report": str(self.lcov_base),
                "head_report": str(self.lcov_head),
                "format": "lcov",
                "mode": "advisory",
                "out_dir": str(out_dir),
            },
            extra_env={
                "PR_BODY": "summary line\nBUILDKITE_PLUGIN_COVERWHY_FAKE=1\nBUILDKITE_PLUGIN_COVERWHY_MODE=strict\nend",
                **SECRET_CANARIES,
            },
        )
        self.assertEqual(proc.returncode, 0, f"Buildkite failed on multiline unrelated env var: {proc.stderr}")
        assert status is not None
        self.assertEqual(status["diagnostic_status"], "ok")
        self.assertEqual(status["mode"], "advisory")
        _assert_clean_output(self, proc, out_dir)

    def test_11_regression_native_exit_file_symlink_and_internal_whitespace_and_empty_override(self) -> None:
        ne_real = self.root / "native-exit-real"
        ne_real.write_text("3\n", encoding="utf-8")
        ne_sym = self.root / "native-exit-sym"
        ne_sym.symlink_to(ne_real)
        ne_ws = self.root / "native-exit-ws"
        ne_ws.write_text("1 2\n", encoding="utf-8")

        for provider in FILE_EXIT_PROVIDERS:
            with self.subTest(provider=provider, case="symlink_native_exit_file"):
                out_dir = self.root / f"w7-ne-sym-{provider}"
                proc, status, out_dir = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": str(self.lcov_base),
                        "head_report": str(self.lcov_head),
                        "format": "lcov",
                        "native_exit_file": str(ne_sym),
                        "out_dir": str(out_dir),
                    },
                )
                self.assertEqual(proc.returncode, 2, f"{provider} swallowed symlinked native_exit_file")
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "invalid_input")

            with self.subTest(provider=provider, case="internal_space_native_exit_file"):
                out_dir = self.root / f"w7-ne-ws-{provider}"
                proc, status, out_dir = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": str(self.lcov_base),
                        "head_report": str(self.lcov_head),
                        "format": "lcov",
                        "native_exit_file": str(ne_ws),
                        "out_dir": str(out_dir),
                    },
                )
                self.assertEqual(proc.returncode, 2, f"{provider} mangled '1 2' into rc={proc.returncode}")
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "invalid_input")

        # Empty NATIVE_EXIT_CODE="" must not mask BITBUCKET_EXIT_CODE="4".
        out_bb = self.root / "w7-bb-empty-native"
        proc_bb, status_bb, out_bb = self._run(
            "bitbucket",
            {
                "report_kind": "coverage",
                "base_report": str(self.lcov_base),
                "head_report": str(self.lcov_head),
                "format": "lcov",
                "native_exit_code": "",
                "BITBUCKET_EXIT_CODE": "4",
                "out_dir": str(out_bb),
            },
        )
        self.assertEqual(proc_bb.returncode, 4, f"Empty NATIVE_EXIT_CODE masked BITBUCKET_EXIT_CODE: {proc_bb.stderr}")
        assert status_bb is not None
        self.assertEqual(status_bb["native_exit_code"], 4)


if __name__ == "__main__":
    unittest.main()
