"""Safety regressions found after v0.7.0. Each failed on the released commit."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PY = ('{"meta":{"format":3,"version":"7.18.0","branch_coverage":false},'
      '"files":{"app.py":{"executed_lines":[1],"missing_lines":[]}}}')


def added_file(quoted):
    """A Git diff entry for a new one-line file whose quoted name is given."""
    return (f'diff --git "a/{quoted}" "b/{quoted}"\nnew file mode 100644\nindex 0000000..1111111\n'
            f'--- /dev/null\n+++ "b/{quoted}"\n@@ -0,0 +1 @@\n+y = 2\n')


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()

    def put(self, name, text):
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def run_py(self, script, *args, **kwargs):
        kwargs.setdefault("stdout", subprocess.PIPE)
        kwargs.setdefault("stderr", subprocess.PIPE)
        return subprocess.run([sys.executable, "-B", str(ROOT / script), *map(str, args)],
                              text=True, cwd=self.tmp, timeout=60, **kwargs)


class DiffTextOutput(Case):
    def test_patch_paths_cannot_start_a_command_or_reach_the_terminal(self):
        self.put("c.json", PY)
        self.put("p.patch", added_file(r"z\n::error title=X::fake\n.py")
                 + added_file(r"e\033[2Jred.py")
                 + 'diff --git "a/o\\n::warning::a.py" "b/n\\n::warning::b.py"\nsimilarity index 100%\n'
                   'rename from "o\\n::warning::a.py"\nrename to "n\\n::warning::b.py"\n')
        done = self.run_py("coverwhy.py", "c.json", "c.json", "--diff", "p.patch")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([line for line in done.stdout.splitlines() if line.lstrip().startswith("::")], [])
        self.assertNotIn("\x1b", done.stdout)
        self.assertIn(r"z\n::error title=X::fake\n.py", done.stdout)
        self.assertIn(r"o\n::warning::a.py -> n\n::warning::b.py", done.stdout)

    def test_source_warning_is_escaped(self):
        import pydiff

        report = {"before": [1, 1], "after": [1, 1], "unit": "executable lines", "delta_pp": 0.0,
                  "excluded_before": 0, "excluded_after": 0, "disjoint_paths": False,
                  "summary": dict.fromkeys(("changed_covered", "changed_missed", "changed_excluded",
                                            "changed_unmapped", "existing_newly_covered",
                                            "existing_lost_coverage", "newly_excluded", "no_longer_excluded",
                                            "deleted_covered", "deleted_missed", "deleted_excluded"), 0),
                  "renamed_files": [], "unmatched_diff_files": [], "files": [],
                  "source_warnings": ["a\n::error::w: source file not found"]}
        report["summary"]["changed_line_coverage_pct"] = None
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            pydiff.render_python_diff(report)
        self.assertNotIn("\n::error", out.getvalue())


if __name__ == "__main__":
    unittest.main()
