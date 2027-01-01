"""CLI ergonomics, doctor readability, Windows path/pipe edge cases, and native producer verification."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import coverwhy_doctor as doctor

ROOT = Path(__file__).resolve().parent
KITS = ROOT / "examples/workspace-kits"
CANARY = "PRIVATE_ERGONOMICS_CANARY_98214"


class DoctorReadabilityAndContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = tempfile.TemporaryDirectory(prefix="cw-dx-cli-")
        self.addCleanup(self.sandbox.cleanup)
        self.root = Path(self.sandbox.name).resolve()

    def write(self, rel: str, data: bytes) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def run_doctor(self, *args: str, expected: int = 0) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "coverwhy_doctor", *args],
            check=False,
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=35,
        )
        self.assertEqual(proc.returncode, expected, proc.stderr + proc.stdout)
        return proc

    def test_human_doctor_output_is_readable_without_raw_json_walls(self) -> None:
        proc = self.run_doctor(str(KITS / "go/head"))
        self.assertIn("Summary:", proc.stdout)
        self.assertIn("Coverage: 3/3 statements covered", proc.stdout)
        self.assertNotIn("Observed counts: {", proc.stdout)
        self.assertIn("Limits:", proc.stdout)

        multi = self.run_doctor(str(KITS / "python/head"))
        self.assertIn("Discovered reports:", multi.stdout)
        self.assertIn("Recognized reports: 2", multi.stdout)
        self.assertNotIn('{"format":', multi.stdout)

        plan_json = json.loads(
            self.run_doctor("--pair", str(KITS / "go/base"), str(KITS / "go/head"), "--local-view", "--json").stdout
        )
        self.assertEqual(plan_json["schema"], doctor.SCHEMA)
        rendered_plan = doctor._render(plan_json)
        self.assertIn("Candidate pairs:", rendered_plan)
        self.assertIn("Pair #1 [selectable]", rendered_plan)
        self.assertNotIn('{"baseline":', rendered_plan)

        p0 = plan_json["pairs"][0]
        cmp_proc = self.run_doctor(
            "--pair", str(KITS / "go/base"), str(KITS / "go/head"),
            "--select", str(p0["id"]), "--confirm-scope", "--verify",
            p0["baseline"]["sha256"], p0["candidate"]["sha256"],
        )
        self.assertIn("Baseline -> Candidate: 2/3 -> 3/3 statements", cmp_proc.stdout)
        self.assertIn("File scope changed: no", cmp_proc.stdout)

    def test_doctor_preserves_privacy_and_escapes_ci_commands_in_human_mode(self) -> None:
        xml = (
            f'<testsuite name="{CANARY}" tests="1" failures="1">'
            f'<testcase classname="a" name="{CANARY}"><failure message="##[error]{CANARY}"/></testcase>'
            "</testsuite>"
        ).encode()
        path = self.write("müşteri dir with spaces/report.xml", xml)
        proc = self.run_doctor("--file", str(path))
        self.assertNotIn(CANARY, proc.stdout + proc.stderr)
        self.assertIn("Tests: 1 recorded (0 passed, 1 failed", proc.stdout)
        self.assertNotIn("##[", proc.stdout)

    def test_doctor_actionable_diagnostics_across_failure_scenarios(self) -> None:
        base = self.write("shrink/base.out", b"mode: set\na.go:1.1,2.1 8 1\nb.go:1.1,2.1 10 0\n")
        head = self.write("shrink/head.out", b"mode: set\na.go:1.1,2.1 8 1\n")
        h1 = hashlib.sha256(base.read_bytes()).hexdigest()
        h2 = hashlib.sha256(head.read_bytes()).hexdigest()
        shrink = self.run_doctor("--compare", str(base), str(head), "--confirm-scope", "--verify", h1, h2)
        self.assertIn("less code was measured", shrink.stdout.lower())
        self.assertIn("File scope changed: yes", shrink.stdout)

        g_set = self.write("incompat/a.out", b"mode: set\na.go:1.1,2.1 2 1\n")
        g_cnt = self.write("incompat/b.out", b"mode: count\na.go:1.1,2.1 2 1\n")
        incompat = self.run_doctor("--compare", str(g_set), str(g_cnt), expected=2)
        self.assertIn("different formats, units or coverage modes", incompat.stdout)
        self.assertIn("Baseline: 2/2 statements covered", incompat.stdout)
        self.assertNotIn('{"branch_data_ignored":', incompat.stdout)

        head.write_bytes(b"mode: set\na.go:1.1,2.1 4 1\n")
        stale = self.run_doctor("--compare", str(base), str(head), "--confirm-scope", "--verify", h1, h2, expected=2)
        self.assertIn("Status: changed", stale.stdout)

        bad_flag = self.run_doctor("--not-a-flag", CANARY, expected=2)
        self.assertNotIn(CANARY, bad_flag.stdout + bad_flag.stderr)

    def test_workspace_scan_human_guidance_suggests_single_report_command(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "coverwhy_workspace", "scan", str(KITS / "go/head")],
            check=False, cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Single-report inspection:", proc.stdout)
        self.assertIn("coverwhy", proc.stdout)

        jproc = subprocess.run(
            [sys.executable, "-B", "-m", "coverwhy_workspace", "scan", str(KITS / "java/head")],
            check=False, cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(jproc.returncode, 0, jproc.stderr)
        self.assertIn("Single-report inspection:", jproc.stdout)
        self.assertIn("coverwhy-tests", jproc.stdout)
        self.assertIn("diagnose", jproc.stdout)


    def test_doctor_local_view_unicode_cp1252_and_full_verify_hashes(self) -> None:
        base = self.write("proj Ω base/coverage.out", b"mode: set\na.go:1.1,2.1 2 0\n")
        head = self.write("proj Ω head/coverage.out", b"mode: set\na.go:1.1,2.1 2 1\n")
        h1 = hashlib.sha256(base.read_bytes()).hexdigest()
        h2 = hashlib.sha256(head.read_bytes()).hexdigest()
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "cp1252"
        env["PYTHONUTF8"] = "0"
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "coverwhy_doctor", "--compare", str(base), str(head), "--local-view"],
            check=False, cwd=ROOT, env=env, capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn(h1, proc.stdout)
        self.assertIn(h2, proc.stdout)
        pair_proc = subprocess.run(
            [sys.executable, "-B", "-m", "coverwhy_doctor", "--pair", str(base.parent), str(head.parent), "--local-view"],
            check=False, cwd=ROOT, env=env, capture_output=True, text=True, timeout=35,
        )
        self.assertEqual(pair_proc.returncode, 0, pair_proc.stderr + pair_proc.stdout)
        self.assertIn(f"--verify {h1} {h2}", pair_proc.stdout)


    def test_workspace_scan_single_report_command_is_valid_and_includes_root(self) -> None:
        sub = self.root / "nested app"
        self.write("nested app/reports/coverage.out", b"mode: set\na.go:1.1,2.1 2 1\n")
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "coverwhy_workspace", "scan", str(sub)],
            check=False, cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        line = next(ln for ln in proc.stdout.splitlines() if ln.startswith("Single-report inspection:"))
        self.assertNotIn("coverwhy & ", line)
        self.assertIn("nested app", line)

    @unittest.skipUnless(os.name == "posix", "POSIX command examples")
    def test_single_report_guidance_preserves_dash_prefixed_relative_paths(self) -> None:
        cases = (
            ("-coverage", "coverage.out", b"mode: set\na.go:1.1,2.1 2 1\n", "coverwhy", []),
            ("-tests", "report.xml", b'<testsuite tests="1"><testcase name="t"/></testsuite>',
             "testhealth", ["diagnose"]),
        )
        env = {**os.environ, "PYTHONPATH": str(ROOT)}
        for folder, name, body, module, prefix in cases:
            with self.subTest(folder=folder):
                self.write(folder + "/" + name, body)
                scan = subprocess.run(
                    [sys.executable, "-B", "-m", "coverwhy_workspace", "scan", "--", folder],
                    cwd=self.root, env=env, capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(scan.returncode, 0, scan.stderr)
                guidance = next(line for line in scan.stdout.splitlines() if line.startswith("Single-report inspection:"))
                argv = shlex.split(guidance.split(": ", 1)[1])
                self.assertEqual(argv[1:], [*prefix, "--", folder + "/" + name])
                result = subprocess.run(
                    [sys.executable, "-B", "-m", module, *argv[1:]],
                    cwd=self.root, env=env, capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_closed_pipe_in_human_doctor_mode(self) -> None:
        p = subprocess.Popen(
            [sys.executable, "-B", "-m", "coverwhy_doctor", str(KITS / "go/head")],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        assert p.stdout is not None and p.stderr is not None
        p.stdout.close()
        err = p.stderr.read()
        p.stderr.close()
        self.assertEqual(p.wait(timeout=20), 0, err)
        self.assertNotIn("BrokenPipeError", err)


class NativeProducerIntegrationTests(unittest.TestCase):
    """Executes genuine local producers (Python coverage.py + pytest; Node.js test runner) when installed."""

    def setUp(self) -> None:
        self.sandbox = tempfile.TemporaryDirectory(prefix="cw-native-prod-")
        self.addCleanup(self.sandbox.cleanup)
        self.root = Path(self.sandbox.name).resolve()

    def test_native_python_pytest_and_coverage_py_end_to_end(self) -> None:
        try:
            import coverage as _cov  # noqa: F401
            import pytest as _pytest  # noqa: F401
        except ImportError:
            self.skipTest("pytest and coverage.py not installed in this interpreter")

        proj = self.root / "py sample Ω"
        proj.mkdir()
        (proj / "calc.py").write_text(
            "def add(a, b):\n"
            "    if a < 0:\n"
            "        return b\n"
            "    return a + b\n",
            encoding="utf-8",
        )
        (proj / "test_calc.py").write_text(
            "from calc import add\n"
            "def test_pos(): assert add(1, 2) == 3\n"
            "def test_neg(): assert add(-1, 2) == 2\n",
            encoding="utf-8",
        )
        r1 = subprocess.run(
            [sys.executable, "-m", "coverage", "run", "-m", "pytest", "-q", "--junitxml=base-junit.xml"],
            check=False, cwd=proj, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        subprocess.run([sys.executable, "-m", "coverage", "json", "-o", "base-cov.json"], cwd=proj, check=True, timeout=20)
        subprocess.run([sys.executable, "-m", "coverage", "xml", "-o", "base-cov.xml"], cwd=proj, check=True, timeout=20)

        r2 = subprocess.run(
            [sys.executable, "-m", "coverage", "run", "-m", "pytest", "-q", "-k", "test_pos", "--junitxml=head-junit.xml"],
            check=False, cwd=proj, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        subprocess.run([sys.executable, "-m", "coverage", "json", "-o", "head-cov.json"], cwd=proj, check=True, timeout=20)

        cw = subprocess.run(
            [sys.executable, str(ROOT / "coverwhy.py"), str(proj / "base-cov.json"), str(proj / "head-cov.json"), "--explain", "--json"],
            check=False, cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(cw.returncode, 0, cw.stderr)
        data = json.loads(cw.stdout)
        self.assertEqual(data["format"], "coverage-py")
        self.assertLess(data["after"][0], data["before"][0])

        jt = subprocess.run(
            [sys.executable, str(ROOT / "testhealth.py"), "compare", str(proj / "base-junit.xml"), str(proj / "head-junit.xml"), "--json"],
            check=False, cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(jt.returncode, 0, jt.stderr)
        jdata = json.loads(jt.stdout)
        self.assertEqual(jdata["counts"]["missing"], 1)

    def test_native_node_test_runner_junit_and_lcov_end_to_end(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        proj = self.root / "node sample"
        proj.mkdir()
        (proj / "math.mjs").write_text(
            "export function sum(a, b) {\n  if (a < 0) return b;\n  return a + b;\n}\n",
            encoding="utf-8",
        )
        (proj / "math.test.mjs").write_text(
            "import test from 'node:test';\n"
            "import assert from 'node:assert/strict';\n"
            "import { sum } from './math.mjs';\n"
            "test('adds positive', () => assert.equal(sum(2, 3), 5));\n"
            "test('handles negative', () => assert.equal(sum(-1, 3), 3));\n",
            encoding="utf-8",
        )
        r_j = subprocess.run(
            [node, "--test", "--test-reporter=junit", "--test-reporter-destination=junit.xml", "math.test.mjs"],
            check=False, cwd=proj, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(r_j.returncode, 0, r_j.stdout + r_j.stderr)
        self.assertTrue((proj / "junit.xml").exists())

        r_l = subprocess.run(
            [node, "--test", "--experimental-test-coverage", "--test-reporter=lcov", "--test-reporter-destination=lcov.info", "math.test.mjs"],
            check=False, cwd=proj, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(r_l.returncode, 0, r_l.stdout + r_l.stderr)
        self.assertTrue((proj / "lcov.info").exists())

        diag = subprocess.run(
            [sys.executable, str(ROOT / "testhealth.py"), "diagnose", str(proj / "junit.xml"), "--json"],
            check=False, cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(diag.returncode, 0, diag.stderr)
        self.assertEqual(json.loads(diag.stdout)["counts"]["passed"], 2)

        cov = subprocess.run(
            [sys.executable, str(ROOT / "coverwhy.py"), str(proj / "lcov.info"), "--json"],
            check=False, cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(cov.returncode, 0, cov.stderr)
        self.assertEqual(json.loads(cov.stdout)["format"], "lcov")


if __name__ == "__main__":
    unittest.main()
