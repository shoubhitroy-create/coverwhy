"""Ordinary local history classification through the provider's real Stage 6."""
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import coverwhy_history as history
from scripts import coverwhy_ci_workflow as workflow


class BulkHistoryStage6(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.db = cls.root / "history.sqlite"
        cls.source_root = Path(history.__file__).resolve().parent
        cls.cli("init", "--db", cls.db)
        cls.lcov = cls.root / "base.info"
        cls.lcov.write_text("SF:app.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n")
        cls.go = cls.root / "head.out"
        cls.go.write_text("mode: set\napp.go:1.1,2.1 2 1\n")
        cls.tests = cls.root / "unit.xml"
        cls.tests.write_text('<testsuite name="unit" tests="1" failures="0">'
                             '<testcase classname="app" name="test_one"/></testsuite>')
        for name, day, fmt, report, junit in (
            ("base", 1, "lcov", cls.lcov, cls.tests),
            ("same-format", 2, "lcov", cls.lcov, cls.tests),
            ("changed-format", 3, "go", cls.go, cls.tests),
            ("gap", 4, None, None, None),
            ("control-no-tests", 5, "go", cls.go, None),
            ("tied", 1, "lcov", cls.lcov, cls.tests),
        ):
            cls.record("demo", name, day, fmt, report, junit)

    @classmethod
    def cli(cls, *args):
        proc = subprocess.run([sys.executable, "-B", "-m", "coverwhy_history", *map(str, args)],
                              cwd=cls.source_root, capture_output=True, timeout=30)
        if proc.returncode:
            raise AssertionError(proc.stderr.decode())
        return json.loads(proc.stdout)

    @classmethod
    def record(cls, project, run, day, fmt, report, junit=None):
        args = ["record", "--db", cls.db, "--project", project, "--branch", "main",
                "--scope", "unit", "--run-id", run, "--commit", str(day)*40,
                "--observed-at", f"2026-01-01T00:00:0{day}Z", "--ci-state", "passed"]
        if report is not None:
            args.extend(("--complete", "--format", fmt, "--coverage", report))
        else:
            args.append("--no-reports")
        if junit is not None:
            args.extend(("--tests", junit))
        cls.cli(*args)

    def stage(self, head, project="demo", base="base"):
        # Only resolve the same exact source root as the real producer, to let
        # isolated overlay tests run without copying the complete checkout.
        with patch.object(workflow, "REPO_ROOT", self.source_root):
            return workflow._stage6_history(self.db, project, "main", "unit", base, head, None)

    def test_family_availability_is_independent(self):
        both = self.stage("same-format")
        self.assertEqual(both["status"], "compared")
        self.assertEqual(both["comparable_families"], ["coverage", "tests"])
        self.assertEqual(both["coverage_delta_status"], "observed_delta")
        self.assertEqual(both["tests_delta_status"], "observed_delta")
        tests_only = self.stage("changed-format")
        self.assertEqual(tests_only["status"], "compared")
        self.assertEqual(tests_only["comparable_families"], ["tests"])
        self.assertEqual(tests_only["coverage_delta_status"], "incompatible_coverage_format")
        self.assertEqual(tests_only["tests_delta_status"], "observed_delta")
        coverage_only = self.stage("control-no-tests", base="changed-format")
        self.assertEqual(coverage_only["comparable_families"], ["coverage"])
        self.assertEqual(coverage_only["tests_delta_status"], "no_comparable_observation")

    def test_evidence_absence_and_selection_errors_are_not_compared(self):
        gap = self.stage("gap")
        self.assertEqual(gap["compare_status"], "selected_endpoints")
        self.assertEqual(gap["status"], "history_selected_endpoints_without_comparable_delta")
        self.assertEqual(gap["comparable_families"], [])
        self.assertEqual(gap["coverage_delta_status"], "no_comparable_observation")
        self.assertEqual(gap["tests_delta_status"], "no_comparable_observation")
        for head, base, expected in (("missing", "base", "history_missing_endpoint"),
                                     ("base", "same-format", "history_reverse_time_order"),
                                     ("tied", "base", "history_ambiguous_time")):
            stage = self.stage(head, base=base)
            self.assertEqual(stage["status"], expected)
            self.assertEqual(stage["comparable_families"], [])

    def test_actual_gcc_v2_history_and_advertised_formats(self):
        if not shutil.which("gcc") or not shutil.which("gcov"):
            self.skipTest("native GCC/gcov unavailable")
        root = self.root / "native"
        root.mkdir()
        (root / "stock.c").write_text("int choose(int x) {\n if (x)\n  return 1;\n return 0;\n}\n")
        (root / "main.c").write_text("int choose(int);\nint main(int argc, char **argv) {\n"
                                     " if (argc > 1) choose(1);\n return 0;\n}\n")
        def native(*args):
            return subprocess.run(args, cwd=root, capture_output=True, check=True, timeout=30).stdout
        native("gcc", "--coverage", "-O0", "-c", "stock.c", "main.c")
        native("gcc", "--coverage", "stock.o", "main.o", "-o", "app")
        for run, day, args in (("base", 1, ()), ("head", 2, ("x",))):
            native(str(root / "app"), *args)
            raw = native("gcov", "-j", "-b", "-c", "-t", "stock.c")
            if json.loads(raw).get("format_version") != "2":
                self.skipTest("native GCC gcov JSON v2 unavailable")
            path = root / (run + ".json")
            path.write_bytes(raw)
            self.record("native", run, day, "gcov-json", path)
            for filename in ("stock.gcda", "main.gcda"):
                (root / filename).unlink()
        stage = self.stage("head", project="native")
        self.assertEqual(stage["status"], "compared")
        self.assertEqual(stage["comparable_families"], ["coverage"])
        self.assertEqual(stage["supported_history_formats"], ["auto", *history.FORMATS])
        self.assertIn("gcov-json", stage["supported_history_formats"])
        self.assertEqual(stage["comparison"]["deltas"]["coverage"]["covered"], 3)
        self.assertEqual(stage["comparison"]["deltas"]["coverage"]["measured"], 0)
        self.assertEqual(stage["comparison"]["deltas"]["coverage"]["percentage_points_display"], "75.000000")


if __name__ == "__main__":
    unittest.main()
