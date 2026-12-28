"""End-to-end installed-style CLI contracts for explicit report diff adapters."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_coverwhy_line_diff import lc, patch, xml


class ChangedLineDiffCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "src").mkdir()
        (self.root / "src/a.js").write_text("old\nnew covered\nnew missed\n")
        (self.root / "patch.diff").write_text(patch())

    def run_cli(self, fmt, base, head, *extra, source=True):
        (self.root / "base.report").write_text(base)
        (self.root / "head.report").write_text(head)
        command = [sys.executable, str(Path(__file__).with_name("coverwhy.py")),
                   str(self.root / "base.report"), str(self.root / "head.report"),
                   "--format", fmt, "--json", "--diff", str(self.root / "patch.diff")]
        if source:
            command.extend(["--source-root", str(self.root)])
        return subprocess.run(command + list(extra), capture_output=True, text=True)

    def pair(self, fmt, report_path="src/a.js", hits=None):
        if hits is None:
            hits = {1: 1, 2: 1, 3: 0}
        if fmt == "lcov":
            return lc(report_path, {1: 1}), lc(report_path, hits)
        return xml([(report_path, {1: 1})]), xml([(report_path, hits)])

    def test_exact_candidate_gate_and_existing_pair_totals(self):
        for fmt in ("lcov", "cobertura"):
            base, head = self.pair(fmt)
            for threshold, rc in (("50", 0), ("50.0000000000000001", 1), ("100", 1)):
                with self.subTest(fmt=fmt, threshold=threshold):
                    actual = self.run_cli(fmt, base, head, "--min-changed-coverage", threshold)
                    self.assertEqual(actual.returncode, rc, actual.stderr)
                    data = json.loads(actual.stdout)
                    self.assertEqual((data["before"], data["after"]), ([1, 1], [2, 3]))
                    self.assertEqual(data["changed_line_evidence"]["coverage_percent"], "50.00")
                    gate = data["changed_line_gate"]
                    self.assertTrue(gate["complete"])
                    self.assertEqual((gate["covered"], gate["measured"]), (1, 2))
            advisory = self.run_cli(fmt, base, head)
            self.assertEqual(advisory.returncode, 0, advisory.stderr)
            self.assertNotIn("changed_line_gate", json.loads(advisory.stdout))

    def test_missing_or_unverified_cannot_pass_even_zero(self):
        for fmt in ("lcov", "cobertura"):
            base, head = self.pair(fmt, hits={1: 1, 2: 1})
            unknown = self.run_cli(fmt, base, head, "--min-changed-coverage", "0")
            self.assertEqual(unknown.returncode, 1, unknown.stderr)
            data = json.loads(unknown.stdout)
            self.assertFalse(data["changed_line_gate"]["complete"])
            self.assertIsNone(data["changed_line_evidence"]["coverage_percent"])
            self.assertEqual(data["changed_line_evidence"]["observed_subset_coverage_percent"], "100.00")
            base, head = self.pair(fmt)
            unsourced = self.run_cli(fmt, base, head, "--min-changed-coverage", "0", source=False)
            self.assertEqual(unsourced.returncode, 1, unsourced.stderr)
            self.assertFalse(json.loads(unsourced.stdout)["changed_line_gate"]["complete"])

    def test_absolute_head_report_root_and_wrong_mapping(self):
        for fmt in ("lcov", "cobertura"):
            base, head = self.pair(fmt, "/checkout/src/a.js")
            actual = self.run_cli(fmt, base, head, "--head-report-root", "/checkout", "--min-changed-coverage", "50")
            self.assertEqual(actual.returncode, 0, actual.stderr)
            wrong = self.run_cli(fmt, base, head, "--head-report-root", "/other", "--min-changed-coverage", "0")
            self.assertEqual(wrong.returncode, 1, wrong.stderr)
            self.assertFalse(json.loads(wrong.stdout)["changed_line_gate"]["complete"])

    def test_invalid_base_or_unsupported_exclusion_is_not_silent(self):
        base, head = self.pair("lcov")
        malformed = self.run_cli("lcov", "not a coverage report", head)
        self.assertEqual(malformed.returncode, 2, malformed.stderr)
        excluded = self.run_cli("lcov", base, head, "--exclude", "src/*")
        self.assertEqual(excluded.returncode, 2, excluded.stderr)
        self.assertIn("--exclude", excluded.stderr)

    def test_stale_candidate_source_is_invalid(self):
        (self.root / "src/a.js").write_text("old\nSTALE\nnew missed\n")
        base, head = self.pair("lcov")
        actual = self.run_cli("lcov", base, head, "--min-changed-coverage", "0")
        self.assertEqual(actual.returncode, 2, actual.stderr)

    def test_html_and_text_render_gate_and_partial_result(self):
        base, head = self.pair("lcov", hits={1: 1, 2: 1})
        html = self.root / "result.html"
        actual = self.run_cli("lcov", base, head, "--min-changed-coverage", "0", "--html", str(html))
        self.assertEqual(actual.returncode, 1, actual.stderr)
        page = html.read_text()
        self.assertIn("N/A (incomplete evidence)", page)
        self.assertIn("Changed-line gate: fail", page)


if __name__ == "__main__":
    unittest.main()
