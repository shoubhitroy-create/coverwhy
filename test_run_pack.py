"""Real saved native report pack and strict confirmation regression controls."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import coverwhy_run_pack as pack
from coverwhy_doctor import DoctorError
from coverwhy_workspace.scan import Limits, MIB

ROOT=Path(__file__).resolve().parent
KITS=ROOT/"examples/workspace-kits"
CANARY="RUNPACK_PRIVATE_57931"


def go(label: str, hit: int) -> bytes:
    return f"mode: set\n{CANARY}/{label}.go:1.1,2.2 1 {hit}\n".encode()


def junit(label: str, outcome: str="passed") -> bytes:
    skip=int(outcome=="skipped");fail=int(outcome=="failure")
    child=(f'<skipped message="{CANARY}"/>' if skip else f'<failure message="{CANARY}"/>' if fail else "")
    return (f'<testsuite name="{CANARY}-{label}" tests="1" skipped="{skip}" failures="{fail}" errors="0">'
            f'<testcase classname="{CANARY}" name="{label}">{child}</testcase></testsuite>').encode()


class RunPackTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix="cw-run-pack-test-")
        self.addCleanup(temp.cleanup)
        self.dir=Path(temp.name).resolve()
        self.base=self.dir/(CANARY+"-base");self.base.mkdir()
        self.head=self.dir/(CANARY+"-head");self.head.mkdir()

    def put(self, root: Path, relative: str, data: bytes) -> Path:
        p=root/relative;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data);return p

    def simple(self):
        self.put(self.base,"coverage.out",go("a",0))
        self.put(self.head,"coverage.out",go("a",1))
        self.put(self.base,"reports/junit.xml",junit("one"))
        self.put(self.head,"reports/junit.xml",junit("one","skipped"))

    def run_cli(self, *args: object, expected: int=0, local: bool=False):
        command=[sys.executable,"-B","-m","coverwhy_run_pack",*map(str,args),"--json",*(["--local-view"] if local else [])]
        p=subprocess.run(command,cwd=ROOT,text=True,capture_output=True,timeout=70)
        self.assertEqual(p.returncode,expected,p.stderr+"\n"+p.stdout[:1000])
        self.assertFalse(p.stderr,p.stderr)
        if not local:
            self.assertNotIn(CANARY,p.stdout)
            self.assertNotIn(str(self.dir),p.stdout)
        r=json.loads(p.stdout);self.assertTrue(r["advisory_only"])
        self.assertFalse(r["scope_verified"]);self.assertEqual(r["whole_run_completeness"],"unverified")
        return r

    def plan(self,*more: object,expected: int=0):
        return self.run_cli("plan",self.base,self.head,*more,expected=expected,local=True)

    def compare(self,token: str,*more: object,expected: int=0,local: bool=False):
        return self.run_cli("compare",self.base,self.head,"--confirm-plan",token,"--confirm-scope",*more,expected=expected,local=local)

    def existing_doctor(self, *paths: Path):
        if len(paths)==1:args=["--file",str(paths[0])]
        else:args=["--compare",*map(str,paths),"--confirm-scope","--verify",
                   *(hashlib.sha256(p.read_bytes()).hexdigest() for p in paths)]
        p=subprocess.run([sys.executable,"-B","-m","coverwhy_doctor",*args,"--json"],cwd=ROOT,
                         capture_output=True,text=True,timeout=25)
        self.assertEqual(p.returncode,0,p.stderr+p.stdout)
        r=json.loads(p.stdout)
        keys=("status","headline","metrics","review_reasons","signature" if len(paths)==1 else "signatures")
        return {k:r[k] for k in keys}

    def test_native_python_two_report_current_and_confirmed_pair(self):
        b,h=KITS/"python/base",KITS/"python/head"
        for side,target in ((b,self.base),(h,self.head)):
            for path in ("coverage.json","reports/junit.xml"):
                self.put(target,path,(side/path).read_bytes())
        current=self.run_cli("inspect",self.head,local=True)
        self.assertEqual(current["counts"]["current_report_observations"],2)
        for row in current["rows"]:
            self.assertEqual(row["diagnostic"],self.existing_doctor(self.head/row["report"]["path"]))
        default=self.run_cli("plan",self.base,self.head)
        self.assertIsNone(default["plan_digest"]);self.assertEqual(default["ready_pairs"],2)
        self.assertFalse(default["scope_confirmed_by_user"])
        p=self.plan();token=p["plan_digest"];self.assertRegex(token,r"^[0-9a-f]{64}$")
        self.assertEqual(p["ready_pairs"],2)
        r=self.compare(token,local=True)
        self.assertEqual(r["counts"]["compared_report_pairs"],2)
        self.assertEqual(r["plan_digest"],token)
        self.assertTrue(r["exact_recognized_bytes_revalidated"])
        for row in r["rows"]:
            self.assertEqual(row["diagnostic"],self.existing_doctor(
                self.base/row["baseline"]["path"],self.head/row["candidate"]["path"]))
        self.assertNotIn("total_coverage",r)
        self.assertNotIn("total_tests",r)
        self.assertEqual(r["rows"][0]["diagnostic"]["metrics"]["candidate"],[4,4])
        self.assertEqual(r["rows"][1]["diagnostic"]["metrics"]["candidate"]["records"],2)

    def test_native_cross_format_pack_uses_independent_existing_engines(self):
        # Real saved report bytes previously captured in separate controlled
        # producer kits. This exercises parser/engine parity, not a real common
        # run or a claim that Coverlet's different merged inputs are comparable.
        paths={"go":"coverage.out","jest":"coverage/lcov.info",
               "dotnet":"TestResults/coverage.cobertura.xml",
               "java":"target/surefire-reports/TEST-PriceTest.xml"}
        for kit,name in paths.items():
            for side,target in (("base",self.base),("head",self.head)):
                self.put(target,kit+"/"+name,(KITS/kit/side/name).read_bytes())
        p=self.plan();self.assertEqual(p["ready_pairs"],4)
        r=self.compare(p["plan_digest"],local=True)
        self.assertEqual(r["counts"]["compared_report_pairs"],4)
        self.assertEqual({row["baseline"]["format"] for row in r["rows"]},{"go","lcov","cobertura","junit"})
        for row in r["rows"]:
            self.assertEqual(row["diagnostic"],self.existing_doctor(
                self.base/row["baseline"]["path"],self.head/row["candidate"]["path"]))

    def test_redacted_joint_review_not_cover_percentage_gate(self):
        self.simple()
        p=self.plan();r=self.compare(p["plan_digest"])
        self.assertIsNone(r["plan_digest"])
        self.assertEqual(r["counts"]["compared_report_pairs"],2)
        self.assertEqual(r["status"],"compared_selected_pairs_with_notes")
        junit_row=next(row for row in r["rows"] if row["candidate"]["format"]=="junit")
        self.assertEqual(junit_row["diagnostic"]["metrics"]["change_counts"]["newly_skipped"],1)
        self.assertIn("matched_newly_skipped_tests",junit_row["review_observations"])
        self.assertGreater(r["counts"]["rows_with_review_observations"],0)
        public=json.dumps(r)
        for forbidden in (CANARY,str(self.base),str(self.head),p["plan_digest"]):
            self.assertNotIn(forbidden,public)
        raw=subprocess.run([sys.executable,"-B","-m","coverwhy_run_pack","compare",str(self.base),str(self.head),
                            "--confirm-plan",p["plan_digest"],"--confirm-scope"],cwd=ROOT,text=True,capture_output=True,timeout=30)
        self.assertEqual(raw.returncode,0,raw.stderr)
        self.assertIn("newly skipped tests",raw.stdout)
        self.assertNotIn(CANARY,raw.stdout+raw.stderr)

    def test_stale_plan_bytes_new_report_and_changed_selection_block(self):
        self.simple();token=self.plan()["plan_digest"]
        changed=self.head/"coverage.out"
        original=changed.read_bytes();changed.write_bytes(go("a",0))
        stale=self.compare(token,expected=2)
        self.assertEqual(stale["status"],"plan_changed")
        self.assertTrue(all(row["diagnostic"] is None for row in stale["rows"]))
        changed.write_bytes(original)
        extra=self.put(self.head,"extra-coverage.out",go("extra",1))
        self.assertEqual(self.compare(token,expected=2)["status"],"plan_changed")
        extra.unlink()
        self.assertEqual(self.run_cli("compare",self.head,self.base,"--confirm-plan",token,"--confirm-scope",expected=2)["status"],"plan_changed")
        self.assertEqual(self.compare(token,"--only","coverage.out",expected=2)["status"],"plan_changed")
        # The same explicit selection deliberately does not scan other files.
        token=self.plan("--only","coverage.out")["plan_digest"]
        (self.head/"reports/junit.xml").write_bytes(b"not selected")
        r=self.compare(token,"--only","coverage.out")
        self.assertEqual(r["counts"]["compared_report_pairs"],1)
        self.assertEqual(r["selected_scope"],"explicit_paths")

    def test_revalidate_every_recognized_file_before_any_analysis(self):
        self.simple()
        # Even a recognized unmatched report must survive capture unchanged;
        # comparison must stop before all workers if it is changed mid-read.
        removed_or_changed=self.put(self.head,"extra-coverage.out",go("extra",1))
        plan=pack.build_plan(str(self.base),str(self.head))
        actual=pack._snapshot
        fired=False
        def race(root,path,limit):
            nonlocal fired
            snap=actual(root,path,limit)
            if not fired:
                fired=True
                removed_or_changed.write_bytes(go("extra",0))
            return snap
        with mock.patch.object(pack,"_snapshot",side_effect=race),mock.patch.object(pack,"_engine_call",side_effect=AssertionError("worker called before all files verified")):
            out,rc=pack._compare_confirmed_plan(plan,plan.digest,True)
        self.assertTrue(fired);self.assertEqual(rc,2)
        self.assertEqual(out["status"],"evidence_changed_or_unavailable")
        self.assertFalse(out["exact_recognized_bytes_revalidated"])
        self.assertTrue(all(row["diagnostic"] is None for row in out["rows"]))

    def test_ambiguous_identical_moved_incompatible_and_one_sided_rows(self):
        self.put(self.base,"coverage.out",go("paired",0));self.put(self.head,"coverage.out",go("paired",1))
        for name in ("dup1-junit.xml","dup2-junit.xml"):
            self.put(self.base,name,junit("duplicate"))
            self.put(self.head,name,junit("duplicate","failure"))
        for root in (self.base,self.head):
            self.put(root,"stable-coverage.out",go("stable",1))
        lcov0=(KITS/"jest/base/coverage/lcov.info").read_bytes()
        lcov1=(KITS/"jest/head/coverage/lcov.info").read_bytes()
        self.put(self.base,"a/lcov.info",lcov0);self.put(self.head,"b/lcov.info",lcov1)
        # Incompatible same-path, unique coverage.py JSON vs Go instead of
        # a second LCOV pair, retaining a unique plausible moved LCOV path.
        self.put(self.base,"mixed-report.json",(KITS/"python/base/coverage.json").read_bytes())
        self.put(self.head,"mixed-report.json",go("mixed",1))
        self.put(self.base,"report-001.out",go("ordinal",0));self.put(self.head,"report-001.out",go("ordinal",1))
        self.put(self.base,"baseline-coverage.out",go("one-sided",1))
        self.put(self.head,"bad-coverage.json",b"{}")
        self.put(self.head,"candidate-only.cobertura.xml",(KITS/"dotnet/head/TestResults/coverage.cobertura.xml").read_bytes())
        p=self.plan()
        states={r["state"] for r in p["rows"]}
        self.assertTrue({"ready_exact","ambiguous","identical_bytes_distinct_run_unestablished","plausible","incompatible",
                         "opaque_ordinal_identity_unverified","candidate_report_without_paired_baseline"}.issubset(states),p["rows"])
        self.assertEqual(p["ready_pairs"],1)
        self.assertEqual(p["status"],"plan_ready_with_unknown")
        r=self.compare(p["plan_digest"])
        self.assertEqual(r["status"],"evidence_incomplete")
        self.assertEqual(r["counts"]["compared_report_pairs"],1)
        self.assertTrue(all((row["diagnostic"] is not None)==(row["state"]=="compared") for row in r["rows"]))
        self.assertEqual(r["inventories"][1]["omitted"]["unrecognized_or_invalid_candidate"],1)

    def test_explicit_missing_empty_invalid_and_no_ready(self):
        p=self.plan("--only","missing-coverage.out")
        self.assertEqual(p["status"],"nothing_to_compare")
        self.assertEqual(p["rows"][0]["state"],"selected_path_unavailable_both")
        self.assertIsNone(p["plan_digest"])
        current=self.run_cli("inspect",self.base,"--only","missing-coverage.out")
        self.assertEqual(current["status"],"evidence_incomplete")
        self.assertEqual(current["rows"][0]["state"],"selected_path_unavailable")
        self.put(self.base,"coverage.out",b"")
        current=self.run_cli("inspect",self.base)
        self.assertEqual(current["inventories"][0]["omitted"]["empty_candidate"],1)
        self.assertEqual(current["counts"]["current_report_observations"],0)

    def test_protected_links_and_root_overlap(self):
        self.simple()
        linked=self.head/"linked-coverage.out"
        try:
            linked.symlink_to(self.head/"coverage.out")
        except OSError:
            self.skipTest("symlink unavailable")
        hard=self.base/"hard-coverage.out";os.link(self.base/"coverage.out",hard)
        if hasattr(os,"mkfifo"):
            os.mkfifo(self.head/"pipe-coverage.out")
        private=self.put(self.head,".secrets/coverage.out",go("private",1))
        r=self.run_cli("inspect",self.head)
        self.assertGreaterEqual(r["inventories"][0]["omitted"]["link_or_special_file"],1)
        self.assertIn("private_ignored_or_unsafe_name",r["inventories"][0]["omitted"])
        self.assertEqual(r["status"],"evidence_incomplete")
        self.assertEqual(r["counts"]["current_report_observations"],2)
        self.assertEqual(self.run_cli("inspect",self.base,expected=0)["counts"]["current_report_observations"],1)
        self.assertEqual(self.run_cli("plan",self.base,self.base,expected=2)["counts"]["compared_report_pairs"],0)
        nested=self.base/"nested";nested.mkdir()
        self.assertEqual(self.run_cli("plan",self.base,nested,expected=2)["status"],"overlapping_roots")
        self.run_cli("inspect",private.parent,expected=2)
        for selection in ("../coverage.out",".secrets/coverage.out","coverage.out/../../test.xml"):
            self.run_cli("inspect",self.head,"--only",selection,expected=2)
        self.run_cli("inspect",self.head,"--only","coverage.out","--only","coverage.out",expected=2)
        self.run_cli("inspect",str(self.head)+"/../"+self.head.name,expected=2)

    def test_manifest_exact_binding_conflict_and_untrusted_paths(self):
        self.simple()
        a=self.dir/"baseline.cw.json";b=self.dir/"candidate.cw.json"
        for root,path in ((self.base,a),(self.head,b)):
            p=subprocess.run([sys.executable,"-B","-m","coverwhy_workspace","manifest",str(root),"--output",str(path),
                              "--tool","pytest","--config-id","unit","--json"],cwd=ROOT,capture_output=True,text=True,timeout=20)
            self.assertEqual(p.returncode,0,p.stderr+p.stdout)
        args=("--base-manifest",a,"--head-manifest",b)
        plan=self.plan(*args)
        self.assertTrue(all(inv["inventory_manifest"]=="matches_selected_scan" for inv in plan["inventories"]))
        self.assertEqual(self.compare(plan["plan_digest"],*args)["counts"]["compared_report_pairs"],2)
        original=b.read_bytes();changed=json.loads(original)
        changed["run"]["label"]="different-label";b.write_text(json.dumps(changed))
        self.assertEqual(self.compare(plan["plan_digest"],*args,expected=2)["status"],"plan_changed")
        changed["run"]["config_id"]="different"
        b.write_text(json.dumps(changed))
        self.assertIn("declared_run_context_mismatch",self.plan(*args,expected=2)["blocks"])
        changed=json.loads(original);changed["reports"][0]["path"]="../.secrets/"+CANARY
        b.write_text(json.dumps(changed))
        invalid=self.run_cli("plan",self.base,self.head,*args,expected=2)
        self.assertIn("manifest_inventory_mismatch",invalid["blocks"])
        b.write_bytes(b'{"schema":1,"schema":1}')
        self.run_cli("plan",self.base,self.head,*args,expected=2)

    def test_saved_manifest_retains_material_omissions_after_bad_report_disappears(self):
        self.put(self.base,"junit.xml",junit("one","failure"))
        self.put(self.head,"junit.xml",junit("one"))
        bad=self.put(self.head,"extra-junit.xml",b"<testsuite")
        empty=self.put(self.head,"empty-junit.xml",b"")
        unrelated=self.put(self.head,"package.json",b"{}")
        manifest=self.dir/"head.cw.json"
        def save(path):
            proc=subprocess.run([sys.executable,"-B","-m","coverwhy_workspace","manifest",str(self.head),
                                 "--output",str(path),"--json"],cwd=ROOT,capture_output=True,text=True,timeout=20)
            self.assertEqual(proc.returncode,0,proc.stderr+proc.stdout)
            return json.loads(path.read_text())["omitted"]
        self.assertEqual(save(manifest),{"unrecognized or invalid":1,"empty":1,"outside report name policy":1})
        args=("--head-manifest",manifest)
        initial=self.plan(*args)
        self.assertEqual(initial["status"],"plan_ready_with_unknown")
        bad.unlink();empty.unlink();unrelated.unlink()
        plan=self.plan(*args)
        inv=plan["inventories"][1]
        self.assertEqual(inv["inventory_manifest"],"matches_selected_scan")
        self.assertEqual(inv["omitted"],{})
        self.assertEqual(plan["status"],"plan_ready_with_unknown")
        self.assertEqual(inv["manifest_material_omissions"],{"unrecognized_or_invalid_candidate":1,"empty_candidate":1})
        self.assertEqual(plan["ready_pairs"],1)
        comparison=self.compare(plan["plan_digest"],*args)
        self.assertEqual(comparison["status"],"evidence_incomplete")
        self.assertEqual(comparison["counts"]["compared_report_pairs"],1)
        self.assertEqual(comparison["inventories"][1]["manifest_material_omissions"],inv["manifest_material_omissions"])
        current=self.run_cli("inspect",self.head,"--manifest",manifest)
        self.assertEqual(current["status"],"evidence_incomplete")
        self.assertEqual(current["counts"]["current_report_observations"],1)
        # A fresh scan and a new inventory containing only intended selected
        # reports are not tied to the old omitted evidence. A mere known
        # outside-report-name exclusion does not make evidence incomplete.
        plain=self.plan()
        self.assertEqual(plain["status"],"plan_ready")
        self.assertEqual(self.compare(plain["plan_digest"])["status"],"compared_selected_pairs")
        unrelated=self.put(self.head,"package.json",b"{}")
        fresh=self.dir/"fresh.cw.json"
        self.assertEqual(save(fresh),{"outside report name policy":1})
        unrelated.unlink()
        fresh_args=("--head-manifest",fresh)
        new_plan=self.plan(*fresh_args)
        self.assertEqual(new_plan["status"],"plan_ready")
        self.assertEqual(new_plan["inventories"][1]["manifest_material_omissions"],{})
        self.assertEqual(self.compare(new_plan["plan_digest"],*fresh_args)["status"],"compared_selected_pairs")

    def test_partial_discovery_and_recognized_budget_and_worker_limit(self):
        self.simple()
        with mock.patch.object(pack,"LIMITS",Limits(depth=8,entries=1,size=8*MIB,probes=32,seconds=15)):
            plan=pack.build_plan(str(self.base),str(self.head))
        report=pack.plan_report(plan)
        self.assertEqual(report["status"],"plan_blocked")
        self.assertIn("partial_discovery",report["blocks"])
        with mock.patch.object(pack,"MAX_TREE_REPORTS",1):
            p=pack.build_plan(str(self.base),str(self.head))
            self.assertIn("recognized_report_limit",p.blocks)
        p=pack.build_plan(str(self.base),str(self.head))
        with mock.patch.object(pack,"_engine_call",side_effect=DoctorError("partial","private worker error")):
            r,rc=pack._compare_confirmed_plan(p,p.digest,True)
        self.assertEqual(rc,2)
        self.assertEqual(r["status"],"evidence_incomplete")
        self.assertEqual(r["counts"]["compared_report_pairs"],0)
        self.assertNotIn("private worker error",json.dumps(r))

    def test_invalid_argv_and_closed_pipe(self):
        self.simple()
        for args in (("plan",CANARY),("compare",str(self.base),str(self.head),"--confirm-plan",CANARY),
                     ("inspect",str(self.base),CANARY)):
            p=subprocess.run([sys.executable,"-B","-m","coverwhy_run_pack",*args],cwd=ROOT,capture_output=True,text=True,timeout=20)
            self.assertEqual(p.returncode,2)
            self.assertNotIn(CANARY,p.stdout+p.stderr)
        for args in (["--help"],["plan",str(self.base),str(self.head),"--json"]):
            with subprocess.Popen([sys.executable,"-B","-m","coverwhy_run_pack",*args],cwd=ROOT,
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE) as p:
                assert p.stdout is not None
                p.stdout.close();p.stdout=None
                _,err=p.communicate(timeout=35)
                self.assertEqual(p.returncode,0,err)
                self.assertEqual(err,b"")


if __name__=="__main__":unittest.main()
