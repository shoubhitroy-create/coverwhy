"""Ordinary first-run mistakes and parser lifetime during multi-report imports."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cobertura
import coverwhy

EXAMPLES = Path(__file__).parent / "tests" / "fixtures" / "cobertura"
COVERLET = EXAMPLES / "producers" / "coverlet-tests-a.xml"


class CoberturaImportTests(unittest.TestCase):
    def test_release_parser_on_success_and_error(self):
        for data in (COVERLET.read_bytes(), b"<coverage>"):
            with self.subTest(data=data[:32]):
                reader = cobertura._Reader(data)
                if data == b"<coverage>":
                    with self.assertRaisesRegex(ValueError, "truncated"):
                        reader.parse()
                else:
                    reader.parse()
                self.assertFalse(hasattr(reader, "parser"))
                self.assertEqual(reader.class_lines, {})
                self.assertEqual(reader.method_lines, {})

    def test_streaming_normal_producer_report_across_chunk_boundaries(self):
        data = COVERLET.read_bytes()
        original = cobertura.parse_cobertura(data)
        with patch.object(cobertura, "_PARSE_CHUNK", 31):
            self.assertEqual(cobertura.parse_cobertura(data), original)

    def test_small_backlog_budget_fails_guidingly_on_ordinary_report(self):
        with patch.object(cobertura, "_PARSE_CHUNK", 16), patch.object(cobertura, "_MAX_PENDING_BYTES", 32):
            with self.assertRaisesRegex(ValueError, "re-export as a standard Cobertura"):
                cobertura.parse_cobertura(COVERLET.read_bytes())

    def test_two_junit_root_spellings_explain_both_workflows(self):
        for tag in ("testsuite", "testsuites"):
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, "coverwhy-tests.*--tests"):
                cobertura.parse_cobertura(f"<{tag}/>".encode())

    def test_cli_points_to_test_results_command_without_a_coverage_verdict(self):
        with tempfile.TemporaryDirectory() as tmp:
            junit = Path(tmp) / "tests.xml"
            junit.write_text('<testsuite name="sample"><testcase name="passes"/></testsuite>', encoding="utf-8")
            err, out = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    code = coverwhy.main(["--format", "cobertura", str(COVERLET), str(junit)])
                except SystemExit as exc:
                    code = exc.code
            self.assertEqual(code, 2)
            self.assertIn("coverwhy-tests BASE.xml HEAD.xml", err.getvalue())
            self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
