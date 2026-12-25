"""Action checks for v0.7.0. Each failing test is a confirmed defect."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# The Actions runner obeys "##[command]" anywhere in a stdout or stderr line, not only at its start.
COMMAND = "##[set-output name=after_pct;]100"


def coverage_py(name, **entry):
    return json.dumps({"meta": {"format": 3, "version": "7.13.1"}, "files": {name: entry}})


class ActionChecks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def put(self, name, text):
        (self.tmp / name).write_text(text, encoding="utf-8")
        return name

    def action(self, **inputs):
        env = {k: v for k, v in os.environ.items() if not k.startswith("COVER_")}
        env.update({f"COVER_{k}": v for k, v in inputs.items()})
        env.update(GITHUB_STEP_SUMMARY=str(self.tmp / "summary.md"), GITHUB_OUTPUT=str(self.tmp / "output"))
        return subprocess.run([sys.executable, "-I", "-B", str(ROOT / "summary.py")],
                              capture_output=True, text=True, cwd=self.tmp, env=env)

    def assert_no_command(self, result):
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertNotIn("##[", result.stdout + result.stderr)

    def test_lcov_error_does_not_emit_a_workflow_command(self):
        self.assert_no_command(self.action(HEAD=self.put("h.info", f"SF:{COMMAND}\nDA:1,1\n")))

    def test_json_error_does_not_emit_a_workflow_command(self):
        # Also in v0.6.3.
        self.assert_no_command(self.action(HEAD=self.put("h.json", coverage_py(COMMAND))))

    def test_dunder_file_names_are_not_rendered_as_bold(self):
        # Also in v0.6.3: GitHub shows pkg/__init__.py as "pkg/init.py" with "init" in bold.
        head = self.put("h.json", coverage_py("pkg/__init__.py", executed_lines=[1], missing_lines=[]))
        result = self.action(HEAD=head)
        self.assertEqual(result.returncode, 0, result.stderr)
        summary = (self.tmp / "summary.md").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"(?<!\\)__init(?<!\\)__", summary), summary)

    def test_huge_go_counts_are_an_input_error(self):
        # Also in v0.6.3: OverflowError traceback and exit 1, the threshold-failure code.
        size = "1" + "0" * 400
        base = self.put("b.out", f"mode: set\na:1.1,2.2 {size} 1\nb:1.1,2.2 {size} 0\n")
        head = self.put("h.out", "mode: set\na:1.1,2.2 1 1\n")
        result = self.action(BASE=base, HEAD=head)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotEqual(result.returncode, 1)

    def test_consumer_modules_do_not_shadow_the_action(self):
        for name in ("lcov", "cobertura", "diagnose", "coverwhy", "html", "json"):
            self.put(f"{name}.py", "raise SystemExit(77)\n")
        head = self.put("h.info", "SF:a\nDA:1,1\nend_of_record\n")
        result = self.action(BASE=head, HEAD=head)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
