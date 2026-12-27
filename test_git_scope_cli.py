"""Real local Git patch selection and exact coverage gate integration."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


@unittest.skipUnless(shutil.which("git"), "native Git is required")
class GitScopeCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.write("one.py", "a = 1\n")
        self.write("two.py", "b = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.write("one.py", "a = 2\n")
        self.write("two.py", "b = 2\n")
        self.git("add", ".")
        self.git("commit", "-qm", "head")
        self.head = self.git("rev-parse", "HEAD").strip()
        self.report = self.root / "report.info"
        self.report.write_text("SF:one.py\nDA:1,1\nBRDA:1,0,0,1\nBRDA:1,0,1,1\nLF:1\nLH:1\nBRF:2\nBRH:2\nend_of_record\n"
                               "SF:two.py\nDA:1,0\nBRDA:1,0,0,0\nBRDA:1,0,1,0\nLF:1\nLH:0\nBRF:2\nBRH:0\nend_of_record\n")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True)

    def write(self, name, data):
        (self.repo / name).write_bytes(data.encode())

    def run_cli(self, *flags, native=True, mode="committed", base=None, head=None, fmt="lcov", report=None, as_json=True):
        report = report or self.report
        cmd = [sys.executable, "-B", str(ROOT / "coverwhy.py"), str(report), str(report), "--format", fmt,
               "--source-root", str(self.repo)]
        if as_json:
            cmd += ["--json"]
        if native:
            cmd += ["--git-root", str(self.repo), "--git-mode", mode]
            if mode in ("committed", "merge-base"):
                cmd += ["--git-base", base or self.base, "--git-head", head or self.head]
            elif base is not None:
                cmd += ["--git-base", base]
        return subprocess.run(cmd + list(flags), capture_output=True, text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))

    def result(self, proc, rc):
        self.assertEqual(proc.returncode, rc, proc.stderr)
        return json.loads(proc.stdout)

    def test_complete_and_selected_exact_scope(self):
        before = self.git("status", "--porcelain")
        full = self.result(self.run_cli("--min-changed-coverage", "100", "--min-changed-branch-coverage", "100"), 1)
        self.assertEqual(full["changed_line_gate"]["measured"], 2)
        self.assertEqual(full["changed_branch_gate"]["measured"], 4)
        selected = self.result(self.run_cli("--diff-include", "*.py", "--diff-exclude", "two.py",
                                       "--min-changed-coverage", "100", "--min-changed-branch-coverage", "100"), 0)
        self.assertEqual(selected["diff_scope"]["selected"]["entries"], 1)
        self.assertEqual(selected["diff_scope"]["excluded_by_exclude"]["entries"], 1)
        self.assertEqual(selected["changed_line_gate"]["covered"], 1)
        self.assertEqual(selected["changed_branch_gate"]["covered"], 2)
        self.assertFalse(selected["git_patch"]["report_provenance_verified"])
        self.assertEqual(selected["git_patch"]["head_commit"], self.head)
        self.assertEqual(self.git("status", "--porcelain"), before)

    def test_saved_patch_scope_and_missing_candidate(self):
        patch = self.root / "change.diff"
        patch.write_bytes(subprocess.check_output(["git", "-C", str(self.repo), "diff", self.base, self.head]))
        report = self.root / "incomplete.info"
        report.write_text("SF:one.py\nDA:1,1\nLF:1\nLH:1\nend_of_record\n")
        result = self.result(self.run_cli("--diff", str(patch), "--diff-include", "two.py",
                                      "--min-changed-coverage", "0", native=False, report=report), 1)
        self.assertEqual(result["changed_line_evidence"]["counts"]["unknown"], 1)
        self.assertIsNone(result["changed_line_evidence"]["coverage_percent"])
        self.assertNotIn("git_patch", result)

    def test_mutable_untracked_gate_fails_both(self):
        self.write("one.py", "a = 3\n")
        self.write("untracked.py", "c = 1\n")
        report = self.result(self.run_cli("--min-changed-coverage", "0", "--min-changed-branch-coverage", "0",
                                        mode="working-tree"), 1)
        self.assertTrue(report["git_patch"]["untracked_paths_omitted"])
        self.assertEqual(report["changed_line_gate"]["status"], "fail")
        self.assertEqual(report["changed_branch_gate"]["status"], "fail")
        self.assertIsNone(report["changed_line_evidence"]["coverage_percent"])
        self.assertIsNone(report["changed_branch_evidence"]["coverage_percent"])

    def test_immutable_no_applicable_policy(self):
        self.git("rm", "two.py")
        self.git("commit", "-qm", "delete")
        head = self.git("rev-parse", "HEAD").strip()
        args = ("--min-changed-coverage", "100")
        default = self.result(self.run_cli(*args, base=self.head, head=head), 1)
        self.assertEqual(default["changed_line_gate"]["status"], "fail")
        waived = self.result(self.run_cli(*args, "--allow-no-applicable", base=self.head, head=head), 0)
        self.assertEqual(waived["changed_line_gate"]["status"], "not_applicable")
        self.assertFalse(waived["changed_line_gate"]["complete"])
        self.assertIsNone(waived["changed_line_evidence"]["coverage_percent"])
        filtered = self.result(self.run_cli(*args, "--allow-no-applicable", "--diff-include", "nonexistent/*",
                                           base=self.head, head=head), 1)
        self.assertFalse(filtered["no_applicable_decision"]["allowed"])
        self.result(self.run_cli(*args, "--allow-no-applicable", "--min-coverage", "100",
                                 base=self.head, head=head), 1)

    def test_invalid_combinations_and_html(self):
        for flags, native in ((("--diff", "x"), True), (("--git-mode", "staged"), False),
                              (("--diff-include", "../*"), True), (("--exclude", "*.py"), True),
                              (("--allow-no-applicable",), True)):
            with self.subTest(flags=flags):
                self.assertEqual(self.run_cli(*flags, native=native).returncode, 2)
        out = self.root / "review.html"
        proc = self.run_cli("--html", str(out), "--diff-include", "one.py")
        self.result(proc, 0)
        self.assertIn("report-to-commit provenance unverified", out.read_text())
        self.assertEqual(self.run_cli("--html", str(self.repo / "report.html")).returncode, 2)
        self.assertFalse((self.repo / "report.html").exists())

    def test_python_existing_and_native_scope(self):
        report = self.root / "coverage.json"
        report.write_text(json.dumps({"meta": {"version": "7.8.0", "branch_coverage": False},
                                      "files": {"one.py": {"executed_lines": [1], "missing_lines": [], "excluded_lines": []},
                                                "two.py": {"executed_lines": [], "missing_lines": [1], "excluded_lines": []}}}))
        result = self.result(self.run_cli("--min-changed-coverage", "100", "--diff-include", "one.py",
                                        fmt="coverage-py", report=report), 0)
        self.assertEqual(result["changed_line_gate"]["measured"], 1)
        self.assertEqual(result["diff_scope"]["selected"]["entries"], 1)
