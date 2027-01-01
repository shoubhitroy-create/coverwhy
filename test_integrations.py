#!/usr/bin/env python3
"""Local validation and offline execution tests for non-GitHub CI provider integrations."""

from __future__ import annotations

import json
import os
import re
import shutil
import shlex
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
INTEGRATIONS_DIR = REPO_ROOT / "integrations"
# Provider status reports its public wheel pin, not the version of a source-tree test wrapper.
EXPECTED_PINNED_VERSION = "0.8.0"
EXPECTED_WHEEL_SHA256 = "e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b"
UNSAFE_TOKENS = (
    "CODECOV_TOKEN",
    "COVERALLS_TOKEN",
    "CC_TEST_REPORTER_ID",
    "Invoke-Expression",
    "--trusted-host",
    "--insecure",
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

READMES = [
    INTEGRATIONS_DIR / "README.md",
    INTEGRATIONS_DIR / "circleci" / "README.md",
    INTEGRATIONS_DIR / "buildkite" / "README.md",
    INTEGRATIONS_DIR / "gitlab" / "README.md",
    INTEGRATIONS_DIR / "jenkins" / "README.md",
    INTEGRATIONS_DIR / "azure-devops" / "README.md",
    INTEGRATIONS_DIR / "bitbucket" / "README.md",
]

GO_BASE = textwrap.dedent(
    """\
    mode: set
    app/api/api.go:1.1,2.2 8 1
    app/api/api.go:3.1,4.2 2 0
    app/db/db.go:1.1,2.2 10 0
    """
)
GO_HEAD_80 = textwrap.dedent(
    """\
    mode: set
    app/api/api.go:1.1,2.2 8 1
    app/api/api.go:3.1,4.2 2 0
    """
)
LCOV_BASE = textwrap.dedent(
    """\
    TN:
    SF:src/app.js
    DA:1,1
    DA:2,1
    DA:3,0
    DA:4,0
    LF:4
    LH:2
    end_of_record
    """
)
LCOV_HEAD = textwrap.dedent(
    """\
    TN:
    SF:src/app.js
    DA:1,1
    DA:2,1
    DA:3,1
    DA:4,0
    LF:4
    LH:3
    end_of_record
    """
)
JUNIT_BASE = textwrap.dedent(
    """\
    <?xml version="1.0" encoding="utf-8"?>
    <testsuite name="suite" tests="2" failures="0" errors="0" skipped="0">
      <testcase classname="pkg.TestA" name="test_one" time="0.01"/>
      <testcase classname="pkg.TestA" name="test_two" time="0.02"/>
    </testsuite>
    """
)
JUNIT_HEAD_PASS = textwrap.dedent(
    """\
    <?xml version="1.0" encoding="utf-8"?>
    <testsuite name="suite" tests="2" failures="0" errors="0" skipped="0">
      <testcase classname="pkg.TestA" name="test_one" time="0.01"/>
      <testcase classname="pkg.TestA" name="test_two" time="0.02"/>
    </testsuite>
    """
)
JUNIT_HEAD_FAIL = textwrap.dedent(
    """\
    <?xml version="1.0" encoding="utf-8"?>
    <testsuite name="suite" tests="2" failures="1" errors="0" skipped="0">
      <testcase classname="pkg.TestA" name="test_one" time="0.01"/>
      <testcase classname="pkg.TestA" name="test_two" time="0.02">
        <failure message="boom">assertion failed</failure>
      </testcase>
    </testsuite>
    """
)


def extract_circleci_command(config_path: Path) -> str:
    """Extract the embedded `command: |` shell script from the inline CircleCI orb."""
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


def _has_balanced_quotes_outside_comments(text: str) -> list[str]:
    """Lightweight stdlib YAML quote sanity check for non-block scalar lines."""
    errors: list[str] = []
    block_indent: int | None = None
    for lineno, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if block_indent is not None:
            if indent > block_indent:
                continue
            block_indent = None
        if re.search(r":\s*[|>][+-]?\s*$", stripped) or re.match(r"^-\s*[|>][+-]?\s*$", stripped):
            block_indent = indent
            continue
        in_single = False
        in_double = False
        escaped = False
        for ch in raw:
            if escaped:
                escaped = False
                continue
            if ch == "\\" and in_double:
                escaped = True
                continue
            if ch == "#" and not in_single and not in_double:
                break
            if ch == "'" and not in_double:
                in_single = not in_single
            elif ch == '"' and not in_single:
                in_double = not in_double
        if in_single or in_double:
            errors.append(f"line {lineno}: unbalanced quotes: {raw}")
    return errors


def _bash_executable() -> str:
    """Use Git for Windows Bash rather than the unrelated Windows WSL launcher."""
    if os.name == "nt":
        git = shutil.which("git")
        if git:
            for candidate in (Path(git).parent / "bash.exe",
                              Path(git).parent.parent / "bin" / "bash.exe"):
                if candidate.is_file():
                    return str(candidate)
    return shutil.which("bash") or "bash"


def _fixture_process_env() -> dict[str, str]:
    """Small environment for local wrappers, retaining native Windows essentials."""
    env = {"PATH": os.environ.get("PATH", os.defpath),
           "HOME": os.environ.get("HOME", str(Path.home())),
           "PYTHONIOENCODING": "utf-8"}
    if os.name == "nt":
        for name in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP",
                     "TMP", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "SYSTEMDRIVE"):
            if name in os.environ:
                env[name] = os.environ[name]
    return env


def _shell_fixture_path(path: str | Path) -> str:
    """Native absolute and relative fixture paths spelled for Git Bash."""
    return Path(path).as_posix()


def _ordinary_shell_report_path(path: Path, work_root: Path) -> str:
    """Preserve POSIX absolute controls; use supported relative paths on Windows.

    This is only for ordinary fixtures inside the working directory. The shell
    recipes intentionally reject Windows drive-qualified input, so do not use
    it for input-rejection cases.
    """
    return path.relative_to(work_root).as_posix() if os.name == "nt" else path.as_posix()


def _write_fixture_runner(path: Path, script: Path) -> None:
    # Bash scripts need LF on every host, and forward-slash native paths on Windows.
    python = shlex.quote(_shell_fixture_path(sys.executable))
    source = shlex.quote(_shell_fixture_path(script))
    path.write_bytes(f'#!/usr/bin/env bash\nexec {python} {source} "$@"\n'.encode("utf-8"))
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _make_stub_bins(bin_dir: Path) -> tuple[Path, Path]:
    """Create local executable wrappers calling this repo's real coverwhy.py and testhealth.py."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    cw_bin = bin_dir / "coverwhy"
    tests_bin = bin_dir / "coverwhy-tests"
    _write_fixture_runner(cw_bin, REPO_ROOT / "coverwhy.py")
    _write_fixture_runner(tests_bin, REPO_ROOT / "testhealth.py")
    return cw_bin, tests_bin


def _provider_env(provider: str, params: dict[str, str], cw_bin: Path, tests_bin: Path) -> dict[str, str]:
    """Map canonical parameters to each provider's native env vars."""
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
            "native_exit_code": "NATIVE_EXIT_CODE",
        }
        for k, v in params.items():
            if k in key_map:
                env[key_map[k]] = v
            else:
                env[k] = v
    return env


class StaticValidationTests(unittest.TestCase):
    def test_yaml_structure_and_security(self) -> None:
        expected_keys = {
            "circleci": ("version:", "orbs:", "commands:", "jobs:", "workflows:"),
            "buildkite": ("name:", "description:", "configuration:", "additionalProperties: false"),
            "gitlab": ("spec:", "inputs:", "---", "when: always", "CI_MERGE_REQUEST_DIFF_BASE_SHA"),
            "azure-devops": ("parameters:", "steps:", "condition: always()", "System.PullRequest.TargetBranch"),
            "bitbucket": ("definitions:", "pipelines:", "after-script:", "BITBUCKET_PR_DESTINATION_BRANCH"),
        }
        for name, path in YAML_FILES.items():
            with self.subTest(provider=name):
                self.assertTrue(path.is_file(), f"Missing {path}")
                text = path.read_text(encoding="utf-8")
                self.assertNotIn("\t", text, f"Tab character found in {path}")
                quote_errors = _has_balanced_quotes_outside_comments(text)
                self.assertEqual(quote_errors, [], f"Quote errors in {path}: {quote_errors}")
                for key in expected_keys[name]:
                    self.assertIn(key, text, f"Missing expected key {key!r} in {path}")
                for tok in UNSAFE_TOKENS:
                    if tok in text:
                        self.fail(f"Forbidden token {tok!r} found in {path}")
                self.assertNotRegex(text, r"(?m)^\s*eval\s+", f"Unsafe eval in {path}")
                self.assertIsNone(
                    re.search(r"pip\s+install\s+coverwhy(?!==)", text),
                    f"Unpinned pip install coverwhy in {path}",
                )
                self.assertIn(EXPECTED_WHEEL_SHA256, text, f"Missing pinned wheel SHA-256 in {path}")

        circleci_text = YAML_FILES["circleci"].read_text(encoding="utf-8")
        self.assertNotIn("coverwhy/coverwhy@", circleci_text, "Registry orb reference forbidden")

    def test_shell_scripts_syntax_executable_and_pinned(self) -> None:
        for name, path in SHELL_SCRIPTS.items():
            with self.subTest(provider=name):
                self.assertTrue(path.is_file(), f"Missing {path}")
                if os.name == "nt":
                    tracked = subprocess.run(
                        ["git", "ls-files", "--stage", "--", path.relative_to(REPO_ROOT).as_posix()],
                        cwd=REPO_ROOT, capture_output=True, text=True, check=True)
                    self.assertTrue(tracked.stdout.startswith("100755 "), f"{path} is not executable in Git")
                else:
                    mode = path.stat().st_mode
                    self.assertTrue(bool(mode & stat.S_IXUSR), f"{path} is not executable")
                proc = subprocess.run([_bash_executable(), "-n", _shell_fixture_path(path)], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, f"bash -n failed for {path}: {proc.stderr}")
                text = path.read_text(encoding="utf-8")
                self.assertIn(EXPECTED_WHEEL_SHA256, text)
                self.assertIn("--require-hashes", text)
                self.assertIn("--only-binary=:all:", text)
                self.assertIn("--no-deps", text)
                self.assertNotRegex(text, r"(?m)^\s*eval\s+")
                for tok in UNSAFE_TOKENS:
                    self.assertNotIn(tok, text)

    def test_circleci_embedded_command_syntax_and_pinning(self) -> None:
        cmd = extract_circleci_command(YAML_FILES["circleci"])
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "circleci.sh"
            script.write_bytes(cmd.encode("utf-8"))
            proc = subprocess.run([_bash_executable(), "-n", _shell_fixture_path(script)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"CircleCI embedded bash -n failed: {proc.stderr}")
        self.assertIn(EXPECTED_WHEEL_SHA256, cmd)
        self.assertIn("--require-hashes", cmd)
        self.assertIn("--only-binary=:all:", cmd)
        self.assertIn("--no-deps", cmd)
        self.assertNotRegex(cmd, r"(?m)^\s*eval\s+")

    def test_jenkinsfile_and_powershell_static_checks(self) -> None:
        jenkinsfile = (INTEGRATIONS_DIR / "jenkins" / "Jenkinsfile").read_text(encoding="utf-8")
        self.assertIn("post {", jenkinsfile)
        self.assertIn("always {", jenkinsfile)
        self.assertIn("currentBuild.result", jenkinsfile)
        self.assertIn("priorResult", jenkinsfile)
        self.assertIn("BASE_REPORT", jenkinsfile)
        code_lines = "\n".join(ln for ln in jenkinsfile.splitlines() if not ln.strip().startswith("//"))
        self.assertNotIn("lastSuccessfulBuild", code_lines)
        self.assertNotIn("copyArtifacts", code_lines)
        self.assertEqual(jenkinsfile.count("{"), jenkinsfile.count("}"), "Unbalanced braces in Jenkinsfile")
        for tok in UNSAFE_TOKENS:
            self.assertNotIn(tok, jenkinsfile)

        ps1 = (INTEGRATIONS_DIR / "jenkins" / "scripts" / "run-coverwhy.ps1").read_text(encoding="utf-8")
        self.assertIn(EXPECTED_WHEEL_SHA256, ps1)
        self.assertIn("--require-hashes", ps1)
        self.assertIn("--only-binary=:all:", ps1)
        self.assertIn("--no-deps", ps1)
        self.assertNotIn("Invoke-Expression", ps1)
        self.assertNotIn("iex ", ps1.lower())
        self.assertNotIn("CODECOV_TOKEN", ps1)
        for lineno, line in enumerate(ps1.splitlines(), start=1):
            self.assertIsNone(
                re.search(r'"[^"]*(?<!\{)\$[A-Za-z_][A-Za-z0-9_]*:[^"]*"', line),
                f"Unbraced $Var: interpolation in run-coverwhy.ps1 line {lineno}: {line}",
            )
        self.assertEqual(ps1.count("{"), ps1.count("}"), "Unbalanced braces in run-coverwhy.ps1")

    def test_readmes_state_no_public_publication_and_pin_hash(self) -> None:
        for readme in READMES:
            with self.subTest(readme=str(readme.relative_to(REPO_ROOT))):
                text = readme.read_text(encoding="utf-8")
                self.assertIn(EXPECTED_WHEEL_SHA256, text)
                self.assertRegex(text.lower(), r"not published|no public registry|not a published")
                for tok in UNSAFE_TOKENS:
                    if tok in ("CODECOV_TOKEN", "Invoke-Expression"):
                        self.assertNotRegex(text, rf"(?i)(export|requires|run|call)\s+`?{re.escape(tok)}`?")
                    else:
                        self.assertNotIn(tok, text)


class ProviderExecutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cw_bin, self.tests_bin = _make_stub_bins(self.root / "bin")
        self.circleci_script = self.root / "circleci-run.sh"
        self.circleci_script.write_bytes(extract_circleci_command(YAML_FILES["circleci"]).encode("utf-8"))
        self.circleci_script.chmod(0o755)

        self.runners = {
            "circleci": self.circleci_script,
            **SHELL_SCRIPTS,
        }

        self.go_base = self.root / "base.out"
        self.go_head = self.root / "head.out"
        self.go_base.write_text(GO_BASE, encoding="utf-8")
        self.go_head.write_text(GO_HEAD_80, encoding="utf-8")

        self.junit_base = self.root / "base.junit.xml"
        self.junit_head_pass = self.root / "head-pass.junit.xml"
        self.junit_head_fail = self.root / "head-fail.junit.xml"
        self.junit_base.write_text(JUNIT_BASE, encoding="utf-8")
        self.junit_head_pass.write_text(JUNIT_HEAD_PASS, encoding="utf-8")
        self.junit_head_fail.write_text(JUNIT_HEAD_FAIL, encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, provider: str, params: dict[str, str], cwd: Path | None = None) -> tuple[subprocess.CompletedProcess[str], dict | None]:
        script = self.runners[provider]
        env = _provider_env(provider, params, self.cw_bin, self.tests_bin)
        proc = subprocess.run(
            [_bash_executable(), _shell_fixture_path(script)],
            cwd=str(cwd or self.root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        out_dir = Path(params.get("out_dir", "coverwhy-artifacts"))
        if not out_dir.is_absolute():
            out_dir = (cwd or self.root) / out_dir
        status_path = out_dir / "status.json"
        status = json.loads(status_path.read_text(encoding="utf-8")) if status_path.is_file() else None
        return proc, status

    def test_all_providers_clean_coverage_pass(self) -> None:
        for provider in self.runners:
            with self.subTest(provider=provider):
                out_dir = self.root / f"out-clean-{provider}"
                proc, status = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": _ordinary_shell_report_path(self.go_base, self.root),
                        "head_report": _ordinary_shell_report_path(self.go_head, self.root),
                        "format": "go",
                        "mode": "advisory",
                        "out_dir": _ordinary_shell_report_path(out_dir, self.root),
                    },
                )
                self.assertEqual(proc.returncode, 0, f"{provider} stderr: {proc.stderr}")
                assert status is not None
                self.assertEqual(status["schema"], "coverwhy-provider-status-v1")
                self.assertEqual(status["diagnostic_status"], "ok")
                self.assertEqual(status["coverwhy_version"], EXPECTED_PINNED_VERSION)
                self.assertEqual(status["wheel_sha256"], EXPECTED_WHEEL_SHA256)
                self.assertEqual(status["coverage_exit_code"], 0)
                self.assertIsNone(status["junit_exit_code"])
                self.assertTrue((out_dir / "coverage.json").is_file())
                self.assertFalse((out_dir / "junit.md").exists())
                cov = json.loads((out_dir / "coverage.json").read_text(encoding="utf-8"))
                self.assertEqual(cov["after"], [8, 10])

    def test_all_providers_coverage_and_junit_separation(self) -> None:
        for provider in self.runners:
            with self.subTest(provider=provider):
                out_dir = self.root / f"out-both-{provider}"
                proc, status = self._run(
                    provider,
                    {
                        "report_kind": "both",
                        "base_report": _ordinary_shell_report_path(self.go_base, self.root),
                        "head_report": _ordinary_shell_report_path(self.go_head, self.root),
                        "junit_base": _ordinary_shell_report_path(self.junit_base, self.root),
                        "junit_head": _ordinary_shell_report_path(self.junit_head_pass, self.root),
                        "format": "go",
                        "mode": "advisory",
                        "out_dir": _ordinary_shell_report_path(out_dir, self.root),
                    },
                )
                self.assertEqual(proc.returncode, 0, f"{provider} stderr: {proc.stderr}")
                assert status is not None
                self.assertEqual(status["coverage_exit_code"], 0)
                self.assertEqual(status["junit_exit_code"], 0)
                self.assertTrue((out_dir / "coverage.json").is_file())
                self.assertTrue((out_dir / "junit.md").is_file())
                self.assertTrue((out_dir / "junit.json").is_file())

    def test_all_providers_missing_artifacts_exit_2(self) -> None:
        for provider in self.runners:
            with self.subTest(provider=provider, case="missing_base"):
                out_dir = self.root / f"out-miss-base-{provider}"
                proc, status = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": _shell_fixture_path(self.root / "does-not-exist.out"),
                        "head_report": _shell_fixture_path(self.go_head),
                        "mode": "advisory",
                        "out_dir": _shell_fixture_path(out_dir),
                    },
                )
                self.assertEqual(proc.returncode, 2, f"{provider} stderr: {proc.stderr}")
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "missing_artifact")
                self.assertEqual(status["effective_exit_code"], 2)

            with self.subTest(provider=provider, case="empty_head"):
                empty = self.root / "empty.out"
                empty.write_text("", encoding="utf-8")
                out_dir = self.root / f"out-empty-{provider}"
                proc, status = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": _shell_fixture_path(self.go_base),
                        "head_report": _shell_fixture_path(empty),
                        "mode": "strict",
                        "out_dir": _shell_fixture_path(out_dir),
                    },
                )
                self.assertEqual(proc.returncode, 2)
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "missing_artifact")

    def test_all_providers_preserve_native_failure_even_when_coverage_passes(self) -> None:
        for provider in self.runners:
            expected_native = "1" if provider == "buildkite" else "3"
            with self.subTest(provider=provider):
                out_dir = self.root / f"out-native-fail-{provider}"
                proc, status = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": _ordinary_shell_report_path(self.go_base, self.root),
                        "head_report": _ordinary_shell_report_path(self.go_head, self.root),
                        "format": "go",
                        "mode": "advisory",
                        "native_exit_code": expected_native,
                        "out_dir": _ordinary_shell_report_path(out_dir, self.root),
                    },
                )
                self.assertEqual(proc.returncode, int(expected_native), f"{provider} stderr: {proc.stderr}")
                assert status is not None
                self.assertEqual(status["native_exit_code"], int(expected_native))
                self.assertEqual(status["coverage_exit_code"], 0)
                self.assertEqual(status["effective_exit_code"], int(expected_native))
                self.assertTrue((out_dir / "coverage.json").is_file())

    def test_bitbucket_exit_code_and_posix_wraparound_clamp(self) -> None:
        out_bb = self.root / "out-bb-exit"
        proc, status = self._run(
            "bitbucket",
            {
                "report_kind": "coverage",
                "base_report": str(self.go_base),
                "head_report": str(self.go_head),
                "format": "go",
                "BITBUCKET_EXIT_CODE": "4",
                "out_dir": str(out_bb),
            },
        )
        self.assertEqual(proc.returncode, 4)
        assert status is not None
        self.assertEqual(status["native_exit_code"], 4)

        out_clamp = self.root / "out-clamp"
        proc2, status2 = self._run(
            "gitlab",
            {
                "report_kind": "coverage",
                "base_report": str(self.go_base),
                "head_report": str(self.go_head),
                "format": "go",
                "native_exit_code": "256",
                "out_dir": str(out_clamp),
            },
        )
        self.assertEqual(proc2.returncode, 1)
        assert status2 is not None
        self.assertEqual(status2["native_exit_code"], 1)

    def test_all_providers_spaces_and_option_like_filename(self) -> None:
        spaced_dir = self.root / "dir with spaces"
        spaced_dir.mkdir()
        evil_base = spaced_dir / "-evil.info"
        spaced_head = spaced_dir / "head report.info"
        evil_base.write_text(LCOV_BASE, encoding="utf-8")
        spaced_head.write_text(LCOV_HEAD, encoding="utf-8")

        for provider in self.runners:
            with self.subTest(provider=provider):
                out_dir = spaced_dir / f"out {provider}"
                proc, status = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": "./dir with spaces/-evil.info",
                        "head_report": "./dir with spaces/head report.info",
                        "format": "lcov",
                        "mode": "advisory",
                        "out_dir": str(out_dir),
                    },
                    cwd=self.root,
                )
                self.assertEqual(proc.returncode, 0, f"{provider} stderr: {proc.stderr}")
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "ok")
                cov = json.loads((out_dir / "coverage.json").read_text(encoding="utf-8"))
                self.assertEqual(cov["before"], [2, 4])
                self.assertEqual(cov["after"], [3, 4])

    def test_all_providers_invalid_report_kind_and_mode_exit_2(self) -> None:
        for provider in self.runners:
            with self.subTest(provider=provider, case="bad_report_kind"):
                out_dir = self.root / f"out-bad-kind-{provider}"
                proc, status = self._run(
                    provider,
                    {
                        "report_kind": "sarif",
                        "base_report": str(self.go_base),
                        "head_report": str(self.go_head),
                        "out_dir": str(out_dir),
                    },
                )
                self.assertEqual(proc.returncode, 2)
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "invalid_input")

            with self.subTest(provider=provider, case="bad_mode"):
                out_dir = self.root / f"out-bad-mode-{provider}"
                proc, status = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": str(self.go_base),
                        "head_report": str(self.go_head),
                        "mode": "yolo",
                        "out_dir": str(out_dir),
                    },
                )
                self.assertEqual(proc.returncode, 2)
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "invalid_input")

    def test_all_providers_advisory_vs_strict_threshold_and_junit_gate(self) -> None:
        for provider in self.runners:
            with self.subTest(provider=provider, mode="advisory"):
                out_dir = self.root / f"out-adv-{provider}"
                proc, status = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": _ordinary_shell_report_path(self.go_base, self.root),
                        "head_report": _ordinary_shell_report_path(self.go_head, self.root),
                        "format": "go",
                        "mode": "advisory",
                        "min_coverage": "99",
                        "out_dir": _ordinary_shell_report_path(out_dir, self.root),
                    },
                )
                self.assertEqual(proc.returncode, 0, f"{provider} stderr: {proc.stderr}")
                assert status is not None
                self.assertEqual(status["coverage_exit_code"], 1)
                self.assertEqual(status["diagnostic_status"], "coverage_failed")

            with self.subTest(provider=provider, mode="strict"):
                out_dir = self.root / f"out-strict-{provider}"
                proc, status = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": _ordinary_shell_report_path(self.go_base, self.root),
                        "head_report": _ordinary_shell_report_path(self.go_head, self.root),
                        "format": "go",
                        "mode": "strict",
                        "min_coverage": "99",
                        "out_dir": _ordinary_shell_report_path(out_dir, self.root),
                    },
                )
                self.assertEqual(proc.returncode, 1, f"{provider} stderr: {proc.stderr}")
                assert status is not None
                self.assertEqual(status["coverage_exit_code"], 1)
                self.assertEqual(status["diagnostic_status"], "coverage_failed")

        out_jgate = self.root / "out-junit-gate-strict"
        proc_j, status_j = self._run(
            "gitlab",
            {
                "report_kind": "junit",
                "junit_base": _ordinary_shell_report_path(self.junit_base, self.root),
                "junit_head": _ordinary_shell_report_path(self.junit_head_fail, self.root),
                "mode": "strict",
                "fail_on_test_regression": "true",
                "out_dir": _ordinary_shell_report_path(out_jgate, self.root),
            },
        )
        self.assertEqual(proc_j.returncode, 1, proc_j.stderr)
        assert status_j is not None
        self.assertEqual(status_j["diagnostic_status"], "junit_failed")
        self.assertTrue((out_jgate / "junit-gate.txt").is_file())

    def test_buildkite_strict_plugin_input_validation(self) -> None:
        evil = self.root / "-evil.info"
        evil.write_text(LCOV_BASE, encoding="utf-8")

        cases = [
            ("unknown_option", {"BUILDKITE_PLUGIN_COVERWHY_UNKNOWN": "1", "base_report": str(self.go_base), "head_report": str(self.go_head)}),
            ("empty_explicit_option", {"BUILDKITE_PLUGIN_COVERWHY_FORMAT": "", "base_report": str(self.go_base), "head_report": str(self.go_head)}),
            ("leading_dash_path", {"base_report": "-evil.info", "head_report": str(self.go_head)}),
            ("traversal_path", {"base_report": "../base.out", "head_report": str(self.go_head)}),
            ("backslash_path", {"base_report": "dir\\base.out", "head_report": str(self.go_head)}),
        ]
        for label, extra in cases:
            with self.subTest(case=label):
                out_dir = self.root / f"out-bk-{label}"
                params = {"report_kind": "coverage", "out_dir": str(out_dir), **extra}
                proc, status = self._run("buildkite", params)
                self.assertEqual(proc.returncode, 2, f"{label}: stderr={proc.stderr}")
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "invalid_input")

    def test_symlink_and_traversal_rejected_across_providers(self) -> None:
        link = self.root / "link.out"
        link.symlink_to(self.go_base)
        for provider in ("circleci", "gitlab", "jenkins", "azure-devops", "bitbucket"):
            with self.subTest(provider=provider, case="symlink"):
                out_dir = self.root / f"out-sym-{provider}"
                proc, status = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": str(link),
                        "head_report": str(self.go_head),
                        "out_dir": str(out_dir),
                    },
                )
                self.assertEqual(proc.returncode, 2)
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "invalid_input")

            with self.subTest(provider=provider, case="traversal"):
                out_dir = self.root / f"out-trav-{provider}"
                proc, status = self._run(
                    provider,
                    {
                        "report_kind": "coverage",
                        "base_report": "../escape.out",
                        "head_report": str(self.go_head),
                        "out_dir": str(out_dir),
                    },
                )
                self.assertEqual(proc.returncode, 2)
                assert status is not None
                self.assertEqual(status["diagnostic_status"], "invalid_input")

    @unittest.skipUnless(shutil.which("pwsh"), "pwsh not installed in sandbox; Jenkins PowerShell runtime untested")
    def test_jenkins_powershell_runtime(self) -> None:
        ps1 = INTEGRATIONS_DIR / "jenkins" / "scripts" / "run-coverwhy.ps1"
        out_dir = self.root / "out-ps1"
        env = _provider_env(
            "jenkins",
            {
                "report_kind": "coverage",
                "base_report": str(self.go_base),
                "head_report": str(self.go_head),
                "format": "go",
                "mode": "advisory",
                "out_dir": str(out_dir),
            },
            self.cw_bin,
            self.tests_bin,
        )
        if os.name == "nt":
            for key, mod in (("COVERWHY_BIN", "coverwhy.py"),
                             ("COVERWHY_TESTS_BIN", "testhealth.py")):
                cmd = self.root / f"{key.lower()}.cmd"
                cmd.write_bytes(
                    f'@echo off\r\n"{sys.executable}" "{REPO_ROOT / mod}" %*\r\n'.encode("utf-8"))
                env[key] = str(cmd)
            env["COVERWHY_PYTHON"] = sys.executable
        proc = subprocess.run(["pwsh", "-NoProfile", "-File", str(ps1)], env=env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
