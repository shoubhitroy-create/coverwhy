"""Actual CLI history checkpoints and fixed-cohort portfolio trends."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class PortfolioTrendCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.db = cls.root / "history.sqlite"
        cls.history("init", "--db", cls.db, "--flags")
        cls.low = cls.write("small-low.info", "SF:a.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n")
        cls.high = cls.write("small-high.info", "SF:a.py\nDA:1,1\nDA:2,1\nLF:2\nLH:2\nend_of_record\n")
        cls.partial = cls.write("partial.info", "SF:a.py\nDA:1,1\nLF:2\nLH:1\nend_of_record\n")
        cls.large_base = cls.cobertura("large-base.xml", 2)
        cls.large_head = cls.cobertura("large-head.xml", 4)
        cls.go_base = cls.write("go-base.out", "mode: set\nquote.go:1.1,2.2 6 1\nquote.go:3.1,4.2 4 0\n")
        cls.go_middle = cls.write("go-middle.out", "mode: set\nquote.go:1.1,2.2 5 1\nquote.go:3.1,4.2 3 0\n")
        cls.go_head = cls.write("go-head.out", "mode: set\nquote.go:1.1,2.2 7 1\nquote.go:3.1,4.2 1 0\n")
        cls.passed = cls.write("passed.xml", '<testsuite name="quote" tests="2" failures="0"><testcase classname="quote" name="one"/><testcase classname="quote" name="two"/></testsuite>')
        cls.failed = cls.write("failed.xml", '<testsuite name="quote" tests="2" failures="1"><testcase classname="quote" name="one"/><testcase classname="quote" name="two"><failure/></testcase></testsuite>')
        for n, report in enumerate((cls.low, cls.high, cls.high, cls.low, cls.partial), 1):
            cls.record("small", None, n, report, cls.failed if n == 4 else cls.passed)
        for n, report in ((1, cls.large_base), (3, cls.large_head), (4, cls.large_head), (5, cls.high)):
            cls.record("large", None, n, report, cls.passed)
        for n, report in enumerate((cls.go_base, cls.go_middle, cls.go_head, cls.go_head, cls.go_head), 1):
            cls.record("go", "unit", n, report, cls.passed)
        cls.small = cls.export("small.json", "trend", "small", None)
        cls.large = cls.export("large.json", "audit-trend", "large", None,
                               *(value for n in range(1, 6) for value in
                                 ("--expect", f"r{n}", f"{n:040x}", f"2026-01-{n:02}T00:00:00Z")))
        cls.go = cls.export("go.json", "trend", "go", "unit")
        cls.members = [
            {"project": "small", "branch": "main", "scope": "unit-linux", "flag": None,
             "unit": "lines", "format": "lcov", "history": cls.small.name},
            {"project": "large", "branch": "main", "scope": "unit-linux", "flag": None,
             "unit": "lines", "format": "cobertura", "history": cls.large.name},
            {"project": "go", "branch": "main", "scope": "unit-linux", "flag": "unit",
             "unit": "statements", "format": "go", "history": cls.go.name},
        ]

    @classmethod
    def write(cls, name, text):
        path = cls.root / name
        path.write_text(text, encoding="utf-8")
        return path

    @classmethod
    def cobertura(cls, name, covered):
        lines = "".join(f'<line number="{n}" hits="{int(n <= covered)}"/>' for n in range(1, 9))
        return cls.write(name, f'<coverage lines-valid="8" lines-covered="{covered}" line-rate="{covered/8}">'
                         '<packages><package name="q"><classes><class name="q" filename="q.py">'
                         f'<lines>{lines}</lines></class></classes></package></packages></coverage>')

    @staticmethod
    def invoke(module, *args):
        return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)],
                              capture_output=True, check=False)

    @classmethod
    def history(cls, *args):
        result = cls.invoke("coverwhy_history", *args)
        if result.returncode:
            raise AssertionError(result.stderr)
        return json.loads(result.stdout)

    @classmethod
    def context(cls, project, flag):
        return ["--db", cls.db, "--project", project, "--branch", "main", "--scope", "unit-linux",
                *(("--flag", flag) if flag else ())]

    @classmethod
    def record(cls, project, flag, day, report, tests):
        cls.history("record", *cls.context(project, flag), "--run-id", f"r{day}",
                    "--commit", f"{day:040x}", "--observed-at", f"2026-01-{day:02}T00:00:00Z",
                    "--ci-state", "passed", "--complete", "--coverage", report, "--tests", tests)

    @classmethod
    def export(cls, filename, command, project, flag, *args):
        result = cls.invoke("coverwhy_history", command, *cls.context(project, flag), *args)
        if result.returncode:
            raise AssertionError(result.stderr)
        path = cls.root / filename
        path.write_bytes(result.stdout)
        return path

    @staticmethod
    def point(label, small, large, go):
        return {"label": label, "runs": {"small": small, "large": large, "go": go}}

    def trend(self, *points, members=None, expected=0):
        path = self.root / "manifest.json"
        path.write_text(json.dumps({"members": members or self.members, "checkpoints": list(points)}))
        result = self.invoke("coverwhy_portfolio_trend", path)
        self.assertEqual(result.returncode, expected, result.stderr)
        if expected:
            self.assertFalse(result.stdout)
            return None, result.stderr
        return json.loads(result.stdout), result.stdout

    @staticmethod
    def cohorts(point):
        return {cohort["unit"]: cohort for cohort in point["coverage_cohorts"]}

    def test_four_checkpoints_weighted_units_and_no_gap_bridge(self):
        before = self.db.read_bytes()
        points = [self.point(f"c{n}", f"r{n}", f"r{n}", f"r{n}") for n in range(1, 5)]
        report, raw = self.trend(*points)
        self.assertEqual(report["schema"], "coverwhy-portfolio-checkpoints-v1")
        self.assertEqual(report["status"], "evidence_incomplete")
        start, middle, after, later = report["checkpoints"]
        self.assertEqual(self.cohorts(start)["lines"]["totals"],
                         {"covered": 3, "measured": 10, "percentage_display": "30.000000"})
        self.assertEqual(self.cohorts(start)["statements"]["totals"]["covered"], 6)
        line_gap = self.cohorts(middle)["lines"]
        self.assertEqual(line_gap["status"], "incomplete_cohort")
        self.assertIsNone(line_gap["totals"])
        self.assertEqual(line_gap["unavailable_members"],
                         [{"project": "large", "status": "expected_run_not_recorded"}])
        self.assertEqual(self.cohorts(middle)["statements"]["delta_from_previous"]["percentage_points_display"], "2.500000")
        self.assertEqual(self.cohorts(after)["lines"]["totals"],
                         {"covered": 6, "measured": 10, "percentage_display": "60.000000"})
        self.assertEqual(self.cohorts(after)["lines"]["delta_from_previous"],
                         {"status": "adjacent_checkpoint_incomplete"})
        self.assertEqual(self.cohorts(after)["statements"]["delta_from_previous"]["covered"], 2)
        self.assertEqual(self.cohorts(later)["lines"]["delta_from_previous"]["percentage_points_display"], "-10.000000")
        self.assertEqual(start["test_cohort"]["totals"]["records"], 6)
        self.assertIsNone(middle["test_cohort"]["totals"])
        self.assertEqual(after["test_cohort"]["delta_from_previous"]["status"], "adjacent_checkpoint_incomplete")
        self.assertEqual(later["test_cohort"]["delta_from_previous"]["failure"], 1)
        self.assertEqual(self.db.read_bytes(), before)
        _, reversed_members = self.trend(*points, members=list(reversed(self.members)))
        self.assertEqual(raw, reversed_members)

    def test_missing_selection_unknown_run_and_changed_format_are_distinct(self):
        report, _ = self.trend(self.point("first", "r1", "not-listed", "r1"),
                               self.point("middle", "r2", None, "r2"),
                               self.point("format-change", "r5", "r5", "r5"))
        unknown, absent, change = report["checkpoints"]
        self.assertEqual(self.cohorts(unknown)["lines"]["unavailable_members"],
                         [{"project": "large", "status": "run_not_in_export"}])
        self.assertEqual(self.cohorts(absent)["lines"]["unavailable_members"],
                         [{"project": "large", "status": "not_selected"}])
        self.assertEqual(self.cohorts(change)["lines"]["unavailable_members"], [
            {"project": "large", "status": "declared_coverage_format_mismatch"},
            {"project": "small", "status": "incomplete"}])
        self.assertEqual(change["test_cohort"]["status"], "observed_checkpoint")
        self.assertIsNone(self.cohorts(change)["lines"]["totals"])

    def test_overlapping_selected_time_windows_do_not_create_delta(self):
        report, _ = self.trend(self.point("first", "r1", "r3", "r1"),
                               self.point("second", "r2", "r4", "r2"))
        first, second = report["checkpoints"]
        self.assertEqual(self.cohorts(first)["lines"]["status"], "observed_checkpoint")
        line = self.cohorts(second)["lines"]
        self.assertEqual(line["status"], "observed_checkpoint")
        self.assertEqual(line["observation_window"], {"earliest": "2026-01-02T00:00:00Z",
                                                     "latest": "2026-01-04T00:00:00Z"})
        self.assertEqual(line["delta_from_previous"], {"status": "overlapping_endpoint_windows"})
        self.assertEqual(self.cohorts(second)["statements"]["delta_from_previous"]["status"], "observed_delta")

    def test_fixed_cohort_and_unique_run_ids_required(self):
        first = self.point("first", "r1", "r1", "r1")
        incomplete = {"label": "second", "runs": {"small": "r2", "go": "r2"}}
        self.trend(first, incomplete, expected=2)
        self.trend(first, self.point("second", "r2", "r3", "r1"), expected=2)
        self.trend(first, self.point("first", "r2", "r3", "r2"), expected=2)

    def test_truncated_source_cannot_invent_missing_observation(self):
        limit = self.export("small-truncated.json", "trend", "small", None, "--limit", 1)
        members = [dict(row, history=limit.name) if row["project"] == "small" else row for row in self.members]
        report, _ = self.trend(self.point("first", "r1", "r1", "r1"),
                               self.point("last", "r5", "r4", "r5"), members=members)
        small = next(row for row in report["members"] if row["project"] == "small")
        self.assertTrue(small["export_limited"])
        self.assertEqual(self.cohorts(report["checkpoints"][0])["lines"]["unavailable_members"],
                         [{"project": "small", "status": "run_not_in_export"}])


if __name__ == "__main__":
    unittest.main()
