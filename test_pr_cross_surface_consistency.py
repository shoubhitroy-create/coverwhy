"""Strict PR receipt checks through real subprocess entry points.

Controlled large LCOV reports exercise rational boundaries independently of
display precision. The optional native Node/Git journey produces actual LCOV
and JUnit output; service ingest success is not used as a gate.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
HEAD = "b" * 40
BASE = "a" * 40


class CrossSurface(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()
        self.config = self.work / "coverwhy.json"
        self.report = self.work / "policy.json"
        self.info = self.work / "unit.info"
        self.env = {**os.environ, "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1"}

    def run_py(self, module, *args):
        return subprocess.run([sys.executable, "-m", module, *map(str, args)], cwd=self.work,
                              env=self.env, capture_output=True, timeout=40)

    def produce(self, gates, *args, head=HEAD, expected=None):
        config = {"schema_version": 1, "flags": {"unit": {"format": "lcov", "reports": ["unit.info"]}},
                  **gates}
        self.config.write_text(json.dumps(config), encoding="utf-8")
        p = self.run_py("coverwhy_policy", "--config", self.config, "--commit", head, "--json", *args)
        self.assertIn(p.returncode, (0, 1), p.stderr)
        if expected is not None:
            self.assertEqual(p.returncode, expected, p.stdout)
        self.report.write_bytes(p.stdout)
        return p.returncode, json.loads(p.stdout)

    def preview(self, policy=0, native=0, head=HEAD, digest=None):
        return self.run_py("coverwhy_pr_check_preview", "--head", head, "--native-exit", native,
                           "--policy-exit", policy, "--report", self.report, "--report-sha256",
                           digest or hashlib.sha256(self.report.read_bytes()).hexdigest())

    def reject(self, policy=0, native=0, head=HEAD):
        p = self.preview(policy, native, head)
        self.assertEqual((p.returncode, p.stdout), (native or 2, b""), p.stderr)
        self.assertNotIn(b"Traceback", p.stderr)

    def write_report(self, obj):
        self.report.write_text(json.dumps(obj), encoding="utf-8")

    def lcov(self, n, covered):
        (self.work / "a.py").write_text("x = 1\n" * n, encoding="utf-8")
        self.info.write_text("SF:a.py\n" + "".join(f"DA:{i},{int(i <= covered)}\n"
                             for i in range(1, n + 1)) + "end_of_record\n", encoding="utf-8")

    def drop_report(self, n, base_hits, head_hits, threshold, expected):
        self.lcov(n, base_hits)
        snapshot = self.work / "before.json"
        snapshot.unlink(missing_ok=True)
        self.produce({}, "--save-snapshot", snapshot, head=BASE, expected=0)
        self.lcov(n, head_hits)
        return self.produce({"project": {"max_drop_pp": threshold}}, "--baseline", snapshot,
                            "--expect-baseline-commit", BASE, expected=expected)[1]

    def test_rounded_drop_incompatible_with_exact_current_count(self):
        # True baseline 50.0049995%, head 49.9950005%; reported floor 50.00.
        original = self.drop_report(10001, 5001, 5000, "0.01", 0)
        self.assertEqual((original["checks"][0]["baseline"], original["checks"][0]["actual"]),
                         ("50.00", "0.009"))
        self.assertEqual(self.preview().returncode, 0)
        # Plausible displayed drop, but *every* value compatible with both
        # display intervals exceeds 0.0045. Rehashing does not fix the lie.
        manipulated = copy.deepcopy(original)
        manipulated["checks"][0].update(actual="0.004", threshold="0.0045")
        self.write_report(manipulated)
        self.reject()
        self.reject(native=19)
        # No value in the true intersection is above the asserted limit.
        manipulated = copy.deepcopy(original)
        manipulated.update(verdict="fail", exit_code=1)
        manipulated["checks"][0].update(actual="0.014", threshold="0.0149999", status="fail")
        self.write_report(manipulated)
        self.reject(policy=1)
        # Broadly consistent ambiguity is not a contradiction. Without the
        # exact baseline counts, both a pass and failure may be possible.
        manipulated = copy.deepcopy(original)
        manipulated["checks"][0].update(threshold="0.0095")
        self.write_report(manipulated)
        self.assertEqual(self.preview().returncode, 0)
        manipulated.update(verdict="fail", exit_code=1)
        manipulated["checks"][0]["status"] = "fail"
        self.write_report(manipulated)
        self.assertEqual(self.preview(1).returncode, 1)

    def test_perfect_baseline_is_exact_and_negative_drop_preserved(self):
        original = self.drop_report(2, 2, 2, "0", 0)
        self.assertEqual(self.preview().returncode, 0)
        original.update(verdict="fail", exit_code=1)
        original["checks"][0]["status"] = "fail"
        self.write_report(original)
        self.reject(1)
        # 100.00 is not the interval [100, 100.01); 100.001 is impossible.
        original["checks"][0]["actual"] = "0.001"
        self.write_report(original)
        self.reject(1)
        improved = self.drop_report(3, 1, 2, "0", 0)
        self.assertEqual(improved["checks"][0]["actual"], "-33.334")
        self.assertEqual(self.preview().returncode, 0)
        for key, value in (("actual", "-101.000"), ("baseline", "101.00"),
                           ("threshold", "-1"), ("threshold", "bogus")):
            altered = copy.deepcopy(improved)
            altered["checks"][0][key] = value
            self.write_report(altered)
            self.reject()

    def test_non_applicable_patch_must_have_consistent_zero_row(self):
        self.lcov(2, 1)
        (self.work / "docs.md").write_text("after\n", encoding="utf-8")
        patch = self.work / "ignored.patch"
        patch.write_text("diff --git a/docs.md b/docs.md\n--- a/docs.md\n+++ b/docs.md\n"
                         "@@ -1 +1 @@\n-before\n+after\n", encoding="utf-8")
        rc, original = self.produce({"project": {"min": "50"}, "patch": {"min": "100"},
                                     "ignore": ["docs.md"]}, "--diff", patch, expected=0)
        self.assertEqual(self.preview(rc).returncode, 0)
        for update in ({"status": "inconclusive"}, {"status": "observed"}, {"covered": 1},
                       {"measured": 1}, {"percent": "0.00"}, {"measured": False},
                       {"uncovered": 1}, {"partial": 1}, {"unmeasured": -1}):
            bad = copy.deepcopy(original)
            bad["scopes"]["total"]["patch"].update(update)
            self.write_report(bad)
            self.reject()
        bad = copy.deepcopy(original)
        next(c for c in bad["checks"] if c["kind"] == "patch")["actual"] = "0.00"
        self.write_report(bad)
        self.reject()

    def test_failing_gate_cannot_be_relabelled_not_applicable(self):
        self.lcov(2, 1)
        _, original = self.produce({"project": {"min": "100"}, "flags": {"unit": {
            "format": "lcov", "reports": ["unit.info"], "project": {"min": "50"}}}}, expected=1)
        bad = copy.deepcopy(original)
        bad.update(verdict="pass", exit_code=0)
        bad["checks"][0].update(status="not_applicable", actual=None)
        self.write_report(bad)
        self.reject()
        # An indirect failure cannot be waived by replacing its own status,
        # even if some other real gate passed.
        before = self.work / "before.json"
        self.lcov(2, 2)
        self.produce({}, "--save-snapshot", before, head=BASE)
        self.lcov(2, 1)
        _, genuine = self.produce({"project": {"min": "50"}, "indirect": {"max_lost_lines": 0}},
                                  "--baseline", before, expected=1)
        self.assertEqual(self.preview(1).returncode, 1)
        bad = copy.deepcopy(genuine)
        bad.update(verdict="pass", exit_code=0)
        lost = next(c for c in bad["checks"] if c["kind"] == "indirect")
        lost.update(status="pass")
        self.write_report(bad)
        self.reject()
        lost.update(status="not_applicable", actual=None)
        self.write_report(bad)
        self.reject()


if __name__ == "__main__":
    unittest.main()
