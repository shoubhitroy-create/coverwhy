"""Actual local CLI contract tests for GitHub Checks request-body and summary export."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
HEAD = "b" * 40
CHECK_NAME = "CoverWhy / native tests and coverage policy"
JS = ("function a(x) {\n  if (x) { return 1 }\n  return 0\n}\n"
      "function b() {\n  return 2\n}\n")


def run(module, *args):
    return subprocess.run([sys.executable, "-B", "-m", module, *map(str, args)], cwd=ROOT,
                          capture_output=True, check=False, timeout=20)


class CheckPayloadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.receipt = self.root / "policy.json"
        self.config = self.root / "coverwhy.json"
        self.report = self.root / "unit.info"
        (self.root / "code.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
        self.report.write_text("SF:code.py\nDA:1,1\nDA:2,0\nend_of_record\n", encoding="utf-8")

    def produce(self, gate="50", *, extra=None, reports=None, args=(), head=HEAD):
        config = {"schema_version": 1, "flags": {"unit": {"format": "lcov",
                  "reports": ["unit.info"] if reports is None else reports}}}
        if gate is not None:
            config["project"] = {"min": gate}
        config.update(extra or {})
        self.config.write_text(json.dumps(config), encoding="utf-8")
        actual = run("coverwhy_policy", "--config", self.config, "--commit", head, "--json", *args)
        self.assertIn(actual.returncode, (0, 1), actual.stderr)
        self.receipt.write_bytes(actual.stdout)
        return actual.returncode, json.loads(actual.stdout)

    def arguments(self, policy=0, native=0, *, head=HEAD, digest=None, report=None):
        return ["--head", head, "--native-exit", str(native), "--policy-exit", str(policy),
                "--report", str(self.receipt if report is None else report), "--report-sha256",
                hashlib.sha256(self.receipt.read_bytes()).hexdigest() if digest is None else digest]

    def preview(self, policy=0, native=0, *, fmt="github-check-run", **kwargs):
        args = self.arguments(policy, native, **kwargs)
        if fmt is not None:
            args += ["--format", fmt]
        return run("coverwhy_pr_check_preview", *args)

    def body(self, rc, conclusion, proc, *, head=HEAD):
        self.assertEqual(proc.returncode, rc, proc.stderr)
        self.assertEqual(proc.stderr, b"")
        body = json.loads(proc.stdout)
        self.assertEqual(set(body), {"name", "head_sha", "status", "conclusion", "output"})
        self.assertEqual((body["name"], body["head_sha"], body["status"], body["conclusion"]),
                         (CHECK_NAME, head, "completed", conclusion))
        self.assertEqual(set(body["output"]), {"title", "summary"})
        for key in ("title", "summary"):
            self.assertIs(type(body["output"][key]), str)
            self.assertTrue(body["output"][key])
        self.assertLessEqual(len(body["output"]["summary"]), 65535)
        self.assertLess(len(proc.stdout), 4096)
        return body

    def rejected(self, proc, rc=2):
        self.assertEqual((proc.returncode, proc.stdout), (rc, b""), proc.stderr)
        self.assertTrue(proc.stderr)
        self.assertNotIn(b"Traceback", proc.stderr)

    def test_success_schema_determinism_and_shared_summary(self):
        rc, _ = self.produce()
        first = self.preview(rc)
        body = self.body(0, "success", first)
        self.assertEqual(first.stdout, self.preview(rc).stdout)
        markdown = self.preview(rc, fmt="summary")
        self.assertEqual((markdown.returncode, markdown.stderr), (0, b""))
        # The text export uses native line endings, unlike the JSON string.
        self.assertEqual(markdown.stdout.decode().replace("\r\n", "\n").rstrip("\n"),
                         body["output"]["summary"])
        self.assertIn(HEAD, body["output"]["summary"])
        original = self.preview(rc, fmt=None)
        self.assertEqual(original.stdout, self.preview(rc, fmt="plan").stdout)
        self.assertEqual(json.loads(original.stdout)["kind"], "coverwhy-pr-check-preview")

    def test_policy_failed_and_inconclusive_are_failure_bodies(self):
        for threshold, reports, result in (("100", None, "failed_policy"),
                                           ("50", ["missing.info"], "inconclusive")):
            with self.subTest(result=result):
                rc, _ = self.produce(threshold, reports=reports)
                self.assertEqual(rc, 1)
                body = self.body(1, "failure", self.preview(rc))
                self.assertIn(result, body["output"]["summary"])

    def test_native_failure_and_valid_policy_both_represented(self):
        for threshold, result in (("50", "passed"), ("100", "failed_policy")):
            rc, _ = self.produce(threshold)
            body = self.body(17, "failure", self.preview(rc, 17))
            summary = body["output"]["summary"]
            self.assertIn("native_failed", summary)
            self.assertIn(result, summary)
            self.assertIn("17", summary)
            self.assertEqual(self.preview(rc, 17, fmt="summary").returncode, 17)

    def test_policy_execution_error_never_reads_report(self):
        for native in (0, 19):
            proc = run("coverwhy_pr_check_preview", "--head", HEAD, "--native-exit", native,
                       "--policy-exit", 7, "--report", "PRIVATE_MISSING", "--report-sha256", "PRIVATE_DIGEST",
                       "--format", "github-check-run")
            body = self.body(native or 7, "failure", proc)
            summary = body["output"]["summary"]
            self.assertIn("policy_execution_error", summary)
            self.assertIn("unavailable", summary)
            self.assertNotIn("PRIVATE", json.dumps(body))

    def test_zero_gates_is_not_success(self):
        rc, _ = self.produce(None)
        self.assertEqual(rc, 0)
        body = self.body(1, "failure", self.preview(rc))
        self.assertIn("no_applicable_gate", body["output"]["summary"])

    def ignored_diff(self):
        target = self.root / "docs.patch"
        (self.root / "docs.md").write_text("after\n", encoding="utf-8")
        target.write_text("diff --git a/docs.md b/docs.md\n--- a/docs.md\n+++ b/docs.md\n"
                          "@@ -1 +1 @@\n-before\n+after\n", encoding="utf-8")
        return target

    def test_not_applicable_gates_alone_or_with_pass(self):
        patch = self.ignored_diff()
        extra = {"patch": {"min": "100"}, "ignore": ["docs.md"]}
        for gate, expected in ((None, 1), ("50", 0)):
            rc, receipt = self.produce(gate, extra=extra, args=("--diff", patch))
            self.assertEqual(rc, 0, receipt)
            self.assertIn("not_applicable", [c["status"] for c in receipt["checks"]])
            body = self.body(expected, "failure" if expected else "success", self.preview(rc))
            self.assertIn("Not applicable", body["output"]["summary"])

    def test_stale_digest_head_absent_and_bad_json_never_emit_body(self):
        self.produce()
        for options in ({"digest": "0"*64}, {"head": "c"*40}, {"head": "bad"},
                        {"report": self.root/"private-absent.json"}):
            for native in (0, 31):
                self.rejected(self.preview(native=native, **options), native or 2)
        self.receipt.write_text('{"secret":', encoding="utf-8")
        self.rejected(self.preview())

    def test_advisory_failed_policy_receipt_rejected(self):
        rc, _ = self.produce("100", args=("--advisory",))
        self.assertEqual(rc, 0)
        self.rejected(self.preview(rc))

    def test_cli_format_and_duplicate_metadata_fail_closed(self):
        self.produce()
        args = self.arguments(native=23)
        for suffix in (["--format", "private-secret"], ["--format", "summary", "--format", "github-check-run"],
                       ["--format", "github-check-run", "--native-exit", "0"]):
            result = run("coverwhy_pr_check_preview", *args, *suffix)
            self.rejected(result)
            self.assertNotIn(b"private-secret", result.stderr)

    def test_no_report_names_problem_text_or_markup_leaked(self):
        name = "PRIVATE_REPORT_99@someone<script>##[warning].info"
        rc, receipt = self.produce(reports=[name], extra={"flags": {"unit": {"format": "lcov",
                                                                              "reports": [name], "expected_reports": 1}}})
        self.assertIn("PRIVATE_REPORT_99", json.dumps(receipt))
        self.assertEqual(rc, 1)
        for fmt in ("github-check-run", "summary", None):
            proc = self.preview(rc, fmt=fmt)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            for marker in (b"PRIVATE_REPORT", b"@someone", b"<script>", b"##[", str(self.root).encode()):
                self.assertNotIn(marker, proc.stdout + proc.stderr)

    def test_bounded_output_many_scopes_without_labels(self):
        extra = {"components": {f"PRIVATE_COMPONENT_{i}": {"paths": ["code.py"], "project": {"min": "50"}}
                                 for i in range(32)}}
        rc, receipt = self.produce(extra=extra)
        self.assertEqual(receipt["gates_configured"], 33)
        body = self.body(0, "success", self.preview(rc))
        self.assertNotIn("PRIVATE_COMPONENT", json.dumps(body))
        self.assertIn("33", body["output"]["summary"])

    def test_exact_64_character_declared_head_not_truncated(self):
        head = "a"*64
        rc, _ = self.produce(head=head)
        self.body(0, "success", self.preview(rc, head=head), head=head)

    def write_metrics(self, *, branch=True, function=True, append=False):
        source = JS + ("function c(y) {\n  if (y) { return 3 }\n  return 4\n}\n" if append else "")
        (self.root / "m.js").write_text(source, encoding="utf-8")
        rows = ["SF:m.js"]
        if function:
            rows += ["FN:1,a", "FN:5,b", "FNDA:1,a", "FNDA:0,b"]
            if append:
                rows += ["FN:8,c", "FNDA:1,c", "FNF:3", "FNH:2"]
            else:
                rows += ["FNF:2", "FNH:1"]
        if branch:
            rows += ["BRDA:2,0,0,1", "BRDA:2,0,1,0"]
            if append:
                rows += ["BRDA:9,0,0,1", "BRDA:9,0,1,0", "BRF:4", "BRH:2"]
            else:
                rows += ["BRF:2", "BRH:1"]
        rows += ["DA:2,1", "DA:3,1", "DA:6,0"]
        if append:
            rows += ["DA:9,1", "DA:10,1"]
        self.report.write_text("\n".join(rows + ["end_of_record"]) + "\n", encoding="utf-8")
        if append:
            target = self.root / "metric.patch"
            target.write_text("diff --git a/m.js b/m.js\n--- a/m.js\n+++ b/m.js\n"
                              "@@ -7,0 +8,4 @@\n" +
                              "".join("+"+line+"\n" for line in source.splitlines()[7:]),
                              encoding="utf-8")
            return target
        return None

    def test_real_project_branch_function_exact_thresholds(self):
        self.write_metrics()
        for minimum, expected in (("50", 0), ("50.001", 1)):
            extra = {metric: {"project": {"min": minimum}} for metric in ("branches", "functions")}
            rc, receipt = self.produce(None, extra=extra)
            self.assertEqual(rc, expected, receipt)
            self.assertEqual({c["kind"] for c in receipt["checks"]}, {"branch_project", "function_project"})
            self.body(expected, "failure" if expected else "success", self.preview(rc))
            self.assertEqual(self.preview(rc, fmt=None).returncode, expected)

    def test_metric_patch_uses_its_own_counts_not_project(self):
        patch = self.write_metrics(append=True)
        for minimum, expected in (("50", 0), ("50.001", 1)):
            extra = {metric: {"patch": {"min": minimum}} for metric in ("branches", "functions")}
            rc, receipt = self.produce(None, extra=extra, args=("--diff", patch))
            self.assertEqual(rc, expected, receipt)
            self.assertEqual({c["actual"] for c in receipt["checks"]}, {"50.00", "100.00"})
            self.body(expected, "failure" if expected else "success", self.preview(rc))

    def test_real_component_and_flag_metrics_are_bound_to_their_scope(self):
        self.write_metrics()
        flags = {"unit": {"format": "lcov", "reports": ["unit.info"],
                          "branches": {"project": {"min": "50"}}}}
        components = {"component": {"paths": ["m.js"], "functions": {"project": {"min": "50"}}}}
        rc, receipt = self.produce(None, extra={"flags": flags, "components": components})
        self.assertEqual(rc, 0, receipt)
        self.assertEqual({(c["scope"], c["kind"]) for c in receipt["checks"]},
                         {("flag:unit", "branch_project"), ("component:component", "function_project")})
        self.body(0, "success", self.preview(rc))
        row = receipt["scopes"]["flag:unit"]["metrics"].pop("branches")
        receipt["scopes"]["component:component"]["metrics"]["branches"] = row
        self.receipt.write_text(json.dumps(receipt), encoding="utf-8")
        self.rejected(self.preview())

    def test_missing_metrics_inconclusive_even_if_line_gate_passes(self):
        self.write_metrics(branch=False, function=False)
        extra = {metric: {"project": {"min": "0"}} for metric in ("branches", "functions")}
        rc, receipt = self.produce("50", extra=extra)
        self.assertEqual(rc, 1)
        self.assertEqual([c["status"] for c in receipt["checks"]], ["pass", "inconclusive", "inconclusive"])
        self.body(1, "failure", self.preview(rc))

    def test_mutated_metric_rows_and_thresholds_never_emit_body(self):
        self.write_metrics()
        extra = {metric: {"project": {"min": "50"}} for metric in ("branches", "functions")}
        rc, receipt = self.produce("50", extra=extra)
        self.assertEqual(rc, 0)
        for metric, kind in (("branches", "branch_project"), ("functions", "function_project")):
            for changes in ({"covered": True}, {"covered": 3}, {"measured": 0},
                            {"percent": "100.00"}, {"status": "inconclusive"}):
                q = copy.deepcopy(receipt)
                q["scopes"]["total"]["metrics"][metric]["project"].update(changes)
                self.receipt.write_text(json.dumps(q), encoding="utf-8")
                self.rejected(self.preview())
            q = copy.deepcopy(receipt)
            next(c for c in q["checks"] if c["kind"] == kind)["threshold"] = "50.001"
            self.receipt.write_text(json.dumps(q), encoding="utf-8")
            self.rejected(self.preview())
            q = copy.deepcopy(receipt)
            del q["scopes"]["total"]["metrics"][metric]
            self.receipt.write_text(json.dumps(q), encoding="utf-8")
            self.rejected(self.preview())
            q = copy.deepcopy(receipt)
            q["checks"] = [c for c in q["checks"] if c["kind"] != kind]
            q["gates_configured"] -= 1
            self.receipt.write_text(json.dumps(q), encoding="utf-8")
            self.rejected(self.preview())

    def test_unknown_metric_cannot_be_relabelled_as_a_line_gate(self):
        self.write_metrics()
        extra = {"branches": {"project": {"min": "50"}}}
        rc, receipt = self.produce(None, extra=extra)
        self.assertEqual(rc, 0)
        q = copy.deepcopy(receipt)
        q["checks"][0]["kind"] = "mystery_project"
        self.receipt.write_text(json.dumps(q), encoding="utf-8")
        self.rejected(self.preview())
        q = copy.deepcopy(receipt)
        q["scopes"]["total"]["metrics"].pop("branches")
        self.receipt.write_text(json.dumps(q), encoding="utf-8")
        self.rejected(self.preview())

    def test_non_applicable_metric_requires_zero_measurement(self):
        self.report.write_text("SF:code.py\nFNF:0\nFNH:0\nDA:1,1\nDA:2,1\nend_of_record\n", encoding="utf-8")
        rc, receipt = self.produce(None, extra={"functions": {"project": {"min": "100"}}})
        self.assertEqual(rc, 0, receipt)
        self.assertEqual(receipt["checks"][0]["status"], "not_applicable")
        self.body(1, "failure", self.preview(rc))
        receipt["scopes"]["total"]["metrics"]["functions"]["project"]["measured"] = 10
        self.receipt.write_text(json.dumps(receipt), encoding="utf-8")
        self.rejected(self.preview())
