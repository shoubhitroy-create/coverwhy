"""Doctor integration: real producer kits, confirmation and private bounded intake."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import coverwhy_doctor as doctor
from coverwhy_workspace.scan import Scan
from coverwhy_workspace.plan import metadata

ROOT = Path(__file__).resolve().parent
KITS = ROOT / "examples/workspace-kits"
CANARY = "DO_NOT_PRINT_PRIVATE_VALUE_60237"


def go(hits=1, mode="set", name="customer/example.go"):
    return f"mode: {mode}\n{name}:1.1,2.1 2 {hits}\n".encode()


def junit(failing=False, declared=1, name=CANARY):
    outcome = f'<failure message="{CANARY}"/>' if failing else ""
    return (f'<testsuite name="{CANARY}" tests="{declared}" failures="{int(failing)}">'
            f'<testcase classname="{CANARY}" name="{name}">{outcome}</testcase></testsuite>').encode()


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.sandbox = tempfile.TemporaryDirectory(prefix="cw-doctor-")
        self.addCleanup(self.sandbox.cleanup)
        self.root = Path(self.sandbox.name).resolve()

    def write(self, path, data):
        location = self.root / path
        location.parent.mkdir(parents=True, exist_ok=True)
        location.write_bytes(data)
        return location

    def cli(self, *args, expected=0):
        p = subprocess.run([sys.executable, "-B", "-m", "coverwhy_doctor", *map(str, args), "--json"],
                           cwd=ROOT, capture_output=True, text=True, timeout=35)
        self.assertEqual(p.returncode, expected, p.stderr + p.stdout)
        self.assertNotIn(CANARY, p.stdout + p.stderr)
        self.assertFalse(p.stderr, p.stderr)
        result = json.loads(p.stdout)
        self.assertEqual(result["schema"], doctor.SCHEMA)
        self.assertTrue(result["advisory_only"])
        return result

    def test_real_workspace_current_report_kits(self):
        for kit, fmt, counts in (("go", "go", (3, 3)), ("jest", "lcov", (4, 4)),
                                 ("dotnet", "cobertura", (39, 51)), ("java", "junit", None)):
            with self.subTest(kit=kit):
                row = self.cli(KITS / kit / "head")
                self.assertEqual(row["status"], "current")
                self.assertEqual(row["signature"][0], fmt)
                self.assertFalse(row["scope_confirmed_by_user"])
                self.assertIn("not a regression", row["next_steps"][0])
                if counts:
                    self.assertEqual((row["metrics"]["covered"], row["metrics"]["measured"]), counts)
                else:
                    self.assertGreater(row["metrics"]["records"], 0)

    def test_two_real_reports_do_not_guess(self):
        result = self.cli(KITS / "python/head")
        self.assertEqual(result["status"], "selection-required")
        self.assertEqual(result["recognized_reports"], 2)
        self.assertNotIn("signature", result)
        self.assertTrue(all("path" not in r and "sha256" not in r for r in result["reports"]))
        chosen = self.cli(KITS / "python/head", "--only", "coverage.json")
        self.assertEqual(chosen["metrics"]["covered"], 4)

    def test_plan_and_confirm_real_five_kits(self):
        expected = {"go": ([2, 3], [3, 3]), "jest": ([3, 4], [4, 4]),
                    "python": ([3, 4], [4, 4]), "dotnet": ([25, 51], [39, 51])}
        for name in ("go", "jest", "python", "dotnet", "java"):
            with self.subTest(kit=name):
                args = ("--pair", KITS / name / "base", KITS / name / "head")
                plan = self.cli(*args, "--local-view")
                self.assertEqual(plan["status"], "comparison-ready")
                self.assertFalse(plan["scope_confirmed_by_user"])
                self.assertNotIn("selected", plan)
                for pair in plan["pairs"]:
                    self.assertTrue(pair["selectable"])
                    result = self.cli(*args, "--select", pair["id"], "--confirm-scope", "--verify",
                                      pair["baseline"]["sha256"], pair["candidate"]["sha256"])
                    self.assertEqual(result["status"], "compared")
                    self.assertTrue(result["scope_confirmed_by_user"] and result["exact_bytes_revalidated"])
                    self.assertNotIn("path", result["selected"][0])
                    if pair["baseline"]["format"] != "junit":
                        self.assertEqual((result["metrics"]["baseline"], result["metrics"]["candidate"]), expected[name])
                    else:
                        self.assertGreater(result["metrics"]["candidate"]["records"], 0)

    def test_missing_workspace_static_hints_no_commands_executed(self):
        sentinel = self.root / "created-by-script"
        self.write("pyproject.toml", '[tool.pytest.ini_options]\naddopts = "--cov-report=xml --junitxml=junit.xml"\n'.encode())
        self.write(".github/workflows/ci.yml", f"jobs:\n  test:\n    steps:\n      - run: go test -coverprofile=coverage.out; touch {sentinel}\n      - run: echo {CANARY}\n".encode())
        result = self.cli(self.root)
        self.assertEqual(result["status"], "missing")
        hints = result["producer_hints"]
        self.assertEqual(hints["status"], "static-only")
        self.assertIn("go test", hints["commands"])
        self.assertIn("cobertura", hints["output_formats"])
        self.assertIn("junit", hints["output_formats"])
        self.assertFalse(sentinel.exists())
        self.assertNotIn(str(self.root), json.dumps(result))

    def test_target_source_and_environment_are_not_imported(self):
        marker = self.root / "unexpected-import"
        for module in ("coverwhy.py", "testhealth.py", "sitecustomize.py", "coverwhy_doctor.py"):
            self.write(module, f"open({str(marker)!r}, 'w').write('ran')\n".encode())
        self.write("coverage.out", go())
        snap = doctor._explicit(str(self.root / "coverage.out"), doctor.MIB)
        with patch.dict(os.environ, {"PYTHONPATH": str(self.root)}):
            # Check the actual isolated child, independent of the outer
            # launching interpreter's startup configuration.
            result = doctor._engine([snap], 15)
        self.assertEqual(result["status"], "current")
        self.assertFalse(marker.exists())

    def test_private_current_junit_unicode_filename(self):
        path = self.write("müşteri results/test result.xml", junit(True))
        result = self.cli("--file", path)
        self.assertEqual(result["status"], "current")
        self.assertEqual(result["metrics"]["outcomes"]["failure"], 1)
        self.assertNotIn("test result", json.dumps(result))
        local = self.cli("--file", path, "--local-view")
        self.assertEqual(local["selected"][0]["path"], str(path))
        self.assertEqual(local["selected"][0]["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())

    def test_empty_and_wrong_format(self):
        empty = self.cli("--file", self.write("coverage.out", b""), expected=2)
        self.assertEqual(empty["status"], "missing")
        wrong = self.cli("--file", self.write("package.json", json.dumps({"name": CANARY}).encode()), expected=2)
        self.assertEqual(wrong["status"], "unusable")
        absent = self.cli("--file", self.root / "none.out", expected=2)
        self.assertEqual(absent["status"], "missing")

    def test_known_partial_coverage_and_junit_are_not_success(self):
        coverage = self.cli("--file", ROOT / "tests/fixtures/v071/coveragepy-7.17.0-two-roots-dropped.cobertura", expected=2)
        self.assertEqual(coverage["status"], "partial")
        self.assertIn("Full-run coverage is unknown", coverage["headline"])
        wrong = self.cli("--file", self.write("junit.xml", junit(declared=2)), expected=2)
        self.assertEqual(wrong["status"], "partial")
        self.assertEqual(wrong["metrics"]["records"], 1)
        self.assertEqual(wrong["metrics"]["summary_mismatches"], 1)
        empty = self.cli("--file", self.write("empty.junit", b'<testsuite tests="0"/>'), expected=2)
        self.assertEqual(empty["status"], "partial")

    def test_direct_compare_plan_requires_confirmation_and_replays_exact_bytes(self):
        base = self.write("old/coverage.out", go(0))
        head = self.write("new/coverage.out", go(1))
        plan = self.cli("--compare", base, head, "--local-view")
        self.assertEqual(plan["status"], "comparison-ready")
        self.assertFalse(plan["scope_confirmed_by_user"])
        self.assertIn("confirm", plan["headline"].lower())
        hashes = [item["sha256"] for item in plan["selected"]]
        verdict = self.cli("--compare", base, head, "--confirm-scope", "--verify", *hashes)
        self.assertEqual(verdict["status"], "compared")
        self.assertEqual(verdict["metrics"]["baseline"], [0, 2])
        self.assertEqual(verdict["metrics"]["candidate"], [2, 2])
        self.assertNotIn("customer/example.go", json.dumps(verdict))
        self.write("new/coverage.out", go(0))
        stale = self.cli("--compare", base, head, "--confirm-scope", "--verify", *hashes, expected=2)
        self.assertEqual(stale["status"], "changed")
        self.assertFalse(stale["scope_confirmed_by_user"])

    def test_direct_mismatched_go_mode_does_not_compare(self):
        base = self.write("base.out", go(0, mode="set"))
        head = self.write("head.out", go(1, mode="count"))
        ready = self.cli("--compare", base, head, expected=2)
        self.assertEqual(ready["status"], "incompatible")
        verified = self.cli("--compare", base, head, "--confirm-scope", "--verify",
                            hashlib.sha256(base.read_bytes()).hexdigest(), hashlib.sha256(head.read_bytes()).hexdigest(), expected=2)
        self.assertEqual(verified["status"], "incompatible")

    def test_junit_compare_regressions_without_test_names_or_gate(self):
        left = self.write("base.junit", junit(False)); right = self.write("head.junit", junit(True))
        hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in (left, right)]
        row = self.cli("--compare", left, right, "--confirm-scope", "--verify", *hashes)
        self.assertEqual(row["status"], "compared")
        self.assertEqual(row["metrics"]["change_counts"]["regression"], 1)
        self.assertEqual(row["metrics"]["candidate"]["outcomes"]["failure"], 1)

    def test_workspace_stale_fingerprint(self):
        left = self.write("base/coverage.out", go(0)); right = self.write("head/coverage.out", go(1))
        args = ("--pair", left.parent, right.parent)
        plan = self.cli(*args, "--local-view")
        pair = plan["pairs"][0]
        right.write_bytes(go(1, name="other/example.go"))
        row = self.cli(*args, "--select", pair["id"], "--confirm-scope", "--verify",
                       pair["baseline"]["sha256"], pair["candidate"]["sha256"], expected=2)
        self.assertEqual(row["status"], "changed")

    def test_plausible_move_and_duplicate_reports_cannot_dispatch(self):
        left = self.write("old/a/coverage.out", go(0)); right = self.write("new/b/coverage.out", go(1))
        args = ("--pair", left.parents[1], right.parents[1])
        result = self.cli(*args)
        self.assertEqual(result["status"], "selection-required")
        self.assertEqual(result["pairs"][0]["status"], "plausible")
        row = self.cli(*args, "--select", 1, "--confirm-scope", "--verify", "0" * 64, "1" * 64, expected=2)
        self.assertEqual(row["status"], "blocked")
        self.write("new/a/coverage.out", go(1))
        result = self.cli(*args)
        self.assertFalse(any(p["selectable"] for p in result["pairs"]))

    def test_partial_scan_blocks_even_exact_match(self):
        left = self.write("base/coverage.out", go(0)); right = self.write("head/coverage.out", go(1))
        self.write("head/extra/test.out", go(1))
        args = ("--pair", left.parent, right.parent, "--max-depth", 0)
        result = self.cli(*args, expected=2)
        self.assertEqual(result["status"], "blocked")
        self.assertTrue(result["scan_partial"])
        self.assertEqual(result["metrics"]["selectable_pairs"], 0)

    def test_manifest_mismatch_blocks_pair(self):
        left = self.write("base/coverage.out", go(0)); right = self.write("head/coverage.out", go(1))
        inv = Scan().run(left.parent)
        inv.update(kind="inventory", run=metadata(tool="Go tests"))
        manifest = self.write("base.cw.json", json.dumps(inv).encode())
        left.write_bytes(go(0, name="changed/example.go"))
        result = self.cli("--pair", left.parent, right.parent, "--base-manifest", manifest, expected=2)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("changed since inventory", " ".join(result["review_reasons"]))

    def test_identical_bytes_not_distinct_run(self):
        left = self.write("base/coverage.out", go()); right = self.write("head/coverage.out", go())
        direct = self.cli("--compare", left, right)
        self.assertEqual(direct["status"], "identical")
        paired = self.cli("--pair", left.parent, right.parent)
        self.assertFalse(paired["pairs"][0]["selectable"])

    def test_private_and_special_paths_rejected(self):
        path = self.write(".env", go())
        row = self.cli("--file", path, expected=2)
        self.assertEqual(row["status"], "blocked")
        path = self.write("reports/coverage.out", go())
        link = self.root / "link.out"
        try:
            os.link(path, link)
        except OSError:
            self.skipTest("hard links are not available on this filesystem")
        self.assertEqual(self.cli("--file", link, expected=2)["status"], "blocked")

    def test_symlink_paths_not_followed(self):
        actual = self.write("real/coverage.out", go())
        link = self.root / "other.out"
        try:
            link.symlink_to(actual)
            ancestor = self.root / "alias"
            ancestor.symlink_to(actual.parent, target_is_directory=True)
        except OSError:
            self.skipTest("symlink creation unavailable")
        for path in (link, ancestor / actual.name):
            with self.subTest(path=path.name):
                self.assertEqual(self.cli("--file", path, expected=2)["status"], "blocked")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "FIFO unsupported")
    def test_fifo_path_never_read(self):
        link = self.root / "coverage.out"
        os.mkfifo(link)
        self.assertEqual(self.cli("--file", link, expected=2)["status"], "blocked")

    def test_cross_platform_untrusted_paths_are_rejected(self):
        for path in (r"\\server\share\coverage.out", r"\\?\C:\coverage.out", "https://a/coverage.out", "NUL.out", "C:coverage.out"):
            with self.subTest(path=path):
                row = self.cli("--file", path, expected=2)
                self.assertIn(row["status"], ("blocked", "missing"))

    def test_limit_and_worker_timeout_fail_without_raw_details(self):
        path = self.write("coverage.out", b"x" * (doctor.MIB+1))
        self.assertEqual(self.cli("--file", path, "--max-mib", 1, expected=2)["status"], "blocked")
        snap = doctor._explicit(str(self.write("small.out", go())), doctor.MIB)
        with patch("coverwhy_doctor.subprocess.run", side_effect=subprocess.TimeoutExpired([CANARY], 1)):
            with self.assertRaisesRegex(doctor.DoctorError, "time limit") as cm:
                doctor._engine([snap], 1)
            self.assertNotIn(CANARY, str(cm.exception))

    def test_entities_and_oversized_json_do_not_produce_new_results(self):
        for data in (f'<!DOCTYPE testsuite [<!ENTITY x SYSTEM "file:///no/{CANARY}">]><testsuite>&x;</testsuite>'.encode(),
                     (f'{{"meta":{{}},"files":{{"{CANARY}":' + '9' * 5000 + '}}').encode()):
            result = self.cli("--file", self.write("report.xml", data), expected=2)
            self.assertEqual(result["status"], "unusable")

    def test_argparse_does_not_echo_private_arguments(self):
        for args in (("--file", "a", "--confirm-scope"), ("--unknown", CANARY),
                     ("--compare", "a", "b", "--confirm-scope", "--verify", CANARY, CANARY)):
            p = subprocess.run([sys.executable, "-B", "-m", "coverwhy_doctor", *args], cwd=ROOT, capture_output=True, text=True)
            self.assertEqual(p.returncode, 2)
            self.assertNotIn(CANARY, p.stdout + p.stderr)

    def test_actual_closed_pipe(self):
        p = subprocess.Popen([sys.executable, "-B", "-m", "coverwhy_doctor", str(KITS / "go/head"), "--json"],
                             cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        assert p.stdout is not None and p.stderr is not None
        p.stdout.close()
        err = p.stderr.read(); p.stderr.close()
        self.assertEqual(p.wait(timeout=20), 0, err)
        self.assertNotIn("BrokenPipeError", err)


if __name__ == "__main__":
    unittest.main()
