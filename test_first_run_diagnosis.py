"""Public CLI / Action behavior for a first-time user; no network or CI tokens."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import coverwhy
import diagnose

ROOT = Path(__file__).resolve().parent
BASE = ROOT / "examples/base.out"
HEAD = ROOT / "examples/head.out"


class FirstRunDiagnosis(unittest.TestCase):
    @unittest.skipUnless(
        sys.platform == "win32"
        and os.environ.get("GITHUB_ACTIONS") == "true"
        and os.environ.get("GITHUB_EVENT_NAME") == "push"
        and os.environ.get("GITHUB_REF") == "refs/heads/qa/windows-v070-pypi-20261226",
        "one-off published-distribution check on the isolated Windows QA branch",
    )
    def test_published_windows_v070(self):
        subprocess.run([sys.executable, "-I", str(ROOT / "tests/win070_published.py")],
                       cwd=ROOT, check=True, timeout=540)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", str(ROOT / "coverwhy.py"), *args],
                              capture_output=True, text=True, encoding="utf-8")

    def test_help_description_lists_the_four_positional_coverage_formats(self):
        banner = coverwhy._argument_parser().description
        for term in ("Go", "coverage.py JSON", "LCOV", "Cobertura XML"):
            with self.subTest(term=term):
                self.assertIn(term, banner)
        self.assertNotIn("JUnit", banner)  # only an optional second pair

    def test_exported_delta_and_text_share_the_diagnosis(self):
        cases = [
            ((8, 20), (8, 10), "warn", "Caution"),
            ((8, 10), (9, 10), "pos", "Better"),
            ((9, 10), (8, 10), "neg", "Worse"),
            ((8, 10), (8, 10), "neutral", "Neutral"),
            ((8, 10), (9, 20), "warn", "Caution"),
        ]
        for before, after, tone, label in cases:
            with self.subTest(before=before, after=after):
                report = coverwhy.compare({"same.go": before}, {"same.go": after})
                page = coverwhy.render_html(report)
                self.assertIn(f'<small>Delta</small><strong class="{tone}">', page)
                self.assertIn("<small>Scope</small>", page)
                report["diagnosis"] = diagnose.diagnose(report)
                page = coverwhy.render_html(report)
                self.assertIn(f'<small>Delta</small><strong class="{tone}">', page)
                self.assertIn("<small>File list</small>", page)
                self.assertIn(f'<strong>{label}', page)
                if tone == "warn":
                    self.assertNotIn('class="fill pos"', page)
                    self.assertNotIn('class="num pos"', page)

    def test_junit_swap_and_concern_stay_advisory(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            base, head = folder / "base.xml", folder / "head.xml"
            base.write_text('<testsuite name="s"><testcase name="one"/></testsuite>')
            head.write_text('<testsuite name="s"><testcase name="one"><skipped/></testcase></testsuite>')
            left, right = folder / "b.out", folder / "h.out"
            left.write_text('mode: set\na.go:1.1,2.1 1 0\n')
            right.write_text('mode: set\na.go:1.1,2.1 1 1\n')
            html = folder / "report.html"
            p = self.run_cli(left, right, "--tests", base, head, "--html", html, "--json")
            self.assertEqual(p.returncode, 0, p.stderr)
            diagnosis = json.loads(p.stdout)["diagnosis"]
            self.assertEqual(diagnosis["severity"], "caution")
            page = html.read_text(encoding="utf-8")
            self.assertLess(page.index("<h1>"), page.index("Diagnosis [caution]"))
            self.assertIn('<small>Delta</small><strong class="warn">', page)
            self.assertIn("do not show what caused", diagnosis["limits"])
            head.write_text("<coverage/>")  # A coverage report in a test-results slot.
            for args, expected in (((), 0), (("--min-coverage", "99"), 1)):
                p = self.run_cli(BASE, HEAD, "--tests", base, head, "--json", *args)
                self.assertEqual(p.returncode, expected, p.stderr)
                result = json.loads(p.stdout)
                self.assertNotIn("test_health", result)
                self.assertIn("JUnit", result["test_health_error"])
                self.assertIn("coverage report", result["test_health_error"])
                self.assertIn("head JUnit", p.stderr)

    def test_real_coverlet_reports_with_no_matching_paths_get_a_noncausal_hint(self):
        producers = ROOT / "tests/fixtures/cobertura/producers"
        early = coverwhy.read_profile(producers / "coverlet-tests-a.xml")
        late = coverwhy.read_profile(producers / "coverlet-tests-b.xml")
        report = coverwhy.compare(early, late)
        self.assertTrue(any(note.startswith("No file paths match") for note in report["notes"]))
        self.assertTrue(all(row["scope"] != "both" for row in report["files"]))
        self.assertEqual((report["before"], report["after"]), ([26, 47], [25, 51]))
        # Even a single common unchanged file is evidence against calling these completely disjoint.
        shared = late._replace(files={**late.files, "Cart.cs": early.files["Cart.cs"]})
        report = coverwhy.compare(early, shared)
        self.assertFalse(any(note.startswith("No file paths match") for note in report.get("notes", [])))

    def test_action_directory_error_names_input_and_file_only_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            env = {k: v for k, v in os.environ.items() if not k.startswith("COVER_")}
            outputs, summary = folder / "out", folder / "summary"
            env.update(GITHUB_OUTPUT=str(outputs), GITHUB_STEP_SUMMARY=str(summary))
            for base, head, name in ((tmp, str(HEAD), "base"), ("", tmp, "head")):
                p = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "summary.py")],
                                   capture_output=True, text=True, encoding="utf-8",
                                   env=dict(env, COVER_BASE=base, COVER_HEAD=head))
                self.assertEqual(p.returncode, 2, p.stderr)
                self.assertIn(f"{name} input", p.stderr)
                self.assertIn("coverage report file", p.stderr)
                self.assertIn("coverwhy BASE_DIR HEAD_DIR", p.stderr)
                self.assertFalse(outputs.exists())
                self.assertFalse(summary.exists())


if __name__ == "__main__":
    unittest.main()
