"""Subprocess-level CLI/output contract for the unreleased coverage policy."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_policy


ROOT = Path(__file__).resolve().parent


class PolicyCLIOutputTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.write("src/a.py", "x = 1\ny = 2\n")
        self.write("unit.info", "SF:src/a.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n")
        self.config = {"schema_version": 1, "flags": {"unit": {"format": "lcov", "reports": ["unit.info"]}}}

    def write(self, name, value):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value, encoding="utf-8")
        return path

    def invoke(self, *args, env=None):
        self.write("coverwhy.json", json.dumps(self.config))
        return subprocess.run([sys.executable, "-B", str(ROOT / "coverwhy_policy.py"), *args],
                              cwd=self.root, env=env, capture_output=True, text=True, timeout=20)

    def test_help_and_advisory_distinguish_process_and_gate_verdict(self):
        help_result = self.invoke("--help")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("coverwhy-check", help_result.stdout)
        self.assertIn("--advisory", help_result.stdout)
        self.assertEqual(self.invoke("--version").returncode, 0)
        pass_result = self.invoke("--json")
        self.assertEqual(pass_result.returncode, 0, pass_result.stderr)
        self.assertEqual(json.loads(pass_result.stdout)["verdict"], "pass")
        self.config["project"] = {"min": "100"}
        failed = self.invoke("--json")
        advisory = self.invoke("--json", "--advisory")
        self.assertEqual((failed.returncode, advisory.returncode), (1, 0))
        self.assertEqual(json.loads(failed.stdout), json.loads(advisory.stdout))
        self.assertEqual(json.loads(advisory.stdout)["exit_code"], 1)
        self.assertEqual(self.invoke("--config", "missing.json", "--advisory").returncode, 2)

    @unittest.skipUnless(shutil.which("git"), "requires local Git")
    def test_documented_advisory_snapshot_capture_then_real_gate(self):
        # Same configuration as the docs, with small synthetic saved Go-format
        # reports. No test producer, external repository or network is used.
        self.config = {
            "schema_version": 1,
            "flags": {"unit": {"format": "go", "reports": ["unit.out"]},
                      "integration": {"format": "go", "reports": ["it-*.out"],
                                      "expected_reports": 3, "carryforward": True}},
            "components": {"api": {"paths": ["api/**"], "project": {"min": "80"}}},
            "ignore": ["**/*.pb.go"], "project": {"max_drop_pp": "0.5"},
            "patch": {"min": "90"}, "indirect": {"max_lost_lines": 0},
        }
        before = "package api\n\n" + "".join(f"func {name}() int {{ return {index} }}\n"
                                              for index, name in enumerate("ABCD", 1))

        def git(*args):
            return subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                                   "-c", "commit.gpgsign=false", *args], cwd=self.root, check=True,
                                  capture_output=True, text=True).stdout.strip()

        def reports(n):
            for i, name in enumerate(("unit.out", "it-1.out", "it-2.out", "it-3.out")):
                self.write(name, "mode: set\n" + "".join(
                    f"api/calc.go:{line}.15,{line}.25 1 {int(j==i or n==5 and j==4 and i==0)}\n"
                    for j, line in enumerate(range(3, 3+n))))

        self.write("coverwhy.json", json.dumps(self.config))
        self.write("go.mod", "module example.com/demo\n\ngo 1.20\n")
        self.write("api/calc.go", before)
        self.write(".gitignore", "*.out\ncoverwhy-base.json\n")
        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "base")
        base = git("rev-parse", "HEAD")
        git("update-ref", "refs/remotes/origin/main", base)
        reports(4)
        result = self.invoke("--advisory", "--commit", base, "--save-snapshot", "coverwhy-base.json", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["verdict"], "inconclusive")
        snapshot = json.loads((self.root / "coverwhy-base.json").read_text(encoding="utf-8"))
        self.assertIs(snapshot["complete"], True)

        self.write("api/calc.go", before+"func E() int { return 5 }\n")
        git("commit", "-qam", "head")
        reports(5)
        merge_base = git("merge-base", "HEAD", "origin/main")
        result = self.invoke("--baseline", "coverwhy-base.json", "--expect-baseline-commit",
                             merge_base, "--git-base", "origin/main", "--json")
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["verdict"], "pass")
        self.assertEqual(report["gates_configured"], 4)

    def test_report_marker_is_neutralized_without_changing_decoded_json(self):
        marker = "src/a##[notice]CW_OUTPUT_CANARY.py"
        self.write("unit.info", f"SF:{marker}\nDA:1,1\nLF:1\nLH:1\nend_of_record\n")
        plain = self.invoke()
        encoded = self.invoke("--json")
        self.assertEqual((plain.returncode, encoded.returncode), (1, 1))
        self.assertNotIn("##[", plain.stdout)
        self.assertNotIn("##[", encoded.stdout)
        self.assertIn("#\\x23[", plain.stdout)
        report = json.loads(encoded.stdout)
        self.assertEqual(report["verdict"], "inconclusive")
        self.assertTrue(any(p["path"] == marker for p in report["problems"]))

    def test_errors_and_argparse_cannot_inject_runner_commands(self):
        paths = (("--config", "absent##[notice]CW_PATH\n::notice::CW_ERROR"),
                 ("--unknown##[notice]CW_ARG\n::notice::CW_ARG_ERROR",))
        for args in paths:
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertNotIn("##[", result.stderr)
                self.assertNotIn("\n::", result.stderr)
                self.assertNotIn("Traceback", result.stderr)

    def test_render_distinguishes_unavailable_current_and_historical_values(self):
        # Shape supplied by the corrected policy engine: observed counts can
        # exist without a score, and carried counts are historical only.
        report = {
            "verdict": "inconclusive",
            "scopes": {
                "total": {"covered": 2, "measured": 3, "unit": "lines", "percent": None,
                          "status": "inconclusive",
                          "patch": {"covered": 1, "measured": 1, "percent": None}},
                "flag:unit": {"covered": 0, "measured": 0, "unit": None,
                              "percent": None, "status": "inconclusive",
                              "patch": {"covered": 0, "measured": 0, "percent": None,
                                        "status": "inconclusive"}},
                "component:mixed": {"covered": None, "measured": None, "unit": None,
                                    "percent": None, "status": "mixed_units"},
            },
            "flags": {"unit": {"carried": {"from_commit": "a"*40, "runs": 1, "changed_files": ["src/a.py"]},
                               "historical_reference_only": {"covered": 2, "measured": 3,
                                                             "unit": "lines", "percent": "66.66"}}},
            "checks": [], "patch_files": None, "indirect": None, "problems": [],
        }
        text = coverwhy_policy.render(report)
        self.assertIn("score unavailable (2/3 observed lines; incomplete evidence)", text)
        self.assertIn("patch score unavailable (1/1 observed changed lines)", text)
        self.assertIn("patch score unavailable (incomplete or unmeasured evidence)", text)
        self.assertIn("no score (mixed units: not combined)", text)
        self.assertIn("no current score (incomplete or unmeasured evidence)", text)
        self.assertIn("historical reference only, excluded from current gates", text)
        self.assertIn("Historical reported coverage: 66.66% (2/3 lines); not current coverage.", text)
        self.assertNotIn("None%", text)
        self.assertNotIn("counted as uncovered", text)

    def test_unrepresentable_console_character_preserves_policy_verdict(self):
        self.write("unit.info", "SF:src/é.py\nDA:1,1\nLF:1\nLH:1\nend_of_record\n")
        result = self.invoke(env={**os.environ, "PYTHONIOENCODING": "ascii"})
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("INCONCLUSIVE", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_closed_stdout_pipe_preserves_policy_exit(self):
        self.write("coverwhy.json", json.dumps(self.config))
        for args, verdict in (([], 0), (["--json"], 0)):
            with self.subTest(args=args, verdict=verdict):
                self._closed_pipe(args, verdict)
        self.config["project"] = {"min": "100"}
        self.write("coverwhy.json", json.dumps(self.config))
        for args, verdict in (([], 1), (["--json"], 1), (["--json", "--advisory"], 0)):
            with self.subTest(args=args, verdict=verdict):
                self._closed_pipe(args, verdict)

    def _closed_pipe(self, args, verdict):
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, "wb") as output:
            result = subprocess.run([sys.executable, "-B", str(ROOT / "coverwhy_policy.py"), *args],
                                    cwd=self.root, stdout=output, stderr=subprocess.PIPE, timeout=20)
        self.assertEqual(result.returncode, verdict, result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)

    @unittest.skipUnless(Path("/dev/full").exists(), "requires an unwritable output device")
    def test_failed_nonpipe_output_is_exit_2(self):
        self.write("coverwhy.json", json.dumps(self.config))
        with open("/dev/full", "wb") as output:
            result = subprocess.run([sys.executable, "-B", str(ROOT / "coverwhy_policy.py"), "--json"],
                                    cwd=self.root, stdout=output, stderr=subprocess.PIPE, timeout=20)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
