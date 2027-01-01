"""Actual offline CLI composition and adversarial receipt-binding controls."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NATIVE = ROOT/"examples/branch-line-adapters"


def run(module, *args):
    return subprocess.run([sys.executable, "-B", "-m", module, *map(str,args)], cwd=ROOT,
                          capture_output=True, check=False, timeout=30)


def raw(body):
    return (json.dumps(body, sort_keys=True)+"\n").encode()


def digest(data):
    return sha256(data).hexdigest()


@unittest.skipUnless(shutil.which("git"), "local Git fixture required")
class AssemblyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        cls.source = cls.root/"project"
        cls.source.mkdir()

        def git(*args):
            return subprocess.run(["git","-C",str(cls.source),"-c","user.name=Fixture",
                "-c","user.email=fixture@example.invalid","-c","commit.gpgsign=false",
                "-c","core.autocrlf=false","-c","core.hooksPath="+str(cls.root/"no-hooks"),*args],
                capture_output=True,check=True,timeout=15).stdout
        git("init","-q")
        (cls.source/"app.py").write_bytes(b"def f(x):\n    if x:\n        return 1\n    return 2\n")
        git("add","app.py")
        git("commit","-qm","base")
        (cls.source/"app.py").write_bytes((NATIVE/"app.py").read_bytes())
        git("add","app.py")
        git("commit","-qm","candidate")
        cls.head = git("rev-parse","HEAD").decode().strip()
        cls.patch = git("diff","--no-ext-diff","HEAD^","HEAD","--","app.py")
        cls.patch_path = cls.root/"native.patch"
        cls.patch_path.write_bytes(cls.patch)
        # Actual saved native coverage.py LCOV report for the byte-identical
        # controlled fixture. This is a local replay, not a fresh hosted run.
        (cls.source/"head.info").write_bytes((NATIVE/"head.info").read_bytes())
        config = cls.source/"policy.json"
        config.write_text(json.dumps({"schema_version":1,"flags":{"unit":{
            "format":"lcov","reports":["head.info"]}},"project":{"min":"70"}}),encoding="utf-8")
        result = run("coverwhy_policy","--config",config,"--root",cls.source,"--commit",cls.head,"--json")
        if result.returncode != 0:
            raise AssertionError(result.stdout, result.stderr)
        policy = cls.root/"policy-result.json"
        policy.write_bytes(result.stdout)
        cls.bodies = {}
        for native_exit in (0,17):
            create = run("coverwhy_pr_check_preview","--head",cls.head,"--native-exit",native_exit,
                        "--policy-exit",0,"--report",policy,"--report-sha256",digest(result.stdout),
                        "--format","github-check-run")
            if create.returncode != native_exit:
                raise AssertionError(create.stderr)
            cls.bodies[native_exit] = create.stdout

        result = run("coverwhy_candidate_diff",cls.source/"head.info","--format","lcov",
                     "--diff",cls.patch_path,"--source-root",cls.source,"--changed-branches","--json")
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        saved = cls.root/"coverage-review.json"
        saved.write_bytes(result.stdout)
        projected = run("coverwhy_annotations",saved,cls.patch_path,"--source-root",cls.source,
                        "--output-format","github-checks")
        if projected.returncode != 0:
            raise AssertionError(projected.stderr)
        cls.native_plan = projected.stdout

    def invoke(self, body=None, plan=None, patch_digest=None, rc=0, **overrides):
        body_bytes = self.bodies[0] if body is None else body if isinstance(body,bytes) else raw(body)
        plan_bytes = self.native_plan if plan is None else plan if isinstance(plan,bytes) else raw(plan)
        body_path = self.root/"assembly-body.json"
        plan_path = self.root/"assembly-annotations.json"
        body_path.write_bytes(body_bytes)
        plan_path.write_bytes(plan_bytes)
        values = {"head":self.head,"patch-sha256":patch_digest or digest(self.patch),
                  "body-sha256":digest(body_bytes),"annotation-sha256":digest(plan_bytes)}
        values.update(overrides)
        args = [str(body_path),str(plan_path)]
        for key,value in values.items():
            args += ["--expected-"+key,value]
        result = run("coverwhy_check_annotation_plan",*args)
        self.assertEqual(result.returncode,rc,result.stderr)
        if rc:
            self.assertEqual(result.stdout,b"")
            self.assertNotIn(b"Traceback",result.stderr)
            return None
        self.assertEqual(result.stderr,b"")
        payload = json.loads(result.stdout)
        self.assertEqual(payload["schema"],"coverwhy-check-annotation-assembly-v1")
        self.assertEqual(payload["expected_head"],self.head)
        self.assertEqual(payload["expected_patch_sha256"],values["patch-sha256"])
        self.assertEqual(payload["check_body_sha256"],digest(body_bytes))
        self.assertEqual(payload["annotation_plan_sha256"],digest(plan_bytes))
        self.assertIs(payload["posted"],False)
        self.assertIs(payload["report_provenance_verified"],False)
        self.assertIs(payload["network_verified"],False)
        return payload

    def test_native_fixture_and_original_gate_outcome_preserved(self):
        for code in (0,17):
            with self.subTest(native_exit=code):
                original = json.loads(self.bodies[code])
                payload = self.invoke(body=self.bodies[code])
                create = payload["create_body"]
                self.assertEqual(create["output"].pop("annotations")[0]["path"],"app.py")
                self.assertEqual(create,original)
                self.assertEqual(payload["annotation_count"],1)
                self.assertEqual(payload["update_bodies"],[])
                self.assertIs(payload["updates_require_real_check_run_id"],False)

    def synthetic_plan(self, misses):
        # Existing actual projection of a controlled added-line source/patch
        # establishes real batching without inventing a server receipt.
        root = self.root/"batch"
        root.mkdir(exist_ok=True)
        name = "code%,file.py"
        values = ["v=1"]*101
        (root/name).write_text("\n".join(values)+"\n",encoding="utf-8")
        patch = (f"diff --git a/{name} b/{name}\n--- /dev/null\n+++ b/{name}\n@@ -0,0 +1,101 @@\n"+
                 "".join("+"+line+"\n" for line in values)).encode()
        path = root/"change.patch"
        path.write_bytes(patch)
        row = {"path":name,"status":"observed","covered":list(range(misses+1,102)),
               "uncovered":list(range(1,misses+1)),"unmeasured":[],"unknown":[]}
        report = {"mode":"candidate-diff","format":"lcov","baseline_supplied":False,
            "changed_line_evidence":{"format":"lcov","status":"complete","source_verified":True,
            "report_note_count":0,"report_incomplete_count":0,
            "counts":{"covered":101-misses,"uncovered":misses,"unmeasured":0,"unknown":0,"opaque_files":0},
            "coverage_percent":f"{100*(101-misses)/101:.2f}","files":[row]}}
        saved = root/"coverage.json"
        saved.write_bytes(raw(report))
        plan = run("coverwhy_annotations",saved,path,"--source-root",root,"--output-format","github-checks")
        self.assertEqual(plan.returncode,0,plan.stderr)
        return plan.stdout,digest(patch)

    def test_zero_and_two_bounded_request_fragments(self):
        for n in (0,50,51,100):
            with self.subTest(n=n):
                plan,patch = self.synthetic_plan(n)
                # Synthetic batch contract test, not a claim that the native
                # fixture head owns this unrelated artificial patch.
                payload = self.invoke(plan=plan,patch_digest=patch)
                create = payload["create_body"]
                self.assertEqual(payload["annotation_count"],n)
                self.assertIs(payload["updates_require_real_check_run_id"],n>50)
                if n==0:
                    self.assertEqual(create,json.loads(self.bodies[0]))
                else:
                    self.assertEqual(len(create["output"]["annotations"]),min(50,n))
                self.assertEqual(len(payload["update_bodies"]),int(n>50))
                for update in payload["update_bodies"]:
                    self.assertEqual(set(update),{"output"})
                    self.assertEqual(len(update["output"]["annotations"]),n-50)
                    for key in ("title","summary"):
                        self.assertEqual(update["output"][key],create["output"][key])
                    self.assertFalse(set(update)&{"status","conclusion","head_sha","id"})
                    self.assertEqual(update["output"]["annotations"][0]["path"],"code%,file.py")
                    self.assertEqual(update["output"]["annotations"][0]["start_line"],51)

    def test_expected_head_and_patch_and_both_artifact_byte_receipts(self):
        for overrides in ({"head":"b"*40 if self.head!="b"*40 else "a"*40},
                          {"patch-sha256":"0"*64},{"body-sha256":"0"*64},
                          {"annotation-sha256":"0"*64}):
            with self.subTest(overrides=overrides):
                self.invoke(rc=2,**overrides)

    def test_tampered_fields_rejected_even_with_new_digest(self):
        for field,value in (("path","../private.py"),("annotation_level","failure"),("message","unexpected tool text"),
                            ("end_line",1000),("start_line",True)):
            with self.subTest(field=field):
                plan = json.loads(self.native_plan)
                plan["batches"][0]["annotations"][0][field] = value
                self.invoke(plan=plan,rc=2)
        body = json.loads(self.bodies[0])
        body["output"]["summary"] += "\nInjected summary"
        self.invoke(body=body,rc=2)
        body = json.loads(self.bodies[17])
        body["conclusion"] = "success"
        self.invoke(body=body,rc=2)
        body = json.loads(self.bodies[0])
        body["output"]["annotations"] = []
        self.invoke(body=body,rc=2)

    def test_scope_duplicates_and_truncation_rejected(self):
        for field,value in (("annotated_hunks_verified",False),("report_provenance_verified",True),
                            ("withheld_metrics",["branch"]),("withheld_observed_targets",1),
                            ("source_report_omitted_rows",1),("annotation_count",2)):
            with self.subTest(field=field):
                plan = json.loads(self.native_plan)
                plan[field] = value
                self.invoke(plan=plan,rc=2)
        duplicate = json.loads(self.native_plan)
        duplicate["batches"][0]["annotations"].append(copy.deepcopy(duplicate["batches"][0]["annotations"][0]))
        duplicate["annotation_count"] = 2
        self.invoke(plan=duplicate,rc=2)
        plan,dig = self.synthetic_plan(101)
        # The producer honestly reports its cap; assembly refuses truncation.
        self.assertEqual(json.loads(plan)["omitted_annotations"],1)
        self.invoke(plan=plan,patch_digest=dig,rc=2)
        oversized,dig = self.synthetic_plan(51)
        oversized = json.loads(oversized)
        oversized["batches"] = [{"annotations":[a for b in oversized["batches"] for a in b["annotations"]]}]
        self.invoke(plan=oversized,patch_digest=dig,rc=2)
        duplicate_key = self.native_plan.replace(b'{"annotated_hunks_verified": true,',
                                                b'{"annotated_hunks_verified": true,"annotated_hunks_verified": true,',1)
        self.assertNotEqual(duplicate_key,self.native_plan)
        self.invoke(plan=duplicate_key,rc=2)
