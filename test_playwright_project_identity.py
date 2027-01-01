"""Ordinary Playwright exporter compatibility, using preserved native reports."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import testhealth

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests" / "fixtures" / "junit"


class PlaywrightProjectIdentity(unittest.TestCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "testhealth.py"), *map(str, args)],
                              capture_output=True, text=True, timeout=10)

    def fixture_cli(self, *args):
        return self.cli(FIXTURES / "playwright-projects.base.junit",
                        FIXTURES / "playwright-projects.head.junit", *args)

    def test_two_native_playwright_projects_default_remains_conservative(self):
        result = self.fixture_cli("--comparable", "--fail-on-regression", "--json")
        self.assertEqual(result.returncode, 2, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["scope"]["matched_identities"], 0)
        self.assertEqual(data["change_counts"]["ambiguous_identity"], 7)
        self.assertNotIn("suite_hostname_is_project", data["scope"])

    def test_two_native_projects_opt_in_matches_hand_counted_transitions(self):
        result = self.fixture_cli("--suite-hostname-is-project", "--comparable",
                                  "--fail-on-regression", "--json")
        self.assertEqual(result.returncode, 1, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["scope"]["matched_identities"], 8)
        self.assertTrue(data["scope"]["suite_hostname_is_project"])
        counts = {k: v for k, v in data["change_counts"].items() if v}
        self.assertEqual(counts, {"regression": 2, "recovered": 2, "newly_skipped": 2,
                                  "baseline_only": 4, "candidate_only": 2, "unchanged": 2})
        failing = [change for change in data["changes"] if change["category"] == "regression"]
        for row in failing:
            self.assertTrue(row["identity"]["name"].endswith("breaks"))
        self.assertEqual({row["identity"]["suite"][0]["name"] for row in failing}, {"a", "b"})
        self.assertEqual({row["identity"]["suite"][0]["kind"] for row in failing}, {"project"})

    def test_text_identifies_explicit_mode(self):
        result = self.fixture_cli("--suite-hostname-is-project", "--comparable")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Suite hostnames treated as project labels (caller assertion", result.stdout)

    def test_generic_machine_names_still_not_part_of_default_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            base, head = Path(temp) / "base.xml", Path(temp) / "head.xml"
            for path, host in ((base, "worker-one"), (head, "worker-two")):
                path.write_text(f'<testsuite name="S" hostname="{host}" tests="1">'
                                '<testcase classname="C" name="t" time="1"/>'
                                '</testsuite>', encoding="utf-8")
            default = self.cli(base, head, "--comparable", "--json")
            self.assertEqual(default.returncode, 0, default.stderr)
            self.assertEqual(json.loads(default.stdout)["scope"]["matched_identities"], 1)
            explicit = self.cli(base, head, "--suite-hostname-is-project", "--comparable",
                                "--fail-on-regression", "--json")
            self.assertEqual(explicit.returncode, 2, explicit.stderr)
            self.assertEqual(json.loads(explicit.stdout)["scope"]["matched_identities"], 0)

    def test_explicit_mode_requires_consistent_project_declarations(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "report.xml"
            path.write_text('<testsuite name="S" tests="1">'
                            '<testcase classname="C" name="t"/></testsuite>', encoding="utf-8")
            result = self.cli(path, path, "--suite-hostname-is-project", "--json")
            self.assertEqual(result.returncode, 2)
            self.assertIn("requires nonempty suite hostname", result.stderr)
            base = testhealth.read_report(FIXTURES / "playwright-projects.base.junit")
            head = testhealth.read_report(FIXTURES / "playwright-projects.head.junit",
                                          suite_hostname_is_project=True)
            with self.assertRaisesRegex(testhealth.ReportError, "same project-qualified identity mode"):
                testhealth.compare_reports(base, head, comparable=True)


if __name__ == "__main__":
    unittest.main()
