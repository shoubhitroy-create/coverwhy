"""Actual reviewed Python local runs + selected receipt, strict composition controls."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_local_run_proof as proof
import coverwhy_pr_composed_delivery as composed
import coverwhy_pr_semantic_replay as semantic
import coverwhy_pr_selected_delivery as selected
import coverwhy_provider_handoff as handoff
import test_pr_service_preflight as fixture

SOURCE = Path(__file__).resolve().parent


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@unittest.skipUnless(os.name == "posix" and fixture.GIT and fixture.WHEEL_BIN and importlib.util.find_spec("coverage"),
                     "requires POSIX, Git, coverage.py and trusted local published wheel")
class NativeComposedDelivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="cw-composed-proof.")
        cls.addClassCleanup(temp.cleanup)
        work = Path(temp.name).resolve(); repo = work / "repo"; repo.mkdir()
        output = work / "output"; output.mkdir()
        cls.env = {**{k:v for k,v in os.environ.items() if not k.startswith("GIT_")}, "PYTHONPATH":str(SOURCE),
                   "PYTHONDONTWRITEBYTECODE":"1", "GIT_AUTHOR_NAME":"Controlled fixture", "GIT_AUTHOR_EMAIL":"fixture@example.invalid",
                   "GIT_COMMITTER_NAME":"Controlled fixture", "GIT_COMMITTER_EMAIL":"fixture@example.invalid"}

        def run(args, rc=0, env=cls.env):
            p = subprocess.run(list(map(str,args)),cwd=repo,env=env,capture_output=True,timeout=120)
            if p.returncode!=rc:raise AssertionError((args,p.returncode,rc,p.stderr,p.stdout))
            return p.stdout

        def py(module,*args,rc=0):return run([sys.executable,"-B","-m",module,*args],rc)
        def git(*args):return run([fixture.GIT,*args]).decode().strip()
        (repo/"src").mkdir();(repo/"tests").mkdir();(repo/"src/__init__.py").touch()
        source=repo/"src/main.py";source.write_text("def plus(x):\n    return x+1\n")
        tests=repo/"tests/test_main.py";tests.write_text("import unittest\nfrom src.main import plus\nclass Example(unittest.TestCase):\n def test_plus(self): self.assertEqual(plus(1),2)\n")
        cfg=fixture.put(repo/"coverwhy.json",{"schema_version":1,"flags":{"unit":{"format":"coverage-py","reports":["head.report"]}},"project":{"min":"100"}}).read_bytes()
        producer=json.loads(py("coverwhy_local_run_proof","identify"))
        git("init","-q");git("add","--all");git("-c","commit.gpgsign=false","commit","-qm","ancestor");ancestor=git("rev-parse","HEAD")
        source.write_text(source.read_text()+"# base\n");git("add","-u");git("-c","commit.gpgsign=false","commit","-qm","base");base=git("rev-parse","HEAD")

        def native_run(name, reviewed, head, number, rc):
            nonce=secrets.token_hex(32)
            req={"schema":proof.SCHEMA,"nonce":nonce,"reviewed_config_sha256":hashlib.sha256(cfg).hexdigest(),"producer":producer,
                 "project":fixture.PROJECT,"repository":fixture.REPO,"branch":fixture.BRANCH,"head":head,"base":reviewed,
                 "pull_request":fixture.PR,"workflow_id":fixture.WORKFLOW,"run_number":number,"run_attempt":1,"author_id":fixture.AUTHOR}
            rp=fixture.put(work/f"request-{name}.json",req);p=work/f"proof-{name}.json"
            p.write_bytes(py("coverwhy_local_run_proof","run","--request",rp,"--expect-request-sha256",sha(rp),
                             "--expect-nonce",nonce,"--source-repo",repo,"--output-parent",output,rc=rc))
            assert json.loads(p.read_bytes())["native_exit"]==rc
            return req,rp,p,output/("run-"+nonce)

        _,_,_,baseline=native_run("base",ancestor,base,fixture.RUN,0)
        baseline_spool=work/"baseline";baseline_spool.mkdir();shutil.copyfile(baseline/"head.report",baseline_spool/"head.report")
        baseline_snapshot=work/"baseline.json";shutil.copyfile(baseline/"head.report",repo/"head.report")
        common=["--config","coverwhy.json","--expect-policy-sha256",handoff.policy_sha256(cfg),"--json"]
        py("coverwhy_policy",*common,"--expect-tested-commit",base,"--save-snapshot",baseline_snapshot);(repo/"head.report").unlink()

        def inventory(spool,head,run_id):
            return {"schema":handoff.inventory.MANIFEST_SCHEMA,"project":fixture.PROJECT,"repository":fixture.REPO,"branch":fixture.BRANCH,
                    "commit":head,"run_id":run_id,"scope":"local","expected_flags":1,"flags":{"unit":{"format":"coverage-py",
                    "expected_reports":1,"reports":{"native":fixture.member(spool,"head.report")}}}}

        cls.inputs={}
        for native in (0,1):
            if native:tests.write_text(tests.read_text().replace("plus(1),2","plus(1),3"))
            else:source.write_text(source.read_text()+"# head\n")
            git("add","-u");git("-c","commit.gpgsign=false","commit","-qm",f"head-{native}");head=git("rev-parse","HEAD")
            number=fixture.RUN+native
            req,rp,p,produced=native_run(str(native),base,head,number,native)
            spool=work/f"spool-{native}";spool.mkdir()
            for name in ("head.report","head.xml"):shutil.copyfile(produced/name,spool/name)
            shutil.copyfile(produced/"head.report",repo/"head.report")
            report=json.loads(py("coverwhy_policy",*common,"--policy-commit",base,"--expect-tested-commit",head,"--baseline",baseline_snapshot,"--expect-baseline-commit",base));(repo/"head.report").unlink()
            (spool/"coverwhy.json").write_bytes(cfg);policy=fixture.put(spool/"policy.json",report)
            provider=work/f"wrapper-{native}"
            pe={**cls.env,"CW_REPORT_KIND":"both","CW_MODE":"advisory","CW_FORMAT":"coverage-py","CW_BASE_REPORT":str(baseline/"head.report"),
                "CW_HEAD_REPORT":str(spool/"head.report"),"CW_JUNIT_BASE":str(baseline/"head.xml"),"CW_JUNIT_HEAD":str(spool/"head.xml"),
                "CW_BASELINE_REF":base,"CW_OUT_DIR":str(provider),"NATIVE_EXIT_CODE":str(native),"COVERWHY_BIN":fixture.WHEEL_BIN,
                "COVERWHY_TESTS_BIN":str(Path(fixture.WHEEL_BIN).with_name("coverwhy-tests")),"COVERWHY_PYTHON":sys.executable}
            run(["bash",SOURCE/"integrations/gitlab/scripts/run-coverwhy.sh"],native,pe);shutil.copyfile(provider/"status.json",spool/"status.json")
            hm=inventory(spool,head,f"gh-{fixture.WORKFLOW}-{number}-1")
            hp=fixture.put(spool/"handoff.json",{"schema":handoff.SCHEMA,"inventory":hm,"provider":"gitlab-ci","status":fixture.member(spool,"status.json"),
                           "policy":fixture.member(spool,"policy.json"),"config":fixture.member(spool,"coverwhy.json"),"policy_exit":0,
                           "baseline_commit":base,"native_exit":native,"observed_at":"2026-01-01T00:00:00Z",
                           "junit":{"expected":1,"reports":{"native":fixture.member(spool,"head.xml")}}})
            received=json.loads(py("coverwhy_provider_handoff",hp,"--root",spool,"--expect-sha256",sha(hp)))
            evidence=fixture.put(spool/"evidence.json",received["evidence"]);db=spool/"db.sqlite";py("coverwhy_service","init","--db",db);py("coverwhy_service","ingest","--db",db,evidence)
            query=spool/"query.json";query.write_bytes(py("coverwhy_service","query","run","--db",db,"--project",fixture.PROJECT,"--repository",fixture.REPO,"--run-id",hm["run_id"]))
            check=spool/"check.json";check.write_bytes(py("coverwhy_pr_check_preview","--head",head,"--native-exit",native,"--policy-exit",0,"--report",policy,"--report-sha256",sha(policy),"--format","github-check-run",rc=native))
            intent=fixture.put(spool/"intent.json",{"schema":"coverwhy-pr-service-preflight-v1",**{k:req[k] for k in proof.IDENTITY.split()},
                     "native_exit":native,"handoff_sha256":sha(hp),"query_sha256":sha(query),"evidence_sha256":received["service_evidence_sha256"],"check_sha256":sha(check),"comment_sha256":None})
            replay=fixture.put(spool/"replay.json",{"schema":semantic.SCHEMA,"intent_sha256":sha(intent),"baseline_inventory":inventory(baseline_spool,base,"baseline"),"diff_mode":"none"})
            args=["--native-exit",native,"--intent",intent,"--root",spool,"--handoff",hp,"--query",query,"--check",check]
            sem=spool/"semantic.json";sem.write_bytes(py("coverwhy_pr_semantic_replay",replay,"--expect-sha256",sha(replay),*args,"--source-repo",repo,"--baseline-root",baseline_spool,rc=native))
            guard=spool/"guard.json";guard.write_bytes(py("coverwhy_pr_semantic_intent",replay,"--expect-replay-sha256",sha(replay),"--semantic-receipt",sem,"--expect-semantic-receipt-sha256",sha(sem),*args,rc=native))
            verified=spool/"verified.json";verified.write_bytes(py("coverwhy_local_run_proof","verify","--request",rp,"--expect-request-sha256",sha(rp),"--expect-nonce",req["nonce"],"--proof",p,"--expect-proof-sha256",sha(p),"--replay-manifest",replay,"--expect-replay-sha256",sha(replay),"--semantic-receipt",sem,"--expect-semantic-sha256",sha(sem),*args,rc=native))
            chosen=fixture.put(spool/"selection.json",{"schema":selected.SCHEMA,"state":"open","observed_at":"2026-01-02T00:00:00Z",**{k:req[k] for k in selected.IDENTITY.split()},"intent_sha256":sha(intent),"query_sha256":sha(query),"evidence_sha256":received["service_evidence_sha256"]})
            selection_args=["--selection",chosen,"--expect-selection-sha256",sha(chosen),"--guard",guard,"--expect-guard-sha256",sha(guard),"--intent",intent,"--query",query,"--check",check]
            sr=spool/"selected-receipt.json";sr.write_bytes(py("coverwhy_pr_selected_delivery",*selection_args,rc=native))
            vals={"verified-local-proof":verified,"expect-verified-local-proof-sha256":sha(verified),"selected-receipt":sr,"expect-selected-receipt-sha256":sha(sr),"expect-nonce":req["nonce"],"native-exit":native,
                  "request":rp,"proof":p,"replay-manifest":replay,"semantic-receipt":sem,"selection":chosen,"guard":guard,"intent":intent,"root":spool,"handoff":hp,"query":query,"check":check}
            cls.inputs[native]=(vals,selection_args)
        saved=os.environ.get("CW_COMPOSED_DELIVERY_RECEIPTS")
        if saved:
            destination=Path(saved);destination.mkdir(parents=True,exist_ok=True)
            for native,(vals,_) in cls.inputs.items():
                sub=destination/f"native-{native}";sub.mkdir();shutil.copytree(vals["root"],sub/"spool",ignore=shutil.ignore_patterns('db.sqlite'))
                for key in ('request','proof'):shutil.copyfile(vals[key],sub/(key+'.json'))
                (sub/'pins.json').write_text(json.dumps({k:v for k,v in vals.items() if not isinstance(v,Path)},sort_keys=True))

    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.scratch=Path(temp.name);self.number=0

    def invoke(self,native,rc,changes=None,label="compose"):
        vals=copy.copy(self.inputs[native][0]);vals.update(changes or {})
        args=[sys.executable,"-B","-m","coverwhy_pr_composed_delivery",*[x for k,v in vals.items() for x in ('--'+k,str(v))]]
        p=subprocess.run(args,cwd=SOURCE,capture_output=True,timeout=45);self.assertEqual(p.returncode,rc,p.stderr)
        self.number+=1;saved=os.environ.get("CW_COMPOSED_DELIVERY_RECEIPTS")
        if saved:
            sub=Path(saved)/self._testMethodName/f'{self.number:02}-{label}';sub.mkdir(parents=True)
            (sub/'stdout.json').write_bytes(p.stdout);(sub/'stderr.txt').write_bytes(p.stderr);(sub/'exit.txt').write_text(str(rc)+'\n')
        return p

    def test_actual_native_success_and_failure(self):
        for native in (0,1):
            p=self.invoke(native,native);self.assertFalse(p.stderr);d=json.loads(p.stdout)
            self.assertIs(d['eligible_success_intent'],native==0);self.assertEqual(d['native_exit'],native)
            self.assertTrue(d['local_proof_receipt_reverified']);self.assertTrue(d['selected_delivery_receipt_reverified'])
            self.assertEqual(d['service_gate'],'native_failed' if native else 'passed')
            for flag in ('local_process_reexecuted_by_composer','identity_authenticated','remote_freshness_verified','publisher_authorized','network_used','journal_read_or_written'):self.assertIs(d[flag],False)

    def test_red_before_selected_alone_ignores_invalid_proof_compose_blocks(self):
        vals,selection_args=self.inputs[0]
        old=subprocess.run([sys.executable,'-B','-m','coverwhy_pr_selected_delivery',*map(str,selection_args)],cwd=SOURCE,capture_output=True,timeout=30)
        self.assertEqual(old.returncode,0);self.assertEqual(old.stdout,vals['selected-receipt'].read_bytes())
        bad=self.scratch/'bad-proof.json';bad.write_bytes(vals['proof'].read_bytes()+b'\n')
        p=self.invoke(0,2,{'proof':bad},'invalid-raw-proof');self.assertFalse(p.stdout)
        p=self.invoke(0,2,{'expect-verified-local-proof-sha256':'0'*64},'invalid-verified-pin');self.assertFalse(p.stdout)
        # Matching selected native failure must remain nonzero even with bad proof.
        p=self.invoke(1,1,{'proof':bad},'invalid-failure-proof');self.assertFalse(p.stdout)
        saved=os.environ.get('CW_COMPOSED_DELIVERY_RECEIPTS')
        if saved:(Path(saved)/'red-before-selected-alone.json').write_bytes(old.stdout)
        print('selected gate alone accepted valid ordinary receipt with invalid local proof supplied only to composer; strict composition refused',flush=True)

    def test_cross_run_stale_and_tampered_inputs_block(self):
        a,_=self.inputs[0];b,_=self.inputs[1]
        for changes in ({'selected-receipt':b['selected-receipt'],'expect-selected-receipt-sha256':b['expect-selected-receipt-sha256']},
                        {'verified-local-proof':b['verified-local-proof'],'expect-verified-local-proof-sha256':b['expect-verified-local-proof-sha256']},
                        {'request':b['request']},{'expect-nonce':b['expect-nonce']},{'selection':b['selection']},{'query':b['query']},
                        {'guard':b['guard']},{'expect-selected-receipt-sha256':'1'*64}):
            with self.subTest(keys=list(changes)):self.assertFalse(self.invoke(0,2,changes).stdout)
        # Each independently valid selection includes its genuine own guard
        # and snapshot, but may not be joined to the other actual run's proof.
        for native, other in ((0,b),(1,a)):
            crossed={key:other[key] for key in ('selected-receipt','expect-selected-receipt-sha256','selection','guard')}
            self.assertFalse(self.invoke(native,native or 2,crossed,'cross-complete-selected-lineage').stdout)
        # Re-pinned structurally valid selected/verified receipt tampering cannot
        # survive exact recomputation of original inputs.
        for name,pinfield,key,value in (('selected-receipt','expect-selected-receipt-sha256','plan_sha256','2'*64),
                                        ('verified-local-proof','expect-verified-local-proof-sha256','raw_policy_sha256','3'*64)):
            d=json.loads(a[name].read_bytes());d[key]=value;path=fixture.put(self.scratch/f'{name}.json',d)
            self.assertFalse(self.invoke(0,2,{name:path,pinfield:sha(path)}).stdout)
        spool=self.scratch/'altered-spool';shutil.copytree(a['root'],spool)
        (spool/'head.xml').write_bytes((spool/'head.xml').read_bytes()+b'\n')
        self.assertFalse(self.invoke(0,2,{'root':spool},'tampered-junit').stdout)
        shutil.copyfile(a['root']/'head.xml',spool/'head.xml')
        (spool/'head.report').write_bytes((spool/'head.report').read_bytes()+b'\n')
        self.assertFalse(self.invoke(0,2,{'root':spool},'tampered-coverage').stdout)
        shutil.copyfile(a['root']/'head.report',spool/'head.report')
        (spool/'policy.json').write_bytes((spool/'policy.json').read_bytes()+b'\n')
        self.assertFalse(self.invoke(0,2,{'root':spool},'tampered-raw-policy').stdout)
