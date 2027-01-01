"""Genuine coverage.py JSON and Git patch omission controls."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_policy_required_shard_native import native_json_file

ROOT = Path(__file__).resolve().parent
GIT = shutil.which("git")
BASE = "def answer():\n    return 1\n"


@unittest.skipUnless(GIT and importlib.util.find_spec("coverage"), "native Git and coverage.py unavailable")
class NativePythonUnmeasured(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.env = {**{k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                    "PYTHONPATH": str(ROOT), "PYTHONDONTWRITEBYTECODE": "1",
                    "GIT_AUTHOR_NAME": "Controlled fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
                    "GIT_COMMITTER_NAME": "Controlled fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid"}

    def run_tool(self, args, rc=0):
        got = subprocess.run(list(map(str, args)), cwd=self.root, env=self.env, capture_output=True, check=False, timeout=30)
        self.assertEqual(got.returncode, rc, (args, got.stdout, got.stderr))
        return got.stdout

    def git(self, *args):
        return self.run_tool([GIT, *args]).decode().strip()

    def write(self, name, text):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def native(self, name="coverage.json"):
        self.run_tool([sys.executable, "-m", "coverage", "run", "--source=src", "run.py"])
        self.run_tool([sys.executable, "-m", "coverage", "json", "-o", name])
        return native_json_file(self.root / name, "src/calc.py")

    def start(self, flags=None, **gates):
        self.git("init", "-q")
        self.write("src/calc.py", BASE)
        self.write("run.py", "from src.calc import answer\nassert answer() > 0\n")
        cfg = {"schema_version": 1, "flags": flags or {"unit": {"format": "coverage-py", "reports": ["coverage.json"]}}, **gates}
        self.write("coverwhy.json", json.dumps(cfg))
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD")
        self.head = self.base
        self.native()
        self.base_report = (self.root / "coverage.json").read_bytes()

    def change(self, text, filename="src/calc.py"):
        self.write(filename, text)
        self.git("add", filename)
        self.git("commit", "-qm", "head")
        self.head = self.git("rev-parse", "HEAD")

    def gate(self, rc, *args, diff=True):
        cmd = [sys.executable, "-B", "-m", "coverwhy_policy", "--config", "coverwhy.json",
               "--expect-tested-commit", self.head, "--policy-commit", self.base, "--json"]
        if diff:
            cmd += ["--git-base", self.base]
        return json.loads(self.run_tool([*cmd, *args], rc))

    def patch(self, result, scope="total"):
        return next(c for c in result["checks"] if c["scope"] == scope and c["kind"] == "patch")

    def test_stale_native_json_false_green_now_inconclusive(self):
        self.start(patch={"min": "100"})
        self.gate(0, "--save-snapshot", "baseline.json", "--advisory")
        self.change("def answer():\n    return 2\n\ndef extra():\n    return 3\n")
        fresh = self.native()
        self.assertIn(5, fresh["missing_lines"])
        honest = self.gate(1, "--baseline", "baseline.json", "--expect-baseline-commit", self.base)
        self.assertEqual((honest["verdict"], self.patch(honest)["actual"]), ("fail", "66.66"))
        self.assertEqual(honest["patch_files"]["src/calc.py"]["uncovered"], [5])
        (self.root / "coverage.json").write_bytes(self.base_report)
        stale = self.gate(1, "--baseline", "baseline.json", "--expect-baseline-commit", self.base)
        self.assertEqual((stale["verdict"], self.patch(stale)["status"], self.patch(stale)["actual"]),
                         ("inconclusive", "inconclusive", None))
        self.assertEqual(stale["patch_files"]["src/calc.py"]["unmeasured"], [3,4,5])
        self.assertIn("explicitly excluded", stale["problems"][0]["reason"])

    def test_explicit_native_pragma_exclusion_is_not_assumed_from_text(self):
        self.start(patch={"min": "100"})
        self.change("def answer():\n    return 2\nx = 3  # pragma: no cover\n")
        fresh = self.native()
        self.assertIn(3, fresh["excluded_lines"])
        result = self.gate(0)
        self.assertEqual(self.patch(result)["status"], "pass")
        self.assertEqual(result["patch_files"]["src/calc.py"]["unmeasured"], [3])
        (self.root / "coverage.json").write_bytes(self.base_report)
        self.assertEqual(self.patch(self.gate(1))["status"], "inconclusive")

    def test_conflicting_native_exclusions_across_reports_and_flags(self):
        for same_flag in (True, False):
            with self.subTest(same_flag=same_flag):
                # Separate source repository for each topology.
                if same_flag is False:
                    self.setUp()
                if same_flag:
                    flags = {"unit": {"format": "coverage-py", "reports": ["coverage.json", "other.json"], "expected_reports": 2}}
                    components = {}
                else:
                    flags = {n: {"format": "coverage-py", "reports": [r]} for n,r in (("fresh","coverage.json"),("stale","other.json"))}
                    components = {"fresh": {"paths": ["src/**"], "flags": ["fresh"], "patch":{"min":"100"}}}
                self.start(flags, patch={"min": "100"}, components=components)
                self.change("def answer():\n    return 2\nx = 3  # pragma: no cover\n")
                fresh = self.native()
                self.assertIn(3, fresh["excluded_lines"])
                (self.root / "other.json").write_bytes(self.base_report)
                result = self.gate(1)
                self.assertEqual(self.patch(result)["status"], "inconclusive")
                if not same_flag:
                    self.assertEqual(self.patch(result,"component:fresh")["status"], "pass")

    def test_fresh_multiline_decorator_comments_and_docstrings(self):
        self.start(patch={"min":"100"})
        self.change("""# A comment
def decorator(fn):
    return fn
@decorator
def answer():
    \"\"\"Example
    body docstring.
    \"\"\"
    # Another comment.
    return (
        2
        + 1
    )
""")
        fresh=self.native()
        result=self.gate(0)
        self.assertFalse(result["problems"])
        self.assertEqual(self.patch(result)["status"],"pass")
        self.assertTrue(result["patch_files"]["src/calc.py"]["unmeasured"])
        self.assertFalse(fresh["missing_lines"])

    def test_no_diff_does_not_invent_patch_evidence(self):
        self.start(project={"min":"100"})
        unchanged=self.gate(0,diff=False)
        self.assertIsNone(unchanged["patch_files"])
        self.change("def answer():\n    return 2\n")
        self.native()
        same=self.gate(0,diff=False)
        self.assertIsNone(same["patch_files"])
        self.assertEqual(same["verdict"],"pass")

    def test_missing_new_source_still_blocks(self):
        self.start(patch={"min":"100"})
        self.change("def extra():\n    return 3\n","src/new.py")
        result=self.gate(1)
        self.assertEqual(self.patch(result)["status"],"inconclusive")
        self.assertTrue(any(p["path"]=="src/new.py" and "absent from every report" in p["reason"] for p in result["problems"]))

    def test_native_annotated_value_omission(self):
        self.start(patch={"min": "100"})
        self.change("def answer():\n    return 2\n\ndef extra():\n    value: int = 3\n")
        fresh = self.native()
        self.assertIn(5, fresh["missing_lines"])
        result = self.gate(1)
        self.assertEqual((self.patch(result)["status"], self.patch(result)["actual"]), ("fail", "66.66"))
        (self.root / "coverage.json").write_bytes(self.base_report)
        result = self.gate(1)
        self.assertEqual((self.patch(result)["status"], self.patch(result)["actual"]), ("inconclusive", None))
        self.assertIn(5, result["patch_files"]["src/calc.py"]["unmeasured"])

    def test_native_annotation_without_runtime_value(self):
        self.start(patch={"min": "100"})
        self.change("def answer():\n    value: int\n    return 2\n")
        fresh = self.native()
        result = self.gate(0)
        self.assertEqual(self.patch(result)["status"], "pass")
        if 2 not in fresh["executed_lines"]:
            self.assertIn(2, result["patch_files"]["src/calc.py"]["unmeasured"])

    def test_native_annotated_value_explicit_exclusion(self):
        self.start(patch={"min": "100"})
        self.change("def answer():\n    return 2\nvalue: int = 3  # pragma: no cover\n")
        fresh = self.native()
        self.assertIn(3, fresh["excluded_lines"])
        self.assertEqual(self.patch(self.gate(0))["status"], "pass")
        (self.root / "coverage.json").write_bytes(self.base_report)
        self.assertEqual(self.patch(self.gate(1))["status"], "inconclusive")

    def test_native_sole_function_pass_omission(self):
        self.start(patch={"min": "100"})
        self.change("def answer():\n    return 2\n\ndef extra():\n    pass\n")
        fresh = self.native()
        self.assertIn(5, fresh["missing_lines"])
        result = self.gate(1)
        self.assertEqual((self.patch(result)["status"], self.patch(result)["actual"]), ("fail", "66.66"))
        (self.root / "coverage.json").write_bytes(self.base_report)
        result = self.gate(1)
        self.assertEqual((self.patch(result)["status"], self.patch(result)["actual"]), ("inconclusive", None))
        self.assertIn(5, result["patch_files"]["src/calc.py"]["unmeasured"])

    def test_native_sole_function_pass_explicit_exclusion(self):
        self.start(patch={"min": "100"})
        self.change("def answer():\n    return 2\n\ndef extra():\n    pass  # pragma: no cover\n")
        fresh = self.native()
        self.assertIn(5, fresh["excluded_lines"])
        self.assertEqual(self.patch(self.gate(0))["status"], "pass")
        (self.root / "coverage.json").write_bytes(self.base_report)
        self.assertEqual(self.patch(self.gate(1))["status"], "inconclusive")

    def test_native_other_pass_may_be_optimized_away(self):
        for source, line in (
            ("def answer():\n    if True:\n        pass\n    return 2\n", 3),
            ("def answer():\n    \"\"\"notes\"\"\"\n    pass\n    return 2\n", 3),
            ("def answer():\n    return 2\n    pass\n", 3),
        ):
            with self.subTest(source=source):
                self.setUp()
                self.start(patch={"min": "100"})
                self.change(source)
                fresh = self.native()
                self.assertNotIn(line, fresh["missing_lines"])
                result = self.gate(0)
                expected = "covered" if line in fresh["executed_lines"] else "unmeasured"
                self.assertIn(line, result["patch_files"]["src/calc.py"][expected])
                self.assertEqual(self.patch(result)["status"], "pass")

    def test_native_async_sole_pass_omission_and_exclusion(self):
        for exclusion in (False, True):
            with self.subTest(exclusion=exclusion):
                self.setUp()
                self.start(patch={"min": "100"})
                body = "    pass" + ("  # pragma: no cover" if exclusion else "")
                self.change("def answer():\n    return 2\n\nasync def extra():\n" + body + "\n")
                fresh = self.native()
                if exclusion:
                    self.assertIn(5, fresh["excluded_lines"])
                    self.assertEqual(self.patch(self.gate(0))["status"], "pass")
                else:
                    self.assertIn(5, fresh["missing_lines"])
                    result = self.gate(1)
                    self.assertEqual((self.patch(result)["status"], self.patch(result)["actual"]), ("fail", "66.66"))
                (self.root / "coverage.json").write_bytes(self.base_report)
                result = self.gate(1)
                self.assertEqual((self.patch(result)["status"], self.patch(result)["actual"]), ("inconclusive", None))

    def test_native_multiline_signature_inline_pass_is_not_separate(self):
        for keyword in ("def", "async def"):
            with self.subTest(keyword=keyword):
                self.setUp()
                self.start(patch={"min": "100"})
                self.change("def answer():\n    return 2\n\n" + keyword + " extra(\n): pass  # inline\n")
                fresh = self.native()
                self.assertNotIn(5, fresh["missing_lines"])
                self.assertNotIn(5, fresh["executed_lines"])
                result = self.gate(0)
                self.assertEqual(self.patch(result)["status"], "pass")
                self.assertIn(5, result["patch_files"]["src/calc.py"]["unmeasured"])

    def test_native_separate_pass_with_tabs_and_encoded_comment(self):
        for keyword in ("def", "async def"):
            with self.subTest(keyword=keyword):
                self.setUp()
                self.start(patch={"min": "100"})
                self.change("# coding: utf-8\ndef answer():\n    return 2\n\n" + keyword
                            + " extra(\n):\n\t# café\n\tpass  # note\n")
                fresh = self.native()
                self.assertIn(8, fresh["missing_lines"])
                self.assertEqual(self.patch(self.gate(1))["status"], "fail")
                (self.root / "coverage.json").write_bytes(self.base_report)
                result = self.gate(1)
                self.assertEqual(self.patch(result)["status"], "inconclusive")

    def test_native_optimized_unreachable_body_not_assumed_executable(self):
        self.start(patch={"min":"100"})
        self.change("def answer():\n    return 2\n    dead = 3\n")
        fresh=self.native()
        # Python/coverage.py versions legitimately disagree on whether an
        # optimized unreachable statement is reported as missing or omitted.
        # Honor the actual producer rather than impose the host interpreter.
        self.assertNotIn(3, fresh["executed_lines"])
        if 3 in fresh["missing_lines"]:
            result=self.gate(1)
            self.assertIn(3,result["patch_files"]["src/calc.py"]["uncovered"])
            self.assertEqual(self.patch(result)["status"],"fail")
        else:
            result=self.gate(0)
            self.assertEqual(result["patch_files"]["src/calc.py"]["unmeasured"],[3])
            self.assertEqual(self.patch(result)["status"],"pass")
        self.assertFalse(result["problems"])


if __name__=="__main__":
    unittest.main()
