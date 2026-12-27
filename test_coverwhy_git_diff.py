"""Native local Git acquisition, no network or repository mutations by the API."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import tempfile
import unittest
from unittest.mock import patch

from coverwhy_git_diff import GitDiffError, _Git, acquire_git_diff
from pydiff import parse_git_diff


@unittest.skipUnless(shutil.which("git"), "requires local Git")
class Acquisition(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        (self.repo / "main.py").write_text("a = 1\nb = 1\n", encoding="utf-8")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.git("tag", "base-tag")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True,
                              capture_output=True, text=True, timeout=15).stdout

    def test_committed_scope_exact_and_immutable(self):
        (self.repo / "main.py").write_text("a = 2\nb = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "head")
        head = self.git("rev-parse", "HEAD").strip()
        (self.repo / "main.py").write_text("a = 999\nb = 1\n")
        before = self.git("status", "--porcelain")
        index = (self.repo / ".git/index").read_bytes()
        result = acquire_git_diff(self.repo, mode="committed", base="base-tag", head="HEAD")
        self.assertEqual((result.base_commit, result.head_commit), (self.base, head))
        self.assertIn("+a = 2", result.text)
        self.assertNotIn("+a = 999", result.text)
        self.assertEqual(result.sha256, hashlib.sha256(result.text.encode()).hexdigest())
        self.assertFalse(result.report_provenance_verified)
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual((self.repo / ".git/index").read_bytes(), index)
        self.assertEqual(len(parse_git_diff(result.text)), 1)

    def test_explicit_staged_unstaged_and_working_tree(self):
        (self.repo / "main.py").write_text("a = 2\nb = 1\n")
        self.git("add", "main.py")
        (self.repo / "main.py").write_text("a = 2\nb = 3\n")
        (self.repo / "untracked.py").write_text("untracked\n")
        before = self.git("status", "--porcelain")
        index = (self.repo / ".git/index").read_bytes()
        staged = acquire_git_diff(self.repo, mode="staged")
        worktree = acquire_git_diff(self.repo, mode="working-tree")
        unstaged = acquire_git_diff(self.repo, mode="unstaged")
        self.assertIn("+a = 2", staged.text)
        self.assertNotIn("+b = 3", staged.text)
        self.assertIn("+b = 3", unstaged.text)
        self.assertNotIn("+a = 2", unstaged.text)
        self.assertIn("+a = 2", worktree.text)
        self.assertIn("+b = 3", worktree.text)
        self.assertTrue(worktree.untracked_paths_omitted)
        self.assertTrue(unstaged.untracked_paths_omitted)
        self.assertNotIn("untracked.py", worktree.text)
        self.assertEqual((staged.base_commit, staged.head_commit), (self.base, None))
        self.assertEqual((unstaged.base_commit, unstaged.head_commit), (None, None))
        self.assertEqual(self.git("status", "--porcelain"), before)
        self.assertEqual((self.repo / ".git/index").read_bytes(), index)

    def test_merge_base_not_direct_base(self):
        self.git("branch", "other")
        (self.repo / "main.py").write_text("a = 2\nb = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "candidate")
        self.git("branch", "candidate")
        self.git("checkout", "-q", "other")
        (self.repo / "main.py").write_text("a = 1\nb = 7\n")
        self.git("add", ".")
        self.git("commit", "-qm", "other")
        other = self.git("rev-parse", "HEAD").strip()
        result = acquire_git_diff(self.repo, mode="merge-base", base="other", head="candidate")
        self.assertEqual(result.base_commit, self.base)
        self.assertEqual(result.requested_base_commit, other)
        self.assertIn("+a = 2", result.text)
        self.assertNotIn("-b = 7", result.text)

    def test_copy_and_rename_are_full_destination_additions(self):
        self.git("mv", "main.py", "moved.py")
        (self.repo / "copy.py").write_text((self.repo / "moved.py").read_text())
        self.git("add", ".")
        self.git("commit", "-qm", "move and copy")
        diff = acquire_git_diff(self.repo, mode="committed", base=self.base, head="HEAD")
        statuses = {f.new_path or f.old_path: f.status for f in parse_git_diff(diff.text)}
        self.assertEqual(statuses, {"copy.py": "added", "main.py": "deleted", "moved.py": "added"})
        for entry in parse_git_diff(diff.text):
            if entry.status == "added":
                self.assertEqual(sum(len(h.added_lines) for h in entry.hunks), 2)

    def test_invalid_roots_and_reference_syntax(self):
        nested = self.repo / "nested"
        nested.mkdir()
        for root in (nested, Path(self.tmp.name), self.repo / "missing"):
            with self.subTest(root=root), self.assertRaises(GitDiffError):
                acquire_git_diff(root, mode="committed", base="HEAD", head="HEAD")
        for ref in ("--output=somewhere", "HEAD~1", "HEAD:main.py", "@{0}", "HEAD..HEAD", "HEAD^", "", "missing-ref", "../main"):
            with self.subTest(ref=ref), self.assertRaises(GitDiffError):
                acquire_git_diff(self.repo, mode="committed", base=ref, head="HEAD")
        for kw in (dict(mode="unstaged", base="HEAD"), dict(mode="staged", head="HEAD"),
                   dict(mode="committed", head="HEAD"), dict(mode="working-tree", base="")):
            with self.subTest(kw=kw), self.assertRaises(GitDiffError):
                acquire_git_diff(self.repo, **kw)

    def test_injected_git_environment_ignored(self):
        with patch.dict(os.environ, {"GIT_DIR": str(Path(self.tmp.name) / "missing.git"),
                                     "GIT_WORK_TREE": str(Path(self.tmp.name)),
                                     "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "diff.external",
                                     "GIT_CONFIG_VALUE_0": "not-real"}):
            result = acquire_git_diff(self.repo, mode="committed", base="HEAD", head="HEAD")
        self.assertEqual(result.text, "")

    def test_configured_external_diff_and_textconv_not_executed(self):
        self.git("config", "diff.external", "nonexistent-coverwhy-helper")
        self.git("config", "diff.fake.textconv", "nonexistent-coverwhy-helper")
        (self.repo / ".gitattributes").write_text("*.py diff=fake\n")
        (self.repo / "main.py").write_text("a = 4\nb = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "head")
        result = acquire_git_diff(self.repo, mode="committed", base=self.base, head="HEAD")
        self.assertIn("+a = 4", result.text)

    def test_worktree_filters_refused_without_running(self):
        self.git("config", "filter.fake.clean", "nonexistent-coverwhy-helper")
        for mode in ("working-tree", "unstaged"):
            with self.subTest(mode=mode), self.assertRaisesRegex(GitDiffError, "filter"):
                acquire_git_diff(self.repo, mode=mode)
        self.assertEqual(acquire_git_diff(self.repo, mode="committed", base="HEAD", head="HEAD").text, "")

    def test_mutable_scope_refuses_hidden_tracked_modifications(self):
        other = self.repo / "other.py"
        other.write_text("x=1\n")
        self.git("add", "other.py")
        self.git("commit", "-qm", "other file")
        for flag in ("assume-unchanged", "skip-worktree"):
            with self.subTest(flag=flag):
                self.git("update-index", "--" + flag, "main.py")
                (self.repo / "main.py").write_text("a = 999\nb = 1\n")
                other.write_text("x=2\n")
                # Native diff omits main.py; refuse to present this as a
                # complete mutable patch even though another file is visible.
                self.assertNotIn("999", self.git("diff", "HEAD"))
                for mode in ("working-tree", "unstaged"):
                    with self.assertRaisesRegex(GitDiffError, "assume-unchanged or skip-worktree"):
                        acquire_git_diff(self.repo, mode=mode)
                self.assertEqual(acquire_git_diff(self.repo, mode="staged").text, "")
                self.assertEqual(acquire_git_diff(self.repo, mode="committed", base="HEAD", head="HEAD").text, "")
                self.git("update-index", "--no-" + flag, "main.py")
                (self.repo / "main.py").write_text("a = 1\nb = 1\n")
        self.assertIn("+x=2", acquire_git_diff(self.repo, mode="working-tree").text)

    def test_patch_limit_and_deadline_reject_without_partial_success(self):
        (self.repo / "main.py").write_text("A" * 6000)
        with patch("coverwhy_git_diff.MAX_PATCH_BYTES", 1024):
            with self.assertRaisesRegex(GitDiffError, "output limit"):
                acquire_git_diff(self.repo, mode="working-tree")
        with patch("coverwhy_git_diff.MAX_SECONDS", 0):
            with self.assertRaisesRegex(GitDiffError, "time limit"):
                acquire_git_diff(self.repo, mode="committed", base="HEAD", head="HEAD")

    def test_partial_clone_config_refused_offline(self):
        self.git("config", "remote.origin.promisor", "true")
        self.git("config", "remote.origin.url", "https://invalid.invalid/repo")
        with self.assertRaisesRegex(GitDiffError, "Partial/promisor"):
            acquire_git_diff(self.repo, mode="committed", base="HEAD", head="HEAD")

    def test_unmerged_index_refused(self):
        self.git("branch", "other")
        (self.repo / "main.py").write_text("a = 2\nb = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "first")
        self.git("branch", "first")
        self.git("checkout", "-q", "other")
        (self.repo / "main.py").write_text("a = 9\nb = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "other")
        failed = subprocess.run(["git", "merge", "--no-edit", "first"], cwd=self.repo,
                                capture_output=True, text=True, timeout=15)
        self.assertNotEqual(failed.returncode, 0)
        for mode in ("working-tree", "staged", "unstaged"):
            with self.subTest(mode=mode), self.assertRaisesRegex(GitDiffError, "unmerged"):
                acquire_git_diff(self.repo, mode=mode)

    def test_noncanonical_config_does_not_change_patch_prefixes(self):
        self.git("config", "diff.noprefix", "true")
        self.git("config", "diff.mnemonicPrefix", "true")
        self.git("config", "diff.suppressBlankEmpty", "true")
        (self.repo / "main.py").write_text("a = 2\nb = 1\n")
        result = acquire_git_diff(self.repo, mode="working-tree")
        self.assertIn("diff --git a/main.py b/main.py", result.text)
        self.assertEqual(parse_git_diff(result.text)[0].new_path, "main.py")

    def test_active_subprocess_deadline(self):
        # Self-authored subprocess fixture proves that a running process rather
        # than merely a preflight deadline is actually terminated.
        start = time.monotonic()
        runner = _Git(self.repo, start + 0.2)
        runner.command = [sys.executable]
        with self.assertRaisesRegex(GitDiffError, "time limit"):
            runner.run("-c", "import time; time.sleep(10)")
        self.assertLess(time.monotonic() - start, 3.0)

    def test_ambiguous_short_ref_refused(self):
        self.git("branch", "duplicate")
        self.git("tag", "duplicate")
        with self.assertRaises(GitDiffError):
            acquire_git_diff(self.repo, mode="committed", base="duplicate", head="HEAD")


if __name__ == "__main__":
    unittest.main()
