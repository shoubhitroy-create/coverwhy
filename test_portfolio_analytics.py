"""Ordinary local history portfolio acceptance through the actual CLI."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class PortfolioCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.db = cls.root / "history.sqlite"
        cls.history("init", "--db", cls.db, "--flags")
        cls.passing = cls.write("passed.xml", '<testsuite name="quote" tests="2" failures="0"><testcase classname="parcel" name="one"/><testcase classname="parcel" name="two"/></testsuite>')
        cls.failing = cls.write("failed.xml", '<testsuite name="quote" tests="2" failures="1"><testcase classname="parcel" name="one"/><testcase classname="parcel" name="two"><failure/></testcase></testsuite>')
        cls.lcov_low = cls.lcov("small-base.info", 1, 2)
        cls.lcov_high = cls.lcov("small-head.info", 2, 2)
        cls.lcov_other = cls.lcov("large-other.info", 4, 8)
        cls.cob_low = cls.cobertura("large-base.xml", 2, 8)
        cls.cob_high = cls.cobertura("large-head.xml", 4, 8)
        cls.partial = cls.write("partial.info", "SF:src/quote.py\nDA:1,1\nLF:2\nLH:1\nend_of_record\n")
        cls.go_low = cls.write("go-base.out", "mode: set\nquote.go:1.1,2.2 6 1\nquote.go:3.1,4.2 4 0\n")
        cls.go_high = cls.write("go-head.out", "mode: set\nquote.go:1.1,2.2 5 1\nquote.go:3.1,4.2 3 0\n")
        specs = [
            ("small", None, "base", 1, cls.lcov_low, cls.passing),
            ("small", None, "head", 3, cls.lcov_high, cls.failing),
            ("small", None, "partial", 4, cls.partial, cls.failing),
            ("large", None, "base", 2, cls.cob_low, cls.passing),
            ("large", None, "head", 4, cls.cob_high, cls.passing),
            ("large", None, "changed-format", 5, cls.lcov_other, cls.passing),
            ("large", None, "late-base", 4, cls.cob_low, cls.passing),
            ("large", None, "late-head", 6, cls.cob_high, cls.passing),
            ("go", "unit", "base", 1, cls.go_low, cls.passing),
            ("go", "unit", "head", 3, cls.go_high, cls.passing),
        ]
        for project, flag, run, day, cov, tests in specs:
            cls.record(project, flag, run, day, cov, tests)
        cls.small = cls.endpoint("small", None, "base", "head")
        cls.large = cls.endpoint("large", None, "base", "head")
        cls.go = cls.endpoint("go", "unit", "base", "head")
        cls.missing = cls.endpoint("large", None, "base", "not-recorded")
        cls.switched = cls.endpoint("large", None, "base", "changed-format")
        cls.overlap = cls.endpoint("large", None, "late-base", "late-head")
        cls.incomplete = cls.endpoint("small", None, "base", "partial")

    @classmethod
    def write(cls, name, text):
        path = cls.root / name
        path.write_text(text, encoding="utf-8")
        return path

    @classmethod
    def lcov(cls, name, covered, measured):
        return cls.write(name, "SF:src/quote.py\n" +
                         "".join(f"DA:{n},{int(n <= covered)}\n" for n in range(1, measured + 1)) +
                         f"LF:{measured}\nLH:{covered}\nend_of_record\n")

    @classmethod
    def cobertura(cls, name, covered, measured):
        rate = covered / measured
        lines = "".join(f'<line number="{n}" hits="{int(n <= covered)}"/>'
                        for n in range(1, measured + 1))
        return cls.write(name, f'<coverage lines-valid="{measured}" lines-covered="{covered}" line-rate="{rate}">'
                         f'<packages><package name="quote"><classes><class name="Quote" filename="quote.py">'
                         f'<lines>{lines}</lines></class></classes></package></packages></coverage>')

    @staticmethod
    def invoke(module, *args):
        return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                              capture_output=True, check=False)

    @classmethod
    def history(cls, *args):
        result = cls.invoke("coverwhy_history", *args)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        return json.loads(result.stdout)

    @classmethod
    def context(cls, project, flag):
        return ["--db", cls.db, "--project", project, "--branch", "main", "--scope", "unit-linux",
                *(("--flag", flag) if flag else ())]

    @classmethod
    def record(cls, project, flag, run, day, cov, tests):
        cls.history("record", *cls.context(project, flag), "--run-id", run, "--commit",
                    f"{day:040x}", "--observed-at", f"2026-01-{day:02}T00:00:00Z",
                    "--ci-state", "failed" if tests == cls.failing else "passed",
                    "--complete", "--coverage", cov, "--tests", tests)

    @classmethod
    def endpoint(cls, project, flag, base, head):
        args = ["compare", *cls.context(project, flag), "--base-run-id", base, "--head-run-id", head]
        result = cls.invoke("coverwhy_history", *args)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        path = cls.root / f"{project}-{base}-{head}.json"
        path.write_bytes(result.stdout)
        return ["--member", project, "main", "unit-linux", flag or "-",
                "statements" if project == "go" else "lines", base, head, path]

    def portfolio(self, *members, expected=0):
        result = self.invoke("coverwhy_portfolio_analytics", *(arg for row in members for arg in row))
        self.assertEqual(result.returncode, expected, result.stderr)
        if expected:
            self.assertFalse(result.stdout)
            return None, result.stderr
        return json.loads(result.stdout), result.stdout

    def cohorts(self, doc):
        return {cohort["unit"]: cohort for cohort in doc["coverage_cohorts"]}

    def test_fixed_cohort_weights_and_distinct_units(self):
        before = self.db.read_bytes()
        result, raw = self.portfolio(self.small, self.large, self.go)
        self.assertEqual(result["schema"], "coverwhy-portfolio-endpoints-v1")
        self.assertEqual(result["member_count"], 3)
        cohorts = self.cohorts(result)
        lines, statements = cohorts["lines"], cohorts["statements"]
        # Weighted formula: (1+2)/(2+8)=30%, (2+4)/(2+8)=60%.
        # Arithmetic mean of repository percentages would give 37.5%/75%.
        self.assertEqual(lines["status"], "observed_delta")
        self.assertEqual(lines["base"], {"covered": 3, "measured": 10, "percentage_display": "30.000000"})
        self.assertEqual(lines["head"], {"covered": 6, "measured": 10, "percentage_display": "60.000000"})
        self.assertEqual(lines["delta"]["percentage_points_display"], "30.000000")
        self.assertEqual(lines["expected_members"], 2)
        self.assertEqual(lines["comparable_members"], 2)
        # Go result remains a separate weighted statement cohort; no blended percentage.
        self.assertEqual(statements["base"], {"covered": 6, "measured": 10, "percentage_display": "60.000000"})
        self.assertEqual(statements["head"], {"covered": 5, "measured": 8, "percentage_display": "62.500000"})
        self.assertEqual(statements["delta"]["covered"], -1)
        self.assertTrue(statements["delta"]["denominator_shrank"])
        self.assertEqual(result["test_cohort"]["base"]["records"], 6)
        self.assertEqual(result["test_cohort"]["delta"]["failure"], 1)
        self.assertEqual(result["test_cohort"]["delta"]["passed"], -1)
        self.assertEqual(result["test_cohort"]["unit"], "reported_test_records")
        self.assertEqual(self.db.read_bytes(), before)
        _, reordered = self.portfolio(self.go, self.large, self.small)
        self.assertEqual(raw, reordered)

    def test_missing_member_withholds_entire_unit_not_comparable_subset(self):
        result, _ = self.portfolio(self.small, self.missing, self.go)
        lines = self.cohorts(result)["lines"]
        self.assertEqual(lines["status"], "incomplete_cohort")
        self.assertEqual(lines["expected_members"], 2)
        self.assertEqual(lines["comparable_members"], 1)
        self.assertEqual(lines["unavailable_members"], [{"project": "large", "status": "missing_endpoint"}])
        self.assertIsNone(lines["base"])
        self.assertIsNone(lines["head"])
        self.assertIsNone(lines["delta"])
        self.assertEqual(self.cohorts(result)["statements"]["status"], "observed_delta")
        self.assertEqual(result["test_cohort"]["status"], "incomplete_cohort")

    def test_independent_families_and_format_switch(self):
        result, _ = self.portfolio(self.incomplete, self.switched, self.go)
        lines = self.cohorts(result)["lines"]
        self.assertEqual(lines["status"], "incomplete_cohort")
        self.assertEqual(lines["unavailable_members"], [
            {"project": "large", "status": "incompatible_coverage_format"},
            {"project": "small", "status": "no_comparable_observation"}])
        self.assertEqual(lines["comparable_members"], 0)
        # Distinct source coverage collectors may be incomparable even when
        # the recorded JUnit outcomes remain independently comparable.
        self.assertEqual(result["test_cohort"]["status"], "observed_delta")
        self.assertEqual(result["test_cohort"]["delta"]["failure"], 1)

    def test_overlapping_windows_and_wrong_unit_status(self):
        result, _ = self.portfolio(self.small, self.overlap)
        lines = self.cohorts(result)["lines"]
        self.assertEqual(lines["status"], "overlapping_endpoint_windows")
        self.assertEqual(lines["comparable_members"], 2)
        self.assertIsNone(lines["delta"])
        self.assertEqual(result["test_cohort"]["status"], "overlapping_endpoint_windows")
        wrong = list(self.go)
        wrong[5] = "lines"
        result, _ = self.portfolio(self.small, wrong)
        lines = self.cohorts(result)["lines"]
        self.assertEqual(lines["status"], "incomplete_cohort")
        self.assertEqual(lines["unavailable_members"], [{"project": "go", "status": "declared_coverage_unit_mismatch"}])

    def test_one_series_per_distinct_project_and_explicit_ids(self):
        self.portfolio(self.small, self.incomplete, expected=2)
        mismatched = list(self.large)
        mismatched[7] = "another-run"
        self.portfolio(self.small, mismatched, expected=2)


if __name__ == "__main__":
    unittest.main()
