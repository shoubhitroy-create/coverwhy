"""Red-team regressions for v0.7.0. Each expectedFailure is a confirmed, unfixed defect."""
import json
import os
import subprocess
import sys
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest import mock

import coverwhy
import testhealth

ROOT = Path(__file__).resolve().parent
GO = "mode: set\nf.go:1.1,2.2 1 1\n"
COB = ('<coverage><packages><package><classes><class filename="a"><lines>'
       '<line number="1" hits="{}"/></lines></class></classes></package></packages></coverage>')


class SecurityRegressions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def put(self, name, text):
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_py(self, script, *args, **kwargs):
        return subprocess.run([sys.executable, "-B", str(ROOT / script), *map(str, args)],
                              capture_output=True, text=True, cwd=self.tmp, **kwargs)

    @unittest.expectedFailure
    def test_long_namespace_is_not_quadratic(self):
        # About 4 MB of input; currently well over a minute.
        path = self.put("ns.xml", '<coverage xmlns="%s"><packages/>%s</coverage>'
                        % ("u" * 4_000_000, "<a/>" * 40_000))
        try:
            result = self.run_py("coverwhy.py", path, timeout=10)
        except subprocess.TimeoutExpired:
            self.fail("parsing did not finish in 10 seconds")
        self.assertEqual(result.returncode, 2)

    @unittest.expectedFailure
    def test_oversized_lcov_is_not_read_whole(self):
        path = self.put("big.info", "SF:a\n" + "DA:1,1\n" * 700_000)
        with mock.patch.object(coverwhy, "MAX_REPORT_BYTES", 1000):
            tracemalloc.start()
            try:
                with self.assertRaises(ValueError):
                    coverwhy.read_profile(path, fmt="lcov")
                peak = tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()
        self.assertLess(peak, 2_000_000)

    @unittest.expectedFailure
    def test_clover_file_does_not_abort_directory_comparison(self):
        for side in ("base", "head"):
            self.put(f"{side}/c.out", GO)
            self.put(f"{side}/clover.xml", '<coverage clover="3.2.0"><project/></coverage>')
        result = self.run_py("coverwhy.py", "base", "head")
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.expectedFailure
    def test_long_xml_prolog_does_not_skip_a_report(self):
        for side, hits in (("base", 1), ("head", 0)):
            self.put(f"{side}/c.out", GO)
            self.put(f"{side}/c.xml", "<!--" + "x" * 5000 + "-->" + COB.format(hits))
        result = self.run_py("coverwhy.py", "base", "head", "--max-drop-pp", "0")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    @unittest.expectedFailure
    def test_step_summary_notes_do_not_render_markdown(self):
        report = self.put("e.info", "SF:![p](https://x.invalid/p.png)\nDA:1,1\nLF:9\nend_of_record\n")
        env = dict(os.environ, COVER_HEAD=str(report), COVER_BASE=str(report),
                   GITHUB_STEP_SUMMARY=str(self.tmp / "summary.md"),
                   GITHUB_OUTPUT=str(self.tmp / "output"))
        for key in ("COVER_FORMAT", "COVER_EXCLUDE", "COVER_STRICT", "COVER_NORMALIZE",
                    "COVER_BY_PACKAGE", "COVER_MIN_COVERAGE", "COVER_MAX_DROP_PP"):
            env.pop(key, None)
        result = self.run_py("summary.py", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("![p](", (self.tmp / "summary.md").read_text(encoding="utf-8"))

    @unittest.expectedFailure
    def test_deeply_nested_json_is_a_usage_error(self):
        result = self.run_py("coverwhy.py", self.put("deep.json", '{"a":' * 100_000))
        self.assertEqual(result.returncode, 2, result.stderr[-200:])
        self.assertNotIn("Traceback", result.stderr)

    @unittest.expectedFailure
    def test_test_report_output_is_bounded(self):
        opened = "".join(f'<testsuite name="{"n" * 2000}{i}">' for i in range(30))
        cases = "".join(f'<testcase classname="c" name="t{i}"/>' for i in range(1000))
        base = testhealth.read_report(self.put("a.xml", opened + cases + "</testsuite>" * 30))
        head = testhealth.read_report(self.put("b.xml", '<testsuite name="s"/>'))
        # About 90 KB of input.
        self.assertLess(len(json.dumps(testhealth.compare_reports(base, head))), 32 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
