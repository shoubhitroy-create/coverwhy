"""Strict policy checks against real Git patches and deliberate truncation."""
import os
import shutil
import subprocess
import unittest

from pydiff import parse_git_diff
import test_service_policy_redteam as fixture


@unittest.skipUnless(shutil.which("git"), "native Git is unavailable")
class PreheaderNativeTests(fixture.Workspace):
    def git(self, *args):
        return subprocess.run(["git", *map(str, args)], cwd=self.root, check=True,
                              capture_output=True, text=True).stdout

    def init(self, algo="sha1"):
        self.git("init", "-q", "--object-format=" + algo)
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "core.filemode", "true")
        self.write("a.js", fixture.SOURCE)
        self.git("add", "a.js")
        self.git("commit", "-qm", "base")

    def patch(self, *extra):
        return self.git("diff", "--no-ext-diff", "--no-textconv", "--full-index", *extra)

    @staticmethod
    def truncate(diff):
        return diff[:diff.index("\n--- ") + 1]

    def test_native_uncovered_added_line_truncation_is_not_a_pass(self):
        self.init()
        self.write("a.js", fixture.SOURCE + "e()\n")
        self.lcov("unit.info", {"a.js": {**fixture.FULL, 5: 0}})
        diff = self.patch()
        self.assertIn("@@", diff)
        config = dict(fixture.LCOV, patch={"min": "90"})
        self.policy(config, "--diff", self.write("all.patch", diff), code=1)
        self.policy(config, "--diff", self.write("cut.patch", self.truncate(diff)), code=2)
        with self.assertRaises(ValueError):
            parse_git_diff(diff.splitlines()[0] + "\n")

    @unittest.skipIf(os.name == "nt", "native POSIX executable bit")
    def test_native_mode_only_and_mode_with_content_truncation(self):
        self.init()
        (self.root / "a.js").chmod(0o755)
        self.assertEqual(parse_git_diff(self.patch())[0].status, "mode-only")
        self.write("a.js", fixture.SOURCE + "e()\n")
        diff = self.patch()
        self.assertEqual(parse_git_diff(diff)[0].status, "modified")
        with self.assertRaises(ValueError):
            parse_git_diff(self.truncate(diff))

    def test_empty_sha1_sha256_added_deleted(self):
        # Separate repos keep their actual object formats. A legitimate empty
        # file has lifecycle metadata and the native empty-blob hash.
        for algo in ("sha1", "sha256"):
            with self.subTest(algo=algo):
                original = self.root
                sub = original / algo
                sub.mkdir()
                self.root = sub
                try:
                    self.init(algo)
                    self.write("empty.js", "")
                    self.git("add", "empty.js")
                    diff = self.patch("--cached")
                    self.assertNotIn("\n--- ", diff)
                    self.assertEqual(parse_git_diff(diff)[0].status, "added")
                    self.git("commit", "-qm", "empty file")
                    self.git("rm", "empty.js")
                    diff = self.patch("--cached")
                    self.assertNotIn("\n--- ", diff)
                    self.assertEqual(parse_git_diff(diff)[0].status, "deleted")
                    self.write("nonempty.js", "x()\n")
                    self.git("add", "nonempty.js")
                    full = self.patch("--cached", "--", "nonempty.js")
                    self.assertEqual(parse_git_diff(full)[0].status, "added")
                    with self.assertRaises(ValueError):
                        parse_git_diff(self.truncate(full))
                    self.git("reset", "-q", "HEAD")
                    self.git("rm", "a.js")
                    full = self.patch("--cached", "--", "a.js")
                    self.assertEqual(parse_git_diff(full)[0].status, "deleted")
                    with self.assertRaises(ValueError):
                        parse_git_diff(self.truncate(full))
                finally:
                    self.root = original

    def test_native_pure_and_changed_rename(self):
        self.init()
        self.git("mv", "a.js", "b.js")
        pure = self.patch("--cached", "-M")
        self.assertEqual(parse_git_diff(pure)[0].status, "renamed")
        self.write("b.js", fixture.SOURCE + "e()\n")
        self.git("add", "b.js")
        diff = self.patch("--cached", "-M")
        self.assertEqual(parse_git_diff(diff)[0].status, "renamed")
        with self.assertRaises(ValueError):
            parse_git_diff(self.truncate(diff))

    def test_native_pure_and_changed_copy(self):
        self.init()
        self.write("b.js", fixture.SOURCE)
        self.git("add", "b.js")
        pure = self.patch("--cached", "-C", "--find-copies-harder")
        self.assertEqual(parse_git_diff(pure)[0].status, "copied")
        self.write("b.js", fixture.SOURCE + "e()\n")
        self.git("add", "b.js")
        diff = self.patch("--cached", "-C", "--find-copies-harder")
        self.assertEqual(parse_git_diff(diff)[0].status, "copied")
        with self.assertRaises(ValueError):
            parse_git_diff(self.truncate(diff))

    def test_native_binary_marker_and_patch_preserved(self):
        self.init()
        self.write("a.bin", b"\x00a")
        self.git("add", "a.bin")
        self.git("commit", "-qm", "binary")
        self.write("a.bin", b"\x00b")
        for extra in ((), ("--binary",)):
            with self.subTest(extra=extra):
                self.assertEqual(parse_git_diff(self.patch(*extra))[0].status, "binary")

    def test_standalone_unified_patch_preserved(self):
        self.assertEqual(parse_git_diff("--- a/a.js\n+++ b/a.js\n@@ -1 +1 @@\n-x\n+y\n")[0].status,
                         "modified")
        with self.assertRaises(ValueError):
            parse_git_diff("--- a/a.js\n+++ b/a.js\n")


class GoUnchangedScopeTests(fixture.Workspace):
    def test_zero_statement_span_is_not_evidence_of_unchanged_executable_code(self):
        after = fixture.GO_SOURCE + "\nfunc C(a int) int {\n\treturn a + 3\n}\n"
        self.write("go.mod", "module example.com/d\n")
        self.write("c/c.go", fixture.GO_SOURCE)
        first, second, third = (3, 19, 5, 1), (7, 19, 9, 1), (11, 19, 13, 1)
        self.write("unit.out", fixture.go_profile(first, second))
        snapshot = self.snapshot(fixture.GO)
        self.write("c/c.go", after)
        change = self.write("c.patch", fixture.modified("c/c.go", fixture.GO_SOURCE, after))
        config = dict(fixture.GO, project={"min": "90"}, indirect={"max_lost_lines": 0})
        full = fixture.go_profile(first, second, third)
        self.write("unit.out", full)
        self.policy(config, "--baseline", snapshot, "--diff", change, code=0)
        # Deliberately damaged coverprofile, with the missing positive-count
        # function's coordinates retained as a zero-count structural span.
        self.write("unit.out", full.replace("3.19,5.2 1 1", "3.19,5.2 0 1"))
        report = self.policy(config, "--baseline", snapshot, "--diff", change, code=1)
        self.assertIn("inconclusive", self.statuses(report))
        self.assertTrue(any("unchanged measured line" in p["reason"] for p in report["problems"]))
