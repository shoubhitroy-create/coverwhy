"""Opt-in comparable endpoint evidence status through the actual history CLI."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


KEY = ("--project", "demo", "--branch", "main", "--scope", "unit-linux")


class RequireComparableCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.db = cls.root / "history.sqlite"
        cls.cli("init")
        cls.high = cls.write("high.info", "SF:a.py\nDA:1,1\nDA:2,1\nLF:2\nLH:2\nend_of_record\n")
        cls.low = cls.write("low.info", "SF:a.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n")
        cls.go = cls.write("go.out", "mode: set\na.go:2.1,4.1 2 1\n")
        cls.partial = cls.write("partial.info", "SF:a.py\nDA:1,1\nLF:2\nLH:1\nend_of_record\n")
        cls.passed = cls.write("passed.xml", '<testsuite name="a" tests="1" failures="0"><testcase classname="a" name="one"/></testsuite>')
        cls.failed = cls.write("failed.xml", '<testsuite name="a" tests="1" failures="1"><testcase classname="a" name="one"><failure/></testcase></testsuite>')
        cls.record("coverage-base", 1, "--coverage", cls.high, "--complete")
        cls.record("coverage-head", 2, "--coverage", cls.low, "--complete")
        cls.record("both-base", 1, "--coverage", cls.high, "--tests", cls.passed, "--complete")
        cls.record("both-head", 2, "--coverage", cls.low, "--tests", cls.failed, "--complete")
        cls.record("go-head", 2, "--coverage", cls.go, "--tests", cls.failed, "--complete")
        cls.record("same-time", 1, "--coverage", cls.high, "--complete")
        cls.record("gap", 3, "--no-reports")
        cls.record("unattested", 3, "--coverage", cls.high, "--tests", cls.passed)
        cls.record("partial", 3, "--coverage", cls.partial, "--tests", cls.passed, "--complete")

    @classmethod
    def write(cls, name, data):
        path = cls.root / name
        path.write_text(data, encoding="utf-8")
        return path

    @classmethod
    def invoke(cls, command, *args):
        return subprocess.run([sys.executable, "-B", "-m", "coverwhy_history", command,
                               "--db", str(cls.db), *map(str, args)], capture_output=True, check=False)

    @classmethod
    def cli(cls, command, *args):
        result = cls.invoke(command, *args)
        if result.returncode:
            raise AssertionError(result.stderr)
        return json.loads(result.stdout)

    @classmethod
    def record(cls, run, day, *args):
        cls.cli("record", *KEY, "--run-id", run, "--commit", f"{day:040x}",
                "--observed-at", f"2026-01-{day:02}T00:00:00Z", *args)

    def comparison(self, base, head, allowed):
        args = (*KEY, "--base-run-id", base, "--head-run-id", head)
        default = self.invoke("compare", *args)
        self.assertEqual(default.returncode, 0, default.stderr)
        self.assertFalse(default.stderr)
        for family, flag in (("any", ("--require-comparable",)),
                             ("any", ("--require-comparable", "any")),
                             ("coverage", ("--require-comparable", "coverage")),
                             ("tests", ("--require-comparable", "tests")),
                             ("both", ("--require-comparable", "both"))):
            with self.subTest(base=base, head=head, flag=flag):
                result = self.invoke("compare", *args, *flag)
                self.assertEqual(result.returncode, 0 if family in allowed else 2, result.stderr)
                self.assertEqual(result.stdout, default.stdout)
                self.assertFalse(result.stderr)
        return json.loads(default.stdout)

    def test_observed_negative_coverage_delta_is_comparable_not_a_gate(self):
        before = self.db.read_bytes()
        report = self.comparison("coverage-base", "coverage-head", {"any", "coverage"})
        self.assertEqual(report["deltas"]["coverage"]["status"], "observed_delta")
        self.assertEqual(report["deltas"]["coverage"]["percentage_points_display"], "-50.000000")
        self.assertEqual(report["deltas"]["tests"], {"status": "no_comparable_observation"})
        report = self.comparison("both-base", "both-head", {"any", "coverage", "tests", "both"})
        self.assertEqual(report["deltas"]["tests"]["failure"], 1)
        self.assertEqual(self.db.read_bytes(), before)

    def test_missing_reverse_and_tied_time_requirements_fail_without_json_change(self):
        for base, head, status in (("coverage-base", "missing", "missing_endpoint"),
                                   ("coverage-head", "coverage-base", "reverse_time_order"),
                                   ("coverage-base", "same-time", "ambiguous_time")):
            report = self.comparison(base, head, set())
            self.assertEqual(report["status"], status)
            self.assertEqual(report["deltas"], {family: {"status": status}
                                                 for family in ("coverage", "tests")})

    def test_mixed_coverage_format_does_not_substitute_valid_test_delta(self):
        report = self.comparison("both-base", "go-head", {"any", "tests"})
        self.assertEqual(report["status"], "selected_endpoints")
        self.assertEqual(report["deltas"]["coverage"], {"status": "incompatible_coverage_format"})
        self.assertEqual(report["deltas"]["tests"]["status"], "observed_delta")
        self.assertEqual(report["deltas"]["tests"]["failure"], 1)

    def test_uncollected_unattested_and_partial_evidence_remains_independent(self):
        report = self.comparison("both-base", "gap", set())
        self.assertEqual(report["deltas"]["coverage"], {"status": "no_comparable_observation"})
        report = self.comparison("both-base", "unattested", set())
        self.assertEqual(report["deltas"]["tests"], {"status": "completeness_not_attested"})
        report = self.comparison("both-base", "partial", {"any", "tests"})
        self.assertEqual(report["deltas"]["coverage"], {"status": "no_comparable_observation"})
        self.assertEqual(report["deltas"]["tests"]["status"], "observed_delta")


if __name__ == "__main__":
    unittest.main()
