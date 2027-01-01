"""Actual Go full and intentionally truncated reports through the local composition."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as xml

import coverwhy_pr_go_inventory_intent as compose
import coverwhy_pr_semantic_replay as replay
import coverwhy_provider_handoff as handoff
import test_pr_service_preflight as fixture

GO = shutil.which("go")
SOURCE = Path(replay.__file__).parent


@unittest.skipUnless(GO and fixture.GIT and fixture.WHEEL_BIN, "requires genuine Go, Git, trusted published wheel")
class GoSemanticInventory(unittest.TestCase):
    def test_actual_go_composition(self):
        probe = subprocess.run([GO, "version"], capture_output=True, text=True, timeout=10)
        if probe.returncode or not probe.stdout.startswith("go version go"):
            self.skipTest("genuine Go toolchain unavailable")
        with tempfile.TemporaryDirectory(prefix="cw-go-compose.") as folder:
            root = Path(folder).resolve()
            env = {**{k:v for k,v in os.environ.items() if not k.startswith("GIT_")},
                   "PYTHONPATH": os.pathsep.join([str(Path(compose.__file__).parent),str(SOURCE)]),
                   "PYTHONDONTWRITEBYTECODE":"1", "GOPROXY":"off", "GOSUMDB":"off", "GOTOOLCHAIN":"local",
                   "GIT_AUTHOR_NAME":"Controlled fixture", "GIT_AUTHOR_EMAIL":"fixture@example.invalid",
                   "GIT_COMMITTER_NAME":"Controlled fixture", "GIT_COMMITTER_EMAIL":"fixture@example.invalid"}
            def run(args, expected=0, env_=env):
                p=subprocess.run(list(map(str,args)),cwd=root,env=env_,capture_output=True,timeout=90)
                self.assertEqual(p.returncode,expected,(args,p.stderr[-2000:],p.stdout[-2000:]));return p.stdout
            def py(module,*args,expected=0):return run([sys.executable,"-B","-m",module,*args],expected)
            def git(*args):return run([fixture.GIT,*args]).decode().strip()
            def pin(path):return fixture.sha(path.read_bytes())
            def put(path,doc):return fixture.put(path,doc)
            def manifest(spool,commit,rid):
                return {"schema":handoff.inventory.MANIFEST_SCHEMA,"project":fixture.PROJECT,"repository":fixture.REPO,
                        "branch":fixture.BRANCH,"commit":commit,"run_id":rid,"scope":"local","expected_flags":1,
                        "flags":{"unit":{"format":"go","expected_reports":1,"reports":{"native":fixture.member(spool,"head.report")}}}}
            source={"go.mod":"module example.test/compose\n\ngo 1.20\n","a.go":"package compose\nfunc First() int { return 1 }\n",
                    "z.go":"package compose\nfunc Second() int { return 2 }\nfunc Untested() int { return 3 }\n",
                    "coverage_test.go":'package compose\nimport "testing"\nfunc TestNative(t *testing.T){ if First()!=1 || Second()!=2 { t.Fail() } }\nfunc TestExtra(t *testing.T){ if Untested()!=3 { t.Fail() } }\n'}
            git("init","-q")
            for name,raw in source.items():(root/name).write_text(raw)
            cfg=put(root/"coverwhy.json",{"schema_version":1,"flags":{"unit":{"format":"go","reports":["head.report"],"expected_reports":1}},"project":{"min":"100"}})
            cfg_sha=handoff.policy_sha256(cfg.read_bytes());git("add","--all");git("-c","commit.gpgsign=false","commit","-qm","base");base=git("rev-parse","HEAD")
            def native(label,all_tests=False):
                native_log=run([GO,"test","-json","-count=1","-coverprofile=head.report",*(["-run=TestNative"] if not all_tests else []),"./..."])
                (root/(label+".native.jsonl")).write_bytes(native_log)
                events=[json.loads(row) for row in native_log.splitlines()]
                names={e["Test"] for e in events if e.get("Test") and e["Action"]=="pass"}
                self.assertEqual(names,{"TestNative","TestExtra"} if all_tests else {"TestNative"})
                j=xml.Element("testsuite",tests=str(len(names)),failures="0")
                for name in sorted(names):xml.SubElement(j,"testcase",classname="native",name=name)
                (root/(label+".xml")).write_bytes(xml.tostring(j))
                raw=(root/"head.report").read_bytes();(root/(label+".full")).write_bytes(raw)
                lines=raw.splitlines(keepends=True);self.assertEqual(len(lines),4)
                if not all_tests:self.assertEqual(lines[-1].split()[-1],b"0")
                (root/(label+".partial")).write_bytes(b"".join(lines[:-1]))
            native("base")
            common=["--json","--expect-policy-sha256",cfg_sha]
            for mode,rc in (("full",1),("partial",0)):
                (root/"head.report").write_bytes((root/("base."+mode)).read_bytes());spool=root/("base-"+mode);spool.mkdir()
                shutil.copyfile(root/"head.report",spool/"head.report")
                py("coverwhy_policy",*common,"--expect-tested-commit",base,"--save-snapshot",root/(mode+".snapshot"),expected=rc)
            (root/"coverage_test.go").write_text(source["coverage_test.go"]+"\n// Test source revision changes without measured source drift.\n")
            git("add","-u");git("-c","commit.gpgsign=false","commit","-qm","head");head=git("rev-parse","HEAD");native("head");native("head-pass",True)
            def reference(label,commit,report,candidate):
                d=root/label;d.mkdir();m=put(d/"reference.json",{"schema":compose.go.SCHEMA,"tested_commit":commit,"reference_sha256":pin(report)})
                receipt=compose.go.verify(m,pin(m),report,candidate,pin(candidate),commit)
                rp=put(d/"receipt.json",receipt)
                return compose.Reference(m,pin(m),report,rp,pin(rp))
            def ref_args(side,ref):
                return [f"--{side}-reference-manifest",ref.manifest,f"--{side}-expect-reference-manifest-sha256",ref.manifest_sha256,
                        f"--{side}-reference-report",ref.report,f"--{side}-inventory-receipt",ref.receipt,
                        f"--{side}-expect-inventory-receipt-sha256",ref.receipt_sha256]
            for mode,rc in (("full",1),("partial",0),("passing",0)):
                base_mode="full" if mode=="passing" else mode
                base_spool=root/("base-"+base_mode);bm=manifest(base_spool,base,"baseline")
                (root/"head.report").write_bytes((root/("head-pass.full" if mode=="passing" else "head."+mode)).read_bytes())
                shutil.copyfile(root/("head-pass.xml" if mode=="passing" else "head.xml"), root/"selected-head.xml")
                report=json.loads(py("coverwhy_policy",*common,"--expect-tested-commit",head,"--policy-commit",base,"--baseline",root/(base_mode+".snapshot"),"--expect-baseline-commit",base,expected=rc))
                spool=root/mode;spool.mkdir()
                for name in ("head.report","coverwhy.json"):shutil.copyfile(root/name,spool/name)
                shutil.copyfile(root/"selected-head.xml",spool/"head.xml")
                raw=manifest(spool,head,f"gh-{fixture.WORKFLOW}-{fixture.RUN}-1")
                provider=root/("provider-"+mode)
                wrapper={**env,"CW_REPORT_KIND":"both","CW_MODE":"advisory","CW_FORMAT":"go","CW_BASE_REPORT":str(base_spool/"head.report"),
                         "CW_HEAD_REPORT":str(spool/"head.report"),"CW_JUNIT_BASE":str(root/"base.xml"),"CW_JUNIT_HEAD":str(spool/"head.xml"),
                         "CW_BASELINE_REF":base,"CW_OUT_DIR":str(provider),"NATIVE_EXIT_CODE":"0","COVERWHY_BIN":fixture.WHEEL_BIN,
                         "COVERWHY_TESTS_BIN":str(Path(fixture.WHEEL_BIN).with_name("coverwhy-tests")),"COVERWHY_PYTHON":sys.executable}
                run(["bash",SOURCE/"integrations/gitlab/scripts/run-coverwhy.sh"],env_=wrapper)
                shutil.copyfile(provider/"status.json",spool/"status.json");put(spool/"policy.json",report)
                doc={"schema":handoff.SCHEMA,"inventory":raw,"provider":"gitlab-ci","status":fixture.member(spool,"status.json"),
                     "policy":fixture.member(spool,"policy.json"),"config":fixture.member(spool,"coverwhy.json"),"policy_exit":rc,
                     "baseline_commit":base,"native_exit":0,"observed_at":"2026-01-01T00:00:00Z","junit":{"expected":1,"reports":{"native":fixture.member(spool,"head.xml")}}}
                hp=put(spool/"handoff.json",doc);received=json.loads(py("coverwhy_provider_handoff",hp,"--root",spool,"--expect-sha256",pin(hp)))
                evidence=put(spool/"evidence.json",received["evidence"]);db=spool/"db.sqlite"
                py("coverwhy_service","init","--db",db);py("coverwhy_service","ingest","--db",db,evidence)
                query=spool/"query.json";query.write_bytes(py("coverwhy_service","query","run","--db",db,"--project",fixture.PROJECT,"--repository",fixture.REPO,"--run-id",raw["run_id"]))
                check=spool/"check.json";check.write_bytes(py("coverwhy_pr_check_preview","--head",head,"--native-exit",0,"--policy-exit",rc,"--report",spool/"policy.json","--report-sha256",doc["policy"]["sha256"],"--format","github-check-run",expected=rc))
                intent=put(spool/"intent.json",{"schema":"coverwhy-pr-service-preflight-v1","project":fixture.PROJECT,"repository":fixture.REPO,
                            "branch":fixture.BRANCH,"head":head,"base":base,"pull_request":fixture.PR,"workflow_id":fixture.WORKFLOW,
                            "run_number":fixture.RUN,"run_attempt":1,"author_id":fixture.AUTHOR,"native_exit":0,"handoff_sha256":pin(hp),
                            "query_sha256":pin(query),"evidence_sha256":received["service_evidence_sha256"],"check_sha256":pin(check),"comment_sha256":None})
                rp=put(spool/"replay.json",{"schema":replay.SCHEMA,"intent_sha256":pin(intent),"baseline_inventory":bm,"diff_mode":"none"})
                shared=["--native-exit",0,"--intent",intent,"--root",spool,"--handoff",hp,"--query",query,"--check",check]
                receipt=spool/"semantic.json";receipt.write_bytes(py("coverwhy_pr_semantic_replay",rp,"--expect-sha256",pin(rp),*shared,"--source-repo",root,"--baseline-root",base_spool,expected=rc))
                args=[rp,"--expect-replay-sha256",pin(rp),"--semantic-receipt",receipt,"--expect-semantic-receipt-sha256",pin(receipt),*shared]
                old=json.loads(py("coverwhy_pr_semantic_intent",*args,expected=rc));self.assertEqual(old["eligible_success_intent"],rc==0)
                b=reference(mode+"-b",base,root/"base.full",base_spool/"head.report");h=reference(mode+"-h",head,root/"head.full",spool/"head.report")
                comp=[*args,"--baseline-root",base_spool]
                def combined(left,right,outcome,tag):
                    command=list(map(str,[sys.executable,"-B","-m","coverwhy_pr_go_inventory_intent",*comp,*ref_args("baseline",left),*ref_args("current",right)]))
                    proc=subprocess.run(command,cwd=root,env=env,capture_output=True,timeout=90)
                    self.assertEqual(proc.returncode,outcome,(tag,proc.stderr,proc.stdout));out=proc.stdout
                    (spool/(tag+".json")).write_bytes(out)
                    (spool/(tag+".stderr")).write_bytes(proc.stderr)
                    (spool/(tag+".exit")).write_text(str(proc.returncode)+"\n")
                    self.assertEqual(bool(proc.stderr),not bool(out))
                    if not out:return None
                    d=json.loads(out);self.assertTrue(d["selected_reference_inventory_matched_on_both_sides"])
                    self.assertFalse(d["native_profile_completeness_proven"]);self.assertFalse(d["report_to_commit_provenance_verified"]);self.assertFalse(d["native_execution_verified"])
                    self.assertEqual(d["eligible_success_intent"],rc==0);return d
                if mode=="full":
                    self.assertIsNotNone(combined(b,h,1,"full-policy-fail"))
                    self.assertIsNone(combined(h,b,2,"wrong-side"))
                    self.assertIsNone(combined(b._replace(receipt_sha256="a"*64),h,2,"bad-pin"))
                elif mode=="partial":
                    self.assertIsNone(combined(b,h,2,"full-reference-refused"))
                    pb=reference("partial-b-wrong-reference",base,root/"base.partial",base_spool/"head.report")
                    ph=reference("partial-h-wrong-reference",head,root/"head.partial",spool/"head.report")
                    self.assertIsNone(combined(pb,h,2,"current-refused"));self.assertIsNone(combined(b,ph,2,"baseline-refused"))
                    self.assertIsNotNone(combined(pb,ph,0,"incomplete-reference-limitation"))
                    altered=json.loads(pb.receipt.read_bytes());altered["candidate_blocks"]+=1
                    forged=put(root/"forged.json",altered)
                    self.assertIsNone(combined(pb._replace(receipt=forged,receipt_sha256=pin(forged)),ph,2,"forged-receipt"))
                else:
                    self.assertIsNotNone(combined(b,h,0,"genuine-full-pass"))
                    original=(spool/"head.report").read_bytes()
                    (spool/"head.report").write_bytes((root/"head.partial").read_bytes())
                    self.assertIsNone(combined(b,h,2,"altered-current-refused"))
                    (spool/"head.report").write_bytes(original)
                (spool/"ordinary-guard.json").write_text(json.dumps(old))
            saved=os.environ.get("CW_GO_COMPOSE_RECEIPTS")
            if saved:
                target=Path(saved);target.mkdir(parents=True,exist_ok=True)
                shutil.copytree(root,target,dirs_exist_ok=True,ignore=shutil.ignore_patterns('.git','*.sqlite','*.sqlite-*'))
                run([fixture.GIT,"bundle","create",target/"source.bundle","--all"])
