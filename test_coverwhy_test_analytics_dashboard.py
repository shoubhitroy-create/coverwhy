"""Focused dashboard controls using actual local analytics output."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest

import coverwhy_test_analytics as analytics
import coverwhy_test_analytics_dashboard as dashboard


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.paths = []
        for i, body in enumerate(("", '<failure/>', "", '<rerunFailure/>')):
            path = self.root / f"{i}.xml"
            path.write_text(f'<testsuite name="PRIVATE_SUITE" tests="1"><testcase classname="PRIVATE_CLASS" '
                            f'name="PRIVATE_TEST" file="PRIVATE_PATH" time="{i+1}">{body}</testcase></testsuite>')
            self.paths.append(path)
        self.report = analytics.analyze(self.paths[:3], same_scope=True)

    def html(self, report):
        return dashboard.render(dashboard.validate(report))

    def test_adverse_and_samples(self):
        html = self.html(self.report)
        self.assertIn("1 / 3", html)
        self.assertIn("Alternation candidate", html)
        self.assertIn("minimum 20 positive samples", html)

    def test_retry_not_passed(self):
        report = analytics.analyze([self.paths[0], self.paths[3], self.paths[2]], same_scope=True)
        self.assertIn("retry:", self.html(report))
        self.assertIn("inconclusive evidence gap", self.html(report))

    def test_no_eligible_identities_explicit(self):
        missing = self.root / "missing.xml"
        report = analytics.analyze([missing, missing], same_scope=True)
        self.assertIn("No eligible longitudinal test identities", self.html(report))
        self.assertIn("Zero candidate counts do not establish absence of failures", self.html(report))

    def test_copy_not_sampled(self):
        report = analytics.analyze([self.paths[0], self.paths[0], self.paths[2]], same_scope=True)
        self.assertIn("copy of 1; not sampled", self.html(report))

    def test_gap(self):
        report = analytics.analyze([self.paths[0], self.root / "missing.xml", self.paths[2]], same_scope=True)
        self.assertIn("unavailable", self.html(report))
        self.assertIn("inconclusive evidence gap", self.html(report))

    def test_private_labels_not_embedded(self):
        html = self.html(self.report)
        for marker in ("PRIVATE_SUITE", "PRIVATE_CLASS", "PRIVATE_TEST", "PRIVATE_PATH"):
            self.assertNotIn(marker, html)
        self.report["limits"] = ['<script src="https://example.invalid/SECRET"></script>']
        self.assertNotIn("SECRET", self.html(self.report))

    def test_schema_rejected(self):
        bad = copy.deepcopy(self.report)
        bad["schema"] = "coverage-history"
        with self.assertRaises(ValueError):
            dashboard.validate(bad)

    def test_forged_sample_rejected(self):
        bad = copy.deepcopy(self.report)
        bad["tests"][0]["duration_distribution"]["positive_samples"] += 1
        with self.assertRaises(ValueError):
            dashboard.validate(bad)

    def test_omitted_row_count_rejected(self):
        bad = copy.deepcopy(self.report)
        bad["omitted_test_rows"] = 99
        with self.assertRaises(ValueError):
            dashboard.validate(bad)

    def test_cli_exclusive_output_and_invalid_json(self):
        source, out = self.root / "report.json", self.root / "report.html"
        source.write_text(json.dumps(self.report))
        self.assertEqual(dashboard.main([str(source), "--output", str(out)]), 0)
        before = out.read_bytes()
        self.assertEqual(dashboard.main([str(source), "--output", str(out)]), 2)
        self.assertEqual(out.read_bytes(), before)
        source.write_text('{"schema":"x","schema":"y"}')
        self.assertEqual(dashboard.main([str(source), "--output", str(self.root / "bad.html")]), 2)
        self.assertFalse((self.root / "bad.html").exists())

    @unittest.skipUnless(os.environ.get("COVERWHY_TEST_CHROMIUM"), "optional local Chromium")
    def test_browser_mobile_keyboard_and_no_network(self):
        from playwright.sync_api import sync_playwright
        path = self.root / "dashboard.html"
        path.write_text(self.html(self.report))
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=os.environ["COVERWHY_TEST_CHROMIUM"],
                                                 args=["--no-sandbox"])
            page = browser.new_page(viewport={"width": 320, "height": 700})
            requests = []
            page.on("request", lambda r: requests.append(r.url))
            page.goto(path.as_uri())
            self.assertEqual(page.locator("table").count(), 3)
            self.assertEqual(page.locator("caption").count(), 3)
            self.assertTrue(page.locator("th[scope=col]").count() > 15)
            page.keyboard.press("Tab")
            self.assertEqual(page.evaluate("document.activeElement.textContent"), "Skip to report")
            page.keyboard.press("Tab")
            self.assertEqual(page.evaluate("document.activeElement.textContent"), "Report slots")
            self.assertEqual(page.evaluate("document.documentElement.scrollWidth"), 320)
            self.assertTrue(page.locator(".scroll").first.evaluate("e=>e.scrollWidth>e.clientWidth"))
            self.assertEqual(requests, [path.as_uri()])
            browser.close()


if __name__ == "__main__":
    unittest.main()
