"""Retained genuine GCC 13 native exports; no fresh GCC 13 claim."""
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import coverwhy_gcov as gcov

ROOT = Path(__file__).resolve().parent
FIXTURE = ROOT / "tests/service-native"


class GcovJsonV1Advisory(unittest.TestCase):
    def test_retained_native_cross_export_totals(self):
        manifest = json.loads((FIXTURE / "manifest.json").read_text())
        self.assertIn("13.3.0", manifest["versions"]["gcov"])
        for side, expected, summary in (
            ("base", (4, 9, 3, 6), ("44.44% of 9", "50.00% of 6")),
            ("head", (11, 13, 5, 8), ("84.62% of 13", "62.50% of 8")),
        ):
            paths = [f"out/{side}/c/{name}" for name in ("stock.gcov.json", "stock.info", "summary.txt")]
            for path in paths:
                self.assertEqual(hashlib.sha256((FIXTURE / path).read_bytes()).hexdigest(),
                                 manifest["files"][path]["sha256"])
            raw = (FIXTURE / paths[0]).read_bytes()
            values = list(gcov.parse_gcov_json_v1(raw).values())
            self.assertEqual(len(values), 1)
            row = values[0]
            self.assertEqual((row.executed, row.measured, row.taken, row.arcs), expected)
            self.assertEqual(row.physical, expected[1])
            lcov = (FIXTURE / paths[1]).read_text().splitlines()
            counts = {k: int(v) for r in lcov if ":" in r for k, v in [r.split(":", 1)]
                      if k in ("LH", "LF", "BRH", "BRF")}
            self.assertEqual(tuple(counts[k] for k in ("LH", "LF", "BRH", "BRF")), expected)
            native = (FIXTURE / paths[2]).read_text()
            self.assertIn("Lines executed:" + summary[0], native)
            self.assertIn("Taken at least once:" + summary[1], native)

    def test_retained_native_cli_gzip_and_advisory_contract(self):
        base = FIXTURE / "out/base/c/stock.gcov.json"
        head = FIXTURE / "out/head/c/stock.gcov.json"
        with tempfile.TemporaryDirectory() as directory:
            zipped = Path(directory) / "head.gcov.json.gz"
            zipped.write_bytes(gzip.compress(head.read_bytes()))
            report = subprocess.run([sys.executable, "-B", "-m", "coverwhy_gcov",
                                     "--format", "json-v1", "--base", str(base), "--head", str(zipped)],
                                    cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(report.returncode, 0, report.stderr)
        out = json.loads(report.stdout)
        self.assertEqual(out["schema"], "coverwhy-gcov-json-v1-advisory-v1")
        self.assertEqual((out["before"], out["after"]), ([4, 9], [11, 13]))
        for side, expected in (("before", (3, 6)), ("after", (5, 8))):
            self.assertEqual(tuple(out["observation_" + side][k] for k in
                                   ("taken_branch_records", "branch_records")), expected)
        self.assertEqual(out["format_version"], "1")
        self.assertEqual(out["branch_identity_evidence"], "unavailable")
        self.assertEqual(out["function_entry_evidence"], "unavailable")
        self.assertFalse(out["policy_gate_supported"])
        self.assertFalse(out["report_completeness_verified"])
        self.assertFalse(out["report_provenance_verified"])
        self.assertEqual(out["status"], "observed_only")

    def test_existing_v2_and_text_dialects_do_not_guess_v1(self):
        base = FIXTURE / "out/base/c/stock.gcov.json"
        for parser in (gcov.parse_gcov_json, gcov.parse_gcov_json_lines, gcov.parse_gcov_json_functions):
            with self.assertRaisesRegex(gcov.GcovError, "version 2"):
                parser(base.read_bytes())
        for options in ([], ["--format", "json-v2"]):
            result = subprocess.run([sys.executable, "-B", "-m", "coverwhy_gcov", *options,
                                     "--base", str(base), "--head", str(base)], cwd=ROOT,
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
