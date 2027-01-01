"""Offline contract tests, through both source-checkout module entry points."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HEAD = "b" * 40
ROOT = Path(__file__).resolve().parent


def run(module, *args):
    return subprocess.run([sys.executable, "-m", module, *map(str, args)], cwd=ROOT,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)


class PreviewTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.report = self.root / "receipt.json"
        (self.root / "code.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
        (self.root / "unit.info").write_text("TN:\nSF:code.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n",
                                             encoding="utf-8")

    def produce(self, gate="50", reports=None, extra=None, args=()):
        config = {"schema_version": 1, "flags": {"unit": {"format": "lcov", "reports": reports or ["unit.info"]}}}
        if gate is not None:
            config["project"] = {"min": gate}
        config.update(extra or {})
        config_path = self.root / "coverwhy.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        proc = run("coverwhy_policy", "--config", config_path, "--commit", HEAD, "--json", *args)
        self.assertIn(proc.returncode, (0, 1), proc.stderr)
        self.report.write_bytes(proc.stdout)
        return proc.returncode

    def preview(self, policy=0, native=0, *, head=HEAD, digest=None, path=None):
        return run("coverwhy_pr_check_preview", "--head", head, "--native-exit", native, "--policy-exit", policy,
                   "--report", path or self.report, "--report-sha256", digest or hashlib.sha256(self.report.read_bytes()).hexdigest())

    def test_real_policy_success_and_determinism(self):
        rc = self.produce()
        first = self.preview(rc)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, self.preview(rc).stdout)
        plan = json.loads(first.stdout)
        self.assertEqual((plan["conclusion"], plan["gates"]["pass"], plan["head_sha"]), ("success", 1, HEAD))

    def test_native_failure_has_precedence_over_policy_pass_or_fail(self):
        for threshold in ("50", "100"):
            rc = self.produce(threshold)
            result = self.preview(rc, 17)
            self.assertEqual(result.returncode, 17, result.stderr)
            plan = json.loads(result.stdout)
            self.assertEqual((plan["conclusion"], plan["reason"], plan["policy_exit"]), ("failure", "native_failed", rc))

    def test_real_policy_fail_and_missing_inputs(self):
        for gate, files, why in (("100", None, "failed_policy"), ("50", ["missing.info"], "inconclusive")):
            rc = self.produce(gate, files)
            result = self.preview(rc)
            self.assertEqual(result.returncode, 1, result.stderr)
            plan = json.loads(result.stdout)
            self.assertEqual((plan["conclusion"], plan["reason"]), ("failure", why))

    def test_evidence_only_policy_never_makes_green_check(self):
        rc = self.produce(None)
        self.assertEqual(rc, 0)
        result = self.preview(rc)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout)["reason"], "no_applicable_gate")

    def test_all_not_applicable_from_real_policy(self):
        empty_patch = self.root / "unrelated.patch"
        empty_patch.write_text("diff --git a/doc.md b/doc.md\n--- a/doc.md\n+++ b/doc.md\n@@ -1 +1 @@\n-before\n+after\n",
                               encoding="utf-8")
        (self.root / "doc.md").write_text("after\n", encoding="utf-8")
        status = self.produce(None, extra={"patch": {"min": "90"}, "ignore": ["doc.md"]},
                              args=("--diff", str(empty_patch)))
        self.assertEqual(status, 0, self.report.read_bytes())
        result = self.preview(status)
        self.assertEqual(result.returncode, 1, result.stderr)
        plan = json.loads(result.stdout)
        self.assertEqual((plan["reason"], plan["gates"]["not_applicable"]), ("no_applicable_gate", 1))

    def test_non_advisory_receipt_required(self):
        rc = self.produce("100", args=("--advisory",))
        self.assertEqual(rc, 0)
        proc = self.preview(rc)
        self.assertEqual((proc.returncode, proc.stdout), (2, b""))

    def test_stale_or_substituted_report_not_emitted(self):
        self.produce()
        for kw in ({"digest": "0" * 64}, {"head": "c" * 40}, {"head": "abc"}, {"path": self.root / "missing.json"}):
            with self.subTest(kw=kw):
                result = self.preview(**kw)
                self.assertEqual((result.returncode, result.stdout), (2, b""))
                failed = self.preview(native=31, **kw)
                self.assertEqual((failed.returncode, failed.stdout), (31, b""))

    def test_duplicate_metadata_does_not_override_native_failure(self):
        self.produce()
        for repeated in (("--native-exit", "0"), ("--native-exit=0",),
                         ("--head", HEAD), ("--report", str(self.report))):
            result = run("coverwhy_pr_check_preview", "--head", HEAD, "--native-exit", "33",
                         "--policy-exit", "0", "--report", self.report, "--report-sha256",
                         hashlib.sha256(self.report.read_bytes()).hexdigest(), *repeated)
            self.assertEqual((result.returncode, result.stdout), (2, b""), repeated)

    def test_determinate_minimum_requires_matching_scope_and_exact_counts(self):
        self.produce()
        original = json.loads(self.report.read_bytes())
        for update in ({"status": "inconclusive", "percent": None}, {"covered": True},
                       {"percent": "60.00"}, {"covered": 0}, {"measured": 0}):
            bad = {**original, "scopes": {**original["scopes"],
                   "total": {**original["scopes"]["total"], **update}}}
            self.report.write_text(json.dumps(bad), encoding="utf-8")
            result = self.preview()
            self.assertEqual((result.returncode, result.stdout), (2, b""))
        # Exact threshold conflict even though percent and actual agree.
        original["checks"][0]["threshold"] = "50.0001"
        self.report.write_text(json.dumps(original), encoding="utf-8")
        result = self.preview()
        self.assertEqual((result.returncode, result.stdout), (2, b""))

    def test_real_patch_minimum_uses_the_patch_not_project_denominator(self):
        patch = self.root / "selected.patch"
        patch.write_text("diff --git a/code.py b/code.py\n--- a/code.py\n+++ b/code.py\n"
                         "@@ -1 +1 @@\n-a = 0\n+a = 1\n", encoding="utf-8")
        rc = self.produce(None, extra={"patch": {"min": "100"}}, args=("--diff", patch))
        real = json.loads(self.report.read_bytes())
        self.assertEqual((rc, real["scopes"]["total"]["percent"],
                          real["scopes"]["total"]["patch"]["percent"]), (0, "50.00", "100.00"))
        self.assertEqual(self.preview(rc).returncode, 0)
        real["scopes"]["total"]["patch"]["status"] = "not_applicable"
        self.report.write_text(json.dumps(real), encoding="utf-8")
        result = self.preview(rc)
        self.assertEqual((result.returncode, result.stdout), (2, b""))

    def test_indirect_gate_cannot_skip_changed_baseline_file_without_diff(self):
        baseline = self.root / "saved-baseline.json"
        config = {"indirect": {"max_lost_lines": 0}}
        self.assertEqual(self.produce(None, args=("--save-snapshot", baseline)), 0)
        (self.root / "code.py").write_text("a = 1\nb = 3\n", encoding="utf-8")
        (self.root / "unit.info").write_text(
            "TN:\nSF:code.py\nDA:1,0\nDA:2,1\nLF:2\nLH:1\nend_of_record\n", encoding="utf-8")
        rc = self.produce(None, extra=config, args=("--baseline", baseline))
        # An unchanged line lost coverage in a file which also changed. A missing
        # diff cannot turn an incomplete comparison into a proven zero loss.
        self.assertEqual(rc, 1)
        report = json.loads(self.report.read_bytes())
        self.assertEqual(report["checks"][0]["status"], "inconclusive")
        self.assertEqual(report["checks"][0]["actual"], None)
        self.assertEqual(json.loads(self.preview(rc).stdout)["reason"], "inconclusive")

        patch = self.root / "actual.patch"
        patch.write_text("diff --git a/code.py b/code.py\n--- a/code.py\n+++ b/code.py\n"
                         "@@ -2 +2 @@\n-b = 2\n+b = 3\n", encoding="utf-8")
        rc = self.produce(None, extra=config, args=("--baseline", baseline, "--diff", patch))
        self.assertEqual(rc, 1)
        report = json.loads(self.report.read_bytes())
        self.assertEqual(report["indirect"]["lost"], {"code.py": [1]})
        self.assertEqual(report["checks"][0]["status"], "fail")
        self.assertEqual(json.loads(self.preview(rc).stdout)["reason"], "failed_policy")
        # Aggregate-only comparisons are still useful when a source file
        # changes and no diff was requested.
        rc = self.produce("50", args=("--baseline", baseline))
        self.assertEqual(rc, 0)
        self.assertEqual(self.preview(rc).returncode, 0)

    def test_indirect_gate_unchanged_files_still_compare_without_diff(self):
        baseline = self.root / "same-source.json"
        self.assertEqual(self.produce(None, args=("--save-snapshot", baseline)), 0)
        config = {"indirect": {"max_lost_lines": 0}}
        rc = self.produce(None, extra=config, args=("--baseline", baseline))
        self.assertEqual(rc, 0)
        self.assertEqual(self.preview(rc).returncode, 0)
        (self.root / "unit.info").write_text(
            "TN:\nSF:code.py\nDA:1,0\nDA:2,1\nLF:2\nLH:1\nend_of_record\n", encoding="utf-8")
        rc = self.produce(None, extra=config, args=("--baseline", baseline))
        self.assertEqual(rc, 1)
        report = json.loads(self.report.read_bytes())
        self.assertEqual(report["indirect"]["lost"], {"code.py": [1]})
        self.assertEqual(report["checks"][0]["actual"], "1")
        self.assertEqual(json.loads(self.preview(rc).stdout)["reason"], "failed_policy")

    def test_indirect_gate_missing_baseline_source_needs_explicit_deletion(self):
        baseline = self.root / "saved-baseline.json"
        self.assertEqual(self.produce(None, args=("--save-snapshot", baseline)), 0)
        (self.root / "code.py").unlink()
        config = {"indirect": {"max_lost_lines": 0}}
        # A stale report still citing missing source cannot prove any loss total.
        rc = self.produce(None, extra=config, args=("--baseline", baseline))
        self.assertEqual(rc, 1)
        self.assertIsNone(json.loads(self.report.read_bytes())["checks"][0]["actual"])
        self.assertEqual(json.loads(self.preview(rc).stdout)["reason"], "inconclusive")
        # A new, legitimate report does not itself prove deletion rather than rename.
        (self.root / "next.py").write_text("a = 1\nb = 3\n", encoding="utf-8")
        (self.root / "unit.info").write_text(
            "TN:\nSF:next.py\nDA:1,1\nDA:2,1\nLF:2\nLH:2\nend_of_record\n", encoding="utf-8")
        rc = self.produce(None, extra=config, args=("--baseline", baseline))
        self.assertEqual(rc, 1)
        self.assertIsNone(json.loads(self.report.read_bytes())["checks"][0]["actual"])
        self.assertEqual(json.loads(self.preview(rc).stdout)["reason"], "inconclusive")
        patch = self.root / "deleted.patch"
        patch.write_text("diff --git a/code.py b/code.py\n"
                         "deleted file mode 100644\n--- a/code.py\n+++ /dev/null\n"
                         "@@ -1,2 +0,0 @@\n-a = 1\n-b = 2\n", encoding="utf-8")
        rc = self.produce(None, extra=config, args=("--baseline", baseline, "--diff", patch))
        self.assertEqual(rc, 0)
        self.assertEqual(self.preview(rc).returncode, 0)

    def test_indirect_gate_withholds_total_when_only_some_files_are_comparable(self):
        report_path = self.root / "unit.info"
        (self.root / "second.py").write_text("a = 1\n", encoding="utf-8")
        baseline = self.root / "saved-baseline.json"
        report_path.write_text("SF:code.py\nDA:1,1\nDA:2,1\nend_of_record\n"
                               "SF:second.py\nDA:1,1\nend_of_record\n", encoding="utf-8")
        self.assertEqual(self.produce(None, args=("--save-snapshot", baseline)), 0)
        (self.root / "code.py").write_text("a = 1\nb = 3\n", encoding="utf-8")
        report_path.write_text("SF:code.py\nDA:1,1\nDA:2,1\nend_of_record\n"
                               "SF:second.py\nDA:1,0\nend_of_record\n", encoding="utf-8")
        rc = self.produce(None, extra={"indirect": {"max_lost_lines": 1}}, args=("--baseline", baseline))
        self.assertEqual(rc, 1)
        report = json.loads(self.report.read_bytes())
        self.assertEqual(report["indirect"]["lost"], {"second.py": [1]})
        self.assertIsNone(report["checks"][0]["actual"])
        self.assertEqual(json.loads(self.preview(rc).stdout)["reason"], "inconclusive")

    def test_explicit_conflicting_lcov_versions_cannot_make_strict_pr_green(self):
        def section(version, first, second):
            return (f"TN:\nSF:{self.root / 'code.py'}\n" + (f"VER:{version}\n" if version is not None else "") +
                    f"DA:1,{first}\nDA:2,{second}\nLF:2\nLH:{first+second}\nend_of_record\n")

        for layout in ("combined", "one_flag", "two_flags"):
            for expected, version in ((1, "build-B"), (0, "build-A"), (0, None)):
                with self.subTest(layout=layout, version=version):
                    a, b = section("build-A", 1, 0), section(version, 0, 1)
                    flags = {}
                    if layout == "combined":
                        (self.root / "unit.info").write_text(a+b, encoding="utf-8")
                        flags["unit"] = {"format": "lcov", "reports": ["unit.info"]}
                    else:
                        (self.root / "unit.info").write_text(a, encoding="utf-8")
                        (self.root / "other.info").write_text(b, encoding="utf-8")
                        flags["unit"] = {"format": "lcov", "reports": ["unit.info"]}
                        if layout == "one_flag":
                            flags["unit"]["reports"].append("other.info")
                        else:
                            flags["other"] = {"format": "lcov", "reports": ["other.info"]}
                    rc = self.produce("100", extra={"flags": flags})
                    self.assertEqual(rc, expected)
                    report = json.loads(self.report.read_bytes())
                    result = self.preview(rc)
                    if expected:
                        self.assertEqual(result.returncode, 1)
                        self.assertEqual(report["checks"][0]["status"], "inconclusive")
                        self.assertIn("source version", json.dumps(report["problems"]))
                        self.assertEqual(json.loads(result.stdout)["reason"], "inconclusive")
                    else:
                        self.assertEqual(result.returncode, 0)
                        self.assertEqual(report["scopes"]["total"]["percent"], "100.00")
                        self.assertEqual(json.loads(result.stdout)["reason"], "passed")
                    self.assertNotIn(b"build-A", result.stdout + result.stderr + self.report.read_bytes())
                    self.assertNotIn(b"build-B", result.stdout + result.stderr + self.report.read_bytes())

    def test_different_lcov_source_files_may_declare_different_versions(self):
        (self.root / "second.py").write_text("a = 1\n", encoding="utf-8")
        (self.root / "unit.info").write_text(
            "SF:code.py\nVER:alpha\nDA:1,1\nDA:2,1\nend_of_record\n"
            "SF:second.py\nVER:beta\nDA:1,1\nend_of_record\n", encoding="utf-8")
        rc = self.produce("100")
        self.assertEqual(rc, 0)
        self.assertEqual(self.preview(rc).returncode, 0)

    def test_noncompleted_policy_needs_no_report(self):
        result = run("coverwhy_pr_check_preview", "--head", HEAD, "--native-exit", "0", "--policy-exit", "2")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(json.loads(result.stdout)["reason"], "policy_execution_error")

    def test_malformed_and_contradictory_reports_fail_closed(self):
        self.produce()
        real = json.loads(self.report.read_bytes())
        edits = ({"gates_configured": True}, {"gates_configured": 2}, {"exit_code": True},
                 {"verdict": "fail"}, {"checks": [dict(real["checks"][0], status="unknown")]},
                 {"problems": [{"reason": "oops"}]}, {"checks": real["checks"] * 2, "gates_configured": 2},
                 {"checks": [dict(real["checks"][0], actual=None)]},
                 {"checks": [dict(real["checks"][0], scope="no-such-scope")]})
        for replacement in edits:
            self.report.write_text(json.dumps({**real, **replacement}), encoding="utf-8")
            proc = self.preview()
            self.assertEqual((proc.returncode, proc.stdout), (2, b""), replacement)
        self.report.write_text('{"schema_version":1,"schema_version":1}', encoding="utf-8")
        proc = self.preview()
        self.assertEqual((proc.returncode, proc.stdout), (2, b""))

    def test_redaction_and_unsafe_argv(self):
        self.produce()
        original = json.loads(self.report.read_bytes())
        original["problems"] = [{"reason": "private-secret ::error:: ##[error] @someone\nBAD"}]
        original.update(verdict="inconclusive", exit_code=1)
        self.report.write_text(json.dumps(original), encoding="utf-8")
        proc = self.preview(1)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["problem_count"], 1)
        for token in (b"private", b"::error", b"##[", b"someone", b"BAD", b"code.py"):
            self.assertNotIn(token, proc.stdout + proc.stderr)
        for bad in ("-1", "256", "bad::error::"):
            proc = self.preview(native=bad)
            self.assertEqual((proc.returncode, proc.stdout), (2, b""))
            self.assertNotIn(bad.encode(), proc.stderr)

    def test_oversized_and_symlink_report_rejected(self):
        self.report.write_bytes(b" " * (4 * 1024 * 1024 + 1))
        result = self.preview()
        self.assertEqual((result.returncode, result.stdout), (2, b""))
        self.produce()
        alias = self.root / "linked.json"
        try:
            os.symlink(self.report, alias)
        except OSError:
            return  # Some Windows environments may not permit symlinks.
        result = self.preview(path=alias)
        self.assertEqual((result.returncode, result.stdout), (2, b""))


if __name__ == "__main__":
    unittest.main()
