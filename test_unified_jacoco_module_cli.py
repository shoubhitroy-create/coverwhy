"""Receipt-bound same-basename JaCoCo module CLI integration and safety checks."""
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

ROOT = Path(__file__).resolve().parent
FIX = ROOT/"examples/jacoco-module-lines"
REPORTS = [FIX/"one/true.xml",FIX/"one/false.xml",FIX/"two/true.xml"]


class UnifiedJaCoCoModuleCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.receipts = self.root/"receipts.json"
        self.rows = json.loads((FIX/"receipts.json").read_text())
        self.write_receipts(self.rows)

    def write_receipts(self, rows):
        self.receipts.write_text(json.dumps(rows),encoding="utf-8")

    def command(self, *extra, reports=REPORTS, receipts=True, attest=True, fmt="jacoco", source=FIX, saved=FIX/"patch.diff"):
        args=[str(p) for p in reports]+["--format",fmt]
        if receipts:
            args += ["--jacoco-module-receipts",str(self.receipts)]
        if attest:
            args += ["--attest-module-receipts"]
        if saved is not None:
            args += ["--diff",str(saved)]
        if source is not None:
            args += ["--source-root",str(source)]
        return args+list(extra)

    def cli(self, *extra, **kwargs):
        return subprocess.run([sys.executable,"-B",str(ROOT/"coverwhy_candidate_diff.py"),
                               *self.command(*extra,**kwargs),"--json"],capture_output=True,text=True)

    def obj(self, q, rc):
        self.assertEqual(q.returncode,rc,q.stderr)
        return json.loads(q.stdout)

    def test_legacy_single_report_and_module_command(self):
        single = self.obj(self.cli("--project-prefix","one/src","--diff-include","one/*",
                                   "--min-changed-coverage","50", reports=REPORTS[:1],
                                   receipts=False,attest=False),0)
        self.assertNotIn("modules",single["changed_line_evidence"])
        legacy = subprocess.run([sys.executable,"-B","-m","coverwhy_java_module_lines",
                                 *map(str,REPORTS),"--receipts",str(self.receipts),"--attest-receipts",
                                 "--diff",str(FIX/"patch.diff"),"--source-root",str(FIX),
                                 "--min-changed-coverage","75"],capture_output=True,text=True,cwd=ROOT)
        standalone = self.obj(legacy,0)
        expected_gate = standalone.pop("changed_line_gate")
        self.assertFalse(standalone.pop("report_provenance_verified"))
        unified = self.obj(self.cli("--min-changed-coverage","75"),0)
        self.assertEqual(unified["changed_line_evidence"],standalone)
        gate = unified["changed_line_gate"]
        self.assertEqual({k:v for k,v in gate.items() if k!="failures"},expected_gate)
        self.assertFalse(unified["report_provenance_verified"])

    def test_native_disjoint_module_and_complementary_shards_exact_threshold(self):
        v = self.obj(self.cli("--min-changed-coverage","75.0000000001"),1)
        gate=v["changed_line_gate"]
        self.assertEqual((gate["complete"],gate["covered"],gate["measured"],gate["status"]),(True,3,4,"fail"))
        e=v["changed_line_evidence"]
        self.assertEqual(e["coverage_percent"],"75.00")
        self.assertEqual([x["project_prefix"] for x in e["modules"]],["one/src","two/src"])
        self.assertEqual([len(x["report_sha256"]) for x in e["modules"]],[2,1])
        self.assertFalse(e["module_attestation"]["independently_verified"])
        self.assertIsNone(e["branch_counts"])
        self.assertFalse(e["branch_merge_supported"])

    def test_all_outputs_safe_and_preserve_gate(self):
        paths=[self.root/("review."+s) for s in ("json","md","html","txt")]
        flags=[flag for fmt,p in zip(("json","markdown","html","annotations"),paths) for flag in ("--"+fmt+"-file",str(p))]
        v=self.obj(self.cli("--min-changed-coverage","75.0001",*flags),1)
        self.assertEqual(json.loads(paths[0].read_text()),v)
        for p in paths[1:3]:
            b=p.read_text()
            self.assertIn("JaCoCo explicit module line union",b)
            self.assertIn("FAIL",b)
            self.assertIn("Aggregate branch or instruction identity OR is unsupported",b)
        self.assertIn("Content-Security-Policy",paths[2].read_text())
        anns=paths[3].read_text()
        self.assertIn("::warning file=two/src/shared/A.java,line=7",anns)
        self.assertNotIn("return 44",anns)
        old=paths[0].read_bytes()
        self.assertEqual(self.cli("--min-changed-coverage","75.0001",*flags).returncode,2)
        self.assertEqual(paths[0].read_bytes(),old)

    def test_missing_module_and_filter_never_fake_whole_scope(self):
        self.write_receipts(self.rows[:2])
        v=self.obj(self.cli("--min-changed-coverage","0",reports=REPORTS[:2]),1)
        self.assertFalse(v["changed_line_gate"]["complete"])
        self.assertIsNone(v["changed_line_evidence"]["coverage_percent"])
        selected=self.obj(self.cli("--diff-include","one/*","--min-changed-coverage","100",reports=REPORTS[:2]),0)
        self.assertEqual((selected["changed_line_gate"]["covered"],selected["changed_line_gate"]["measured"]),(2,2))
        self.assertEqual(selected["diff_scope"]["selected"]["entries"],1)
        self.assertEqual(selected["diff_scope"]["unfiltered"]["entries"],2)

    def test_unknown_source_and_excluded_all_fail_zero(self):
        v=self.obj(self.cli("--min-changed-coverage","0",source=None),1)
        self.assertFalse(v["changed_line_gate"]["complete"])
        self.assertIsNone(v["changed_line_evidence"]["coverage_percent"])
        v=self.obj(self.cli("--diff-exclude","*", "--min-changed-coverage","0"),1)
        self.assertFalse(v["changed_line_gate"]["complete"])
        self.assertIsNone(v["changed_line_evidence"]["coverage_percent"])

    def test_receipt_errors_rejected_before_output(self):
        dest=self.root/"review.json"
        for mutate in [
            lambda r:r[0].update(report_sha256="0"*64),
            lambda r:r[1].update(configuration_sha256="1"*64),
            lambda r:r[1].update(source_revision="1"*40),
            lambda r:r[1].update(producer="different producer"),
            lambda r:r[1].update(project_prefix="../outside"),
            lambda r:r[0].update(extra="unknown key"),
            lambda r:r.pop(),
        ]:
            rows=deepcopy(self.rows);mutate(rows);self.write_receipts(rows)
            q=self.cli("--min-changed-coverage","0","--json-file",str(dest))
            self.assertEqual(q.returncode,2,q.stderr)
            self.assertFalse(dest.exists())
        duplicate=[self.rows[0],self.rows[0]]
        self.write_receipts(duplicate)
        self.assertEqual(self.cli("--min-changed-coverage","0",reports=[REPORTS[0],REPORTS[0]]).returncode,2)

    def test_unsafe_incompatible_flags_and_missing_explicit_permission(self):
        dest=self.root/"review.json"
        for flag in [("--project-prefix","one/src"),("--report-root",""),("--normalize-separators",),
                     ("--same-revision-and-config",),("--changed-branches",),("--min-changed-branch-coverage","0"),
                     ("--fully-covered-changed-lines",),("--min-fully-covered-changed-lines","0"),
                     ("--branch-shard-attestations",str(self.receipts)),("--allow-no-applicable",),("--include-untracked",)]:
            with self.subTest(flag=flag):
                q=self.cli(*flag,"--min-changed-coverage","0","--json-file",str(dest))
                self.assertEqual(q.returncode,2,q.stderr)
                self.assertFalse(dest.exists())
        for kwargs in [{"attest":False},{"receipts":False},{"fmt":"lcov"},{"reports":REPORTS[:1]}]:
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.cli(**kwargs).returncode,2)

    def test_policy_threshold_override_and_incompatible_policy(self):
        policy=self.root/"policy.json"
        policy.write_text('{"schema":1,"min_changed_coverage":"80"}')
        self.obj(self.cli("--config-file",str(policy)),1)
        v=self.obj(self.cli("--config-file",str(policy),"--min-changed-coverage","75"),0)
        self.assertIn("min_changed_coverage",v["config_receipt"]["cli_overrides"])
        policy.write_text('{"schema":1,"min_changed_branch_coverage":"0"}')
        self.assertEqual(self.cli("--config-file",str(policy)).returncode,2)

    def test_receipt_report_and_saved_patch_read_only_once(self):
        import coverwhy_evidence_io
        original=coverwhy_evidence_io.read_selected_bytes
        target_counts={p:0 for p in [*REPORTS,self.receipts,FIX/"patch.diff"]}
        def tracked(path,limit):
            if path in target_counts:
                target_counts[path]+=1
            return original(path,limit)
        with patch.object(coverwhy_evidence_io,"read_selected_bytes",tracked), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(self.command("--min-changed-coverage","75")),0)
        self.assertEqual(set(target_counts.values()),{1})

    def test_linked_saved_patch_not_accepted(self):
        linked=self.root/"link.diff"
        try:
            linked.symlink_to(FIX/"patch.diff")
        except (OSError,NotImplementedError):
            self.skipTest("symlink unavailable")
        self.assertEqual(self.cli("--min-changed-coverage","0",saved=linked).returncode,2)

    def test_renderer_rejects_forged_module_attestations(self):
        v=self.obj(self.cli("--min-changed-coverage","75"),0)
        for mutate in [lambda e:e["module_attestation"].update(independently_verified=True),
                       lambda e:e.update(branch_merge_supported=True),
                       lambda e:e["modules"][0].update(project_prefix="../outside"),
                       lambda e:e["modules"][0].update(report_sha256=["notahash"]),
                       lambda e:e["modules"][1].update(report_sha256=e["modules"][0]["report_sha256"])]:
            x=deepcopy(v);mutate(x["changed_line_evidence"])
            with self.assertRaises(ValueError):
                render_markdown(x)

    @unittest.skipUnless(shutil.which("git"),"native Git required")
    def test_native_immutable_head_binding_once_and_mutable_ref_rejection(self):
        repo=self.root/"repo";repo.mkdir()
        for module in ("one","two"):
            shutil.copytree(FIX/module/"src",repo/module/"src")
        def git(*args):
            return subprocess.check_output(["git","-C",str(repo),*args],text=True).strip()
        git("init","-q");git("config","user.name","fixture");git("config","user.email","fixture@example.invalid")
        git("config","core.autocrlf","false")
        # Commit the exact saved patch's base then candidate. Receipts below
        # bind this controlled local fixture commit, not the original producer.
        git("apply","--reverse",str(FIX/"patch.diff"));git("add",".");git("commit","-qm","base");base=git("rev-parse","HEAD")
        git("apply",str(FIX/"patch.diff"));git("add",".");git("commit","-qm","head");head=git("rev-parse","HEAD")
        rows=deepcopy(self.rows)
        for row in rows: row["source_revision"]=head
        self.write_receipts(rows)
        flags=["--git-root",str(repo),"--git-mode","committed","--git-base",base,"--git-head",head,
               "--min-changed-coverage","75"]
        import coverwhy_git_diff
        real=coverwhy_git_diff.acquire_git_diff
        stdout=io.StringIO()
        with patch.object(coverwhy_git_diff,"acquire_git_diff",wraps=real) as acquired, redirect_stdout(stdout), redirect_stderr(io.StringIO()):
            self.assertEqual(main(self.command(*flags,"--json",source=repo,saved=None)),0)
            self.assertEqual(acquired.call_count,1)
        v=json.loads(stdout.getvalue())
        self.assertEqual(v["git_patch"]["head_commit"],head)
        self.assertEqual((v["changed_line_gate"]["covered"],v["changed_line_gate"]["measured"]),(3,4))
        self.assertFalse(v["report_provenance_verified"])
        self.assertEqual(self.cli(*flags,source=repo,saved=None).returncode,0)
        highlighted = self.root / "module-highlight.html"
        result = self.cli(*flags, "--html-source-highlighting", "--html-file", str(highlighted),
                          source=repo, saved=None)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("module receipt review does not support ordinary-line source highlighting", result.stderr)
        self.assertFalse(highlighted.exists())
        self.assertEqual(self.cli("--git-root",str(repo),"--git-mode","working-tree","--git-base",base,
                                source=repo,saved=None).returncode,2)
        self.assertEqual(self.cli("--git-root",str(repo),"--git-mode","committed","--git-base",base,
                                source=repo,saved=None).returncode,2)
        self.write_receipts(self.rows)
        self.assertEqual(self.cli(*flags,source=repo,saved=None).returncode,2)


if __name__=="__main__":
    unittest.main()
