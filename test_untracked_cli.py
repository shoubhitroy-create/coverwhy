"""Real native untracked scope integration: explicit opt-in, no index mutation."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


@unittest.skipUnless(shutil.which("git"), "native Git required")
class UntrackedCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.autocrlf", "false")
        (self.repo / "tracked.py").write_bytes(b"a = 1\n")
        (self.repo / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.report = self.root / "head.info"

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args])

    def coverage(self, *files):
        text = ""
        for path, hits in files:
            text += "SF:" + path + "\n" + "".join(f"DA:{i},{hit}\n" for i, hit in enumerate(hits, 1))
            text += f"LF:{len(hits)}\nLH:{sum(bool(n) for n in hits)}\nend_of_record\n"
        self.report.write_text(text, encoding="utf-8")

    def run_cli(self, *flags, paired=False, source=True, mode="working-tree", native=True):
        program = "coverwhy.py" if paired else "coverwhy_candidate_diff.py"
        reports = [str(self.report), str(self.report)] if paired else [str(self.report)]
        cmd = [sys.executable, "-B", str(ROOT / program), *reports, "--format", "lcov", "--json"]
        if native:
            cmd += ["--git-root", str(self.repo), "--git-mode", mode]
            if mode in ("committed", "merge-base"):
                cmd += ["--git-base", "HEAD", "--git-head", "HEAD"]
        if source:
            cmd += ["--source-root", str(self.repo)]
        return subprocess.run(cmd + list(flags), capture_output=True, text=True)

    def result(self, proc, rc):
        self.assertEqual(proc.returncode, rc, proc.stderr)
        return json.loads(proc.stdout)

    def test_opt_in_native_tracked_and_untracked_known_no_index_mutation(self):
        (self.repo / "tracked.py").write_bytes(b"a = 2\n")
        (self.repo / "new.py").write_bytes(b"b = 1\n")
        (self.repo / "ignored.txt").write_text("ignored local dummy")
        self.coverage(("tracked.py", [1]), ("new.py", [1]))
        before = self.git("status", "--porcelain", "-z")
        index = (self.repo / ".git/index").read_bytes()
        for paired in (False, True):
            default = self.result(self.run_cli("--min-changed-coverage", "100", paired=paired), 1)
            self.assertTrue(default["git_patch"]["untracked_paths_omitted"])
            self.assertNotIn("git_untracked_scope", default)
            optin = self.result(self.run_cli("--include-untracked", "--min-changed-coverage", "100", paired=paired), 0)
            self.assertEqual((optin["changed_line_gate"]["covered"], optin["changed_line_gate"]["measured"]), (2, 2))
            receipt = optin["git_untracked_scope"]
            self.assertEqual((receipt["included_files"], receipt["textual_added_lines"], receipt["opaque_files"]), (1, 1, 0))
            self.assertTrue(receipt["nonignored_only"])
            self.assertFalse(receipt["atomic_snapshot"])
            self.assertFalse(optin["git_patch"]["report_provenance_verified"])
            self.assertFalse(optin["git_patch"]["untracked_paths_omitted"])
            self.assertEqual(set(row["path"] for row in optin["changed_line_evidence"]["files"]), {"tracked.py", "new.py"})
            self.assertNotIn("ignored.txt", json.dumps(optin))
        self.assertEqual(index, (self.repo / ".git/index").read_bytes())
        self.assertEqual(before, self.git("status", "--porcelain", "-z"))

    def test_untracked_missing_report_and_source_cannot_pass_zero(self):
        (self.repo / "tracked.py").write_bytes(b"a = 2\n")
        (self.repo / "new.py").write_bytes(b"b = 1\n")
        self.coverage(("tracked.py", [1]))
        report = self.result(self.run_cli("--include-untracked", "--min-changed-coverage", "0"), 1)
        self.assertEqual(report["changed_line_evidence"]["counts"]["unknown"], 1)
        self.assertIsNone(report["changed_line_evidence"]["coverage_percent"])
        self.coverage(("tracked.py", [1]), ("new.py", [1]))
        report = self.result(self.run_cli("--include-untracked", "--min-changed-coverage", "0", source=False), 1)
        self.assertIsNone(report["changed_line_evidence"]["coverage_percent"])

    def test_binary_opaque_and_explicit_filter(self):
        (self.repo / "new.py").write_bytes(b"b = 1\n")
        (self.repo / "binary.bin").write_bytes(b"\0\xff")
        self.coverage(("new.py", [1]))
        report = self.result(self.run_cli("--include-untracked", "--min-changed-coverage", "0"), 1)
        self.assertEqual(report["changed_line_evidence"]["counts"]["opaque_files"], 1)
        self.assertEqual(report["git_untracked_scope"]["opaque_files"], 1)
        report = self.result(self.run_cli("--include-untracked", "--diff-exclude", "binary.bin",
                                         "--min-changed-coverage", "100"), 0)
        self.assertEqual(report["git_untracked_scope"]["included_files"], 2)
        self.assertEqual(report["diff_scope"]["selected"]["entries"], 1)
        self.assertEqual(report["diff_scope"]["excluded_by_exclude"]["entries"], 1)

    def test_private_and_index_path_collision_are_rejected(self):
        self.coverage(("tracked.py", [1]))
        secret = self.repo / ".env"
        secret.write_text("dummy private fixture")
        proc = self.run_cli("--include-untracked", "--min-changed-coverage", "0")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, "")
        self.assertNotIn("dummy private fixture", proc.stderr)
        secret.unlink()
        self.git("rm", "--cached", "tracked.py")
        index = (self.repo / ".git/index").read_bytes()
        self.assertEqual(self.run_cli("--include-untracked", "--min-changed-coverage", "0").returncode, 2)
        report = self.result(self.run_cli("--include-untracked", "--min-changed-coverage", "100", mode="unstaged"), 0)
        self.assertEqual(report["git_untracked_scope"]["included_files"], 1)
        self.assertEqual(index, (self.repo / ".git/index").read_bytes())

    def test_invalid_optin_modes_and_explicit_saved_patch(self):
        self.coverage(("tracked.py", [1]))
        for mode in ("staged", "committed", "merge-base"):
            self.assertEqual(self.run_cli("--include-untracked", mode=mode).returncode, 2)
        patch = self.root / "empty.patch"
        patch.write_text("")
        self.assertEqual(self.run_cli("--include-untracked", "--diff", str(patch), native=False).returncode, 2)
        self.assertEqual(self.run_cli("--include-untracked", "--allow-no-applicable", "--min-changed-coverage", "0").returncode, 2)

    def test_single_report_untracked_branch_gate_verifies_candidate_scope(self):
        (self.repo / "new.py").write_bytes(b"x = 1\n")
        self.report.write_text("SF:new.py\nDA:1,1\nBRDA:1,0,0,1\nBRDA:1,0,1,1\nLF:1\nLH:1\nBRF:2\nBRH:2\nend_of_record\n")
        default = self.result(self.run_cli("--min-changed-branch-coverage", "100"), 1)
        self.assertFalse(default["changed_branch_gate"]["complete"])
        report = self.result(self.run_cli("--include-untracked", "--min-changed-branch-coverage", "100"), 0)
        self.assertEqual((report["changed_branch_gate"]["covered"], report["changed_branch_gate"]["measured"]), (2, 2))
        self.assertFalse(report["git_untracked_scope"]["atomic_snapshot"])
        self.assertFalse(report["git_patch"]["report_provenance_verified"])

    def test_candidate_annotation_and_markdown_know_untracked_scope(self):
        (self.repo / "new.py").write_bytes(b"b = 1\n")
        self.coverage(("new.py", [0]))
        md = self.root / "review.md"
        annotation = self.root / "review.txt"
        report = self.result(self.run_cli("--include-untracked", "--min-changed-coverage", "100",
                                         "--markdown-file", str(md), "--annotations-file", str(annotation)), 1)
        self.assertIn("Explicit nonignored untracked scope: 1 files", md.read_text())
        self.assertIn("not an atomic worktree snapshot", md.read_text())
        self.assertIn("::warning file=new.py,line=1", annotation.read_text())
        self.assertNotIn("b = 1", annotation.read_text())
        self.assertFalse(report["git_patch"]["report_provenance_verified"])
