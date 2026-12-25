"""Directory discovery, exact thresholds and closed stdout pipes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from coverwhy import evaluate_thresholds


ROOT = Path(__file__).resolve().parent
CLI = [sys.executable, str(ROOT / "coverwhy.py")]


class CliRegressionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name, "base")
        self.head = Path(tmp.name, "head")
        self.base.mkdir()
        self.head.mkdir()

    def compare(self, *options):
        return subprocess.run(
            CLI + [self.base, self.head, "--json", *options], text=True, capture_output=True,
        )

    def test_ignore_json_before_matching_and_keep_stdout_clean(self):
        for root in (self.base, self.head):
            (root / "package.json").write_text('{"name":"app","files":["index.js"]}')
            (root / "svc.json").write_bytes((ROOT / "examples/python-base.json").read_bytes())
        (self.head / "nested").mkdir()
        (self.head / "nested/data.JSON").write_text('[{"other":true}]')
        result = self.compare("--strict-scope")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(json.loads(result.stdout)["profiles"]), ["svc.json"])
        self.assertEqual(result.stderr.count("package.json"), 2)
        self.assertIn("data.JSON", result.stderr)

    def test_unrelated_json_does_not_mask_a_missing_report(self):
        (self.head / "svc.json").write_text("{}")
        (self.base / "svc.json").write_bytes((ROOT / "examples/python-base.json").read_bytes())
        result = self.compare("--strict-scope")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["missing_in_head"], ["svc.json"])

    def test_threshold_fails_when_a_report_stops_being_a_report(self):
        for root in (self.base, self.head):
            (root / "ok.json").write_bytes((ROOT / "examples/python-base.json").read_bytes())
        (self.base / "svc.json").write_bytes((ROOT / "examples/python-base.json").read_bytes())
        (self.head / "svc.json").write_text("{}")
        for flags in (["--max-drop-pp", "0"], ["--min-coverage", "0"]):
            result = self.compare(*flags)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("'svc.json': base is a coverage report but the head file is not", result.stderr)
        self.assertEqual(self.compare().returncode, 0)  # no gate requested

    def test_threshold_warns_about_a_report_missing_in_head(self):
        for root in (self.base, self.head):
            (root / "ok.json").write_bytes((ROOT / "examples/python-base.json").read_bytes())
        (self.base / "gone.json").write_bytes((ROOT / "examples/python-base.json").read_bytes())
        result = self.compare("--max-drop-pp", "0")
        self.assertEqual(result.returncode, 0)  # documented: --strict-scope is the opt-in failure
        self.assertIn("did not cover 1 report(s) missing in head: 'gone.json'", result.stderr)
        self.assertEqual(self.compare("--max-drop-pp", "0", "--strict-scope").returncode, 1)
        self.assertNotIn("did not cover", self.compare().stderr)

    def test_no_reports_or_explicit_non_report_is_an_error(self):
        path = self.head / "package.json"
        path.write_text('{"name":"app"}')
        result = self.compare()
        self.assertEqual(result.returncode, 2)
        self.assertIn("no coverage profiles", result.stderr)
        self.assertEqual(subprocess.run(CLI + [path], capture_output=True).returncode, 2)

    def test_corrupt_reports_still_fail(self):
        (self.head / "valid.out").write_bytes((ROOT / "examples/head.out").read_bytes())
        for data in ('{', '{"meta":{"format":3}}', '{"files":{"x.py":{"missing_lines":[]}}}',
                     '{"meta":{},"files":{}}', '{"meta":{},"meta":{}}'):
            with self.subTest(data=data):
                (self.head / "broken.json").write_text(data)
                result = self.compare()
                self.assertEqual(result.returncode, 2)
                self.assertIn("broken.json", result.stderr)

    def test_threshold_failure_shows_the_difference(self):
        report = {"mode": "single", "total": [19999, 25000]}
        self.assertEqual(evaluate_thresholds(report, min_coverage="80"), [
            "coverage 79.996% (19999/25000) is below minimum 80.000%"
        ])
        self.assertEqual(evaluate_thresholds(report, min_coverage="79.996"), [])
        report = {"before": [1, 1], "after": [999999, 1000000]}
        self.assertIn("-0.0001 pp exceeds max drop 0.0000 pp",
                      evaluate_thresholds(report, max_drop_pp="0")[0])

    @unittest.skipUnless(os.name == "posix", "POSIX pipe semantics")
    def test_closed_pipe_preserves_exit_code(self):
        for size, minimum, expected in ((1, "0", 0), (3000, "1", 1)):
            with self.subTest(size=size):
                path = self.head / "head.out"
                path.write_text("mode: set\n" + "".join(
                    f"x{i}.go:1.1,2.1 1 0\n" for i in range(size)
                ))
                reader, writer = os.pipe()
                os.close(reader)
                with os.fdopen(writer, "wb") as stream:
                    result = subprocess.run(
                        CLI + [path, "--json", "--min-coverage", minimum],
                        stdout=stream, stderr=subprocess.PIPE, text=True,
                    )
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertNotIn("BrokenPipeError", result.stderr)
                self.assertEqual("Threshold failed" in result.stderr, bool(expected))

    def test_threshold_rejects_underscores_and_formats_negatives(self):
        from coverwhy import _fixed_decimal, parse_threshold

        with self.assertRaises(ValueError):
            parse_threshold("80_0", name="--min-coverage", maximum=1000)
        self.assertEqual(_fixed_decimal(-1, 2), "-0.01")
        self.assertEqual(_fixed_decimal(0, 2), "0.00")
        self.assertEqual(_fixed_decimal(123, 2), "1.23")
        self.assertEqual(evaluate_thresholds({"mode": "single", "total": [1, 3]}, min_coverage="33.34"), [
            "coverage 33.33% (1/3) is below minimum 33.34%"
        ])

    def test_go_compact_parser_large_coords_and_duplicate_merge(self):
        from coverwhy import parse

        prof = [
            "mode: atomic",
            "big.go:70000.1,70005.2 3 0",
            "big.go:70000.1,70005.2 3 4",
            "small.go:10.2,12.8 5 0",
            "small.go:10.2,12.8 5 0",
        ]
        self.assertEqual(parse(prof), {"big.go": (3, 3), "small.go": (0, 5)})
        with self.assertRaises(ValueError):
            parse(["mode: set", "big.go:70000.1,70005.2 3 1", "big.go:70000.1,70005.2 4 1"])
