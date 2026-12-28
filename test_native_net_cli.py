"""Diverged real Git branches and coherent merge-base mutable review scopes."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from coverwhy_git_diff import acquire_git_diff, GitDiffError
from pydiff import parse_git_diff

ROOT = Path(__file__).resolve().parent


@unittest.skipUnless(shutil.which("git"), "native Git required")
class NativeNetCLI(unittest.TestCase):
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
        (self.repo / "app.py").write_bytes(b"a = 1\nb = 1\nc = 1\n")
        (self.repo / "base_only.py").write_bytes(b"other = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "common")
        self.common = self.rev("HEAD")
        self.git("checkout", "-qb", "upstream")
        (self.repo / "base_only.py").write_bytes(b"other = 2\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base-side change")
        self.upstream = self.rev("HEAD")
        self.git("checkout", "-qb", "candidate", self.common)
        (self.repo / "app.py").write_bytes(b"a = 2\nb = 1\nc = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "candidate committed")
        self.head = self.rev("HEAD")
        (self.repo / "app.py").write_bytes(b"a = 2\nb = 2\nc = 1\n")
        self.git("add", "app.py")
        self.index_source = self.root / "index-source"
        self.index_source.mkdir()
        (self.index_source / "app.py").write_bytes(self.git("show", ":app.py"))
        (self.repo / "app.py").write_bytes(b"a = 2\nb = 2\nc = 2\n")
        self.report = self.root / "candidate.info"
        self.report.write_text("SF:app.py\nDA:1,1\nDA:2,1\nDA:3,0\nLF:3\nLH:2\nend_of_record\n")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args])

    def rev(self, ref):
        return self.git("rev-parse", ref).decode().strip()

    def run_cli(self, mode, *flags, source=None, paired=False, base=True):
        program = "coverwhy.py" if paired else "coverwhy_candidate_diff.py"
        reports = [str(self.report), str(self.report)] if paired else [str(self.report)]
        command = [sys.executable, "-B", str(ROOT / program), *reports,
                   "--format", "lcov", "--json", "--git-root", str(self.repo), "--git-mode", mode]
        if base:
            command += ["--git-base", "upstream"]
        if source is not None:
            command += ["--source-root", str(source)]
        return subprocess.run(command + list(flags), capture_output=True, text=True)

    def result(self, proc, expected):
        self.assertEqual(proc.returncode, expected, proc.stderr)
        return json.loads(proc.stdout)

    def changed(self, text):
        return {entry.new_path: [nr for hunk in entry.hunks for nr, _ in hunk.added_lines]
                for entry in parse_git_diff(text)}

    def test_existing_base_tip_modes_and_new_ancestor_net_modes(self):
        for mode, direct, expected in (
            ("staged", ["--cached", self.upstream], {"app.py": [1, 2], "base_only.py": [1]}),
            ("working-tree", [self.upstream], {"app.py": [1, 2, 3], "base_only.py": [1]}),
            ("merge-base-staged", ["--cached", self.common], {"app.py": [1, 2]}),
            ("merge-base-working-tree", [self.common], {"app.py": [1, 2, 3]}),
        ):
            with self.subTest(mode=mode):
                patch = acquire_git_diff(self.repo, mode=mode, base="upstream")
                actual = self.git("diff", "--no-renames", *direct, "--").decode()
                self.assertEqual(self.changed(patch.text), self.changed(actual))
                self.assertEqual(self.changed(patch.text), expected)
                self.assertIsNone(patch.head_commit)
                self.assertFalse(patch.report_provenance_verified)
                self.assertEqual(patch.requested_base_commit, self.upstream)
                self.assertEqual(patch.comparison_head_commit, self.head if mode.startswith("merge-base") else None)

    def test_candidate_and_paired_coherent_exact_gate(self):
        status_before = self.git("status", "--porcelain", "-z")
        index_before = (self.repo / ".git/index").read_bytes()
        for paired in (False, True):
            staged = self.result(self.run_cli("merge-base-staged", "--min-changed-coverage", "100",
                                               source=self.index_source, paired=paired), 0)
            self.assertEqual((staged["changed_line_gate"]["covered"], staged["changed_line_gate"]["measured"]), (2, 2))
            actual = self.result(self.run_cli("merge-base-working-tree", "--min-changed-coverage", "66.6666666666666667",
                                               source=self.repo, paired=paired), 1)
            self.assertEqual((actual["changed_line_gate"]["covered"], actual["changed_line_gate"]["measured"]), (2, 3))
            receipt = actual["git_patch"]
            self.assertEqual(receipt["base_commit"], self.common)
            self.assertEqual(receipt["requested_base_commit"], self.upstream)
            self.assertEqual(receipt["comparison_head_commit"], self.head)
            self.assertIsNone(receipt["head_commit"])
            self.assertFalse(receipt["report_provenance_verified"])
            self.assertFalse(actual["diff_scope"]["scope_narrowed"])
        self.assertEqual(index_before, (self.repo / ".git/index").read_bytes())
        self.assertEqual(status_before, self.git("status", "--porcelain", "-z"))

    def test_untracked_opt_in_preserves_merge_base_and_scope(self):
        (self.repo / "new.py").write_bytes(b"d = 1\n")
        self.report.write_text(self.report.read_text() + "SF:new.py\nDA:1,1\nLF:1\nLH:1\nend_of_record\n")
        default = self.result(self.run_cli("merge-base-working-tree", "--min-changed-coverage", "0", source=self.repo), 1)
        self.assertTrue(default["git_patch"]["untracked_paths_omitted"])
        actual = self.result(self.run_cli("merge-base-working-tree", "--include-untracked", "--min-changed-coverage", "75",
                                           source=self.repo), 0)
        self.assertEqual((actual["changed_line_gate"]["covered"], actual["changed_line_gate"]["measured"]), (3, 4))
        self.assertEqual(actual["git_patch"]["comparison_head_commit"], self.head)
        self.assertEqual(actual["git_untracked_scope"]["included_files"], 1)
        self.assertFalse(actual["git_untracked_scope"]["atomic_snapshot"])
        actual = self.result(self.run_cli("merge-base-working-tree", "--include-untracked", "--diff-exclude", "new.py",
                                           "--min-changed-coverage", "66", source=self.repo), 0)
        self.assertEqual(actual["changed_line_gate"]["measured"], 3)
        self.assertEqual(actual["diff_scope"]["excluded_by_exclude"]["entries"], 1)

    def test_source_hidden_index_and_invalid_refs_fail_closed(self):
        # An index gate must not silently treat a newer worktree as the index.
        # The stored context includes the unstaged line, so mismatching source
        # is rejected instead of reporting a positive certification.
        self.assertNotEqual(self.run_cli("merge-base-staged", "--min-changed-coverage", "100",
                                         source=self.repo).returncode, 0)
        self.assertEqual(self.run_cli("merge-base-staged", base=False, source=self.index_source).returncode, 2)
        self.assertEqual(self.run_cli("merge-base-working-tree", "--git-head", "HEAD", source=self.repo).returncode, 2)
        self.assertEqual(self.run_cli("merge-base-working-tree", "--git-base", "HEAD~1", source=self.repo, base=False).returncode, 2)
        self.assertEqual(self.run_cli("merge-base-staged", "--include-untracked", source=self.index_source).returncode, 2)
        self.assertEqual(self.run_cli("merge-base-working-tree", "--allow-no-applicable", "--min-changed-coverage", "0",
                                      source=self.repo).returncode, 2)
        for mark, clear in (("--assume-unchanged", "--no-assume-unchanged"), ("--skip-worktree", "--no-skip-worktree")):
            self.git("update-index", mark, "app.py")
            self.assertEqual(self.run_cli("merge-base-working-tree", "--min-changed-coverage", "0", source=self.repo).returncode, 2)
            self.git("update-index", clear, "app.py")

    def test_no_mutable_success_when_comparison_head_moves(self):
        import coverwhy_git_diff
        original = coverwhy_git_diff._reference
        calls = 0
        def changing(git, name):
            nonlocal calls
            value = original(git, name)
            if name == "HEAD":
                calls += 1
                if calls == 2:
                    return self.common
            return value
        with patch.object(coverwhy_git_diff, "_reference", side_effect=changing), self.assertRaisesRegex(GitDiffError, "HEAD changed"):
            acquire_git_diff(self.repo, mode="merge-base-working-tree", base="upstream")
