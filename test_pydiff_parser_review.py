"""Regression tests for Git patch path identities and coverage scope."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pydiff import compare_python_diff, parse_coverage_py_lines, parse_git_diff


def profile(files):
    return json.dumps({
        "meta": {"format": 3},
        "files": {
            name: {"executed_lines": covered, "missing_lines": missed}
            for name, (covered, missed) in files.items()
        },
    })


def compare(base, head, patch, **options):
    return compare_python_diff(
        parse_coverage_py_lines(profile(base)),
        parse_coverage_py_lines(profile(head)),
        parse_git_diff(patch),
        **options,
    )


class DiffIdentityTests(unittest.TestCase):
    def test_strict_scope_only_pairs_a_rename_when_both_sides_are_measured(self):
        patch = ("diff --git a/old.py b/new.py\nsimilarity index 100%\n"
                 "rename from old.py\nrename to new.py\n")
        same = {"anchor.py": ([1], [])}
        source = dict(same, **{"old.py": ([1], [])})
        target = dict(same, **{"new.py": ([1], [])})
        self.assertFalse(compare(source, target, patch)["scope_changed"])
        self.assertFalse(compare(same, same, patch)["scope_changed"])
        cli = Path(__file__).with_name("coverwhy.py")
        for base, head in [(source, same), (same, target)]:
            with self.subTest(base=base, head=head), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                (root / "base.json").write_text(profile(base), encoding="utf-8")
                (root / "head.json").write_text(profile(head), encoding="utf-8")
                (root / "diff.patch").write_text(patch, encoding="utf-8")
                out = subprocess.run([sys.executable, str(cli), "base.json", "head.json",
                                      "--diff", "diff.patch", "--strict-scope", "--json"],
                                     cwd=root, capture_output=True, text=True)
                self.assertEqual(out.returncode, 1, (out.stdout, out.stderr))
                self.assertTrue(json.loads(out.stdout)["scope_changed"])

    def test_copy_keeps_original_source_available_for_coverage_transitions(self):
        patch = ("diff --git a/original.py b/copy.py\nsimilarity index 66%\n"
                 "copy from original.py\ncopy to copy.py\n"
                 "--- a/original.py\n+++ b/copy.py\n@@ -1,3 +1,2 @@\n a=1\n-b=2\n c=3\n")
        base = {"original.py": ([1, 2, 3], [])}
        head = {"original.py": ([2, 3], [1]), "copy.py": ([1, 2], [])}
        result = compare(base, head, patch)
        rows = {f["file"]: f for f in result["files"]}
        self.assertEqual(rows["original.py"]["status"], "unchanged")
        self.assertEqual(rows["original.py"]["existing_lost_coverage"], [{"old_line": 1, "new_line": 1}])
        self.assertEqual(rows["copy.py"]["status"], "copied")
        self.assertEqual(result["summary"]["deleted_covered"], 0)
        self.assertEqual(result["summary"]["existing_lost_coverage"], 1)

    def test_cannot_reassign_hunks_with_inconsistent_file_headers(self):
        for patch in [
            "diff --git a/one.py b/one.py\n--- a/two.py\n+++ b/two.py\n@@ -1 +1 @@\n-x\n+y\n",
            "diff --git a/one.py b/two.py\nrename from one.py\nrename to other.py\n",
            "diff --git a/one.py b/one.py\n--- a/one.py\n+++ b/one.py\n"
            "--- a/one.py\n+++ b/one.py\n@@ -1 +1 @@\n-x\n+y\n",
        ]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                parse_git_diff(patch)

    def test_git_splits_hunks_at_lf_not_at_formfeeds_in_python_source(self):
        patch = ("diff --git a/mod.py b/mod.py\n--- a/mod.py\n+++ b/mod.py\n"
                 "@@ -1 +1 @@\n-\fx=1\n+\fx=2\n")
        hunk = parse_git_diff(patch)[0].hunks[0]
        self.assertEqual(hunk.added_lines, ((1, "\fx=2"),))
        self.assertEqual(hunk.deleted_lines, ((1, "\fx=1"),))

    def test_diff_path_aliases_cannot_count_the_same_coverage_line_twice(self):
        a = "diff --git a/mod.py b/mod.py\n--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-x=1\n+x=2\n"
        b = a.replace("mod.py", "./mod.py")
        with self.assertRaises(ValueError):
            compare({"mod.py": ([1], [])}, {"mod.py": ([1], [])}, a+b)
