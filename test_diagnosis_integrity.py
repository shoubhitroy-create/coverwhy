"""Regression controls for incomplete evidence and equal-count line identity."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import coverwhy
import diagnose

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests/fixtures/diagnosis-integrity"


class DiagnosisIntegrity(unittest.TestCase):
    def run_cli(self, base, head, *extra):
        return subprocess.run([sys.executable, str(ROOT / "coverwhy.py"), str(FIXTURES / base),
                               str(FIXTURES / head), *extra], capture_output=True, text=True)

    def test_real_native_incomplete_pair_is_caution_without_changing_gates(self):
        report = coverwhy.compare(coverwhy.read_profile(FIXTURES / "base.xml"),
                                  coverwhy.read_profile(FIXTURES / "head.xml"))
        self.assertEqual((report["before"], report["after"]), ([0, 4], [3, 4]))
        self.assertEqual(set(report["incomplete"]), {"base", "head"})
        for opts, rc in (([], 0), (["--min-coverage", "1"], 1),
                         (["--max-drop-pp", "100"], 1), (["--strict-scope"], 0)):
            with self.subTest(opts=opts):
                proc = self.run_cli("base.xml", "head.xml", "--explain", "--json", *opts)
                self.assertEqual(proc.returncode, rc, proc.stderr)
                actual = json.loads(proc.stdout)
                self.assertEqual(actual["before"], report["before"])
                self.assertEqual(actual["after"], report["after"])
                d = actual["diagnosis"]
                self.assertEqual(d["severity"], "caution")
                self.assertIn("incomplete or inconsistent", d["headline"])
                self.assertIn("Observed coverage: 0% -> 75%.", d["facts"])
                self.assertTrue(any("Regenerate complete" in check for check in d["checks"]))
        text = self.run_cli("base.xml", "head.xml", "--explain")
        self.assertIn("Diagnosis [caution]", text.stdout)
        plain = self.run_cli("base.xml", "head.xml")
        self.assertIn(diagnose.COVERAGE_EVIDENCE_WARNING, plain.stdout)

    def test_native_companion_reports_reveal_unchanged_full_counts(self):
        for fmt in ("json", "info"):
            proc = self.run_cli("base." + fmt, "head." + fmt, "--explain", "--json")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual((report["before"], report["after"]), ([3, 8], [3, 8]))
            self.assertEqual(report["diagnosis"]["severity"], "neutral")

    def test_incomplete_decrease_equal_and_benign_notes(self):
        for pair in (([1, 2], [2, 2]), ([2, 2], [1, 2]), ([1, 2], [1, 2])):
            base = {"before": pair[0], "after": pair[1], "files": [], "scope_changed": False}
            for side in ("base", "head"):
                report = {**base, "incomplete": {side: ["missing records"]}}
                self.assertEqual(diagnose.diagnose(report)["severity"], "caution")
        clean = {"before": [1, 2], "after": [2, 2], "files": [], "scope_changed": False}
        for note in ("head: ignored DA:0, which coverage.py before 7.6.2 writes for an empty module",
                     "head: 2 files share the name 'x.py' under different source roots; their lines are counted separately and shown as one row",
                     "head: ignored malformed BRDA record (first on line 1)"):
            self.assertEqual(diagnose.diagnose({**clean, "notes": [note]})["severity"], "better")
        for note in ("head: lines-valid='8' disagrees with line records (4); using line records",
                     "base: conflicting checksums for line 2; the records may come from different source versions",
                     "head: classes were merged by filename, though they could be different files"):
            self.assertEqual(diagnose.diagnose({**clean, "notes": [note]})["severity"], "caution")

    def test_equal_counts_explicit_identity_warning_in_terminal_and_html(self):
        a, b = "swap-base.json", "swap-head.json"
        originals = [json.loads((FIXTURES / p).read_text()) for p in (a, b)]
        self.assertEqual([list(j["files"].values())[0]["executed_lines"] for j in originals], [[1, 2, 3], [1, 2, 4]])
        for extra in ([], ["--explain"]):
            with tempfile.TemporaryDirectory() as tmp:
                page = Path(tmp) / "report.html"
                proc = self.run_cli(a, b, "--html", str(page), *extra)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("No net change in covered (3) or total measured (7)", proc.stdout)
                self.assertIn("Line identity is unknown without source/diff data.", proc.stdout)
                self.assertIn("Line identity is unknown without source/diff data.", page.read_text())

    def test_preview_changes_reuses_caution_and_marks_observed_totals(self):
        proc = subprocess.run([sys.executable, str(ROOT / "testhealth.py"), "changes",
                               "--coverage", str(FIXTURES / "base.xml"), str(FIXTURES / "head.xml"), "--json"],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["status"], "caution")
        self.assertEqual(result["coverage"]["severity"], "caution")
        self.assertIn(diagnose.COVERAGE_EVIDENCE_WARNING, result["headline"])
        self.assertIn("Observed coverage rose from 0% to 75%", result["headline"])
        self.assertEqual(result["related_observations"], [])

    def test_incomplete_default_and_explain_html_has_warning(self):
        for extra in ([], ["--explain"]):
            with tempfile.TemporaryDirectory() as tmp:
                page = Path(tmp) / "report.html"
                proc = self.run_cli("base.xml", "head.xml", "--html", str(page), *extra)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                html = page.read_text()
                self.assertIn(diagnose.COVERAGE_EVIDENCE_WARNING, html)
                self.assertNotIn("<strong>Better:</strong>", html)


if __name__ == "__main__":
    unittest.main()
