"""Ordinary local portfolio preparation against real downstream CLI contracts."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / "examples/local-portfolio-workflow/prepare_review.py"


class PreparePortfolioReview(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="cw-prepare-")
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.member_args = []
        self.junit_args = []
        self.env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(ROOT), os.environ.get("PYTHONPATH", ""))),
                        PYTHONDONTWRITEBYTECODE="1")
        for project in ("api", "web"):
            folder = self.work / project
            folder.mkdir()
            db = folder / "history.sqlite"
            self.cli("coverwhy_history", "init", "--db", db)
            context = ("--db", db, "--project", project, "--branch", "main", "--scope", "unit")
            for side, day, hit in (("base", 1, 0), ("head", 2, 1)):
                cov = folder / f"{side}.info"
                cov.write_text(f"SF:x.py\nDA:1,1\nDA:2,{hit}\nLF:2\nLH:{1+hit}\nend_of_record\n")
                junit = folder / f"{side}.xml"
                second = '<skipped/>' if not hit else ''
                junit.write_text(f'<testsuite name="S" tests="2" skipped="{1-hit}"><testcase classname="C" name="one"/><testcase classname="C" name="two">{second}</testcase></testsuite>')
                self.cli("coverwhy_history", "record", *context, "--run-id", side, "--commit", str(day)*40,
                         "--observed-at", f"2026-01-0{day}T00:00:00Z", "--ci-state", "passed", "--complete",
                         "--coverage", cov, "--tests", junit)
            endpoint = folder / "endpoints.json"
            endpoint.write_bytes(self.cli("coverwhy_history", "compare", *context, "--base-run-id", "base", "--head-run-id", "head").stdout)
            self.member_args += ["--member", project, "main", "unit", "-", "lines", "base", "head", f"{project}/endpoints.json"]
            self.junit_args += ["--junit", project, f"{project}/base.xml", f"{project}/head.xml"]

    def run_command(self, command, expect=0, cwd=None):
        proc = subprocess.run([str(x) for x in command], cwd=cwd or self.work, env=self.env,
                              capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, expect, proc.stderr.decode())
        return proc

    def cli(self, module, *args, expect=0, cwd=None):
        return self.run_command([sys.executable, "-B", "-m", module, *args], expect=expect, cwd=cwd)

    def prepare(self, output, junit=None, expect=0):
        return self.run_command([sys.executable, "-B", SCRIPT, "--output", output, *self.member_args,
                                 *(self.junit_args if junit is None else junit),
                                 "--same-scope-per-project"], expect=expect)

    def saved(self, output, expect=0):
        args = json.loads((output / "review-arguments.json").read_bytes())
        return json.loads(self.cli("coverwhy_portfolio_review", *args, expect=expect, cwd=output).stdout)

    def test_explicit_relative_inputs_replay_from_new_cwd(self):
        output = self.work / "prepared"
        receipt = json.loads(self.prepare(output).stdout)
        self.assertEqual(receipt["status"], "observations")
        self.assertEqual(receipt["endpoint_alignment"], "not_established")
        result = self.saved(output)
        row, = result["coverage_endpoint_report"]["coverage_cohorts"]
        self.assertEqual([row["base"]["covered"], row["base"]["measured"]], [2, 4])
        self.assertEqual([row["head"]["covered"], row["head"]["measured"]], [4, 4])
        self.assertEqual(result["junit_window_report"]["totals"]["recorded_known_pass_or_adverse"], {"adverse": 0, "known": 6})
        manifest = json.loads((output / "tests-manifest.json").read_bytes())
        self.assertEqual(manifest["projects"][0]["reports"], [str(self.work / "api/base.xml"), str(self.work / "api/head.xml")])

    def test_missing_explicit_slot_is_preserved(self):
        output = self.work / "gap"
        junit = self.junit_args[:-1] + ["-", self.junit_args[-1]]
        receipt = json.loads(self.prepare(output, junit, expect=2).stdout)
        self.assertEqual(receipt["status"], "evidence_incomplete")
        result = self.saved(output, expect=2)
        self.assertEqual(result["coverage_endpoint_report"]["coverage_cohorts"][0]["status"], "observed_delta")
        manifest = json.loads((output / "tests-manifest.json").read_bytes())
        self.assertIsNone(manifest["projects"][1]["reports"][1])

    def test_label_mismatch_creates_no_directory(self):
        output = self.work / "wrong"
        junit = list(self.junit_args)
        junit[5] = "other"
        result = self.prepare(output, junit, expect=2)
        self.assertFalse(output.exists())
        self.assertTrue(result.stderr)


if __name__ == "__main__":
    unittest.main()
