"""Explicit per-project native Playwright JUnit hostname identity review."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import coverwhy_test_portfolio as portfolio

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "tests/fixtures/junit"


class PortfolioPlaywrightTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def native(self):
        return [FIXTURES / f"playwright-projects.{side}.junit" for side in ("base", "head")]

    def analyze(self, *projects, **options):
        return portfolio.analyze_portfolio(list(projects), same_scope=True, **options)

    def test_native_retained_hostnames_only_when_project_explicitly_opts_in(self):
        reports = self.native()
        data = self.analyze(portfolio.ProjectSeries("default", reports),
                            portfolio.ProjectSeries("explicit", reports, suite_hostname_is_project=True),
                            outcome_review=True)
        default, explicit = data["projects"]
        self.assertNotIn("suite_hostname_is_project", default)
        self.assertEqual(default["distinct_project_test_identities"], 0)
        self.assertTrue(all(r["recorded"]["duplicate_identity_groups"] for r in default["runs"]))
        self.assertTrue(explicit["suite_hostname_is_project"])
        self.assertEqual(explicit["distinct_project_test_identities"], 14)
        self.assertEqual(explicit["recorded_known_pass_or_adverse"], {"adverse": 4, "known": 20})
        counts = explicit["identity_run_slot_counts"]
        self.assertEqual({k: v for k, v in counts.items() if v},
                         {"passed": 16, "failure": 4, "skipped": 2, "missing": 6})
        self.assertEqual(data["totals"]["project_scoped_test_identities"], 14)
        rows = explicit["outcome_change_review"]["mixed_identity_rows"]
        self.assertTrue(rows)
        self.assertTrue(all(any(item["kind"] == "project" and item["name"] in ("a", "b")
                                     for item in row["display_identity"]["suite"]["path"]) for row in rows))

    def test_generic_machine_hostnames_not_inferred_by_default(self):
        paths = []
        for i, host in enumerate(("runner-one", "runner-two")):
            path = self.root / f"{i}.xml"
            path.write_text(f'<testsuite name="S" tests="1" hostname="{host}">'
                            '<testcase classname="C" name="t" time="0.2"/></testsuite>', encoding="utf-8")
            paths.append(path)
        default, explicit = self.analyze(portfolio.ProjectSeries("default", paths),
                                         portfolio.ProjectSeries("explicit", paths, True))["projects"]
        self.assertEqual(default["distinct_project_test_identities"], 1)
        self.assertEqual(default["identity_run_slot_counts"]["missing"], 0)
        self.assertEqual(explicit["distinct_project_test_identities"], 2)
        self.assertEqual(explicit["identity_run_slot_counts"]["missing"], 2)

    def test_unsupported_project_layout_unavailable_no_fallback(self):
        path = self.root / "report.xml"
        path.write_text('<testsuite name="S" tests="1"><testcase classname="C" name="t"/></testsuite>', encoding="utf-8")
        flagged = self.analyze(portfolio.ProjectSeries("explicit", [path, path], True))["projects"][0]
        self.assertEqual(flagged["runs"][0]["state"], "unavailable")
        self.assertIn("suite_project_hostname_layout_unavailable", flagged["runs"][0]["issues"])
        self.assertEqual(flagged["distinct_project_test_identities"], 0)
        self.assertEqual(flagged["recorded_known_pass_or_adverse"], {"known": 0, "adverse": 0})

    def test_partial_flagged_layout_keeps_exact_parent_identities_out_of_aggregates(self):
        paths = []
        for i, child in enumerate(("", "<failure/>")):
            path = self.root / f"partial-{i}.xml"
            path.write_text(f'<testsuite name="S" hostname="chromium" tests="2">'
                            f'<testcase classname="C" name="t">{child}</testcase></testsuite>', encoding="utf-8")
            paths.append(path)
        result = self.analyze(portfolio.ProjectSeries("flagged", paths, True), partial_review=True)
        row = result["projects"][0]
        self.assertEqual(row["run_counts"]["partial"], 2)
        self.assertEqual(row["distinct_project_test_identities"], 0)
        detail = row["partial_record_review"]["adjacent_pairs"][0]["comparison"]
        self.assertEqual(detail["change_counts"]["regression"], 1)
        self.assertEqual(detail["changed_record_details"][0]["display_identity"]["suite"]["path"][0],
                         {"kind": "project", "name": "chromium", "package": ""})
        self.assertEqual(row["partial_record_review"]["eligible_aggregate_samples_contributed"], 0)

    def test_manifest_boolean_opt_in_and_default_output_unchanged(self):
        paths = [str(path) for path in self.native()]
        manifest = self.root / "manifest.json"
        args = [sys.executable, str(ROOT / "coverwhy_test_portfolio.py"), str(manifest),
                "--same-scope-per-project", "--json"]
        def run(flag=None):
            entry = {"project": "one", "reports": paths}
            if flag is not None:
                entry["suite_hostname_is_project"] = flag
            manifest.write_text(json.dumps({"projects": [entry]}))
            result = subprocess.run(args, capture_output=True, text=True, timeout=12)
            return result
        default, explicit_false = run(), run(False)
        self.assertEqual((default.returncode, explicit_false.returncode), (2, 2))
        self.assertEqual(default.stdout, explicit_false.stdout)
        explicit = run(True)
        self.assertEqual(json.loads(explicit.stdout)["projects"][0]["distinct_project_test_identities"], 14)
        rejected = run("yes")
        self.assertEqual(rejected.returncode, 2)
        self.assertEqual(json.loads(rejected.stdout)["status"], "input_rejected")


if __name__ == "__main__":
    unittest.main()
