"""Exact installed-style CLI controls for additive Java, branch, and shard routes."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
JAVA = ROOT / "examples/java-line-adapters"
BRANCH = ROOT / "examples/branch-line-adapters"


class SecondWaveCLI(unittest.TestCase):
    def run_java(self, fmt, *extra, source=True, mapping=True, as_json=True):
        cmd = [sys.executable, str(ROOT / "coverwhy.py"), str(JAVA / f"base/{fmt}.xml"),
               str(JAVA / f"head/{fmt}.xml"), "--format", fmt, "--diff", str(JAVA / "patch.diff")]
        if as_json:
            cmd.append("--json")
        if source:
            cmd += ["--source-root", str(JAVA / "candidate")]
        if mapping:
            cmd += ["--project-prefix", "src"] if fmt == "jacoco" else ["--head-report-root", "/tmp/diffcover-java-audit/repo"]
        return subprocess.run(cmd + list(extra), capture_output=True, text=True)

    def test_java_line_projection_identity_wording(self):
        from coverwhy import explain_delta
        for fmt in ("jacoco", "clover"):
            with self.subTest(fmt=fmt):
                text = explain_delta({"format": fmt, "unit": "lines", "before": (2, 4), "after": (2, 4)})
                self.assertIn("Line identity", text)
                self.assertNotIn("Statement identity", text)

    def test_native_java_exact_independent_gates(self):
        for fmt in ("jacoco", "clover"):
            for line, branch, rc in (("50", "50", 0), ("50.00000000000001", "50", 1), ("50", "50.00000000000001", 1)):
                with self.subTest(fmt=fmt, line=line, branch=branch):
                    proc = self.run_java(fmt, "--min-changed-coverage", line, "--min-changed-branch-coverage", branch)
                    self.assertEqual(proc.returncode, rc, proc.stderr)
                    data = json.loads(proc.stdout)
                    lg, bg = data["changed_line_gate"], data["changed_branch_gate"]
                    self.assertEqual((lg["covered"], lg["measured"]), (2, 4))
                    self.assertEqual((bg["covered"], bg["measured"]), (1, 2))
                    self.assertEqual(lg["status"], "pass" if line == "50" else "fail")
                    self.assertEqual(bg["status"], "pass" if branch == "50" else "fail")
                    self.assertNotEqual(data["coverage_metric"], data["changed_branch_evidence"]["metric"])

    def test_source_unverified_fails_zero_both_metrics(self):
        for fmt in ("jacoco", "clover"):
            proc = self.run_java(fmt, "--min-changed-coverage", "0", "--min-changed-branch-coverage", "0", source=False)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertIsNone(data["changed_line_evidence"]["coverage_percent"])
            self.assertIsNone(data["changed_branch_evidence"]["coverage_percent"])
            self.assertFalse(data["changed_branch_gate"]["complete"])

    def test_advisory_and_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "report.html"
            proc = self.run_java("clover", "--changed-branches", "--html", str(target), as_json=False)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("Line metric:", proc.stdout)
            self.assertIn("Changed branch outcomes", proc.stdout)
            self.assertNotIn("Changed-branch gate:", proc.stdout)
            self.assertIn("Clove", target.read_text(encoding="utf-8"))
            self.assertIn("Changed branch outcomes", target.read_text(encoding="utf-8"))

    def test_java_mapping_required_and_invalid_branch_options(self):
        proc = self.run_java("jacoco", "--min-changed-coverage", "0", mapping=False)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("project prefix", proc.stderr)
        proc = self.run_java("clover", "--project-prefix", "src")
        self.assertEqual(proc.returncode, 2)
        proc = subprocess.run([sys.executable, str(ROOT / "coverwhy.py"), "a", "b", "--format", "go",
                               "--diff", "patch", "--min-changed-branch-coverage", "0"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("changed branch outcomes require", proc.stderr)

    def test_native_lcov_branch_is_not_line_gate(self):
        self._native_branch_check("lcov", "info")
        self._native_branch_check("cobertura", "xml")

    def _native_branch_check(self, fmt, ext):
        cmd = [sys.executable, str(ROOT / "coverwhy.py"),
               str(BRANCH / f"base.{ext}"), str(BRANCH / f"head.{ext}"),
               "--format", fmt, "--diff", str(BRANCH / "patch.diff"), "--source-root", str(BRANCH),
               "--min-changed-branch-coverage", "50.000000000000001", "--json"]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual((data["changed_branch_gate"]["covered"], data["changed_branch_gate"]["measured"]), (1, 2))

    def test_merge_cli_attestation_scope_exact_threshold(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = root / "one.info", root / "two.info"
            def report(hits):
                return "SF:app.py\n" + "".join(f"DA:{i},{h}\n" for i,h in enumerate(hits, 1)) + f"LF:{len(hits)}\nLH:{sum(bool(h) for h in hits)}\nend_of_record\n"
            a.write_text(report([1, 0, 0]))
            b.write_text(report([0, 1, 0]))
            cmd = [sys.executable, "-B", str(ROOT / "coverwhy_multi_report.py"), str(a), str(b), "--format", "lcov", "--json"]
            for flags, expected in (([], 1), (["--same-revision-and-config", "--min-coverage", "66.6666666666666"], 0),
                                    (["--same-revision-and-config", "--min-coverage", "66.6666666666667"], 1)):
                proc = subprocess.run(cmd + flags, capture_output=True, text=True)
                self.assertEqual(proc.returncode, expected, proc.stderr)
                data = json.loads(proc.stdout)
                self.assertEqual(data["observed_covered_lower_bound"], 2)
                self.assertEqual(data["exact_measured"], 3 if flags else None)
                self.assertIsNone(data["branch_counts"])
            b.write_text(report([1, 1]))
            proc = subprocess.run(cmd + ["--same-revision-and-config", "--min-coverage", "0"], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 1)
            data = json.loads(proc.stdout)
            self.assertIsNone(data["coverage_percent"])
            self.assertFalse(data["gate"]["complete"])
            before = a.read_bytes()
            bad = subprocess.run(cmd + ["--report-root", "only-one"], capture_output=True, text=True)
            self.assertEqual(bad.returncode, 2)
            self.assertEqual(a.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
