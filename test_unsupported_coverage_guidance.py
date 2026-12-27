"""Unknown report guidance must not imply parsing or change exit codes."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from coverwhy import parse_profile
from cobertura import parse_cobertura

ROOT = Path(__file__).parent
COVERLET = {"sample.dll": {"src/App.cs": {"App": {"System.Void App::Run()":
            {"Lines": {"1": 1}, "Branches": []}}}}}
LLVM = {"type": "llvm.coverage.json.export", "version": "2.0.1", "data": [{"files": [], "functions": [], "totals": {}}]}
OPENCOVER = '<?xml version="1.0"?><CoverageSession><Summary/><Modules/></CoverageSession>'


class UnsupportedCoverageGuidanceTests(unittest.TestCase):
    def test_json_recognizes_shapes_not_filenames(self):
        for data, hint, exporter in ((COVERLET, "Coverlet JSON", "Cobertura XML or LCOV"),
                                     (LLVM, "LLVM coverage JSON", "llvm-cov export --format=lcov")):
            for fmt in ("auto", "coverage-py"):
                with self.subTest(hint=hint, fmt=fmt), self.assertRaisesRegex(ValueError, hint + ".*" + exporter):
                    parse_profile(json.dumps(data), fmt=fmt)

    def test_unknown_or_malformed_still_uses_normal_error(self):
        for data in ({}, {"sample.dll": {"Lines": {}, "Branches": []}},
                     {"type": "llvm.coverage.json.export"}, {"sample.dll": {}},
                     {"type": "other", "data": []}):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, "missing or invalid 'meta' object"):
                parse_profile(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "invalid JSON"):
            parse_profile('{"type":"llvm.coverage.json.export",')

    def test_corrupt_native_report_not_mislabelled(self):
        data = dict(LLVM, meta={"format": 3}, files={"x.py": {}})
        with self.assertRaisesRegex(ValueError, "missing 'executed_lines' or 'missing_lines'"):
            parse_profile(json.dumps(data))

    def test_opencover_known_root_and_unrelated_xml(self):
        with self.assertRaisesRegex(ValueError, "OpenCover XML.*not supported.*Cobertura XML or LCOV"):
            parse_cobertura(OPENCOVER.encode())
        with self.assertRaisesRegex(ValueError, "expected <coverage>"):
            parse_cobertura(b"<Other/>")
        with self.assertRaisesRegex(ValueError, "JUnit"):
            parse_cobertura(b"<testsuite/>")

    def test_cli_keeps_exit_two_and_no_report_results(self):
        for content, suffix, hint in ((json.dumps(COVERLET), ".json", "Coverlet JSON"),
                                      (json.dumps(LLVM), ".json", "LLVM coverage JSON"),
                                      (OPENCOVER, ".xml", "OpenCover XML")):
            with self.subTest(hint=hint), tempfile.TemporaryDirectory() as td:
                path = Path(td) / ("coverage" + suffix)
                path.write_text(content, encoding="utf-8")
                result = subprocess.run([sys.executable, str(ROOT/"coverwhy.py"), str(path), str(path)],
                                        capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 2)
                self.assertIn(hint, result.stderr)
                self.assertNotIn("missing or invalid 'meta'", result.stderr)
                self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
