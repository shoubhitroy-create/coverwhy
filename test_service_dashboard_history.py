"""Selected saved run comparison, independent exact arithmetic and native receipts."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import unittest
from fractions import Fraction

import coverwhy_service_dashboard as adapter
import coverwhy_service_contract as contract
import test_service_native_fixtures as native
from test_service_dashboard import run_dashboard


class ComparisonTests(unittest.TestCase):
    def row(self, day=1, covered=1, measured=3, unit="lines"):
        return {"identity": {"project": "private", "repository": "org/private", "branch": "private-main",
                             "commit": "a" * 40, "run_id": "private-run-" + str(day)},
                "scope": "total", "observed_at": f"2026-01-{day:02}T00:00:00Z",
                "scope_record": {"state": "observed", "covered": covered, "measured": measured, "unit": unit},
                "native": {"status": "passed"}, "shards": {"state": "complete"}, "gate": "passed",
                "tests": {"state": "observed", "passed": 1, "unknown": 0, "failed": 0, "error": 0},
                "conflicts": 0, "shared_sources": False, "source_commitments": (("policy-report", str(day), 1),)}

    def test_exact_direction_and_truncation(self):
        a, b = self.row(1, 1, 3), self.row(2, 1, 4)
        self.assertIn("-8.33 percentage points", adapter._selected_delta(a, b, None, None))
        self.assertIn("exact direction down", adapter._selected_delta(a, b, None, None))
        self.assertIn("0.00 percentage points (truncated toward zero, exact direction up)",
                      adapter._selected_delta(self.row(1, 1, 100001), self.row(2, 1, 100000), None, None))
        self.assertIn("coverage unit changed", adapter._selected_delta(a, self.row(2, unit="statements"), None, None))

    def test_no_bridge_across_ineligible_observation(self):
        for edit, reason in (
            (lambda r: r.update(conflicts=1), "rejected conflicts recorded"),
            (lambda r: r.update(scope_record=None), "scope not recorded"),
            (lambda r: r["scope_record"].update(state="carried"), "carried coverage"),
            (lambda r: r["scope_record"].update(state="incomplete"), "incomplete coverage"),
            (lambda r: r["native"].update(status="failed"), "native job failed"),
            (lambda r: r["native"].update(status="skipped"), "native job skipped"),
            (lambda r: r["shards"].update(state="unknown"), "full shard capture"),
            (lambda r: r.update(shared_sources=True), "shared sources reported"),
            (lambda r: r.update(gate="tests_incomplete"), "service gate tests_incomplete"),
            (lambda r: r.update(tests=None), "complete passing JUnit"),
            (lambda r: r["tests"].update(passed=0), "complete passing JUnit"),
            (lambda r: r["scope_record"].update(covered=0, measured=0), "zero measured denominator"),
        ):
            with self.subTest(reason=reason):
                middle = self.row(2); edit(middle)
                page = adapter._history([self.row(1), middle, self.row(3)], False)
                self.assertEqual(page.count("Withheld:"), 2)
                self.assertIn(reason, page)
                self.assertNotIn("percentage points", page)

    def test_tied_times_and_copied_source_snapshot_block_all_incident_edges(self):
        a, b, c, d = [self.row(i) for i in range(1, 5)]
        c["observed_at"] = b["observed_at"]
        page = adapter._history([a,b,c,d], False)
        self.assertEqual(page.count("Withheld:"), 3)
        self.assertIn("tied observation times", page)
        c = self.row(3); c["source_commitments"] = a["source_commitments"]
        page = adapter._history([a,b,c,d], False)
        self.assertEqual(page.count("Withheld:"), 3)
        self.assertIn("identical selected source commitments", page)

    def test_context_and_order_refused(self):
        a, b = self.row(1), self.row(2)
        for key in ("project", "repository", "branch"):
            changed = copy.deepcopy(b); changed["identity"][key] += "-other"
            with self.assertRaises(adapter.ServiceDashboardError):
                adapter._history([a, changed], False)
        with self.assertRaises(adapter.ServiceDashboardError):
            adapter._history([a, {**b, "scope": "flag:unit"}], False)
        with self.assertRaises(adapter.ServiceDashboardError):
            adapter._history([b, a], False)


class NativeSelectedHistory(native.Case):
    def test_native_sqlite_saved_queries_and_optional_browser(self):
        project = "p" * 120
        inputs = []
        expected = []
        counts = []
        for n, (rev, state, shards) in enumerate((("base", "passed", (2,2)), ("head", "passed", (2,2)),
                 ("failing", "failed", (2,2)), ("renamed", "passed", (2,2)),
                 ("inflated", "passed", (2,1))), 1):
            run_id = str(n) + "r" * 119
            commit = native.COMMITS[rev]; fmt = "coverage-py"
            name = native.POLICY_REPORTS["python", fmt]
            files, units = native.oracle.read_report(native.FIXTURES / "out" / rev / name, fmt)
            observed_counts = tuple(native.oracle.totals(files, units)["lines"])
            junit = [rev + "/" + x for x in native.SERVICE_JUNIT["python"]]
            observed_tests = native.oracle.junit([native.FIXTURES / "out" / x for x in junit])
            self.assertEqual(bool(observed_tests["failed"]), state == "failed")
            policy = self.check(rev, {"unit": (fmt, [rev + "/" + name])}, project={"min":"1"})
            self.assertEqual(policy[0], 0)
            path, summary = self.build(run_id, commit, policy=policy, junit=junit,
                                       native=(state, 1 if state == "failed" else 0), shards=shards, day=n, project=project)
            self.store(path)
            if n == 4:
                changed = json.loads(path.read_bytes())
                changed["observed_at"] = "2026-01-10T00:00:00Z"
                conflict = self.dir / "rejected.json"
                conflict.write_bytes(contract.canonical(changed))
                self.store(conflict, expect=3)
            raw = native.python("-m", "coverwhy_service", "query", "run", "--db", self.dir / "evidence.db",
                                "--project", project, "--repository", "fixtures", "--run-id", run_id, cwd=self.dir)
            self.assertEqual(raw.returncode, 0, raw.stderr)
            query = self.dir / f"run-{n}.json"; query.write_bytes(raw.stdout.encode("ascii"))
            item = json.loads(raw.stdout)["items"][0]
            gate = ("policy_inconclusive" if shards[0] != shards[1] else "native_failed" if state == "failed" else "passed")
            self.assertEqual(item["gate"], gate)
            self.assertEqual(item["conflicts"], int(n == 4))
            expected.append(gate); counts.append(observed_counts)
            inputs.append(["--service-run", project, "fixtures", "main", commit, run_id, "total",
                           summary["digest"], hashlib.sha256(query.read_bytes()).hexdigest(), query])
        flat = [x for row in inputs for x in row]
        out = self.dir / "private.html"; named = self.dir / "named.html"
        for target, extra in ((out, ()), (named, ("--show-labels", "--title", "<script>alert(1)</script>" + "T" * 80))):
            done = run_dashboard(self.dir, *flat, "--service-history", *extra, "--output", target)
            self.assertEqual(done.returncode, 0, done.stderr)
        page = out.read_text()
        self.assertIn("unselected runs may exist", page)
        da = Fraction(*counts[1]) - Fraction(*counts[0]); size = abs(da * 10000).__floor__()
        self.assertIn(f"{size//100}.{size%100:02d} percentage points", page)
        self.assertIn("+8 covered; +8 measured", page)
        self.assertEqual(page.count("Withheld:"), 3)
        self.assertIn("native job failed", page)
        self.assertIn("incomplete coverage (gap)", page)
        self.assertIn("rejected conflicts recorded", page)
        self.assertNotIn(project, page)
        self.assertNotIn(inputs[0][5], page)
        self.assertIn('href="#service-run-2"', page)
        self.assertIn('id="service-run-2"', page)
        reversed_args = [x for row in reversed(inputs) for x in row]
        refused = self.dir / "refused.html"
        self.assertEqual(run_dashboard(self.dir, *reversed_args, "--service-history", "--output", refused).returncode, 2)
        self.assertFalse(refused.exists())
        mismatch = inputs[1][:]; mismatch[6] = "flag:unit"
        self.assertEqual(run_dashboard(self.dir, *inputs[0], *mismatch, "--service-history", "--output", refused).returncode, 2)
        self.assertFalse(refused.exists())
        self.assertEqual(run_dashboard(self.dir, *inputs[0], "--service-history", "--output", refused).returncode, 2)
        old = self.dir / "ordinary.html"
        self.assertEqual(run_dashboard(self.dir, *flat, "--output", old).returncode, 0)
        self.assertNotIn('id="service-history"', old.read_text())
        self.assertNotIn('id="service-run-2"', old.read_text())
        print(json.dumps({"actual_native_counts": counts, "gates": expected, "selected_delta": str(da)}), flush=True)
        if not os.environ.get("COVERWHY_TEAM_BROWSER"):
            print("Optional Chromium not requested; HTML assertions completed", flush=True)
            return
        from playwright.sync_api import sync_playwright
        executable = shutil.which(os.environ["COVERWHY_TEAM_BROWSER"])
        self.assertTrue(executable)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=executable, args=["--no-sandbox"])
            try:
                for width in (320, 1100):
                    for target in (out, named):
                        page = browser.new_page(viewport={"width": width, "height": 720})
                        requests, errors = [], []
                        page.on("request", lambda req, observed=requests: observed.append(req.url))
                        page.on("pageerror", lambda error, observed=errors: observed.append(str(error)))
                        page.goto(target.as_uri())
                        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width)
                        self.assertEqual(page.locator("script").count(), 0)
                        page.keyboard.press("Tab")
                        self.assertTrue(page.get_by_role("link", name="Selected saved service runs").evaluate("e=>e===document.activeElement"))
                        page.keyboard.press("Enter")
                        region = page.get_by_role("region", name="Selected service run comparisons")
                        region.focus(); self.assertTrue(region.evaluate("e=>e===document.activeElement"))
                        if width == 320:
                            self.assertTrue(region.evaluate("e=>{e.scrollLeft=80;return e.scrollLeft>0}"))
                        page.keyboard.press("Tab")
                        self.assertTrue(region.locator('a[href="#service-run-1"]').evaluate("e=>e===document.activeElement"))
                        page.keyboard.press("Enter"); self.assertTrue(page.url.endswith("#service-run-1"))
                        self.assertEqual(requests, [target.as_uri()]); self.assertFalse(errors)
                        self.assertEqual(project in page.locator("body").inner_text(), target == named)
                        print(json.dumps({"viewport":width,"labels":target==named,"requests":len(requests),"page_errors":len(errors)}),flush=True)
                        page.close()
            finally:
                browser.close()
