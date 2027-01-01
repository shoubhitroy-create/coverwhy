"""Regression and adversarial tests for Phase 2 GitHub Actions & baseline hardening."""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import baseline  # noqa: E402
import summary  # noqa: E402

COMMIT_A = "a" * 40
TREE_A = "b" * 40
REPO = "octocat/demo"
NOW = datetime(2026, 12, 30, 10, 0, 0, tzinfo=timezone.utc)

LCOV_SAMPLE = """TN:
SF:src/app.js
DA:1,1
DA:2,1
DA:3,0
DA:4,1
LF:4
LH:3
end_of_record
"""

COBERTURA_SAMPLE = """<?xml version="1.0" ?>
<coverage version="1.0" line-rate="0.75" lines-covered="3" lines-valid="4">
  <packages>
    <package name="app">
      <classes>
        <class name="Service" filename="src/Service.java">
          <lines>
            <line number="1" hits="1"/>
            <line number="2" hits="1"/>
            <line number="3" hits="0"/>
            <line number="4" hits="1"/>
          </lines>
        </class>
      </classes>
    </package>
  </packages>
</coverage>
"""

JUNIT_PASS = """<?xml version="1.0" encoding="utf-8"?>
<testsuite name="suite" tests="1" failures="0" errors="0" skipped="0">
  <testcase classname="pkg.TestApp" name="test_ok" time="0.01"/>
</testsuite>
"""

JUNIT_FAIL = """<?xml version="1.0" encoding="utf-8"?>
<testsuite name="suite" tests="2" failures="1" errors="0" skipped="0">
  <testcase classname="pkg.TestApp" name="test_ok" time="0.01"/>
  <testcase classname="pkg.TestApp" name="test_boom" time="0.02">
    <failure message="##[set-output name=pwn;]1 ::error::bad &lt;script&gt;alert(1)&lt;/script&gt;">boom</failure>
  </testcase>
</testsuite>
"""


def _parse_outputs(path: Path):
    if not path.exists():
        return {}
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, val = line.split("=", 1)
        out[key] = val
    return out


class SummaryHardeningTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)

    def put(self, name: str, content: str) -> Path:
        p = self.tmp / name
        p.write_text(content, encoding="utf-8")
        return p

    def run_summary(self, *, set_outputs=True, set_summary=True, include_token=False, **cover_env):
        out_path = self.tmp / "github_output.txt"
        sum_path = self.tmp / "github_summary.md"
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("COVER_") and k not in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "GITHUB_TOKEN")
        }
        if include_token:
            env["GITHUB_TOKEN"] = "ghp_should_not_be_needed"
        if set_outputs:
            env["GITHUB_OUTPUT"] = str(out_path)
        if set_summary:
            env["GITHUB_STEP_SUMMARY"] = str(sum_path)
        for key, value in cover_env.items():
            env[f"COVER_{key}"] = str(value)
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(ROOT / "summary.py")],
            cwd=self.tmp,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        sum_text = sum_path.read_text(encoding="utf-8") if sum_path.exists() else ""
        return proc, sum_text, _parse_outputs(out_path)

    def test_missing_github_env_vars_exit_2_without_traceback(self):
        head = self.put("head.info", LCOV_SAMPLE)
        for missing in ("output", "summary"):
            with self.subTest(missing=missing):
                proc, _, _ = self.run_summary(
                    set_outputs=(missing != "output"),
                    set_summary=(missing != "summary"),
                    HEAD=head,
                )
                self.assertEqual(proc.returncode, 2)
                self.assertNotIn("Traceback", proc.stderr)
                expected = "GITHUB_OUTPUT" if missing == "output" else "GITHUB_STEP_SUMMARY"
                self.assertIn(expected, proc.stderr)

    def test_native_failure_status_never_masked_by_passing_coverage(self):
        head = self.put("head.info", LCOV_SAMPLE)
        junit = self.put("junit.xml", JUNIT_FAIL)
        for status in ("failure", "failed", "cancelled", "timed_out"):
            with self.subTest(status=status):
                for name in ("github_output.txt", "github_summary.md"):
                    (self.tmp / name).unlink(missing_ok=True)
                proc, md, out = self.run_summary(
                    HEAD=head,
                    FORMAT="lcov",
                    MIN_COVERAGE="50",
                    TESTS_HEAD=junit,
                    MODE="gate",
                    NATIVE_TEST_STATUS=status,
                    NATIVE_EXIT_CODE="0",
                )
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(out["native_failed"], "true")
                self.assertEqual(out["diagnostic_status"], "native_failed")
                self.assertEqual(out["effective_mode"], "gate")
                self.assertEqual(out["threshold_failed"], "false")
                self.assertEqual(out["tests_read_failed"], "false")
                self.assertIn("## CoverWhy", md)
                self.assertIn("## Test results", md)
                self.assertIn("## Native test status", md)
                self.assertIn("do not override this failure", md)

    def test_native_nonzero_exit_code_preserved_even_in_advisory_mode(self):
        head = self.put("head.info", LCOV_SAMPLE)
        proc, md, out = self.run_summary(
            HEAD=head,
            FORMAT="lcov",
            MIN_COVERAGE="99",
            MODE="advisory",
            NATIVE_TEST_STATUS="success",
            NATIVE_EXIT_CODE="7",
        )
        self.assertEqual(proc.returncode, 7)
        self.assertEqual(out["effective_mode"], "advisory")
        self.assertEqual(out["threshold_failed"], "true")
        self.assertEqual(out["native_failed"], "true")
        self.assertEqual(out["diagnostic_status"], "native_failed")
        self.assertIn("advisory mode", md)
        self.assertIn("exit_code=`7`", md)

    def test_advisory_vs_gate_mode(self):
        base = self.put("base.info", LCOV_SAMPLE)
        head = self.put("head.info", LCOV_SAMPLE.replace("DA:2,1", "DA:2,0").replace("LH:3", "LH:2"))
        # Gate mode fails on threshold
        proc_gate, _, out_gate = self.run_summary(
            BASE=base, HEAD=head, FORMAT="lcov", MAX_DROP_PP="1", MODE="gate"
        )
        self.assertEqual(proc_gate.returncode, 1)
        self.assertEqual(out_gate["effective_mode"], "gate")
        self.assertEqual(out_gate["threshold_failed"], "true")
        self.assertEqual(out_gate["native_failed"], "false")
        self.assertEqual(out_gate["diagnostic_status"], "threshold_failed")

        # Advisory mode exits 0 on threshold drop
        (self.tmp / "github_output.txt").unlink(missing_ok=True)
        (self.tmp / "github_summary.md").unlink(missing_ok=True)
        proc_adv, md_adv, out_adv = self.run_summary(
            BASE=base, HEAD=head, FORMAT="lcov", MAX_DROP_PP="1", MODE="advisory"
        )
        self.assertEqual(proc_adv.returncode, 0, proc_adv.stderr)
        self.assertEqual(out_adv["effective_mode"], "advisory")
        self.assertEqual(out_adv["threshold_failed"], "true")
        self.assertEqual(out_adv["diagnostic_status"], "threshold_failed")
        self.assertIn("advisory mode: not failing the job", md_adv)

        # Strict-scope violation in advisory mode also exits 0 with diagnostic_status=scope_changed
        head_extra = self.put(
            "head_extra.info",
            LCOV_SAMPLE + "SF:src/new.js\nDA:1,1\nLF:1\nLH:1\nend_of_record\n",
        )
        (self.tmp / "github_output.txt").unlink(missing_ok=True)
        proc_scope, _, out_scope = self.run_summary(
            BASE=base, HEAD=head_extra, FORMAT="lcov", STRICT="true", MODE="advisory"
        )
        self.assertEqual(proc_scope.returncode, 0, proc_scope.stderr)
        self.assertEqual(out_scope["changed"], "true")
        self.assertEqual(out_scope["diagnostic_status"], "scope_changed")

    def test_invalid_mode_and_native_inputs_exit_2(self):
        head = self.put("head.info", LCOV_SAMPLE)
        for overrides in (
            {"MODE": "relaxed"},
            {"NATIVE_TEST_STATUS": "explode"},
            {"NATIVE_EXIT_CODE": "abc"},
            {"NATIVE_EXIT_CODE": "\u0662"},  # Arabic-Indic digit 2
            {"NATIVE_EXIT_CODE": "1\n2"},
        ):
            with self.subTest(overrides=overrides):
                proc, _, _ = self.run_summary(HEAD=head, **overrides)
                self.assertEqual(proc.returncode, 2)
                self.assertNotIn("Traceback", proc.stderr)

    def test_missing_head_with_native_failure_preserves_native_status(self):
        proc, md, out = self.run_summary(
            HEAD=self.tmp / "does-not-exist.info",
            MODE="gate",
            NATIVE_TEST_STATUS="failed",
            NATIVE_EXIT_CODE="4",
        )
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(out["native_failed"], "true")
        self.assertEqual(out["diagnostic_status"], "native_failed")
        self.assertIn("## Native test status", md)
        self.assertIn("missing or unreadable", md)

    def test_missing_head_without_native_failure_reports_missing_input(self):
        proc, _, out = self.run_summary(
            HEAD=self.tmp / "does-not-exist.info",
            MODE="gate",
        )
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(out["native_failed"], "false")
        self.assertEqual(out["diagnostic_status"], "missing_input")

    def test_tests_read_failed_output(self):
        head = self.put("head.info", LCOV_SAMPLE)
        bad_xml = self.put("bad.xml", "<testsuite><broken")
        good_xml = self.put("good.xml", JUNIT_PASS)

        # Coverage + malformed JUnit
        proc, md, out = self.run_summary(HEAD=head, FORMAT="lcov", TESTS_HEAD=bad_xml, MODE="gate")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["tests_read_failed"], "true")
        self.assertEqual(out["diagnostic_status"], "tests_unreadable")
        self.assertIn("test results were not read", md)

        # Coverage + valid JUnit
        (self.tmp / "github_output.txt").unlink(missing_ok=True)
        proc_ok, _, out_ok = self.run_summary(HEAD=head, FORMAT="lcov", TESTS_HEAD=good_xml, MODE="gate")
        self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
        self.assertEqual(out_ok["tests_read_failed"], "false")
        self.assertEqual(out_ok["diagnostic_status"], "ok")

        # Tests-only + missing JUnit
        (self.tmp / "github_output.txt").unlink(missing_ok=True)
        proc_miss, _, out_miss = self.run_summary(TESTS_HEAD=self.tmp / "missing.xml", MODE="gate")
        self.assertEqual(proc_miss.returncode, 2)
        self.assertEqual(out_miss["tests_read_failed"], "true")
        self.assertEqual(out_miss["diagnostic_status"], "tests_unreadable")

        # No tests input
        (self.tmp / "github_output.txt").unlink(missing_ok=True)
        proc_none, _, out_none = self.run_summary(HEAD=head, FORMAT="lcov", MODE="gate")
        self.assertEqual(proc_none.returncode, 0, proc_none.stderr)
        self.assertEqual(out_none["tests_read_failed"], "")
        self.assertEqual(out_none["diagnostic_status"], "ok")

    def test_sanitizes_workflow_commands_controls_html_and_markdown(self):
        out_val = summary._sanitize_output("a##[set-output]b::error::c\r\n\x1b[31m\x00d")
        self.assertNotIn("##[", out_val)
        self.assertNotIn("::", out_val)
        self.assertNotIn("\r", out_val)
        self.assertNotIn("\n", out_val)
        self.assertNotIn("\x1b", out_val)
        self.assertNotIn("\x00", out_val)

        cell = summary._cell("##[cmd] ::warn:: <img src=x onerror=1> [link](https://evil.test) **bold**\r\n\x1b")
        self.assertNotIn("##[", cell)
        self.assertNotIn("::", cell)
        self.assertNotIn("<img", cell)
        self.assertNotIn("://", cell)
        self.assertNotIn("\r", cell)
        self.assertNotIn("\n", cell)
        self.assertNotIn("\x1b", cell)

        # End-to-end malicious JUnit + LCOV path
        evil_lcov = (
            "TN:\n"
            "SF:src/a::b_<script>alert(1)</script>_##[cmd].js\n"
            "DA:1,1\n"
            "end_of_record\n"
        )
        head = self.put("evil.info", evil_lcov)
        junit = self.put("evil.xml", JUNIT_FAIL)
        proc, md, _ = self.run_summary(
            HEAD=head,
            FORMAT="lcov",
            TESTS_HEAD=junit,
            MODE="gate",
            NATIVE_TEST_STATUS="success",
            include_token=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("##[", md)
        self.assertNotIn("<script>", md)
        self.assertNotIn("::error::", md)
        self.assertNotIn("##[", proc.stdout + proc.stderr)

    def test_no_github_token_required(self):
        head = self.put("head.info", LCOV_SAMPLE)
        proc, md, out = self.run_summary(HEAD=head, FORMAT="lcov", MODE="gate", include_token=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["after_pct"], "75.00")
        self.assertIn("75.00% coverage", md)

    def test_action_yml_declares_hardened_inputs_and_outputs(self):
        text = (ROOT / "action.yml").read_text(encoding="utf-8")
        for needle in (
            "native-test-status:",
            "native-exit-code:",
            "mode:",
            "tests-read-failed:",
            "native-failed:",
            "effective-mode:",
            "diagnostic-status:",
            "COVER_MODE: ${{ inputs.mode }}",
            "COVER_NATIVE_TEST_STATUS: ${{ inputs.native-test-status }}",
            "COVER_NATIVE_EXIT_CODE: ${{ inputs.native-exit-code }}",
        ):
            self.assertIn(needle, text)


class _FakeHTTPResponse(io.BytesIO):
    def __init__(self, body: bytes, headers=None):
        super().__init__(body)
        self.headers = headers or {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


class BaselineHardeningTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)

    def _roundtrip_format(self, fmt: str, filename: str, content: str, expected_ext: str, expected_metric: str):
        report = self.tmp / filename
        report.write_text(content, encoding="utf-8")
        bundle = self.tmp / f"bundle-{fmt}"
        manifest = baseline.create_baseline_manifest(
            report_path=report,
            manifest_path=bundle / "manifest.json",
            commit_sha=COMMIT_A,
            tree_sha=TREE_A,
            repository=REPO,
            branch="main",
            workflow="ci.yml",
            run_id="42",
            run_attempt="1",
            fmt=fmt,
            toolchain="test-toolchain-1",
            test_command="run-tests",
            baseline_kind="base-tip",
            copy_report_to_dir=bundle,
            now=NOW,
        )
        self.assertEqual(manifest["format"], fmt)
        self.assertEqual(manifest["language"], "mixed")
        self.assertEqual(manifest["metric"], expected_metric)
        self.assertEqual(manifest["unit"], "lines")
        self.assertEqual(manifest["report_file"], f"report{expected_ext}")
        self.assertEqual(manifest["baseline_kind"], "base-tip")

        # Direct verify
        ver = baseline.verify_baseline(
            manifest_path=bundle / "manifest.json",
            expected_commit=COMMIT_A,
            expected_repo=REPO,
            expected_tree=TREE_A,
            expected_format=fmt,
            expected_config_hash=manifest["config_hash"],
            expected_baseline_kind="base-tip",
            now=NOW,
        )
        self.assertTrue(ver["verified"], ver)

        # Bundle zip extraction + verify
        archive = self.tmp / f"{fmt}.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(bundle / "manifest.json", arcname="manifest.json")
            zf.write(bundle / f"report{expected_ext}", arcname=f"report{expected_ext}")
        extracted = baseline._safe_extract_bundle_zip(archive, self.tmp / f"extracted-{fmt}")
        ver_zip = baseline.verify_baseline(
            manifest_path=extracted,
            expected_commit=COMMIT_A,
            expected_repo=REPO,
            expected_format=fmt,
            expected_config_hash=manifest["config_hash"],
            now=NOW,
        )
        self.assertTrue(ver_zip["verified"], ver_zip)

        # fetch_github_artifact round-trip with mocked opener
        artifact_name = manifest["artifact_name"]
        listing = json.dumps({
            "artifacts": [{
                "id": 99,
                "name": artifact_name,
                "expired": False,
                "created_at": baseline._format_utc(NOW),
                "archive_download_url": "https://api.github.com/download/99",
                "workflow_run": {
                    "id": 42,
                    "head_sha": COMMIT_A,
                    "head_branch": "main",
                    "repository_id": 100,
                    "head_repository_id": 100,
                },
            }]
        }).encode("utf-8")
        zip_bytes = archive.read_bytes()

        def fake_opener(req, timeout=30):
            if "actions/artifacts" in req.full_url:
                return _FakeHTTPResponse(listing)
            return _FakeHTTPResponse(zip_bytes)

        fetched = baseline.fetch_github_artifact(
            repository=REPO,
            expected_commit=COMMIT_A,
            expected_format=fmt,
            expected_config_hash=manifest["config_hash"],
            dest_dir=self.tmp / f"fetched-{fmt}",
            expected_branch="main",
            opener=fake_opener,
            now=NOW,
        )
        self.assertTrue(fetched["verified"], fetched)
        self.assertTrue(Path(fetched["report_path"]).name == f"report{expected_ext}")

    def test_lcov_and_cobertura_create_verify_bundle_and_fetch(self):
        self._roundtrip_format("lcov", "coverage.info", LCOV_SAMPLE, ".info", "line-coverage")
        self._roundtrip_format("cobertura", "coverage.xml", COBERTURA_SAMPLE, ".xml", "line-coverage")

    def test_baseline_kind_backward_compatibility_and_cli(self):
        report = self.tmp / "coverage.info"
        report.write_text(LCOV_SAMPLE, encoding="utf-8")
        legacy_dir = self.tmp / "legacy"
        legacy_manifest = baseline.create_baseline_manifest(
            report_path=report,
            manifest_path=legacy_dir / "manifest.json",
            commit_sha=COMMIT_A,
            repository=REPO,
            fmt="lcov",
            toolchain="node-22",
            test_command="npm test",
            copy_report_to_dir=legacy_dir,
            now=NOW,
        )
        self.assertNotIn("baseline_kind", legacy_manifest)
        # Old v2 manifest without baseline_kind still verifies when omitted
        ver_ok = baseline.verify_baseline(
            manifest_path=legacy_dir / "manifest.json",
            expected_commit=COMMIT_A,
            expected_repo=REPO,
            expected_format="lcov",
            now=NOW,
        )
        self.assertTrue(ver_ok["verified"], ver_ok)
        # Fails cleanly when caller explicitly requires a baseline_kind
        ver_miss = baseline.verify_baseline(
            manifest_path=legacy_dir / "manifest.json",
            expected_commit=COMMIT_A,
            expected_repo=REPO,
            expected_format="lcov",
            expected_baseline_kind="merge-base",
            now=NOW,
        )
        self.assertFalse(ver_miss["verified"])
        self.assertEqual(ver_miss["status"], "mismatch")

        # Invalid baseline_kind rejected on create and schema validation
        with self.assertRaises(ValueError):
            baseline.create_baseline_manifest(
                report_path=report,
                manifest_path=self.tmp / "bad.json",
                commit_sha=COMMIT_A,
                repository=REPO,
                fmt="lcov",
                toolchain="node-22",
                test_command="npm test",
                baseline_kind="latest",
            )
        corrupt = dict(legacy_manifest, baseline_kind="latest")
        (legacy_dir / "manifest.json").write_text(json.dumps(corrupt), encoding="utf-8")
        ver_corrupt = baseline.verify_baseline(
            manifest_path=legacy_dir / "manifest.json",
            expected_commit=COMMIT_A,
            expected_repo=REPO,
            now=NOW,
        )
        self.assertFalse(ver_corrupt["verified"])
        self.assertEqual(ver_corrupt["status"], "corrupt")

        # CLI round-trip with --baseline-kind and --expected-baseline-kind
        cli_dir = self.tmp / "cli-bundle"
        rc = baseline.main([
            "create",
            "--report", str(report),
            "--bundle-dir", str(cli_dir),
            "--commit-sha", COMMIT_A,
            "--repository", REPO,
            "--format", "lcov",
            "--toolchain", "node-22",
            "--test-command", "npm test",
            "--baseline-kind", "merge-base",
        ])
        self.assertEqual(rc, 0)
        rc_ok = baseline.main([
            "verify",
            "--manifest", str(cli_dir / "manifest.json"),
            "--expected-commit", COMMIT_A,
            "--expected-repo", REPO,
            "--expected-format", "lcov",
            "--expected-baseline-kind", "merge-base",
        ])
        self.assertEqual(rc_ok, 0)
        rc_bad = baseline.main([
            "verify",
            "--manifest", str(cli_dir / "manifest.json"),
            "--expected-commit", COMMIT_A,
            "--expected-repo", REPO,
            "--expected-format", "lcov",
            "--expected-baseline-kind", "base-tip",
        ])
        self.assertEqual(rc_bad, 1)

    def test_zip_bomb_ratio_and_traversal_rejected(self):
        report = self.tmp / "coverage.info"
        report.write_text(LCOV_SAMPLE, encoding="utf-8")
        bundle = self.tmp / "b"
        baseline.create_baseline_manifest(
            report_path=report,
            manifest_path=bundle / "manifest.json",
            commit_sha=COMMIT_A,
            repository=REPO,
            fmt="lcov",
            toolchain="node-22",
            test_command="npm test",
            copy_report_to_dir=bundle,
            now=NOW,
        )
        manifest_bytes = (bundle / "manifest.json").read_bytes()

        # >1 MiB zeros compresses >1000x
        bomb_zip = self.tmp / "bomb.zip"
        with zipfile.ZipFile(bomb_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", manifest_bytes)
            zf.writestr("report.info", b"0" * (2 * 1024 * 1024))
        with self.assertRaises(baseline.BaselineError) as ctx:
            baseline._safe_extract_bundle_zip(bomb_zip, self.tmp / "bomb-out")
        self.assertEqual(ctx.exception.status, "corrupt")
        self.assertIn("decompression ratio", str(ctx.exception))

        # Traversal entry rejected
        traversal_zip = self.tmp / "trav.zip"
        with zipfile.ZipFile(traversal_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", manifest_bytes)
            zf.writestr("../report.info", LCOV_SAMPLE.encode("utf-8"))
        with self.assertRaises(baseline.BaselineError) as ctx:
            baseline._safe_extract_bundle_zip(traversal_zip, self.tmp / "trav-out")
        self.assertEqual(ctx.exception.status, "corrupt")


class WorkflowExamplesValidationTests(unittest.TestCase):
    def _known_repo_shas(self):
        sha_re = re.compile(r"uses:\s+[^@\s]+@([0-9a-f]{40})")
        known = set()
        for path in list((ROOT / ".github" / "workflows").glob("*.yml")) + list((ROOT / "examples").glob("*.yml")):
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.lstrip().startswith("#"):
                    continue
                m = sha_re.search(line)
                if m:
                    known.add(m.group(1))
        return known

    def test_hardened_workflow_examples_security_and_structure(self):
        wf_dir = ROOT / "examples" / "workflows"
        expected_files = {
            "README.md",
            "python.yml",
            "javascript.yml",
            "go.yml",
            "jvm.yml",
            "dotnet.yml",
            "cpp.yml",
            "candidate-source-test.yml",
        }
        self.assertTrue(expected_files.issubset({p.name for p in wf_dir.iterdir()}))

        readme = (wf_dir / "README.md").read_text(encoding="utf-8")
        self.assertIn("pull_request_target", readme)
        self.assertIn("0.8.0", readme)
        self.assertIn("JaCoCo", readme)
        self.assertIn(".trx", readme)
        self.assertIn("candidate-source-test.yml", readme)

        known_shas = self._known_repo_shas()
        sha_pin = re.compile(r"uses:\s+([^@\s]+)@([0-9a-f]{40})(?:\s+#.*)?$")
        unpinned_pip = re.compile(r"\bpip3?\s+install\b[^\n]*\bcoverwhy(?!==)")

        for wf in sorted(wf_dir.glob("*.yml")):
            text = wf.read_text(encoding="utf-8")
            code_lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
            code_text = "\n".join(code_lines)
            with self.subTest(workflow=wf.name):
                self.assertNotIn("pull_request_target", code_text)
                self.assertNotIn("write-all", code_text)
                self.assertIsNone(re.search(r":\s*write\b", code_text))
                self.assertIn("permissions:\n  contents: read", code_text)
                self.assertIn("on:\n  pull_request:", code_text)
                self.assertIn("persist-credentials: false", code_text)
                self.assertIn("if: always()", code_text)
                self.assertIsNone(unpinned_pip.search(code_text))

                # Every uses: must be pinned to a real 40-hex SHA already verified in this repo
                uses_lines = [
                    line.strip()
                    for line in code_lines
                    if line.strip().startswith("- uses:") or line.strip().startswith("uses:")
                ]
                self.assertTrue(uses_lines, f"no uses: entries found in {wf.name}")
                for line in uses_lines:
                    m = sha_pin.search(line)
                    self.assertIsNotNone(m, f"unpinned action in {wf.name}: {line}")
                    self.assertIn(m.group(2), known_shas, f"unknown SHA in {wf.name}: {line}")

                # Zero raw ${{ ... }} expressions inside any run: line or block
                in_run_block = False
                run_indent = 0
                for line in code_lines:
                    stripped = line.lstrip()
                    indent = len(line) - len(stripped)
                    if stripped.startswith("run:"):
                        in_run_block = stripped in ("run: |", "run: >", "run: |-")
                        run_indent = indent
                        self.assertNotIn("${{", stripped, f"raw expr in run line of {wf.name}: {stripped}")
                    elif in_run_block:
                        if stripped and indent <= run_indent:
                            in_run_block = False
                        else:
                            self.assertNotIn("${{", stripped, f"raw expr in run block of {wf.name}: {stripped}")

                if wf.name == "jvm.yml":
                    self.assertIn("format: cobertura", code_text)
                    self.assertNotIn("format: jacoco", code_text)
                if wf.name == "candidate-source-test.yml":
                    self.assertNotIn("shoubhitroy-create/coverwhy@", code_text)
                    self.assertIn("summary.py", code_text)
                else:
                    self.assertIn("7c06e37141d3890e4bc4a6b336314a750ff4a35e", code_text)


class ReconciledReviewRegressionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def _run_summary(self, **inputs):
        env = {k: v for k, v in os.environ.items() if not k.startswith("COVER_")}
        env.update({f"COVER_{k}": v for k, v in inputs.items()})
        env.update(
            GITHUB_STEP_SUMMARY=str(self.tmp / "summary.md"),
            GITHUB_OUTPUT=str(self.tmp / "output"),
        )
        return subprocess.run(
            [sys.executable, "-I", "-B", str(ROOT / "summary.py")],
            capture_output=True,
            text=True,
            cwd=self.tmp,
            env=env,
        )

    def test_malformed_signed_native_exit_code_rejected_cleanly(self):
        head = self.tmp / "h.out"
        head.write_text("mode: set\napp.go:1.1,2.2 1 1\n", encoding="utf-8")
        for bad in ("++1", "--1", "+-1", "-+2"):
            res = self._run_summary(HEAD=str(head), NATIVE_EXIT_CODE=bad)
            self.assertEqual(res.returncode, 2, (bad, res.stderr))
            self.assertIn("COVER_NATIVE_EXIT_CODE must be an integer", res.stderr)
            self.assertNotIn("Traceback", res.stderr)

    def test_junit_rendered_summary_escapes_control_chars_and_cr(self):
        junit = self.tmp / "junit.xml"
        junit.write_text(
            '<?xml version="1.0" encoding="utf-8"?>'
            '<testsuite name="s" tests="1" failures="1" errors="0" skipped="0">'
            '<testcase classname="c" name="t_ctrl">'
            '<failure message="bad&#13;line\u009bCSI">detail</failure>'
            '</testcase></testsuite>',
            encoding="utf-8",
        )
        res = self._run_summary(TESTS_HEAD=str(junit))
        self.assertEqual(res.returncode, 0, res.stderr)
        summary_text = (self.tmp / "summary.md").read_text(encoding="utf-8")
        self.assertNotIn("\r", summary_text)
        self.assertNotIn("\u009b", summary_text)


class ActionProvenanceRedTeamTests(unittest.TestCase):
    """Independent red-team checks for summary.py where Wave 4 provenance meets mode/native status."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        self.base_sha = "a" * 40
        self.head_sha = "b" * 40
        self.repo = "example/project"

    def _make_pair(self, fmt, base_name, head_name, *, prefix="pair"):
        pair = {}
        last = None
        for side, name, commit in (("BASE", base_name, self.base_sha), ("HEAD", head_name, self.head_sha)):
            report = self.tmp / f"{prefix}-{name}"
            manifest = self.tmp / f"{prefix}-{name}.manifest.json"
            shutil.copyfile(ROOT / "examples" / name, report)
            last = baseline.create_baseline_manifest(
                report_path=report,
                manifest_path=manifest,
                commit_sha=commit,
                repository=self.repo,
                fmt=fmt,
                toolchain="same toolchain",
                test_command="test all",
            )
            pair[side] = str(report)
            pair[f"{side}_MANIFEST"] = str(manifest)
            pair[f"{side}_COMMIT"] = commit
        assert last is not None
        pair.update(
            REQUIRE_PROVENANCE="true",
            FORMAT=fmt,
            MANIFEST_REPOSITORY=self.repo,
            MANIFEST_CONFIG_HASH=last["config_hash"],
        )
        return pair

    def _make_raw_pair(self, fmt, filename, content, *, prefix="raw"):
        pair = {}
        last = None
        for side, commit in (("BASE", self.base_sha), ("HEAD", self.head_sha)):
            report = self.tmp / f"{prefix}-{side.lower()}-{filename}"
            manifest = self.tmp / f"{prefix}-{side.lower()}-{filename}.manifest.json"
            report.write_text(content, encoding="utf-8")
            last = baseline.create_baseline_manifest(
                report_path=report,
                manifest_path=manifest,
                commit_sha=commit,
                repository=self.repo,
                fmt=fmt,
                toolchain="same toolchain",
                test_command="test all",
            )
            pair[side] = str(report)
            pair[f"{side}_MANIFEST"] = str(manifest)
            pair[f"{side}_COMMIT"] = commit
        assert last is not None
        pair.update(
            REQUIRE_PROVENANCE="true",
            FORMAT="auto",
            MANIFEST_REPOSITORY=self.repo,
            MANIFEST_CONFIG_HASH=last["config_hash"],
        )
        return pair

    def _run_summary(self, inputs, *, extra_env=None, strip_summary_path=False):
        out_path = self.tmp / "github_output.txt"
        sum_path = self.tmp / "github_summary.md"
        out_path.unlink(missing_ok=True)
        sum_path.unlink(missing_ok=True)
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("COVER_") and k not in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY")
        }
        env["GITHUB_OUTPUT"] = str(out_path)
        env["GITHUB_STEP_SUMMARY"] = f"  {sum_path}  " if strip_summary_path else str(sum_path)
        if extra_env:
            env.update(extra_env)
        for key, value in inputs.items():
            env[f"COVER_{key}"] = str(value)
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(ROOT / "summary.py")],
            cwd=self.tmp,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
        )
        md = sum_path.read_text(encoding="utf-8") if sum_path.exists() else ""
        return proc, md, _parse_outputs(out_path)

    def test_provenance_failure_in_advisory_mode_still_exits_2(self):
        base_inputs = self._make_pair("go", "base.out", "head.out")
        cases = {}

        # Missing manifest
        cases["missing"] = {**base_inputs, "HEAD_MANIFEST": str(self.tmp / "missing.manifest.json")}

        # Tampered report (same length)
        tampered = self._make_pair("go", "base.out", "head.out", prefix="tampered")
        head_path = Path(tampered["HEAD"])
        head_path.write_bytes(head_path.read_bytes().replace(b"8 1", b"8 0", 1))
        cases["tampered"] = tampered

        # Stale manifest
        stale = self._make_pair("go", "base.out", "head.out", prefix="stale")
        stale_manifest = Path(stale["BASE_MANIFEST"])
        stale_data = json.loads(stale_manifest.read_text(encoding="utf-8"))
        stale_data["created_at"] = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        stale_manifest.write_text(json.dumps(stale_data), encoding="utf-8")
        cases["stale"] = stale

        # Bad config hash
        cases["bad_hash"] = {**base_inputs, "MANIFEST_CONFIG_HASH": "f" * 64}

        for name, pair in cases.items():
            with self.subTest(case=name):
                proc, md, out = self._run_summary({**pair, "MODE": "advisory"})
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertEqual(out["provenance_status"], "failed")
                self.assertEqual(out["diagnostic_status"], "provenance_failed")
                self.assertEqual(out["effective_mode"], "advisory")
                self.assertEqual(out["native_failed"], "false")
                self.assertIn("## Coverage report provenance", md)
                self.assertIn("Coverage was not compared", md)
                self.assertNotIn("## CoverWhy", md)
                self.assertNotIn("Traceback", proc.stderr)

    def test_provenance_failure_with_native_exit_3_writes_both_sections_and_exits_3(self):
        pair = self._make_pair("go", "base.out", "head.out")
        pair["MANIFEST_REPOSITORY"] = "wrong/repo"
        for mode in ("gate", "advisory"):
            with self.subTest(mode=mode):
                proc, md, out = self._run_summary({
                    **pair,
                    "MODE": mode,
                    "NATIVE_EXIT_CODE": "3",
                    "NATIVE_TEST_STATUS": "failed",
                })
                self.assertEqual(proc.returncode, 3, proc.stderr)
                self.assertEqual(out["provenance_status"], "failed")
                self.assertEqual(out["native_failed"], "true")
                self.assertEqual(out["diagnostic_status"], "native_failed")
                self.assertEqual(out["effective_mode"], mode)
                self.assertIn("## Coverage report provenance", md)
                self.assertIn("Coverage was not compared", md)
                self.assertIn("## Native test status", md)
                self.assertIn("exit_code=`3`", md)
                self.assertNotIn("## CoverWhy", md)

    def test_valid_provenance_with_native_exit_3_preserves_all_sections_and_exits_3(self):
        junit = self.tmp / "junit.xml"
        junit.write_text(JUNIT_PASS, encoding="utf-8")
        configs = (
            ("go", "base.out", "head.out"),
            ("coverage-py", "python-base.json", "python-head.json"),
        )
        for fmt, base_name, head_name in configs:
            with self.subTest(fmt=fmt):
                pair = self._make_pair(fmt, base_name, head_name, prefix=f"ok-{fmt}")
                proc, md, out = self._run_summary({
                    **pair,
                    "MODE": "advisory",
                    "TESTS_HEAD": str(junit),
                    "NATIVE_EXIT_CODE": "3",
                    "NATIVE_TEST_STATUS": "failed",
                })
                self.assertEqual(proc.returncode, 3, proc.stderr)
                self.assertEqual(out["provenance_status"], "verified")
                self.assertEqual(out["native_failed"], "true")
                self.assertEqual(out["diagnostic_status"], "native_failed")
                self.assertEqual(out["effective_mode"], "advisory")
                self.assertEqual(out["tests_read_failed"], "false")
                self.assertIn("## Coverage report provenance", md)
                self.assertIn("**Verified:**", md)
                self.assertIn("## CoverWhy", md)
                self.assertIn("## Test results", md)
                self.assertIn("## Native test status", md)
                self.assertIn("exit_code=`3`", md)

    def test_provenance_rejects_lcov_and_cobertura_explicit_and_auto(self):
        pair = self._make_pair("go", "base.out", "head.out")
        for fmt in ("lcov", "cobertura"):
            with self.subTest(explicit_fmt=fmt):
                proc, md, out = self._run_summary({**pair, "FORMAT": fmt, "MODE": "advisory"})
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertIn("support only Go and coverage.py", proc.stderr)
                self.assertEqual(out["provenance_status"], "failed")
                self.assertEqual(out["diagnostic_status"], "provenance_failed")
                self.assertEqual(out["effective_mode"], "advisory")
                self.assertIn("support only Go and coverage.py", md)

        # Even with FORMAT=auto, schema-v2 LCOV/Cobertura manifests must be rejected
        for fmt, filename, content in (
            ("lcov", "coverage.info", LCOV_SAMPLE),
            ("cobertura", "coverage.xml", COBERTURA_SAMPLE),
        ):
            with self.subTest(auto_fmt=fmt):
                auto_pair = self._make_raw_pair(fmt, filename, content, prefix=f"auto-{fmt}")
                proc, md, out = self._run_summary({**auto_pair, "MODE": "advisory"})
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertIn("support only Go and coverage.py", proc.stderr)
                self.assertEqual(out["provenance_status"], "failed")
                self.assertEqual(out["diagnostic_status"], "provenance_failed")
                self.assertIn("support only Go and coverage.py", md)

    def test_advisory_threshold_failure_without_provenance_exits_0(self):
        head = self.tmp / "head.info"
        head.write_text(LCOV_SAMPLE, encoding="utf-8")
        proc, md, out = self._run_summary({
            "REQUIRE_PROVENANCE": "false",
            "HEAD": str(head),
            "FORMAT": "lcov",
            "MIN_COVERAGE": "99",
            "MODE": "advisory",
        })
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(out["threshold_failed"], "true")
        self.assertEqual(out["diagnostic_status"], "threshold_failed")
        self.assertEqual(out["effective_mode"], "advisory")
        self.assertEqual(out["native_failed"], "false")
        self.assertIn("(advisory mode: not failing the job)", md)

    def test_advisory_cancelled_native_status_exits_1(self):
        head = self.tmp / "head.info"
        head.write_text(LCOV_SAMPLE, encoding="utf-8")
        proc, md, out = self._run_summary({
            "REQUIRE_PROVENANCE": "false",
            "HEAD": str(head),
            "FORMAT": "lcov",
            "MIN_COVERAGE": "50",
            "MODE": "advisory",
            "NATIVE_TEST_STATUS": "cancelled",
        })
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(out["native_failed"], "true")
        self.assertEqual(out["diagnostic_status"], "native_failed")
        self.assertEqual(out["effective_mode"], "advisory")
        self.assertIn("## Native test status", md)
        self.assertIn("status=`cancelled`", md)

    def test_native_exit_code_bounds_never_wrap_to_zero(self):
        head = self.tmp / "head.info"
        head.write_text(LCOV_SAMPLE, encoding="utf-8")
        cases = (
            ("256", "success", 1),
            ("-9", "success", 1),
            ("0", "failed", 1),
            ("512", "", 1),
        )
        for code_raw, status_raw, expected in cases:
            with self.subTest(code=code_raw, status=status_raw):
                proc, _, out = self._run_summary({
                    "HEAD": str(head),
                    "FORMAT": "lcov",
                    "MODE": "advisory",
                    "NATIVE_EXIT_CODE": code_raw,
                    "NATIVE_TEST_STATUS": status_raw,
                })
                self.assertEqual(proc.returncode, expected, proc.stderr)
                self.assertEqual(out["native_failed"], "true")
                self.assertEqual(out["diagnostic_status"], "native_failed")

    def test_secret_env_vars_never_disclosed(self):
        secrets = {
            "GITHUB_TOKEN": "ghp_SUPER_SECRET_TOKEN_12345",
            "CODECOV_TOKEN": "ccv_SUPER_SECRET_CODECOV_67890",
            "AWS_SECRET_ACCESS_KEY": "aws_SUPER_SECRET_KEY_ABCDEF",
        }
        junit = self.tmp / "junit.xml"
        junit.write_text(JUNIT_FAIL, encoding="utf-8")
        pair = self._make_pair("go", "base.out", "head.out")

        for label, inputs in (
            ("verified", {**pair, "MODE": "advisory", "TESTS_HEAD": str(junit), "NATIVE_EXIT_CODE": "3"}),
            ("failed_prov", {**pair, "MANIFEST_REPOSITORY": "wrong/repo", "MODE": "gate", "NATIVE_EXIT_CODE": "3"}),
            ("missing_head", {"HEAD": str(self.tmp / "nope.out"), "MODE": "gate", "NATIVE_TEST_STATUS": "failed"}),
        ):
            with self.subTest(label=label):
                proc, md, out = self._run_summary(inputs, extra_env=secrets)
                combined = "\n".join([
                    md,
                    proc.stdout,
                    proc.stderr,
                    json.dumps(out),
                ])
                for env_name, secret_val in secrets.items():
                    self.assertNotIn(secret_val, combined, f"{env_name} leaked in {label}")

    def test_provenance_head_symlink_oversized_and_malformed_fail_closed(self):
        pair = self._make_pair("go", "base.out", "head.out")
        link = self.tmp / "head-symlink.out"
        try:
            link.symlink_to(pair["HEAD"])
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        proc, md, out = self._run_summary({**pair, "HEAD": str(link), "MODE": "advisory"})
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertEqual(out["provenance_status"], "failed")
        self.assertEqual(out["diagnostic_status"], "provenance_failed")
        self.assertEqual(out["effective_mode"], "advisory")
        self.assertIn("regular non-symlink file", proc.stderr)

        # Oversized head file
        oversized = self._make_pair("go", "base.out", "head.out", prefix="big")
        with Path(oversized["HEAD"]).open("wb") as stream:
            stream.truncate(baseline.MAX_REPORT_BYTES + 1)
        proc_big, _, out_big = self._run_summary({**oversized, "MODE": "advisory"})
        self.assertEqual(proc_big.returncode, 2, proc_big.stderr)
        self.assertEqual(out_big["provenance_status"], "failed")
        self.assertEqual(out_big["diagnostic_status"], "provenance_failed")
        self.assertIn("exceeds maximum size", proc_big.stderr)

        # Malformed JSON manifest
        malformed = self._make_pair("go", "base.out", "head.out", prefix="badjson")
        Path(malformed["HEAD_MANIFEST"]).write_text("{not-json", encoding="utf-8")
        proc_mal, _, out_mal = self._run_summary({**malformed, "MODE": "advisory", "NATIVE_EXIT_CODE": "4"})
        self.assertEqual(proc_mal.returncode, 4, proc_mal.stderr)
        self.assertEqual(out_mal["provenance_status"], "failed")
        self.assertEqual(out_mal["native_failed"], "true")
        self.assertEqual(out_mal["diagnostic_status"], "native_failed")
        self.assertIn("invalid manifest JSON", proc_mal.stderr)

    def test_provenance_unset_mode_and_native_keeps_exact_wave4_output(self):
        pair = self._make_pair("go", "base.out", "head.out")
        pair["MANIFEST_CONFIG_HASH"] = "0" * 64
        proc, md, out = self._run_summary(pair)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertEqual(out, {"provenance_status": "failed"})
        self.assertIn("Coverage was not compared", md)

    def test_native_skipped_and_unknown_not_labeled_passed(self):
        head = self.tmp / "head.info"
        head.write_text(LCOV_SAMPLE, encoding="utf-8")
        for status in ("skipped", "unknown"):
            with self.subTest(status=status):
                proc, md, out = self._run_summary({
                    "HEAD": str(head),
                    "FORMAT": "lcov",
                    "MODE": "gate",
                    "NATIVE_TEST_STATUS": status,
                })
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(out["native_failed"], "false")
                self.assertIn(f"- Outcome: **{status}**", md)
                self.assertNotIn("- Outcome: **passed**", md)

    def test_missing_head_with_tests_and_native_failure_warns_before_native_status(self):
        junit = self.tmp / "junit.xml"
        junit.write_text(JUNIT_PASS, encoding="utf-8")
        proc, md, out = self._run_summary({
            "HEAD": str(self.tmp / "missing.info"),
            "TESTS_HEAD": str(junit),
            "MODE": "gate",
            "NATIVE_TEST_STATUS": "failed",
            "NATIVE_EXIT_CODE": "5",
        })
        self.assertEqual(proc.returncode, 5, proc.stderr)
        self.assertEqual(out["native_failed"], "true")
        self.assertEqual(out["diagnostic_status"], "native_failed")
        self.assertIn("missing or unreadable", md)
        self.assertLess(md.index("missing or unreadable"), md.index("## Native test status"))

    def test_github_step_summary_with_surrounding_whitespace_writes_single_file(self):
        head = self.tmp / "head.info"
        head.write_text(LCOV_SAMPLE, encoding="utf-8")
        proc, md, out = self._run_summary(
            {
                "HEAD": str(head),
                "FORMAT": "lcov",
                "MODE": "gate",
                "NATIVE_TEST_STATUS": "failed",
                "NATIVE_EXIT_CODE": "2",
            },
            strip_summary_path=True,
        )
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertEqual(out["native_failed"], "true")
        self.assertIn("## CoverWhy", md)
        self.assertIn("## Native test status", md)


if __name__ == "__main__":
    unittest.main()
