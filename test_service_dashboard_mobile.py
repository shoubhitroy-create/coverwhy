"""Optional actual browser control for long saved-run labels and title."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import unittest

import test_service_native_fixtures as native
from test_service_dashboard import run_dashboard


@unittest.skipUnless(os.environ.get("COVERWHY_TEAM_BROWSER"), "explicit local Chromium opt-in")
class LongServiceDashboardLabels(native.Case):
    def test_native_saved_query_long_title_and_labels_mobile_and_desktop(self):
        from playwright.sync_api import sync_playwright
        executable = shutil.which(os.environ["COVERWHY_TEAM_BROWSER"])
        self.assertTrue(executable)
        # Exact producer evidence is from the independently retained native
        # Python coverage.py and JUnit fixtures, not a synthetic aggregate row.
        rev = "failing"
        head = native.COMMITS[rev]
        name = native.POLICY_REPORTS["python", "coverage-py"]
        raw = native.FIXTURES / "out" / rev / name
        files, units = native.oracle.read_report(raw, "coverage-py")
        covered, measured = native.oracle.totals(files, units)["lines"]
        policy = self.check(rev, {"unit": ("coverage-py", [rev + "/" + name])}, project={"min": "1"})
        self.assertEqual((policy[1]["scopes"]["total"]["covered"], policy[1]["scopes"]["total"]["measured"]),
                         (covered, measured))
        # Long but valid service identity labels. No unrelated personal data.
        project = "p" * 120
        repository = "example/" + "r" * 108
        branch = "b" * 120
        run_id = "t" * 120
        evidence = self.dir / "evidence.json"
        result = self.service("build", "--project", project, "--repository", repository, "--branch", branch,
                              "--commit", head, "--run-id", run_id, "--observed-at", "2026-01-01T00:00:00Z",
                              "--native-status", "failed", "--native-exit", 1, "--shards-expected", 1,
                              "--shards-received", 1, "--policy-report", policy[3], "--policy-exit", policy[0],
                              "--policy-mode", "strict", "--junit", native.FIXTURES / "out/failing/py/junit-a.xml",
                              "--junit", native.FIXTURES / "out/failing/py/junit-b.xml", "--out", evidence)
        self.store(evidence)
        selected = native.python("-m", "coverwhy_service", "query", "run", "--db", self.dir / "evidence.db",
                                 "--project", project, "--repository", repository, "--run-id", run_id, cwd=self.dir)
        self.assertEqual(selected.returncode, 0, selected.stderr)
        query_raw = selected.stdout.encode("ascii")
        item = json.loads(query_raw)["items"][0]
        self.assertEqual(item["gate"], "native_failed")
        self.assertEqual(item["tests"]["failed"], 1)
        query = self.dir / "query.json"
        query.write_bytes(query_raw)
        query_pin = hashlib.sha256(query_raw).hexdigest()
        self.assertEqual(item["digest"], result["digest"])
        title = "<script>alert(1)</script>" + "X" * 80
        target = self.dir / "labels.html"
        private = self.dir / "private.html"
        args = ["--service-run", project, repository, branch, head, run_id, "total",
                result["digest"], query_pin, query]
        for output, extra in ((target, ("--show-labels", "--title", title)), (private, ())):
            done = run_dashboard(self.dir, *args, *extra, "--output", output)
            self.assertEqual(done.returncode, 0, done.stderr)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=executable, args=["--no-sandbox"])
            observations = []
            try:
                for width in (320, 1100):
                    for output in (private, target):
                        page = browser.new_page(viewport={"width": width, "height": 720})
                        requests, errors = [], []
                        page.on("request", lambda req, observed=requests: observed.append(req.url))
                        page.on("pageerror", lambda error, observed=errors: observed.append(str(error)))
                        page.goto(output.as_uri())
                        body = page.locator("body").inner_text()
                        self.assertIn(f"{covered} / {measured} lines", body)
                        self.assertIn("native_failed", body)
                        self.assertIn("Caller-declared failed; exit 1", body)
                        self.assertEqual(page.locator("script").count(), 0)
                        self.assertEqual(page.get_by_role("rowheader").count(), 11 if output == target else 9)
                        if output == target:
                            self.assertEqual(page.locator("h1").inner_text(), title)
                            for label in (project, repository, branch, run_id, result["digest"], query_pin):
                                self.assertIn(label, body)
                        else:
                            for label in (project, repository, branch, run_id, result["digest"], query_pin):
                                self.assertNotIn(label, body)
                        doc_width = page.evaluate("document.documentElement.scrollWidth")
                        headings = page.locator("h1,h2,h3").evaluate_all(
                            "els=>els.map(e=>({tag:e.tagName,client:e.clientWidth,scroll:e.scrollWidth}))")
                        observations.append({"viewport": width, "labels": output == target,
                                             "document_width": doc_width, "headings": headings})
                        page.keyboard.press("Tab")
                        nav = page.get_by_role("link", name="Selected saved service runs")
                        self.assertTrue(nav.evaluate("e=>e===document.activeElement"))
                        page.keyboard.press("Enter")
                        self.assertTrue(page.url.endswith("#service-runs"))
                        region = page.locator("#service-runs .scroll")
                        region.focus()
                        self.assertTrue(region.evaluate("e=>e===document.activeElement"))
                        if width == 320:
                            self.assertTrue(region.evaluate("e=>e.scrollWidth>e.clientWidth"))
                            self.assertTrue(region.evaluate("e=>{e.scrollLeft=80;return e.scrollLeft>0}"))
                        self.assertEqual(requests, [output.as_uri()])
                        self.assertFalse(errors)
                        page.close()
            finally:
                browser.close()
        # Reproduce both viewports before asserting rather than stopping at
        # the first overflow; the raw receipt contains both measured widths.
        print(json.dumps({"browser_widths": observations}, sort_keys=True), flush=True)
        self.assertTrue(all(row["document_width"] <= row["viewport"] for row in observations), observations)


if __name__ == "__main__":
    unittest.main()
