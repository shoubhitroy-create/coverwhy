"""Unified candidate-only fully covered line metric, separate gates and outputs."""
from __future__ import annotations

from contextlib import redirect_stdout, redirect_stderr
from copy import deepcopy
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from coverwhy_candidate_diff import main
from coverwhy_diff_review_summary import render_markdown
from coverwhy_report_writer import write_reports

ROOT = Path(__file__).resolve().parent
FIX = ROOT / "examples/branch-line-adapters"


class UnifiedFullBranchCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)

    def cli(self, *extra, report=None, fmt="cobertura", source=True, stdout_json=True):
        command = [sys.executable, "-B", str(ROOT/"coverwhy_candidate_diff.py"),
                   str(report or FIX/"head.xml"), "--format", fmt, "--diff", str(FIX/"patch.diff")]
        if source:
            command.extend(["--source-root", str(FIX)])
        if stdout_json:
            command.append("--json")
        return subprocess.run(command + list(extra), capture_output=True, text=True)

    def obj(self, proc, rc):
        self.assertEqual(proc.returncode, rc, proc.stderr)
        return json.loads(proc.stdout)

    def test_legacy_shape_and_standalone_api_unchanged(self):
        old = self.obj(self.cli("--min-changed-coverage", "100"), 0)
        self.assertNotIn("fully_covered_line_evidence", old)
        self.assertNotIn("fully_covered_line_gate", old)
        proc = subprocess.run([sys.executable, "-B", "-m", "coverwhy_full_branch_lines", str(FIX/"head.xml"),
                               "--format", "cobertura", "--diff", str(FIX/"patch.diff"), "--source-root", str(FIX),
                               "--min-fully-covered-changed-lines", "50"], capture_output=True, text=True, cwd=ROOT)
        standalone = self.obj(proc, 0)
        standalone_gate = standalone.pop("fully_covered_line_gate")
        unified = self.obj(self.cli("--min-fully-covered-changed-lines", "50"), 0)
        unified_gate = unified["fully_covered_line_gate"]
        self.assertEqual(unified["fully_covered_line_evidence"], standalone)
        self.assertEqual({k: v for k, v in unified_gate.items() if k != "failures"}, standalone_gate)

    def test_one_native_input_distinct_three_metrics(self):
        v = self.obj(self.cli("--min-changed-coverage", "100", "--min-changed-branch-coverage", "50",
                              "--min-fully-covered-changed-lines", "50.0000000001"), 1)
        self.assertEqual(v["changed_line_gate"]["status"], "pass")
        self.assertEqual(v["changed_branch_gate"]["status"], "pass")
        g = v["fully_covered_line_gate"]
        self.assertTrue(g["complete"])
        self.assertEqual((g["covered"], g["measured"], g["status"]), (1, 2, "fail"))
        self.assertEqual(v["fully_covered_line_evidence"]["coverage_percent"], "50.00")
        v = self.obj(self.cli("--min-changed-branch-coverage", "50.0001",
                              "--min-fully-covered-changed-lines", "50"), 1)
        self.assertEqual(v["changed_branch_gate"]["status"], "fail")
        self.assertEqual(v["fully_covered_line_gate"]["status"], "pass")

    def test_advisory_text_and_json(self):
        v = self.obj(self.cli("--fully-covered-changed-lines"), 0)
        self.assertNotIn("fully_covered_line_gate", v)
        self.assertEqual(v["fully_covered_line_evidence"]["counts"]["fully_covered"], 1)
        q = self.cli("--fully-covered-changed-lines", stdout_json=False)
        self.assertEqual(q.returncode, 0, q.stderr)
        self.assertIn("Fully covered changed lines", q.stdout)
        self.assertIn("not fully covered [2]", q.stdout)

    def test_all_three_formats_preserve_failed_gate_and_safe_output(self):
        paths = {fmt: self.out/f"review.{suffix}" for fmt, suffix in (("json","json"),("markdown","md"),("html","html"))}
        flags = [item for fmt,p in paths.items() for item in ("--"+fmt+"-file",str(p))]
        v = self.obj(self.cli("--min-fully-covered-changed-lines","100",*flags),1)
        self.assertEqual(json.loads(paths["json"].read_text()),v)
        md = paths["markdown"].read_text()
        html = paths["html"].read_text()
        for body in (md, html):
            self.assertIn("Fully covered changed-line gate",body)
            self.assertIn("FAIL",body)
        self.assertIn("Content-Security-Policy", html)
        self.assertNotIn("<script", html)
        before = paths["json"].read_bytes()
        self.assertEqual(self.cli("--min-fully-covered-changed-lines","100",*flags).returncode,2)
        self.assertEqual(paths["json"].read_bytes(),before)

    def test_policy_explicit_exact_threshold_and_override(self):
        p = self.out/"policy.json"
        p.write_text(json.dumps({"schema":1,"min_fully_covered_changed_lines":"51"}))
        v = self.obj(self.cli("--config-file",str(p)),1)
        self.assertEqual(v["fully_covered_line_gate"]["threshold"],"51")
        self.assertEqual(v["config_receipt"]["effective_options"]["min_fully_covered_changed_lines"],"51")
        v = self.obj(self.cli("--config-file",str(p),"--min-fully-covered-changed-lines","50"),0)
        self.assertIn("min_fully_covered_changed_lines",v["config_receipt"]["cli_overrides"])
        p.write_text(json.dumps({"schema":1,"min_fully_covered_changed_lines":51}))
        self.assertEqual(self.cli("--config-file",str(p),"--min-fully-covered-changed-lines","50").returncode,2)

    def test_no_source_incomplete_cannot_pass_zero(self):
        v = self.obj(self.cli("--min-fully-covered-changed-lines","0",source=False),1)
        g = v["fully_covered_line_gate"]
        self.assertFalse(g["complete"])
        self.assertEqual(g["status"],"fail")
        self.assertIsNone(v["fully_covered_line_evidence"]["coverage_percent"])
        self.assertIn("N/A (not established)",render_markdown(v))

    def test_incomplete_branch_scope_no_false_pass(self):
        bad = self.out/"head.json"
        raw = json.loads((FIX/"head.json").read_text())
        raw["meta"]["branch_coverage"] = False
        bad.write_text(json.dumps(raw))
        v = self.obj(self.cli("--min-fully-covered-changed-lines","0",report=bad,fmt="coverage-py"),1)
        self.assertFalse(v["fully_covered_line_gate"]["complete"])
        self.assertIsNone(v["fully_covered_line_evidence"]["coverage_percent"])

    def test_invalid_mode_combinations_preflight_no_outputs(self):
        dest = self.out/"review.json"
        for flags in [
            (str(FIX/"base.xml"),"--same-revision-and-config"),
            ("--allow-no-applicable", "--min-changed-coverage", "0"),
            ("--annotations-file",str(self.out/"review.txt")),
            ("--min-fully-covered-changed-lines","101")
        ]:
            with self.subTest(flags=flags):
                proc = self.cli("--fully-covered-changed-lines","--json-file",str(dest),*flags)
                self.assertEqual(proc.returncode,2,proc.stderr)
                self.assertFalse(dest.exists())

    def test_read_once_saved_diff_and_report(self):
        # Count only user-selected report and patch access (the analyzer also
        # checks local source through the existing protected source reader).
        original = Path.open
        paths = {(FIX/"head.xml"):0,(FIX/"patch.diff"):0}
        def tracked(path,*args,**kwargs):
            if path in paths:
                paths[path] += 1
            return original(path,*args,**kwargs)
        with patch.object(Path,"open",tracked), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            rc = main([str(FIX/"head.xml"),"--format","cobertura","--diff",str(FIX/"patch.diff"),
                       "--source-root",str(FIX),"--min-fully-covered-changed-lines","50",
                       "--min-changed-coverage","100","--min-changed-branch-coverage","50"])
        self.assertEqual(rc,0)
        self.assertEqual(set(paths.values()),{1})

    def test_saved_renderer_rejects_fabricated_metric(self):
        v = self.obj(self.cli("--min-fully-covered-changed-lines","100"),1)
        for mutate in (
            lambda q:q["fully_covered_line_gate"].update(status="pass",failures=[]),
            lambda q:q["fully_covered_line_evidence"]["counts"].update(fully_covered=3),
            lambda q:q["fully_covered_line_evidence"]["files"][0].update(partial_branch_lines=[3]),
            lambda q:q.pop("fully_covered_line_evidence"),
            lambda q:q.update(mode="python-diff"),
        ):
            x = deepcopy(v); mutate(x)
            with self.assertRaises(ValueError):
                render_markdown(x)
        with self.assertRaises(ValueError):
            write_reports(v,{"json":self.out/"fake.json"}, original_status=0)
        self.assertFalse((self.out/"fake.json").exists())

    @unittest.skipUnless(shutil.which("git"),"native Git required")
    def test_native_scope_no_omission_and_no_second_acquisition(self):
        repo = self.out/"repo";repo.mkdir()
        def git(*a):
            return subprocess.check_output(["git","-C",str(repo),*a],text=True).strip()
        git("init","-q");git("config","user.name","fixture");git("config","user.email","fixture@example.invalid")
        git("config","core.autocrlf","false")
        p=repo/"app.py";p.write_text("x = 1\ny = 1\n")
        git("add",".");git("commit","-qm","base");base=git("rev-parse","HEAD")
        p.write_text("x = 2\ny = 2\n");git("add",".");git("commit","-qm","head");head=git("rev-parse","HEAD")
        report=self.out/"head.info"
        report.write_text("SF:app.py\nDA:1,1\nDA:2,1\nLF:2\nLH:2\nBRDA:1,0,0,1\nBRDA:1,0,1,0\nBRF:2\nBRH:1\nend_of_record\n")
        args=[str(report),"--format","lcov","--git-root",str(repo),"--git-mode","committed",
              "--git-base",base,"--git-head",head,"--source-root",str(repo),"--min-fully-covered-changed-lines","50","--json"]
        import coverwhy_git_diff
        original = coverwhy_git_diff.acquire_git_diff
        stdout = io.StringIO()
        with patch.object(coverwhy_git_diff,"acquire_git_diff",wraps=original) as acquired, redirect_stdout(stdout), redirect_stderr(io.StringIO()):
            self.assertEqual(main(args),0)
            self.assertEqual(acquired.call_count,1)
        v=json.loads(stdout.getvalue())
        self.assertEqual((v["fully_covered_line_gate"]["covered"],v["fully_covered_line_gate"]["measured"]),(1,2))
        self.assertEqual(v["git_patch"]["head_commit"],head)
        (repo/"new.py").write_text("not_in_report=1\n")
        working=[str(report),"--format","lcov","--git-root",str(repo),"--git-mode","working-tree",
                 "--git-base",base,"--source-root",str(repo),"--min-fully-covered-changed-lines","0","--json"]
        q=subprocess.run([sys.executable,"-B",str(ROOT/"coverwhy_candidate_diff.py"),*working],capture_output=True,text=True)
        v=self.obj(q,1)
        self.assertTrue(v["git_patch"]["untracked_paths_omitted"])
        self.assertFalse(v["fully_covered_line_gate"]["complete"])
        self.assertEqual(v["fully_covered_line_gate"]["status"],"fail")
        self.assertIsNone(v["fully_covered_line_evidence"]["coverage_percent"])


if __name__ == "__main__":
    unittest.main()
