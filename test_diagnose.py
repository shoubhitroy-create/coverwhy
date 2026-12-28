import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import coverwhy
import diagnose
import testhealth

UP_NO_MORE = ("The percentage increased because less code was measured. "
              "The number of covered statements did not increase.")


def run(base, head, tests=None):
    return diagnose.diagnose(coverwhy.compare(base, head), tests)


def junit(**cases):
    body = "".join(
        f'<testcase classname="t" name="{name}">'
        + (f"<{status}/>" if status != "passed" else "")
        + "</testcase>"
        for name, status in cases.items()
    )
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "r.xml"
        path.write_text(f'<testsuite name="s">{body}</testsuite>')
        return testhealth.read_report(path)


def tests_report(base, head):
    return testhealth.compare_reports(junit(**base), junit(**head))


class CoverageTests(unittest.TestCase):
    def test_example_profiles(self):
        root = Path(__file__).parent / "examples"
        d = run(coverwhy.read_profile(root / "base.out"), coverwhy.read_profile(root / "head.out"))
        self.assertEqual((d["code"], d["severity"], d["headline"]),
                         ("pct_up_no_more_covered", "caution", UP_NO_MORE))
        self.assertEqual(d["facts"][:3], [
            "Coverage: 40% -> 80%.",
            "Covered statements: 8 -> 8 (no change).",
            "Measured statements: 20 -> 10 (-10).",
        ])
        self.assertIn("app/db/db.go", d["facts"][3])

    def test_every_direction(self):
        cases = [
            # before, after, code, severity, headline fragment
            ((8, 20), (6, 10), "pct_up_no_more_covered", "caution", "went down"),
            ((8, 10), (8, 20), "pct_down_no_fewer_covered", "caution", "did not decrease"),
            ((8, 10), (9, 20), "pct_down_no_fewer_covered", "caution", "went up"),
            ((5, 10), (8, 10), "coverage_up", "better", "(5 -> 8)"),
            ((5, 10), (8, 8), "coverage_up", "caution", "both raised"),
            ((5, 10), (18, 20), "coverage_up", "caution", "even though"),
            ((8, 10), (5, 10), "coverage_down", "worse", "(8 -> 5)"),
            ((8, 10), (5, 20), "coverage_down", "caution", "both lowered"),
            ((8, 10), (2, 8), "coverage_down", "caution", "did not offset"),
            ((8, 20), (16, 40), "unchanged", "caution", "more statements are covered"),
            ((16, 40), (8, 20), "unchanged", "caution", "fewer statements are covered"),
            ((0, 10), (0, 20), "unchanged", "caution", "did not change"),
            ((0, 10), (0, 10), "unchanged", "neutral", "did not change (0%)"),
            ((0, 10), (10, 10), "coverage_up", "better", "Coverage increased"),
            ((10, 10), (0, 10), "coverage_down", "worse", "Coverage decreased"),
            ((0, 10), (0, 5), "unchanged", "caution", "less code was measured"),
        ]
        for before, after, code, severity, fragment in cases:
            with self.subTest(before=before, after=after):
                d = run({"a.go": before}, {"a.go": after})
                self.assertEqual((d["code"], d["severity"]), (code, severity), d)
                self.assertIn(fragment, d["headline"])

    def test_files_added_and_removed_are_never_better(self):
        d = run({"a": (5, 10), "old": (0, 2)}, {"a": (8, 10), "new": (2, 2)})
        self.assertEqual(d["severity"], "caution")
        text = " ".join(d["facts"])
        self.assertIn("only in the base report: 1, with 0 of 2", text)
        self.assertIn("only in the head report: 1, with 2 of 2", text)

    def test_same_totals_different_files(self):
        renamed = run({"a": (5, 10)}, {"b": (5, 10)})
        self.assertEqual((renamed["code"], renamed["severity"]), ("unchanged", "caution"))
        self.assertIn("list of measured files", renamed["headline"])
        moved = run({"a": (5, 10), "b": (1, 10)}, {"a": (1, 10), "b": (5, 10)})
        self.assertIn("within files", moved["headline"])
        self.assertIn("fewer covered statements: 1 (a)", " ".join(moved["facts"]))

    def test_rounding_never_hides_a_change(self):
        d = run({"a": (99999, 100000)}, {"a": (100000, 100000)})
        self.assertEqual(d["facts"][0], "Coverage: 99.999% -> 100.000%.")

    def test_excluded_lines(self):
        report = {"before": [5, 10], "after": [8, 10], "files": [], "scope_changed": False,
                  "format": "coverage-py", "unit": "executable lines",
                  "excluded_before": 0, "excluded_after": 3}
        d = diagnose.diagnose(report)
        self.assertEqual(d["severity"], "caution")
        self.assertIn("Excluded lines: 0 -> 3 (+3).", d["facts"])

    def test_rejects_other_modes_and_does_not_mutate(self):
        with self.assertRaises(ValueError):
            diagnose.diagnose({"mode": "single"})
        report = coverwhy.compare({"a": (1, 2)}, {"a": (2, 2)})
        original = copy.deepcopy(report)
        diagnose.diagnose(report)
        self.assertEqual(report, original)

    def test_render_strips_control_characters(self):
        d = run({"a": (1, 2)}, {"a": (1, 2), "x\x1b[31m\u202e\ny": (1, 1)})
        text = diagnose.render_text(d)
        for char in ("\x1b", "\u202e", "\ny"):
            self.assertNotIn(char, text)
        self.assertNotIn("\x1b", json.dumps(d["facts"], ensure_ascii=False))
        self.assertTrue(text.startswith("Diagnosis [caution]: "))


class TestOutcomeTests(unittest.TestCase):
    up = ({"a": (5, 10)}, {"a": (8, 10)})
    same = ({"a": (5, 10)}, {"a": (5, 10)})

    def check(self, base, head, fragment):
        for coverage, code in ((self.up, "coverage_up"), (self.same, None)):
            d = run(*coverage, tests_report(base, head))
            self.assertEqual(d["severity"], "caution", d)
            self.assertIn(fragment, d["headline"])
            if code:
                self.assertEqual(d["code"], code)
            self.assertIn("do not show what caused", d["limits"])
        return d

    def test_newly_failing(self):
        d = self.check({"x": "passed"}, {"x": "failure"}, "1 test that passed before now fails.")
        self.assertEqual(d["code"], "tests_changed_only")
        self.assertIn("t::x", " ".join(d["facts"]))

    def test_newly_skipped(self):
        self.check({"x": "passed"}, {"x": "skipped"}, "1 test is newly skipped.")

    def test_absent(self):
        self.check({"x": "passed", "y": "passed"}, {"x": "passed"}, "not in the newer one")

    def test_no_tests(self):
        self.check({"x": "passed"}, {}, "contains no tests")

    def test_new_failing_and_skipped_to_failing(self):
        self.check({"x": "passed"}, {"x": "passed", "y": "error"}, "1 test fails")
        self.check({"x": "skipped"}, {"x": "failure"}, "1 test fails")

    def test_still_failing_is_not_better(self):
        d = run(*self.up, tests_report({"x": "failure"}, {"x": "failure"}))
        self.assertEqual(d["severity"], "caution")

    def test_new_passing_test_can_be_better(self):
        d = run(*self.up, tests_report({"x": "passed"}, {"x": "passed", "y": "passed"}))
        self.assertEqual(d["severity"], "better")
        d = run(*self.same, tests_report({"x": "passed"}, {"x": "passed", "y": "passed"}))
        self.assertEqual((d["code"], d["severity"]), ("tests_changed_only", "neutral"))

    def test_no_test_changes(self):
        d = run(*self.same, tests_report({"x": "passed"}, {"x": "passed"}))
        self.assertEqual((d["code"], d["severity"]), ("unchanged", "neutral"))

    def test_advisory_cli_equal_mismatch_counts_do_not_imply_improved_tests(self):
        # Same two bare passing testcase records, but declared skipped totals
        # increase from one to two. Both suites disagree, so the equal number
        # of inconsistent suites must not be interpreted as unchanged health.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old, new = root / "base.out", root / "head.out"
            old.write_text("mode: set\nm/a.go:1.1,2.1 1 1\nm/a.go:3.1,4.1 1 0\n",
                           encoding="utf-8")
            new.write_text("mode: set\nm/a.go:1.1,2.1 1 1\nm/a.go:3.1,4.1 1 1\n",
                           encoding="utf-8")
            before, after = root / "base.xml", root / "head.xml"
            cases = '<testcase classname="c" name="a"/><testcase classname="c" name="b"/>'

            def save(path, skipped, body=cases):
                path.write_text(f'<testsuite name="s" tests="2" failures="0" errors="0" skipped="{skipped}">'
                                + body + '</testsuite>', encoding="utf-8")

            def invoke(a, b, extra=()):
                return subprocess.run([sys.executable, str(Path(coverwhy.__file__)), str(a), str(b),
                                       "--tests", str(before), str(after), "--json", *extra],
                                      capture_output=True, text=True, timeout=20)

            for a, b in ((1, 2), (1, 1), (0, 1), (1, 0)):
                with self.subTest(declared_before=a, declared_after=b):
                    save(before, a)
                    save(after, b)
                    result = invoke(old, new, ("--min-coverage", "100"))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    report = json.loads(result.stdout)
                    self.assertEqual(report["before"], [1, 2])
                    self.assertEqual(report["after"], [2, 2])
                    self.assertEqual(report["diagnosis"]["severity"], "caution")
                    self.assertIn("test changes are uncertain", report["diagnosis"]["headline"])
                    self.assertEqual(report["test_health"]["baseline"].get("summary_mismatches", 0), int(bool(a)))
                    self.assertEqual(report["test_health"]["candidate"].get("summary_mismatches", 0), int(bool(b)))
                    self.assertEqual(report["test_health"]["change_counts"]["newly_skipped"], 0)
            # Coverage-only policy continues to fail independently on a true
            # coverage decline; advisory JUnit issues never alter its status.
            failed = invoke(new, old, ("--min-coverage", "100"))
            self.assertEqual(failed.returncode, 1, failed.stderr)
            self.assertEqual(json.loads(failed.stdout)["diagnosis"]["severity"], "worse")

            save(before, 0)
            save(after, 0)
            clean = json.loads(invoke(old, new).stdout)
            self.assertEqual(clean["diagnosis"]["severity"], "better")
            self.assertNotIn("test changes are uncertain", clean["diagnosis"]["headline"])
            save(after, 1, '<testcase classname="c" name="a"><skipped/></testcase>'
                 '<testcase classname="c" name="b"/>')
            actual_skip = json.loads(invoke(old, new).stdout)
            self.assertEqual(actual_skip["test_health"]["change_counts"]["newly_skipped"], 1)
            self.assertIn("1 test is newly skipped", actual_skip["diagnosis"]["headline"])

    def test_loss_stays_worse(self):
        d = run({"a": (8, 10)}, {"a": (5, 10)}, tests_report({"x": "passed"}, {"x": "failure"}))
        self.assertEqual(d["severity"], "worse")


if __name__ == "__main__":
    unittest.main()
