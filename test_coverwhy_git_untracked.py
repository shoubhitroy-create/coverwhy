"""Native Git untracked inclusion and conservative boundary tests."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from coverwhy_git_diff import GitDiffError
from coverwhy_git_untracked import acquire_git_diff_with_untracked
from coverwhy_line_diff import compare_changed_lines
from pydiff import parse_git_diff


@unittest.skipUnless(shutil.which("git"), "requires local Git")
class NativeUntrackedTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)/"repo"
        self.root.mkdir()
        self.git("init","-q")
        self.git("config","user.name","fixture")
        self.git("config","user.email","fixture@example.invalid")
        self.git("config","core.autocrlf","false")
        self.git("config","commit.gpgsign","false")
        (self.root/"tracked.py").write_text("a=1\nb=1\n",encoding="utf-8")
        (self.root/".gitignore").write_text("ignored.txt\n",encoding="utf-8")
        (self.root/".gitattributes").write_text("opaque.dat -diff\n",encoding="utf-8")
        self.git("add",".")
        self.git("commit","-qm","base")

    def git(self,*args):
        return subprocess.run(["git",*args],cwd=self.root,check=True,capture_output=True).stdout

    def capture(self,**options):
        return acquire_git_diff_with_untracked(self.root,**options)

    def test_native_worktree_optin_deterministic_text_binary_empty_unicode_and_ignored(self):
        (self.root/"tracked.py").write_text("a=2\nb=1\n")
        (self.root/"new space é.py").write_bytes(b"first\r\nsecond")
        (self.root/"empty.txt").touch()
        (self.root/"binary.bin").write_bytes(b"\x00\xff")
        (self.root/"opaque.dat").write_text("forced opaque")
        (self.root/"ignored.txt").write_text("must not include")
        before=self.git("status","--porcelain","-z")
        index=(self.root/".git/index").read_bytes()
        omitted=self.capture(mode="working-tree")
        self.assertTrue(omitted.patch.untracked_paths_omitted)
        self.assertFalse(omitted.inclusion_requested)
        self.assertEqual(omitted.included_files,0)
        result=self.capture(mode="working-tree",include_untracked=True)
        self.assertEqual((result.included_files,result.textual_added_lines,result.opaque_files),(4,2,2))
        self.assertFalse(result.patch.untracked_paths_omitted)
        self.assertFalse(result.patch.report_provenance_verified)
        self.assertFalse(result.atomic_snapshot)
        entries={e.new_path:e for e in parse_git_diff(result.patch.text)}
        self.assertEqual(set(entries),{"tracked.py","new space é.py","empty.txt","binary.bin","opaque.dat"})
        self.assertEqual(entries["new space é.py"].hunks[0].added_lines,((1,"first"),(2,"second")))
        self.assertTrue(entries["binary.bin"].is_binary)
        self.assertTrue(entries["opaque.dat"].is_binary)
        self.assertNotIn("forced opaque",result.patch.text)
        self.assertNotIn("must not include",result.patch.text)
        self.assertEqual(result,self.capture(mode="working-tree",include_untracked=True))
        self.assertEqual(before,self.git("status","--porcelain","-z"))
        self.assertEqual(index,(self.root/".git/index").read_bytes())

    def test_native_empty_blob_evidence_and_nonempty_bom_only_are_distinct(self):
        original = self.root
        for algo in ("sha1", "sha256"):
            with self.subTest(algo=algo):
                self.root = original / algo
                self.root.mkdir()
                try:
                    self.git("init", "-q", "--object-format=" + algo)
                    self.git("config", "user.name", "fixture")
                    self.git("config", "user.email", "fixture@example.invalid")
                    self.git("config", "commit.gpgsign", "false")
                    (self.root / "tracked.txt").write_bytes(b"base\n")
                    self.git("add", "tracked.txt")
                    self.git("commit", "-qm", "base")
                    (self.root / "empty.txt").touch()
                    (self.root / "bom.txt").write_bytes(b"\xef\xbb\xbf")
                    before = self.git("status", "--porcelain", "-z")
                    index = (self.root / ".git/index").read_bytes()
                    result = self.capture(mode="working-tree", include_untracked=True)
                    self.assertEqual((result.included_files, result.textual_added_lines, result.opaque_files),
                                     (2, 0, 1))
                    entries = {e.new_path: e for e in parse_git_diff(result.patch.text)}
                    self.assertIsNone(entries["empty.txt"].old_path)
                    self.assertEqual(entries["empty.txt"].status, "added")
                    self.assertEqual(entries["empty.txt"].hunks, ())
                    self.assertTrue(entries["bom.txt"].is_binary)
                    self.assertEqual(before, self.git("status", "--porcelain", "-z"))
                    self.assertEqual(index, (self.root / ".git/index").read_bytes())
                    # The actual native index record proves the synthetic
                    # empty entry uses this repository's object format.
                    self.git("add", "empty.txt", "bom.txt")
                    native = self.git("diff", "--cached", "--full-index", "--", "empty.txt").decode()
                    native_index = next(line for line in native.splitlines() if line.startswith("index "))
                    empty_section = next("diff --git " + section for section in result.patch.text.split("diff --git ")
                                         if section.startswith('"a/empty.txt" '))
                    self.assertIn(native_index + "\n", empty_section)
                    # Removing the evidence is still a rejected truncation;
                    # a raw BOM-only blob must never claim the same empty hash.
                    with self.assertRaises(ValueError):
                        parse_git_diff(empty_section.replace(native_index + "\n", ""))
                    nonempty = self.git("diff", "--cached", "--full-index", "--", "bom.txt").decode()
                    self.assertIn("\n--- ", nonempty)
                    with self.assertRaises(ValueError):
                        parse_git_diff(nonempty[:nonempty.index("\n--- ") + 1])
                finally:
                    self.root = original

    def test_staged_and_unstaged_are_distinct_no_implicit_scope_mix(self):
        (self.root/"tracked.py").write_text("a=2\nb=1\n")
        self.git("add","tracked.py")
        (self.root/"tracked.py").write_text("a=2\nb=3\n")
        (self.root/"new.py").write_text("x=1\n")
        staged=self.capture(mode="staged")
        self.assertIn("+a=2",staged.patch.text)
        self.assertNotIn("+b=3",staged.patch.text)
        self.assertNotIn("new.py",staged.patch.text)
        unstaged=self.capture(mode="unstaged",include_untracked=True)
        self.assertNotIn("+a=2",unstaged.patch.text)
        self.assertIn("+b=3",unstaged.patch.text)
        self.assertIn("+x=1",unstaged.patch.text)
        for kwargs in ({"mode":"staged"},{"mode":"committed","base":"HEAD","head":"HEAD"},{"mode":"merge-base","base":"HEAD","head":"HEAD"}):
            with self.subTest(kwargs=kwargs),self.assertRaises(GitDiffError):
                self.capture(**kwargs,include_untracked=True)

    def test_native_added_lines_are_usable_in_candidate_coverage_without_provenance(self):
        (self.root/"new.py").write_text("a=1\nb=2\n")
        result=self.capture(mode="working-tree",include_untracked=True)
        report="SF:new.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n"
        evidence=compare_changed_lines(report,"lcov",result.patch.text,source_root=self.root)
        self.assertEqual(evidence["status"],"complete")
        self.assertEqual((evidence["counts"]["covered"],evidence["counts"]["uncovered"]),(1,1))
        self.assertFalse(result.patch.report_provenance_verified)

    def test_private_link_and_oversize_rejected_not_silently_omitted(self):
        private=self.root/".env"
        private.write_text("dummy fixture")
        with self.assertRaises(GitDiffError):
            self.capture(mode="working-tree",include_untracked=True)
        private.unlink()
        target=self.root/"source.txt"
        target.write_text("fixture")
        alias=self.root/"linked.txt"
        try:
            alias.symlink_to(target)
        except (OSError,NotImplementedError):
            pass
        else:
            with self.assertRaises(GitDiffError):
                self.capture(mode="working-tree",include_untracked=True)
            alias.unlink()
        try:
            os.link(target,alias)
        except OSError:
            pass
        else:
            with self.assertRaises(GitDiffError):
                self.capture(mode="working-tree",include_untracked=True)
            alias.unlink()
        with patch("coverwhy_git_untracked.MAX_UNTRACKED_FILE_BYTES",2),self.assertRaises(GitDiffError):
            self.capture(mode="working-tree",include_untracked=True)

    def test_index_deleted_then_untracked_same_identity_fails_closed_for_combined_scope(self):
        self.git("rm","--cached","tracked.py")
        with self.assertRaises(GitDiffError):
            self.capture(mode="working-tree",include_untracked=True)
        # Index->worktree unstaged scope has no deletion, so it can add it.
        result=self.capture(mode="unstaged",include_untracked=True)
        entry=parse_git_diff(result.patch.text)[0]
        self.assertEqual((entry.old_path,entry.new_path),(None,"tracked.py"))

    def test_detect_untracked_content_race_and_no_implicit_read(self):
        source=self.root/"new.py"
        source.write_text("a=1\n")
        with patch("coverwhy_git_untracked.read_selected_bytes",side_effect=AssertionError("should not read")):
            self.assertTrue(self.capture(mode="working-tree").patch.untracked_paths_omitted)
        from coverwhy_evidence_io import read_selected_bytes
        called=0
        def mutate(path,limit):
            nonlocal called
            data=read_selected_bytes(path,limit)
            called+=1
            if called==1:
                source.write_text("a=2\n")
            return data
        with patch("coverwhy_git_untracked.read_selected_bytes",side_effect=mutate),self.assertRaises(GitDiffError):
            self.capture(mode="working-tree",include_untracked=True)

    def test_no_untracked_files_produces_same_patch_and_explicit_empty_receipt(self):
        omitted=self.capture(mode="working-tree")
        included=self.capture(mode="working-tree",include_untracked=True)
        self.assertEqual(omitted.patch,included.patch)
        self.assertTrue(included.inclusion_requested)
        self.assertEqual(included.included_files,0)
        self.assertIsNotNone(included.snapshot_sha256)
