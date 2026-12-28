"""Scope counts, exact glob semantics, report binding, and narrow N/A proof."""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch as mock_patch

from coverwhy_diff_scope import (
    DiffScopeError, attach_scope_evidence, select_patch, verified_no_applicable,
)
from coverwhy_git_diff import acquire_git_diff
from coverwhy_line_diff import compare_changed_lines
from test_coverwhy_line_diff import lc, patch, xml


def edit(name):
    return patch(name)


DELETE = ("diff --git a/deleted.py b/deleted.py\ndeleted file mode 100644\n"
          "--- a/deleted.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-code\n")
COPY = ("diff --git a/old.py b/src/copy.py\nsimilarity index 100%\n"
        "copy from old.py\ncopy to src/copy.py\n")
RENAME = ("diff --git a/src/old.py b/docs/renamed.py\nsimilarity index 100%\n"
          "rename from src/old.py\nrename to docs/renamed.py\n")
BINARY = "diff --git a/assets/x.bin b/assets/x.bin\nBinary files a/assets/x.bin and b/assets/x.bin differ\n"


class Selection(unittest.TestCase):
    def test_include_exclude_effects_counted_and_precedence(self):
        text = edit("src/a.js") + edit("src/nested/b.js") + edit("test/c.js") + COPY + BINARY + DELETE
        chosen = select_patch(text, include=["src/*", "test/*"], exclude=["src/nested/*"])
        self.assertEqual([f.new_path for f in chosen.entries], ["src/a.js", "test/c.js", "src/copy.py"])
        result = chosen.as_dict(include_paths=True)
        self.assertEqual(result["unfiltered"]["entries"], 6)
        self.assertEqual(result["unfiltered"]["candidate_added_lines"], 6)
        self.assertEqual(result["unfiltered"]["opaque_candidate_entries"], 2)
        self.assertEqual(result["unfiltered"]["deleted_entries"], 1)
        self.assertEqual(result["selected"]["candidate_added_lines"], 4)
        self.assertEqual(result["selected"]["opaque_candidate_entries"], 1)
        self.assertEqual(result["excluded_by_include"]["entries"], 2)
        self.assertEqual(result["excluded_by_include"]["opaque_candidate_entries"], 1)
        self.assertEqual(result["excluded_by_exclude"]["candidate_added_lines"], 2)
        self.assertTrue(result["scope_narrowed"])

    def test_deterministic_case_sensitive_and_no_basename_fallback(self):
        text = edit("src/a.js") + edit("a.js") + edit("src/A.js")
        result = select_patch(text, include=["*.js"], exclude=["a.js"])
        self.assertEqual([f.new_path for f in result.entries], ["src/a.js", "src/A.js"])
        self.assertEqual([f.new_path for f in select_patch(text, include=["src/a.js"]).entries], ["src/a.js"])
        # Existing nonexistent paths are still selectable. No glob filesystem
        # calls are involved, and scope does not silently vary with checkout.
        with mock_patch("pathlib.Path.exists", side_effect=AssertionError("unexpected filesystem lookup")):
            result = select_patch(edit("nonexistent/sub/file.js"), include=["nonexistent/*"])
        self.assertEqual(result.selected.entries, 1)

    def test_scope_limits_refuse_entire_patch(self):
        with mock_patch("coverwhy_diff_scope.MAX_ENTRIES", 1):
            with self.assertRaisesRegex(DiffScopeError, "too many entries"):
                select_patch(edit("a.js") + edit("b.js"), exclude=["*"])
        with mock_patch("coverwhy_diff_scope.MAX_PATCH_BYTES", 16):
            with self.assertRaisesRegex(DiffScopeError, "oversized"):
                select_patch(edit("a.js"))

    def test_destination_for_rename_and_copy_old_for_delete(self):
        result = select_patch(RENAME + COPY + DELETE, include=["src/*", "deleted.py"])
        self.assertEqual([row.path for row in result.rows if row.decision == "selected"],
                         ["src/copy.py", "deleted.py"])
        self.assertEqual(result.selected.opaque_candidate_entries, 1)
        self.assertEqual(result.selected.deleted_entries, 1)

    def test_invalid_patterns_and_paths_fail_even_when_excluded(self):
        for pattern in ("/abs/*", "../src/*", "./src/*", "C:/src/*", "src\\*", "src//a", "", "a\n*"):
            with self.subTest(pattern=pattern), self.assertRaises(DiffScopeError):
                select_patch(edit("src/a.js"), include=[pattern])
        for values in ("src/*", b"src/*", ["x"] * 65):
            with self.subTest(values=values), self.assertRaises(DiffScopeError):
                select_patch(edit("src/a.js"), exclude=values)
        for path in ("../src/a.js", "/src/a.js", "C:/src/a.js", "src//a.js", "./src/a.js"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                select_patch(edit(path), include=["unmatched/*"])

    def test_normalization_collision_not_hidden_by_filter(self):
        # Git quoting represents a literal backslash in a path; if both raw
        # spellings normalize to one path, reject before exclusion.
        quoted = ('diff --git "a/src\\\\a.js" "b/src\\\\a.js"\n'
                  '--- "a/src\\\\a.js"\n+++ "b/src\\\\a.js"\n'
                  '@@ -1 +1,3 @@\n old\n+new covered\n+new missed\n')
        text = quoted + edit("src/a.js")
        with self.assertRaises(DiffScopeError):
            select_patch(text, exclude=["src/*"], normalize_separators=True)

    def test_attach_scope_preserves_unknown_and_refuses_wrong_paths(self):
        text = edit("src/a.js") + edit("docs/x.js")
        selection = select_patch(text, include=["src/*"])
        # Adapter evaluated only the selected patch, with an absent source path.
        evidence = compare_changed_lines(lc("other.js", {1: 1}), "lcov", edit("src/a.js"))
        scoped = attach_scope_evidence(selection, evidence)
        self.assertEqual(scoped["status"], "inconclusive")
        self.assertEqual(scoped["counts"]["unknown"], 2)
        self.assertEqual(scoped["diff_scope"]["unfiltered"]["entries"], 2)
        self.assertEqual(scoped["diff_scope"]["selected"]["entries"], 1)
        full = compare_changed_lines(lc("other.js", {1: 1}), "lcov", text)
        with self.assertRaises(DiffScopeError):
            attach_scope_evidence(selection, full)


@unittest.skipUnless(shutil.which("git"), "requires local Git")
class NoApplicable(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "-q")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        (self.root / "deleted.py").write_text("code\n")
        (self.root / "retained.py").write_text("kept\n")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip()
        self.git("rm", "deleted.py")
        self.git("commit", "-qm", "delete")
        self.acquisition = acquire_git_diff(self.root, mode="committed", base=self.base, head="HEAD")
        self.selection = select_patch(self.acquisition.text)
        self.evidence = compare_changed_lines(lc("retained.py", {1: 1}), "lcov", self.acquisition.text,
                                              source_root=self.root)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True,
                              capture_output=True, text=True, timeout=15).stdout

    def test_explicit_no_applicable_after_actual_immutable_deletion(self):
        baseline = verified_no_applicable(self.selection, acquisition=self.acquisition, evidence=self.evidence)
        self.assertFalse(baseline.allowed)
        decision = verified_no_applicable(self.selection, acquisition=self.acquisition, evidence=self.evidence, allow=True)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.status, "not_applicable")
        self.assertIsNone(self.evidence["coverage_percent"])

    def test_cobertura_validated_candidate_no_applicable(self):
        evidence = compare_changed_lines(xml([("retained.py", {1: 1})]), "cobertura",
                                         self.acquisition.text, source_root=self.root)
        decision = verified_no_applicable(self.selection, acquisition=self.acquisition,
                                          evidence=evidence, allow=True)
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.status, "not_applicable")

    def test_empty_immutable_patch_is_proved_not_applicable(self):
        acquisition = acquire_git_diff(self.root, mode="committed", base="HEAD", head="HEAD")
        selection = select_patch(acquisition.text)
        evidence = compare_changed_lines(lc("retained.py", {1: 1}), "lcov", acquisition.text)
        decision = verified_no_applicable(selection, acquisition=acquisition, evidence=evidence, allow=True)
        self.assertTrue(decision.allowed)

    def test_all_filtered_fails_even_if_adapter_reports_empty(self):
        selection = select_patch(self.acquisition.text, exclude=["*"])
        evidence = compare_changed_lines(lc("retained.py", {1: 1}), "lcov", "")
        result = verified_no_applicable(selection, acquisition=self.acquisition, evidence=evidence, allow=True)
        self.assertFalse(result.allowed)
        self.assertIn("filtered", result.reason)

    def test_unmeasured_unknown_opaque_and_invalid_adapter_cannot_waive(self):
        for key in ("covered", "uncovered", "unmeasured", "unknown", "opaque_files"):
            evidence = json.loads(json.dumps(self.evidence))
            evidence["counts"][key] = 1
            result = verified_no_applicable(self.selection, acquisition=self.acquisition, evidence=evidence, allow=True)
            self.assertFalse(result.allowed)
        for key, value in (("report_note_count", 1), ("report_incomplete_count", 1), ("status", "inconclusive"),
                           ("coverage_percent", "100.00"), ("files", [])):
            evidence = {**self.evidence, key: value}
            self.assertFalse(verified_no_applicable(self.selection, acquisition=self.acquisition,
                                                   evidence=evidence, allow=True).allowed)
        evidence = json.loads(json.dumps(self.evidence))
        evidence["files"][0]["unknown"] = [1]
        self.assertFalse(verified_no_applicable(self.selection, acquisition=self.acquisition,
                                               evidence=evidence, allow=True).allowed)

    def test_stale_patch_or_mutable_scope_cannot_waive(self):
        stale = replace(self.acquisition, sha256="0" * 64)
        self.assertFalse(verified_no_applicable(self.selection, acquisition=stale,
                                               evidence=self.evidence, allow=True).allowed)
        mutable = acquire_git_diff(self.root, mode="working-tree", base=self.base)
        selection = select_patch(mutable.text)
        self.assertFalse(verified_no_applicable(selection, acquisition=mutable,
                                               evidence=self.evidence, allow=True).allowed)

    def test_changed_text_never_waived_even_if_caller_claims_no_measurement(self):
        (self.root / "retained.py").write_text("# changed comment\n")
        self.git("add", ".")
        self.git("commit", "-qm", "comment")
        actual = acquire_git_diff(self.root, mode="committed", base=self.base, head="HEAD")
        selection = select_patch(actual.text)
        decision = verified_no_applicable(selection, acquisition=actual, evidence=self.evidence, allow=True)
        self.assertFalse(decision.allowed)
        self.assertIn("candidate changes", decision.reason)


if __name__ == "__main__":
    unittest.main()
