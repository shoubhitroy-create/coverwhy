"""Actual CLI contracts for the opt-in changed executable-line coverage threshold."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


def profile(files):
    return json.dumps({
        "meta": {"format": 3, "version": "7.13.4", "branch_coverage": False},
        "files": {name: {"executed_lines": hit, "missing_lines": miss}
                  for name, (hit, miss) in files.items()},
    })


PATCH = ("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1,3 +1,3 @@\n"
         "-a = 1\n-b = 1\n-c = 1\n+a = 2\n+b = 2\n+c = 2\n")
BINARY = ("diff --git a/b.py b/b.py\nindex 1..2 100644\n"
          "Binary files a/b.py and b/b.py differ\n")
COPY = ("diff --git a/a.py b/copied.py\nsimilarity index 100%\n"
        "copy from a.py\ncopy to copied.py\n")


class ChangedGate(unittest.TestCase):
    def run_cli(self, base, head, patch, *args, with_diff=True):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / "base.json").write_text(profile(base))
            (p / "head.json").write_text(profile(head))
            (p / "patch.diff").write_text(patch)
            command = [sys.executable, str(Path(__file__).with_name("coverwhy.py")),
                       str(p / "base.json"), str(p / "head.json"), "--json"]
            if with_diff:
                command.extend(["--diff", str(p / "patch.diff")])
            return subprocess.run(command + list(args), capture_output=True, text=True)

    def test_overall_gate_is_not_the_changed_gate(self):
        base = {"a.py": ([1, 2, 3], []), "other.py": (list(range(1, 101)), [])}
        head = {**base, "a.py": ([1], [2, 3])}
        prior = self.run_cli(base, head, PATCH, "--min-coverage", "90")
        self.assertEqual(prior.returncode, 0, prior.stderr)
        changed = self.run_cli(base, head, PATCH, "--min-coverage", "90", "--min-changed-coverage", "90")
        self.assertEqual(changed.returncode, 1, changed.stderr)
        result = json.loads(changed.stdout)
        self.assertEqual(result["changed_line_gate"]["status"], "fail")
        self.assertTrue(result["changed_line_gate"]["complete"])
        self.assertEqual((result["changed_line_gate"]["covered"], result["changed_line_gate"]["measured"]), (1, 3))

    def test_exact_fraction_boundary(self):
        base = {"a.py": ([1, 2, 3], [])}
        head = {"a.py": ([1, 2], [3])}
        for threshold, rc in (("66.6666666666666666", 0), ("66.6666666666666667", 1), ("0", 0), ("100", 1)):
            result = self.run_cli(base, head, PATCH, "--min-changed-coverage", threshold)
            self.assertEqual(result.returncode, rc, result.stderr)
        result = self.run_cli(base, head, PATCH, "--min-changed-coverage", "101")
        self.assertEqual(result.returncode, 2)

    def test_unmeasured_changed_line_cannot_pass_even_zero(self):
        base = {"a.py": ([1, 2, 3], [])}
        head = {"a.py": ([1, 2], [])}
        result = self.run_cli(base, head, PATCH, "--min-changed-coverage", "0")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("unmapped", result.stderr)

    def test_no_changed_measurement_not_a_pass(self):
        files = {"a.py": ([1, 2, 3], [])}
        result = self.run_cli(files, files, "", "--min-changed-coverage", "0")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("no measured changed", result.stderr)

    def test_binary_measured_or_unmeasured_requires_explicit_exclusion(self):
        files = {"a.py": ([1, 2, 3], [])}
        for include in (False, True):
            report = {**files, "b.py": ([1], [])} if include else files
            result = self.run_cli(report, report, PATCH + BINARY, "--min-changed-coverage", "100")
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("binary", result.stderr)
            output = json.loads(result.stdout)
            self.assertIsNone(output["summary"]["changed_line_coverage_pct"])
            self.assertFalse(output["changed_line_gate"]["complete"])
            excluded = self.run_cli(report, report, PATCH + BINARY, "--exclude", "b.py",
                                    "--min-changed-coverage", "100")
            self.assertEqual(excluded.returncode, 0, excluded.stderr)

    def test_copy_without_full_text_requires_regenerating_patch(self):
        base = {"a.py": ([1, 2, 3], [])}
        head = {**base, "copied.py": ([1], [2, 3])}
        result = self.run_cli(base, head, PATCH + COPY, "--min-changed-coverage", "100")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("copy", result.stderr)

    def test_html_exposes_incomplete_gate_and_escapes_file_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            data = profile({"a.py": ([1, 2, 3], [])})
            (p / "base.json").write_text(data)
            (p / "head.json").write_text(data)
            (p / "patch.diff").write_text(PATCH + BINARY.replace("b.py", "b<unsafe>.py"))
            command = [sys.executable, str(Path(__file__).with_name("coverwhy.py")),
                       str(p / "base.json"), str(p / "head.json"), "--diff", str(p / "patch.diff"),
                       "--min-changed-coverage", "100", "--html", str(p / "result.html")]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            page = (p / "result.html").read_text()
            self.assertIn("Changed-line gate: fail", page)
            self.assertIn("b&lt;unsafe&gt;.py", page)
            self.assertNotIn("b<unsafe>.py", page)

    def test_explicit_source_root_must_contain_changed_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            data = profile({"a.py": ([1, 2, 3], [])})
            (p / "base.json").write_text(data)
            (p / "head.json").write_text(data)
            (p / "patch.diff").write_text(PATCH)
            command = [sys.executable, str(Path(__file__).with_name("coverwhy.py")),
                       str(p / "base.json"), str(p / "head.json"), "--diff", str(p / "patch.diff"),
                       "--min-changed-coverage", "100", "--source-root", str(p.resolve()), "--json"]
            missing = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(missing.returncode, 1, missing.stderr)
            self.assertIn("source verification incomplete", missing.stderr)
            self.assertFalse(json.loads(missing.stdout)["changed_line_gate"]["complete"])
            (p / "a.py").write_text("a = 2\nb = 2\nc = 2\n")
            verified = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(verified.returncode, 0, verified.stderr)
            (p / "a.py").write_text("stale = 1\nb = 2\nc = 2\n")
            stale = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(stale.returncode, 2, stale.stderr)

    def test_wrong_mode_is_usage_error(self):
        files = {"a.py": ([1, 2, 3], [])}
        result = self.run_cli(files, files, PATCH, "--min-changed-coverage", "80", with_diff=False)
        self.assertEqual(result.returncode, 2)
        self.assertIn("--diff", result.stderr)


if __name__ == "__main__":
    unittest.main()
