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
from unittest import mock

import coverwhy
import summary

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


class OperationalErrors(Case):
    """Exit 1 means a failed check. A run that could not finish or report must exit 2."""

    def reports(self, count=1):
        lines = "".join(f"pkg/f{i}.go:1.1,2.2 1 1\n" for i in range(count))
        self.put("base.out", "mode: set\n" + lines)
        self.put("head.out", "mode: set\n" + lines.replace(" 1 1\n", " 2 1\n"))

    def assert_refused(self, done):
        self.assertEqual(done.returncode, 2, done.stderr)
        if done.stderr is not None:
            self.assertNotIn("Traceback", done.stderr)
            self.assertNotIn("Exception ignored", done.stderr)
            self.assertEqual(len(done.stderr.strip().splitlines()), 1, done.stderr)

    @unittest.skipUnless(os.path.exists("/dev/full"), "requires /dev/full (Linux)")
    def test_full_disk_under_stdout(self):
        for count in (1, 3000):
            self.reports(count)
            for extra, unbuffered in (((), ""), (("--json",), ""), ((), "1"), (("--json",), "1")):
                with self.subTest(count=count, extra=extra, unbuffered=unbuffered), open("/dev/full", "w") as full:
                    self.assert_refused(self.run_py("coverwhy.py", "base.out", "head.out", "--max-drop-pp", "0",
                                                    *extra, stdout=full,
                                                    env={**os.environ, "PYTHONUNBUFFERED": unbuffered}))
        # Unbuffered, argparse itself swallows the failed write, so only the buffered case is ours.
        with open("/dev/full", "w") as full:
            self.assert_refused(self.run_py("coverwhy.py", "--version", stdout=full,
                                            env={**os.environ, "PYTHONUNBUFFERED": ""}))

    @unittest.skipUnless(os.path.exists("/dev/full"), "requires /dev/full (Linux)")
    def test_full_disk_under_stderr_never_passes(self):
        self.reports()
        with open("/dev/full", "w") as full:  # nothing to say on stderr: the pass stands
            self.assertEqual(self.run_py("coverwhy.py", "base.out", "head.out", "--min-coverage", "100",
                                         stderr=full).returncode, 0)
        self.put("b/a.out", "mode: set\nf.go:1.1,2.2 1 1\n")
        self.put("b/gone.out", "mode: set\nf.go:1.1,2.2 1 1\n")
        self.put("h/a.out", "mode: set\nf.go:1.1,2.2 1 0\n")
        for minimum in ("0", "50"):  # passing with a warning, and failing
            with self.subTest(minimum=minimum), open("/dev/full", "w") as full:
                done = self.run_py("coverwhy.py", "b", "h", "--min-coverage", minimum, stderr=full)
                self.assertEqual(done.returncode, 2)

    @unittest.skipIf(os.name == "nt", "a closed descriptor is arranged with POSIX preexec_fn")
    def test_closed_stdout(self):
        self.reports()
        self.assert_refused(self.run_py("coverwhy.py", "base.out", "head.out", "--max-drop-pp", "0",
                                        stdout=None, preexec_fn=lambda: os.close(1)))

    @unittest.skipIf(os.name == "nt", "Windows reports a closed pipe as EINVAL, not BrokenPipeError")
    def test_closed_stderr_reader_keeps_the_verdict(self):
        self.put("b/a.out", "mode: set\nf.go:1.1,2.2 1 1\n")
        self.put("b/gone.out", "mode: set\nf.go:1.1,2.2 1 1\n")
        self.put("h/a.out", "mode: set\nf.go:1.1,2.2 1 0\n")
        for minimum, expected in (("0", 0), ("50", 1)):
            with self.subTest(minimum=minimum):
                read, write = os.pipe()
                os.close(read)
                try:
                    done = self.run_py("coverwhy.py", "b", "h", "--min-coverage", minimum, stderr=write)
                finally:
                    os.close(write)
                self.assertEqual(done.returncode, expected)

    def test_exhausted_memory_and_unprintable_totals(self):
        self.reports()
        args = [str(self.tmp / "base.out"), str(self.tmp / "head.out"), "--max-drop-pp", "0"]
        err = io.StringIO()
        with mock.patch.object(coverwhy, "read_profile", side_effect=MemoryError), \
                contextlib.redirect_stderr(err):
            self.assertEqual(coverwhy.main(args), 2)
        self.assertEqual(err.getvalue(), "coverwhy: error: out of memory\n")
        # Only operational errors are converted; a programming error stays visible.
        with mock.patch.object(coverwhy, "read_profile", side_effect=KeyError("bug")), \
                self.assertRaises(KeyError):
            coverwhy.main(args)

    @unittest.skipUnless(hasattr(sys, "set_int_max_str_digits"), "this Python has no integer digit limit")
    def test_totals_beyond_the_digit_limit(self):
        self.put("big.out", "mode: set\n" + "".join(f"a.go:{i}.1,{i}.2 {'9' * 4300} 1\n" for i in range(1, 12)))
        for extra in ((), ("--json",)):
            with self.subTest(extra=extra):
                self.assert_refused(self.run_py("coverwhy.py", "big.out", "big.out", *extra))

    def test_action_reports_operational_errors(self):
        self.reports()
        env = {"COVER_HEAD": str(self.tmp / "head.out"), "GITHUB_OUTPUT": str(self.tmp / "out"),
               "GITHUB_STEP_SUMMARY": str(self.tmp)}  # a directory cannot be appended to
        err = io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stderr(err):
            self.assertEqual(summary.main(), 2)
        self.assertEqual(len(err.getvalue().splitlines()), 1)
        with mock.patch.dict(os.environ, env), contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(summary, "read_profile", side_effect=MemoryError):
            self.assertEqual(summary.main(), 2)


if __name__ == "__main__":
    unittest.main()
