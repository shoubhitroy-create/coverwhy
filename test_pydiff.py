import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pydiff import (
    compare_python_diff,
    parse_coverage_py_lines,
    parse_git_diff,
    render_python_diff,
    render_python_diff_html,
)

ROOT = Path(__file__).parent
CLI = [sys.executable, str(ROOT / "coverwhy.py")]
GO_BASE = ROOT / "examples/base.out"
GO_HEAD = ROOT / "examples/head.out"
HAS_COVERAGE = importlib.util.find_spec("coverage") is not None


def make_py_json(files, *, fmt=3, version="7.18.0", branch=False):
    return json.dumps({
        "meta": {"format": fmt, "version": version, "branch_coverage": branch},
        "files": files,
    })


class PythonSourceAwareDiffTests(unittest.TestCase):
    def test_empty_diff_catches_unchanged_coverage_swap(self):
        base = parse_coverage_py_lines(make_py_json({
            "pkg/mod.py": {"executed_lines": [1, 2], "missing_lines": [3, 4]},
        }))
        head = parse_coverage_py_lines(make_py_json({
            "pkg/mod.py": {"executed_lines": [3, 4], "missing_lines": [1, 2]},
        }))
        report = compare_python_diff(base, head, parse_git_diff(""))
        self.assertEqual(report["before"], [2, 4])
        self.assertEqual(report["after"], [2, 4])
        self.assertEqual(report["delta_pp"], 0.0)
        self.assertIsNone(report["summary"]["changed_line_coverage_pct"])
        self.assertEqual(report["summary"]["existing_newly_covered"], 2)
        self.assertEqual(report["summary"]["existing_lost_coverage"], 2)
        row = report["files"][0]
        self.assertEqual(row["status"], "unchanged")
        self.assertEqual(row["existing_newly_covered"], [{"old_line": 3, "new_line": 3}, {"old_line": 4, "new_line": 4}])
        self.assertEqual(row["existing_lost_coverage"], [{"old_line": 1, "new_line": 1}, {"old_line": 2, "new_line": 2}])

    def test_multiline_line_shift_across_multiple_hunks(self):
        # Insert 3 lines before old line 5 (5->8, 10->13, 15->18), then delete 1 line at old 12 (15->17).
        diff = """diff --git a/app.py b/app.py
index 1111111..2222222 100644
--- a/app.py
+++ b/app.py
@@ -4,0 +5,3 @@
+x = 1
+y = 2
+z = 3
@@ -12,1 +14,0 @@
-old = 0
"""
        base = parse_coverage_py_lines(make_py_json({
            "app.py": {"executed_lines": [5, 10, 15], "missing_lines": [12]},
        }))
        head = parse_coverage_py_lines(make_py_json({
            # old 5->8 (covered), old 10->13 (covered), old 15->17 (now missed!), new 5,6 covered, new 7 missed
            "app.py": {"executed_lines": [5, 6, 8, 13], "missing_lines": [7, 17]},
        }))
        report = compare_python_diff(base, head, parse_git_diff(diff))
        s = report["summary"]
        self.assertEqual(s["changed_covered"], 2)
        self.assertEqual(s["changed_missed"], 1)
        self.assertAlmostEqual(s["changed_line_coverage_pct"], 100 * 2 / 3)
        self.assertEqual(s["deleted_missed"], 1)
        self.assertEqual(s["deleted_covered"], 0)
        self.assertEqual(s["existing_newly_covered"], 0)
        self.assertEqual(s["existing_lost_coverage"], 1)
        row = report["files"][0]
        self.assertEqual(row["existing_lost_coverage"], [{"old_line": 15, "new_line": 17}])
        self.assertEqual(row["deleted_missed"], [12])

    def test_git_rename_pure_and_modified(self):
        pure_rename = """diff --git a/old_mod.py b/new_mod.py
similarity index 100%
rename from old_mod.py
rename to new_mod.py
"""
        base = parse_coverage_py_lines(make_py_json({
            "old_mod.py": {"executed_lines": [1, 2], "missing_lines": [3]},
        }))
        head = parse_coverage_py_lines(make_py_json({
            "new_mod.py": {"executed_lines": [1, 2, 3], "missing_lines": []},
        }))
        report = compare_python_diff(base, head, parse_git_diff(pure_rename))
        self.assertFalse(report["scope_changed"])
        self.assertEqual(report["renamed_files"], [{"old_path": "old_mod.py", "new_path": "new_mod.py"}])
        self.assertEqual(report["summary"]["existing_newly_covered"], 1)
        self.assertEqual(report["summary"]["existing_lost_coverage"], 0)
        self.assertIsNone(report["summary"]["changed_line_coverage_pct"])

        mod_rename = """diff --git a/old_mod.py b/new_mod.py
similarity index 80%
rename from old_mod.py
rename to new_mod.py
index 1111111..2222222 100644
--- a/old_mod.py
+++ b/new_mod.py
@@ -2,0 +3,1 @@
+extra = True
"""
        head2 = parse_coverage_py_lines(make_py_json({
            "new_mod.py": {"executed_lines": [1, 2], "missing_lines": [3, 4]},
        }))
        report2 = compare_python_diff(base, head2, parse_git_diff(mod_rename))
        row = report2["files"][0]
        self.assertEqual(row["status"], "renamed")
        self.assertEqual(row["changed_missed"], [3])
        self.assertEqual(row["existing_newly_covered"], [])
        self.assertEqual(row["existing_lost_coverage"], [])

    def test_deleted_file_vs_omitted_base_only_file(self):
        diff = """diff --git a/gone.py b/gone.py
deleted file mode 100644
index 1111111..0000000
--- a/gone.py
+++ /dev/null
@@ -1,3 +0,0 @@
-a = 1
-b = 2
-c = 3  # pragma: no cover
"""
        base = parse_coverage_py_lines(make_py_json({
            "gone.py": {"executed_lines": [1], "missing_lines": [2], "excluded_lines": [3]},
            "omitted.py": {"executed_lines": [1], "missing_lines": [2]},
            "kept.py": {"executed_lines": [1], "missing_lines": []},
        }))
        head = parse_coverage_py_lines(make_py_json({
            "kept.py": {"executed_lines": [1], "missing_lines": []},
        }))
        report = compare_python_diff(base, head, parse_git_diff(diff))
        s = report["summary"]
        self.assertEqual((s["deleted_covered"], s["deleted_missed"], s["deleted_excluded"]), (1, 1, 1))
        by_file = {r["file"]: r for r in report["files"]}
        self.assertEqual(by_file["gone.py"]["status"], "deleted")
        self.assertTrue(by_file["gone.py"]["in_diff"])
        self.assertEqual(by_file["omitted.py"]["status"], "base-only")
        self.assertFalse(by_file["omitted.py"]["in_diff"])
        self.assertEqual(by_file["omitted.py"]["deleted_missed"], [])

    def test_exclusion_changes_on_unchanged_lines(self):
        base = parse_coverage_py_lines(make_py_json({
            "mod.py": {"executed_lines": [1], "missing_lines": [2, 3], "excluded_lines": [4]},
        }))
        head = parse_coverage_py_lines(make_py_json({
            "mod.py": {"executed_lines": [1, 4], "missing_lines": [2], "excluded_lines": [3]},
        }))
        report = compare_python_diff(base, head, parse_git_diff(""))
        s = report["summary"]
        self.assertEqual(s["newly_excluded"], 1)
        self.assertEqual(s["no_longer_excluded"], 1)
        self.assertEqual(s["existing_newly_covered"], 0)
        row = report["files"][0]
        self.assertEqual(row["newly_excluded"], [{"old_line": 3, "new_line": 3}])
        self.assertEqual(row["no_longer_excluded"], [{"old_line": 4, "new_line": 4}])

    def test_disjoint_paths_never_report_100_percent(self):
        diff = """diff --git a/other/file.py b/other/file.py
new file mode 100644
--- /dev/null
+++ b/other/file.py
@@ -0,0 +1,2 @@
+def f():
+    return 1
"""
        base = parse_coverage_py_lines(make_py_json({
            "src/real.py": {"executed_lines": [1], "missing_lines": []},
        }))
        head = parse_coverage_py_lines(make_py_json({
            "src/real.py": {"executed_lines": [1], "missing_lines": []},
        }))
        report = compare_python_diff(base, head, parse_git_diff(diff))
        self.assertTrue(report["disjoint_paths"])
        self.assertEqual(report["unmatched_diff_files"], ["other/file.py"])
        self.assertEqual(report["summary"]["changed_unmapped"], 2)
        self.assertEqual(report["summary"]["changed_covered"], 0)
        self.assertIsNone(report["summary"]["changed_line_coverage_pct"])

    def test_diff_cover_270_multiline_continuation_fixture(self):
        """Real fixture from Bachmann1234/diff_cover#270 comment 1014926419."""
        source_head = "\n".join([
            "def hello_world_personalized(name, greeting='Hello'):",
            "    return f'{greeting}, {name}!'",
            "",
            "",
            "def other():",
            "    return 1",
            "",
            "def call_hello_world_personalized():",
            "    return hello_world_personalized(",
            "        name='Maciek',",
            "        greeting='Hiya',",
            "    )",
            "",
        ])
        diff = """diff --git a/sample.py b/sample.py
index 1111111..2222222 100644
--- a/sample.py
+++ b/sample.py
@@ -10,0 +11,1 @@
+        greeting='Hiya',
"""
        base = parse_coverage_py_lines(make_py_json({
            "sample.py": {"executed_lines": [1, 5, 8], "missing_lines": [2, 6, 9]},
        }))
        head = parse_coverage_py_lines(make_py_json({
            "sample.py": {"executed_lines": [1, 5, 8], "missing_lines": [2, 6, 9]},
        }))
        # Without --source-root: MUST stay unmapped with pct=None (never 100%)
        no_src = compare_python_diff(base, head, parse_git_diff(diff))
        self.assertEqual(no_src["summary"]["changed_unmapped"], 1)
        self.assertEqual(no_src["summary"]["changed_missed"], 0)
        self.assertIsNone(no_src["summary"]["changed_line_coverage_pct"])
        self.assertEqual(no_src["files"][0]["changed_unmapped"], [11])

        # With --source-root: AST maps line 11 -> statement start line 9 (missed) -> 0.0%
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "sample.py").write_text(source_head, encoding="utf-8")
            with_src = compare_python_diff(base, head, parse_git_diff(diff), source_root=Path(tmp).resolve())
        self.assertEqual(with_src["summary"]["changed_unmapped"], 0)
        self.assertEqual(with_src["summary"]["changed_missed"], 1)
        self.assertEqual(with_src["summary"]["changed_line_coverage_pct"], 0.0)
        row = with_src["files"][0]
        self.assertEqual(row["changed_missed"], [11])
        self.assertEqual(row["multiline_mappings"], [{"line": 11, "mapped_to": 9, "status": "missed"}])

        # Single-line rewrite consistency: also 0.0% on line 9
        diff_single = """diff --git a/sample.py b/sample.py
index 1111111..2222222 100644
--- a/sample.py
+++ b/sample.py
@@ -9,1 +9,1 @@
-    return hello_world_personalized(name='Maciek')
+    return hello_world_personalized(name='Maciek', greeting='Hiya')
"""
        single = compare_python_diff(base, head, parse_git_diff(diff_single))
        self.assertEqual(single["summary"]["changed_missed"], 1)
        self.assertEqual(single["summary"]["changed_line_coverage_pct"], 0.0)

    def test_multiline_signature_and_string_comment_safety(self):
        source = "\n".join([
            "def f(",
            "    a,",
            "    b,",
            "):",
            "    s = '''",
            "    # not a comment",
            "    '''",
            "    # real comment",
            "    return s",
            "",
        ])
        diff = """diff --git a/m.py b/m.py
--- a/m.py
+++ b/m.py
@@ -2,0 +3,1 @@
+    b,
@@ -4,0 +6,1 @@
+    # not a comment
@@ -5,0 +8,1 @@
+    # real comment
"""
        # Line 1 (def f) executed, line 5 (s = '''...) missed, line 9 (return s) missed
        base = parse_coverage_py_lines(make_py_json({
            "m.py": {"executed_lines": [1], "missing_lines": [4, 7]},
        }))
        head = parse_coverage_py_lines(make_py_json({
            "m.py": {"executed_lines": [1], "missing_lines": [5, 9]},
        }))
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "m.py").write_text(source, encoding="utf-8")
            report = compare_python_diff(base, head, parse_git_diff(diff), source_root=Path(tmp).resolve())
        row = report["files"][0]
        # Line 3 maps to def f( (line 1, covered)
        self.assertEqual(row["changed_covered"], [3])
        # Line 6 is inside triple-quoted string s = ''' (line 5, missed) — NOT skipped as comment!
        self.assertEqual(row["changed_missed"], [6])
        # Line 8 is a real comment — skipped as non-code
        self.assertEqual(row["changed_skipped_non_code"], [8])
        self.assertEqual(report["summary"]["changed_unmapped"], 0)

    def test_malformed_diffs_rejected(self):
        bad_diffs = [
            "not a diff at all\n",
            "diff --git a/x.py b/x.py\n--- a/x.py\n@@ -1,2 +1,2 @@\n line1\n",  # missing count
            "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ bad header @@\n",
            "diff --git a/x.py b/x.py\n--- a/x.py\n",  # missing +++
            "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,1 +1,1 @@\n?wat\n",
            # Duplicate target file
            "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,1 +1,1 @@\n-a\n+b\n"
            "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,1 +1,1 @@\n-a\n+c\n",
            # Overlapping hunks
            "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n"
            "@@ -1,3 +1,3 @@\n a\n b\n c\n@@ -2,2 +2,2 @@\n b\n c\n",
            # Hunk in binary entry
            "diff --git a/x.bin b/x.bin\nBinary files a/x.bin and b/x.bin differ\n@@ -1,1 +1,1 @@\n+x\n",
        ]
        for bad in bad_diffs:
            with self.subTest(diff=bad[:40]):
                with self.assertRaises(ValueError):
                    parse_git_diff(bad)

    def test_source_root_path_traversal_and_symlink_rejected(self):
        diff = """diff --git a/../escape.py b/../escape.py
--- a/../escape.py
+++ b/../escape.py
@@ -1,0 +2,1 @@
+x = 1
"""
        base = parse_coverage_py_lines(make_py_json({"../escape.py": {"executed_lines": [1], "missing_lines": []}}))
        head = parse_coverage_py_lines(make_py_json({"../escape.py": {"executed_lines": [1], "missing_lines": []}}))
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, "path traversal"):
                compare_python_diff(base, head, parse_git_diff(diff), source_root=Path(tmp).resolve())

        # Symlink escaping root
        diff_sym = """diff --git a/link.py b/link.py
--- a/link.py
+++ b/link.py
@@ -1,0 +2,1 @@
+x = 1
"""
        with tempfile.TemporaryDirectory() as root_dir, tempfile.TemporaryDirectory() as outside_dir:
            secret = Path(outside_dir) / "secret.py"
            secret.write_text("x = 1\ny = 2\n", encoding="utf-8")
            (Path(root_dir) / "link.py").symlink_to(secret)
            base_s = parse_coverage_py_lines(make_py_json({"link.py": {"executed_lines": [1], "missing_lines": []}}))
            head_s = parse_coverage_py_lines(make_py_json({"link.py": {"executed_lines": [1], "missing_lines": []}}))
            with self.assertRaisesRegex(ValueError, "outside --source-root"):
                compare_python_diff(base_s, head_s, parse_git_diff(diff_sym), source_root=Path(root_dir).resolve())

    def test_cli_integration_go_rejection_branch_notice_windows_and_xss_html(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            patch = t / "c.patch"
            patch.write_text(
                'diff --git "a/pkg/<script>.py" "b/pkg/<script>.py"\n'
                '--- "a/pkg/<script>.py"\n'
                '+++ "b/pkg/<script>.py"\n'
                "@@ -1,1 +1,2 @@\n"
                " a = 1\n"
                "+b = 2\n",
                encoding="utf-8",
            )
            bp = t / "base.json"
            hp = t / "head.json"
            bp.write_text(make_py_json({r"pkg\<script>.py": {"executed_lines": [1], "missing_lines": []}}, branch=True), encoding="utf-8")
            hp.write_text(make_py_json({r"pkg\<script>.py": {"executed_lines": [1, 2], "missing_lines": []}}, branch=True), encoding="utf-8")
            html_out = t / "diff.html"

            run = subprocess.run(
                CLI + [str(bp), str(hp), "--diff", str(patch), "--normalize-separators", "--json", "--html", str(html_out), "--min-coverage", "100"],
                capture_output=True, text=True,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            data = json.loads(run.stdout)
            self.assertTrue(data["branch_data_ignored"])
            self.assertEqual(data["summary"]["changed_covered"], 1)
            self.assertEqual(data["summary"]["changed_line_coverage_pct"], 100.0)

            html_text = html_out.read_text(encoding="utf-8")
            self.assertIn("default-src 'none'", html_text)
            self.assertNotIn("<script>", html_text)
            self.assertIn("&lt;script&gt;", html_text)

            # Threshold failure exit 1
            fail_thr = subprocess.run(
                CLI + [str(bp), str(hp), "--diff", str(patch), "--normalize-separators", "--max-drop-pp", "0", "--min-coverage", "100"],
                capture_output=True, text=True,
            )
            self.assertEqual(fail_thr.returncode, 0)
            bp.write_text(make_py_json({r"pkg\<script>.py": {"executed_lines": [1], "missing_lines": [2]}}, branch=True), encoding="utf-8")
            hp.write_text(make_py_json({r"pkg\<script>.py": {"executed_lines": [1], "missing_lines": [2]}}, branch=True), encoding="utf-8")
            fail_cov = subprocess.run(
                CLI + [str(bp), str(hp), "--diff", str(patch), "--normalize-separators", "--min-coverage", "50.0001"],
                capture_output=True, text=True,
            )
            self.assertEqual(fail_cov.returncode, 1)

            # Go profiles rejected with exit 2
            go_err = subprocess.run(CLI + [str(GO_BASE), str(GO_HEAD), "--diff", str(patch)], capture_output=True, text=True)
            self.assertEqual(go_err.returncode, 2)
            self.assertIn("requires Python coverage.py JSON", go_err.stderr)

            # Invalid flag combinations
            for bad_args in (
                [str(bp), "--source-root", str(t)],
                [str(bp), "--diff", str(patch)],
                [str(bp), str(hp), "--diff", str(patch), "--by-package"],
            ):
                res = subprocess.run(CLI + bad_args, capture_output=True, text=True)
                self.assertEqual(res.returncode, 2)

            # Text rendering smoke test (ensures no KeyError / formatting bug)
            text_run = subprocess.run(
                CLI + [str(bp), str(hp), "--diff", str(patch), "--normalize-separators"],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("Changed lines:", text_run.stdout)
            self.assertIn("branch data is present", text_run.stdout.lower())

    def test_quoted_octal_path_and_standalone_unified_diff_no_newline(self):
        diff = (
            '--- "a/dir/caf\\303\\251.py"\t2026-12-23 00:00:00\n'
            '+++ "b/dir/caf\\303\\251.py"\t2026-12-23 00:01:00\n'
            "@@ -1 +1 @@\n"
            "-x = 1\n"
            "\\ No newline at end of file\n"
            "+x = 2\n"
            "\\ No newline at end of file\n"
        )
        entries = parse_git_diff(diff)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].new_path, "dir/café.py")
        self.assertEqual(entries[0].hunks[0].added_lines, ((1, "x = 2"),))

    @unittest.skipUnless(HAS_COVERAGE, "coverage.py not installed")
    def test_real_coverage_py_multiline_and_git_diff_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)

            sample = repo / "sample.py"
            sample.write_text(
                "def greet(name, greeting='Hello'):\n"
                "    return f'{greeting}, {name}!'\n\n"
                "def call_greet():\n"
                "    return greet(\n"
                "        name='World',\n"
                "    )\n\n"
                "def helper():\n"
                "    return 42\n",
                encoding="utf-8",
            )
            test_py = repo / "test_sample.py"
            test_py.write_text("from sample import helper\nassert helper() == 42\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)

            base_json = Path(tmp) / "base.json"
            subprocess.run([sys.executable, "-m", "coverage", "run", "test_sample.py"], cwd=repo, check=True, capture_output=True)
            subprocess.run([sys.executable, "-m", "coverage", "json", "-o", str(base_json)], cwd=repo, check=True, capture_output=True)

            # Edit: add multiline kwarg in uncovered call_greet() (diff_cover#270 pattern)
            sample.write_text(
                "def greet(name, greeting='Hello'):\n"
                "    return f'{greeting}, {name}!'\n\n"
                "def call_greet():\n"
                "    return greet(\n"
                "        name='World',\n"
                "        greeting='Hi',\n"
                "    )\n\n"
                "def helper():\n"
                "    return 42\n",
                encoding="utf-8",
            )
            head_json = Path(tmp) / "head.json"
            subprocess.run([sys.executable, "-m", "coverage", "run", "test_sample.py"], cwd=repo, check=True, capture_output=True)
            subprocess.run([sys.executable, "-m", "coverage", "json", "-o", str(head_json)], cwd=repo, check=True, capture_output=True)
            patch_file = Path(tmp) / "pr.patch"
            diff_out = subprocess.run(["git", "diff", "-M"], cwd=repo, check=True, capture_output=True, text=True).stdout
            patch_file.write_text(diff_out, encoding="utf-8")

            # Without source-root: line 7 stays unmapped (pct None)
            r_no_src = subprocess.run(
                CLI + [str(base_json), str(head_json), "--diff", str(patch_file), "--json"],
                capture_output=True, text=True, check=True,
            )
            d_no_src = json.loads(r_no_src.stdout)
            self.assertEqual(d_no_src["summary"]["changed_unmapped"], 1)
            self.assertIsNone(d_no_src["summary"]["changed_line_coverage_pct"])

            # With source-root: maps line 7 -> call_greet's `return greet(` line 5 (missed) -> 0.0%
            r_src = subprocess.run(
                CLI + [str(base_json), str(head_json), "--diff", str(patch_file), "--source-root", str(repo.resolve()), "--json"],
                capture_output=True, text=True, check=True,
            )
            d_src = json.loads(r_src.stdout)
            self.assertEqual(d_src["summary"]["changed_missed"], 1)
            self.assertEqual(d_src["summary"]["changed_unmapped"], 0)
            self.assertEqual(d_src["summary"]["changed_line_coverage_pct"], 0.0)
            self.assertEqual(d_src["files"][0]["multiline_mappings"], [{"line": 7, "mapped_to": 5, "status": "missed"}])

            # Ensure library render helpers work cleanly on real output
            render_python_diff(d_src)
            html_out = render_python_diff_html(d_src)
            self.assertIn("0.00%", html_out)


if __name__ == "__main__":
    unittest.main()
