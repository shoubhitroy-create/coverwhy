"""Genuine fixed local Go runs with separately captured native references."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_local_go_inventory_proof as composed
import coverwhy_local_go_run_proof as proof
import coverwhy_pr_semantic_replay as semantic

GO=shutil.which("go")
GIT=shutil.which("git")


@unittest.skipUnless(os.name=="posix" and GO and GIT,"requires local POSIX Git and genuine Go")
class LocalGoInventoryProof(unittest.TestCase):
    def test_native_proof_and_independent_references(self):
        binary=Path(GO).resolve()
        if binary.parent.name!="bin":self.skipTest("requires root Go toolchain executable")
        probe=subprocess.run([binary,"version"],capture_output=True,timeout=10)
        if probe.returncode or not probe.stdout.startswith(b"go version go"):self.skipTest("genuine Go unavailable")
        with tempfile.TemporaryDirectory(prefix="cw-go-inventory-proof-fixture.") as temp:
            root=Path(temp).resolve();repo=root/"source";repo.mkdir();out=root/"runs";out.mkdir();logs=root/"logs";logs.mkdir();reference_home=root/"reference-home";reference_home.mkdir()
            env={**{k:v for k,v in os.environ.items() if not k.startswith("GIT_")},
                 "PYTHONPATH":os.pathsep.join([str(Path(composed.__file__).parent),str(Path(proof.__file__).parent),str(Path(semantic.__file__).parent)]+os.environ.get("PYTHONPATH","").split(os.pathsep)),
                 "PYTHONDONTWRITEBYTECODE":"1","GIT_AUTHOR_NAME":"Controlled fixture","GIT_AUTHOR_EMAIL":"fixture@example.invalid",
                 "GIT_COMMITTER_NAME":"Controlled fixture","GIT_COMMITTER_EMAIL":"fixture@example.invalid"}
            def git(*args):return subprocess.check_output([GIT,*args],cwd=repo,env=env).decode().strip()
            def put(path,value):path.write_text(json.dumps(value,sort_keys=True));return path
            def sha(path):return proof.pf._sha(path.read_bytes())
            def cli(tag,module,*args,expected=0):
                command=list(map(str,[sys.executable,"-B","-m",module,*args]));p=subprocess.run(command,cwd=root,env=env,capture_output=True,timeout=300)
                (logs/(tag+".stdout")).write_bytes(p.stdout);(logs/(tag+".stderr")).write_bytes(p.stderr);(logs/(tag+".exit")).write_text(str(p.returncode)+"\n")
                self.assertEqual(p.returncode,expected,(tag,p.stderr,p.stdout[-2000:]));return p.stdout
            module="example.test/inventory-proof";git("init","-q");mod=repo/"go.mod";mod.write_text("module "+module+"\n\ngo 1.20\n")
            (repo/"main.go").write_text("package fixture\nfunc Covered() int { return 1 }\nfunc Uncovered() int { return 2 }\n")
            tests=repo/"main_test.go";tests.write_text('package fixture\nimport "testing"\nfunc TestNative(t *testing.T) { if Covered()!=1 { t.Fatal("wrong") } }\n')
            git("add","--all");git("-c","commit.gpgsign=false","commit","-qm","reviewed pass")
            producer=json.loads(cli("identify","coverwhy_local_go_run_proof","identify","--go-executable",binary))
            previous=None
            for label,native,nonce in (("pass",0,"a"*64),("fail",1,"b"*64)):
                if native:
                    tests.write_text(tests.read_text().replace("Covered()!=1","Covered()!=2"));git("add","-u");git("-c","commit.gpgsign=false","commit","-qm","reviewed failed test")
                head=git("rev-parse","HEAD");request=put(root/(label+".request.json"),{"schema":proof.SCHEMA,"nonce":nonce,"head":head,
                    "module_path":module,"module_sha256":sha(mod),"producer":producer})
                opt=["--request",request,"--expect-request-sha256",sha(request),"--expect-nonce",nonce,"--output-parent",out]
                receipt=root/(label+".proof.json");receipt.write_bytes(cli(label+"-native-run","coverwhy_local_go_run_proof","run",*opt,"--source-repo",repo,"--go-executable",binary,expected=native))
                candidate=out/("run-"+nonce)/"coverage.out";selected=json.loads(receipt.read_bytes());self.assertEqual(selected["native_exit"],native)
                # Independently captured native reference. Exact same reviewed
                # commit/module and fixed native count mode, separate direct
                # invocation and output path, no reference provenance claim.
                reference=root/(label+".reference.out")
                rc,events,err=proof._capture([str(binary),"test","-json","-count=1","-covermode=count","-coverprofile="+str(reference),"."],repo,
                    proof._environment(reference_home,binary),240,proof.MAX_EVENTS,proof.MAX_STDERR)
                self.assertEqual(rc,native);(root/(label+".reference-events.jsonl")).write_bytes(events);(root/(label+".reference-stderr.txt")).write_bytes(err)
                (root/(label+".reference-exit.txt")).write_text(str(rc)+"\n")
                self.assertEqual(sha(reference),sha(candidate));self.assertEqual(proof._events(events,module,native)["failed"],native)
                def ref_pair(tag,report,expected,claimed_head=head):
                    m=put(root/(tag+".ref-manifest.json"),{"schema":composed.inventory.SCHEMA,"tested_commit":claimed_head,"reference_sha256":sha(report)})
                    r=root/(tag+".inventory-receipt.json")
                    r.write_bytes(cli(tag+"-inventory","coverwhy_go_inventory","--reference-manifest",m,"--expect-manifest-sha256",sha(m),
                        "--reference",report,"--candidate",candidate,"--expect-candidate-sha256",sha(candidate),"--expect-tested-commit",claimed_head,expected=expected))
                    context={"schema":composed.SCHEMA,"tested_commit":head,"module_path":module,"module_sha256":sha(mod),"producer":producer,
                             "scope":composed.SCOPE,"reference_manifest_sha256":sha(m)}
                    c=put(root/(tag+".context.json"),context)
                    return c,m,report,r
                valid=ref_pair(label,reference,0)
                def combined(tag,parts,expected,*,proof_receipt=receipt,nonce_override=nonce,context_pin=None,inventory_pin=None):
                    c,m,report,r=parts
                    args=["--request",request,"--expect-request-sha256",sha(request),"--expect-nonce",nonce_override,"--output-parent",out,
                          "--receipt",proof_receipt,"--expect-receipt-sha256",sha(proof_receipt),"--expect-native-exit",native,
                          "--reference-context",c,"--expect-reference-context-sha256",context_pin or sha(c),"--reference-manifest",m,"--reference-report",report,
                          "--inventory-receipt",r,"--expect-inventory-receipt-sha256",inventory_pin or sha(r)]
                    raw=cli(tag,"coverwhy_local_go_inventory_proof",*args,expected=expected)
                    if not raw:return None
                    d=json.loads(raw);self.assertEqual(d["native_exit"],native);self.assertTrue(d["selected_reference_inventory_matched"])
                    self.assertEqual(d["selected_native_candidate_sha256"],sha(candidate));self.assertEqual(d["reference_sha256"],sha(report));self.assertEqual(d["head"],head)
                    for flag in ("reference_capture_authenticated","reference_completeness_proven","native_profile_completeness_proven","semantic_pr_lineage_verified","publisher_authorized","native_junit_generated","remote_freshness_verified"):
                        self.assertIs(d[flag],False)
                    return d
                self.assertIsNotNone(combined(label+"-composed",valid,native))
                # Tests use independently generated reference bytes. A
                # deliberately incomplete reference cannot match full proof.
                partial=root/(label+".truncated-reference.out");lines=reference.read_bytes().splitlines(keepends=True);self.assertEqual(len(lines),3);self.assertEqual(lines[-1].split()[-1],b"0");partial.write_bytes(b"".join(lines[:-1]))
                mismatch=ref_pair(label+"-partial",partial,1)
                self.assertIsNone(combined(label+"-partial-ref-refused",mismatch,native or 2))
                if not native:
                    c,m,r,inv=valid
                    for field,value in (("scope","different-runner-scope"),("tested_commit","e"*40),("module_sha256","e"*64),("module_path","example.test/other"),("producer",{**producer,"go_sha256":"e"*64})):
                        bad=json.loads(c.read_bytes());bad[field]=value;cp=put(root/(field+".json"),bad)
                        self.assertIsNone(combined("bad-context-"+field,(cp,m,r,inv),2))
                    self.assertIsNone(combined("wrong-context-pin",valid,2,context_pin="e"*64))
                    self.assertIsNone(combined("wrong-inventory-pin",valid,2,inventory_pin="e"*64))
                    bad=json.loads(inv.read_bytes());bad["candidate_blocks"]+=1;forged=put(root/"forged-inventory.json",bad)
                    self.assertIsNone(combined("repinned-inventory",(c,m,r,forged),2))
                    raw=candidate.read_bytes();candidate.write_bytes(partial.read_bytes())
                    self.assertIsNone(combined("changed-proof-candidate",valid,2));candidate.write_bytes(raw)
                    self.assertIsNone(combined("wrong-nonce",valid,2,nonce_override="c"*64))
                    previous=(valid,receipt)
                else:
                    # Even identical report bytes do not make a previous
                    # reference context or local execution receipt current.
                    self.assertIsNone(combined("old-reference-context",previous[0],1))
                    c,m,r,inv=valid
                    self.assertIsNone(combined("old-execution-receipt",valid,1,proof_receipt=previous[1]))
                    old_manifest=previous[0][1];bad=json.loads(c.read_bytes());bad["reference_manifest_sha256"]=sha(old_manifest)
                    altered=put(root/"old-manifest-new-context.json",bad)
                    self.assertIsNone(combined("old-manifest-repinned-context",(altered,old_manifest,previous[0][2],previous[0][3]),1))
            saved=os.environ.get("CW_GO_INVENTORY_PROOF_RECEIPTS")
            if saved:
                target=Path(saved);target.mkdir(parents=True,exist_ok=True)
                shutil.copytree(root,target,dirs_exist_ok=True,ignore=shutil.ignore_patterns('.git','reference-home'))
                subprocess.run([GIT,"bundle","create",target/"source.bundle","--all"],cwd=repo,env=env,check=True)
