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
        # All ordinary fixtures intentionally use the repo's explicit policy,
        # irrespective of Git for Windows system or developer global settings.
        self.git("config", "core.autocrlf", "false")
        (self.repo / "main.py").write_bytes(b"a = 1\nb = 1\n")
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

    def test_builtin_ambient_autocrlf_matches_native_diff_without_global_drivers(self):
        home = Path(self.tmp.name) / "eol-home"
        home.mkdir()
        # Use a temporary HOME rather than touching the developer's .gitconfig.
        # The global filter is deliberately missing: only native eol settings
        # may cross the isolated Git command boundary.
        (home / ".gitconfig").write_text(
            "[core]\n    autocrlf = true\n    eol = crlf\n"
            "[filter \"missing-coverwhy-global\"]\n    clean = nonexistent-coverwhy-helper\n",
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home),
                                     "XDG_CONFIG_HOME": str(home)}):
            for name in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM"):
                os.environ.pop(name, None)
            # Neutralize ambient text/eol attributes so this phase really
            # exercises core.autocrlf, not a host-specific path policy.
            attributes = self.repo / ".git/info/attributes"
            attributes.write_text("main.py !text !eol\n", encoding="utf-8")
            self.git("config", "--unset", "core.autocrlf")
            path = self.repo / "main.py"
            # Seed the index with literal LF, independent of any version-
            # specific automatic normalization during staging.
            path.write_bytes(b"a = 2\nb = 1\n")
            self.git("add", "main.py")
            index_bytes = subprocess.check_output(
                ["git", "show", ":main.py"], cwd=self.repo, timeout=15)
            self.assertEqual(index_bytes, b"a = 2\nb = 1\n")
            path.write_bytes(b"a = 2\r\nb = 3\r\n")
            native = self.git("diff")
            self.assertNotIn("+a = 2", native)
            self.assertIn("+b = 3", native)
            # Arbitrary GIT_* config override must not change the approved
            # standard settings or sneak executable drivers into acquisition.
            with patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(home / "not-the-config")}):
                captured = acquire_git_diff(self.repo, mode="unstaged").text
            self.assertIn("+b = 3", captured)
            self.assertNotIn("+a = 2", captured)
            self.git("config", "core.autocrlf", "false")
            # An explicit per-path policy disables conversion even when
            # the installed Git has default text/line-ending attributes.
            attributes.write_text("main.py -text !eol\n", encoding="utf-8")
            index_bytes = subprocess.check_output(
                ["git", "show", ":main.py"], cwd=self.repo, timeout=15)
            self.assertEqual(index_bytes, b"a = 2\nb = 1\n")
            native_raw = subprocess.check_output(
                ["git", "diff", "--no-color"], cwd=self.repo, timeout=15)
            unnormalized = acquire_git_diff(self.repo, mode="unstaged").text
            self.assertEqual(unnormalized.encode("utf-8"), native_raw)
            # Explicit no-conversion policy must retain genuine CR bytes,
            # rather than silently suppressing a potentially meaningful diff.
            self.assertIn("+a = 2\r\n", unnormalized)
            self.assertIn("+b = 3\r\n", unnormalized)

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

    def test_opt_in_rename_resolves_pinned_commits_even_if_HEAD_moves(self):
        (self.repo / "main.py").write_text("a = 1\nb = 1\nc = 1\nd = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "long base")
        base = self.git("rev-parse", "HEAD").strip()
        self.git("mv", "main.py", "moved file.py")
        (self.repo / "moved file.py").write_text("a = 2\nb = 1\nc = 1\nd = 1\n")
        self.git("add", ".")
        self.git("commit", "-qm", "renamed")
        head = self.git("rev-parse", "HEAD").strip()
        real_run = _Git.run
        def run_and_move(runner, *args, **kwargs):
            if args and args[0] == "diff":
                self.git("checkout", "-q", "--detach", base)
            return real_run(runner, *args, **kwargs)
        with patch.object(_Git, "run", run_and_move):
            result = acquire_git_diff(self.repo, mode="committed", base=base, head="HEAD", detect_renames=True)
        self.assertEqual(result.head_commit, head)
        self.assertEqual(result.base_commit, base)
        self.assertEqual(self.git("rev-parse", "HEAD").strip(), base)
        entries = parse_git_diff(result.text)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].status, "renamed")
        self.assertEqual(entries[0].new_path, "moved file.py")
        self.assertEqual(sum(len(h.added_lines) for h in entries[0].hunks), 1)

    def test_opt_in_rename_does_not_compress_copies_or_execute_drivers(self):
        self.git("config", "diff.renames", "copies")
        self.git("config", "diff.external", "nonexistent-coverwhy-helper")
        (self.repo / "copy.py").write_bytes((self.repo / "main.py").read_bytes())
        self.git("add", ".")
        self.git("commit", "-qm", "copy only")
        result = acquire_git_diff(self.repo, mode="merge-base", base=self.base, head="HEAD", detect_renames=True)
        entry = parse_git_diff(result.text)[0]
        self.assertEqual(entry.status, "added")
        self.assertEqual(sum(len(h.added_lines) for h in entry.hunks), 2)

    def test_opt_in_rename_api_rejects_non_boolean_and_mutable_scopes(self):
        for mode, value in (("working-tree", True), ("unstaged", True), ("staged", True), ("committed", "yes")):
            with self.subTest(mode=mode, value=value), self.assertRaises(GitDiffError):
                acquire_git_diff(self.repo, mode=mode, detect_renames=value)


if __name__ == "__main__":
    unittest.main()
