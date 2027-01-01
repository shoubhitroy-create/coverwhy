"""Real fixed native Go pass/fail and independently pinned local receipts."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_local_go_run_proof as proof
import coverwhy_pr_semantic_replay as semantic

GO = shutil.which("go")
GIT = shutil.which("git")


@unittest.skipUnless(os.name == "posix" and GO and GIT, "requires local POSIX Git and genuine Go")
class LocalGoRunProof(unittest.TestCase):
    def test_native_pass_fail_and_pins(self):
        binary = Path(GO).resolve()
        if binary.parent.name != "bin":self.skipTest("requires root Go toolchain executable")
        tool = subprocess.run([binary,"version"],capture_output=True,timeout=10)
        if tool.returncode or not tool.stdout.startswith(b"go version go"):
            self.skipTest("genuine Go toolchain unavailable")
        with tempfile.TemporaryDirectory(prefix="cw-local-go-proof-fixture.") as temp:
            root=Path(temp).resolve();repo=root/"source";repo.mkdir();out=root/"output";out.mkdir();logs=root/"logs";logs.mkdir()
            env={**{k:v for k,v in os.environ.items() if not k.startswith("GIT_")},
                 "PYTHONPATH":os.pathsep.join([str(Path(proof.__file__).parent),str(Path(semantic.__file__).parent)] + os.environ.get("PYTHONPATH","").split(os.pathsep)),
                 "PYTHONDONTWRITEBYTECODE":"1","GIT_AUTHOR_NAME":"Controlled fixture","GIT_AUTHOR_EMAIL":"fixture@example.invalid",
                 "GIT_COMMITTER_NAME":"Controlled fixture","GIT_COMMITTER_EMAIL":"fixture@example.invalid"}
            def git(*args):return subprocess.check_output([GIT,*args],cwd=repo,env=env).decode().strip()
            def py(tag,*args,expected=0):
                cmd=list(map(str,[sys.executable,"-B","-m","coverwhy_local_go_run_proof",*args]))
                p=subprocess.run(cmd,cwd=root,env=env,capture_output=True,timeout=300)
                (logs/(tag+".stdout")).write_bytes(p.stdout);(logs/(tag+".stderr")).write_bytes(p.stderr);(logs/(tag+".exit")).write_text(str(p.returncode)+"\n")
                self.assertEqual(p.returncode,expected,(tag,p.stderr,p.stdout[-2000:]));return p.stdout
            def put(path,value):path.write_text(json.dumps(value,sort_keys=True));return path
            def sha(path):return proof.pf._sha(path.read_bytes())
            git("init","-q")
            module="example.test/local-proof";mod=repo/"go.mod";mod.write_text("module "+module+"\n\ngo 1.20\n")
            (repo/"main.go").write_text("package fixture\nfunc Covered() int { return 1 }\nfunc Uncovered() int { return 2 }\n")
            tests=repo/"main_test.go";tests.write_text('package fixture\nimport "testing"\nfunc TestNative(t *testing.T) { if Covered()!=1 { t.Fatal("wrong") } }\n')
            git("add","--all");git("-c","commit.gpgsign=false","commit","-qm","genuine pass fixture")
            producer=json.loads(py("identify","identify","--go-executable",binary));self.assertEqual(producer["go_sha256"],sha(binary))
            def request(label,nonce,head=None,edit=None):
                data={"schema":proof.SCHEMA,"nonce":nonce,"head":head or git("rev-parse","HEAD"),"module_path":module,"module_sha256":sha(mod),"producer":producer}
                data.update(edit or {});return put(root/(label+".request.json"),data)
            def run_args(req,nonce):return ["run","--request",req,"--expect-request-sha256",sha(req),"--expect-nonce",nonce,"--source-repo",repo,"--output-parent",out,"--go-executable",binary]
            def verify_args(req,nonce,receipt,native):return ["verify","--request",req,"--expect-request-sha256",sha(req),"--expect-nonce",nonce,"--receipt",receipt,"--expect-receipt-sha256",sha(receipt),"--expect-native-exit",native,"--output-parent",out]
            nonces=("a"*64,"b"*64);receipts=[];requests=[]
            for label,native,nonce in (("pass",0,nonces[0]),("fail",1,nonces[1])):
                if native:
                    tests.write_text(tests.read_text().replace('Covered()!=1','Covered()!=2'))
                    git("add","-u");git("-c","commit.gpgsign=false","commit","-qm","genuine failed test fixture")
                req=request(label,nonce);receipt=root/(label+".receipt.json");receipt.write_bytes(py(label+"-run",*run_args(req,nonce),expected=native));requests.append(req);receipts.append(receipt)
                raw=json.loads(receipt.read_bytes());self.assertEqual(raw["native_exit"],native)
                self.assertEqual(raw["facts"]["coverage"]["measured"],2);self.assertEqual(raw["facts"]["coverage"]["covered"],1)
                self.assertEqual(raw["facts"]["events"]["failed"],native);self.assertEqual(raw["facts"]["events"]["passed"],1-native)
                for flag in ("native_profile_completeness_proven","whole_toolchain_attested","source_execution_sandboxed","native_junit_generated","remote_freshness_verified","publisher_authorized"):
                    self.assertIs(raw[flag],False)
                verified=json.loads(py(label+"-verify",*verify_args(req,nonce,receipt,native),expected=native))
                self.assertTrue(verified["trusted_local_receipt_pin_matched"]);self.assertFalse(verified["local_process_reexecuted_by_verifier"])
                for role,(name,cap) in proof.ARTIFACTS.items():
                    self.assertEqual(raw["artifacts"][role]["sha256"],sha(out/("run-"+nonce)/name))
                self.assertFalse(py(label+"-duplicate-run",*run_args(req,nonce),expected=2))
            # Wrong live checked-out commit, untracked or dirty tracked source,
            # wrong pinned producer/module/nonce: refuse before test execution.
            self.assertFalse(py("stale-source",*run_args(requests[0],nonces[0]),expected=2))
            new="c"*64;(repo/"untracked.txt").write_text("untracked")
            self.assertFalse(py("dirty-untracked",*run_args(request("dirty",new),new),expected=2));(repo/"untracked.txt").unlink()
            old=tests.read_bytes();tests.write_bytes(old+b"\n// dirty\n")
            self.assertFalse(py("dirty-tracked",*run_args(request("dirty-tracked",new),new),expected=2));tests.write_bytes(old)
            bad={**producer,"go_sha256":"d"*64}
            self.assertFalse(py("wrong-producer",*run_args(request("bad-producer",new,edit={"producer":bad}),new),expected=2))
            self.assertFalse(py("wrong-module-digest",*run_args(request("bad-module",new,edit={"module_sha256":"e"*64}),new),expected=2))
            self.assertFalse(py("wrong-nonce",*run_args(request("wrong-nonce",new),"d"*64),expected=2))
            self.assertFalse((out/("run-"+new)).exists())
            # Copied/stale receipt and altered same-nonce native stream are
            # rejected even if a new receipt digest is supplied for a forgery.
            self.assertFalse(py("copied-receipt",*verify_args(requests[0],nonces[0],receipts[1],0),expected=2))
            forged=json.loads(receipts[0].read_bytes());forged["native_exit"]=1;forged_path=put(root/"forged.json",forged)
            self.assertFalse(py("repinned-forged",*verify_args(requests[0],nonces[0],forged_path,0),expected=2))
            pass_events=out/("run-"+nonces[0])/"events.jsonl";saved=pass_events.read_bytes();pass_events.write_bytes((out/("run-"+nonces[1])/"events.jsonl").read_bytes())
            self.assertFalse(py("copied-events",*verify_args(requests[0],nonces[0],receipts[0],0),expected=2));pass_events.write_bytes(saved)
            fail_cov=out/("run-"+nonces[1])/"coverage.out";saved=fail_cov.read_bytes();fail_cov.unlink()
            self.assertFalse(py("missing-failure-coverage",*verify_args(requests[1],nonces[1],receipts[1],1),expected=1));fail_cov.write_bytes(saved)
            # Narrow module scope refuses external dependency directives.
            mod.write_text(mod.read_text()+"\nrequire example.invalid/not-fetched v1.0.0\n");git("add","-u");git("-c","commit.gpgsign=false","commit","-qm","unsupported module directive")
            self.assertFalse(py("external-module-refused",*run_args(request("external",new),new),expected=2));self.assertFalse((out/("run-"+new)).exists())
            saved=os.environ.get("CW_LOCAL_GO_RUN_RECEIPTS")
            if saved:
                target=Path(saved);target.mkdir(parents=True,exist_ok=True)
                shutil.copytree(root,target,dirs_exist_ok=True,ignore=shutil.ignore_patterns('.git'))
                subprocess.run([GIT,"bundle","create",target/"source.bundle","--all"],cwd=repo,env=env,check=True)

    def test_native_build_failure_has_no_run_receipt(self):
        binary=Path(GO).resolve()
        if binary.parent.name != "bin":self.skipTest("requires root Go toolchain executable")
        probe=subprocess.run([binary,"version"],capture_output=True,timeout=10)
        if probe.returncode or not probe.stdout.startswith(b"go version go"):self.skipTest("genuine Go toolchain unavailable")
        with tempfile.TemporaryDirectory(prefix="cw-local-go-build-failure.") as temp:
            root=Path(temp).resolve();repo=root/"source";repo.mkdir();out=root/"out";out.mkdir()
            env={**{k:v for k,v in os.environ.items() if not k.startswith("GIT_")},
                 "PYTHONPATH":os.pathsep.join([str(Path(proof.__file__).parent),str(Path(semantic.__file__).parent)] + os.environ.get("PYTHONPATH","").split(os.pathsep)),
                 "PYTHONDONTWRITEBYTECODE":"1","GIT_AUTHOR_NAME":"Controlled fixture","GIT_AUTHOR_EMAIL":"fixture@example.invalid",
                 "GIT_COMMITTER_NAME":"Controlled fixture","GIT_COMMITTER_EMAIL":"fixture@example.invalid"}
            def git(*args):return subprocess.check_output([GIT,*args],cwd=repo,env=env).decode().strip()
            git("init","-q");mod=repo/"go.mod";mod.write_text("module example.test/build-failure\n\ngo 1.20\n")
            (repo/"main.go").write_text("package fixture\nfunc Broken() int { }\n")
            (repo/"main_test.go").write_text('package fixture\nimport "testing"\nfunc TestNative(t *testing.T) { Broken() }\n')
            git("add","--all");git("-c","commit.gpgsign=false","commit","-qm","controlled invalid build fixture")
            producer=proof.identify(binary,root);nonce="f"*64
            req=root/"request.json";req.write_text(json.dumps({"schema":proof.SCHEMA,"nonce":nonce,"head":git("rev-parse","HEAD"),
                "module_path":"example.test/build-failure","module_sha256":proof.pf._sha(mod.read_bytes()),"producer":producer},sort_keys=True))
            p=subprocess.run([sys.executable,"-B","-m","coverwhy_local_go_run_proof","run","--request",str(req),"--expect-request-sha256",proof.pf._sha(req.read_bytes()),
                              "--expect-nonce",nonce,"--source-repo",str(repo),"--output-parent",str(out),"--go-executable",str(binary)],cwd=root,env=env,capture_output=True,timeout=300)
            self.assertEqual(p.returncode,1,(p.stderr,p.stdout));self.assertFalse(p.stdout);self.assertEqual(p.stderr.decode().strip(),proof.ERROR)
            self.assertEqual(list((out/("run-"+nonce)).iterdir()),[])
            saved=os.environ.get("CW_LOCAL_GO_BUILD_FAILURE_RECEIPTS")
            if saved:
                target=Path(saved);target.mkdir(parents=True,exist_ok=True);shutil.copytree(repo,target/"source",ignore=shutil.ignore_patterns('.git'))
                shutil.copyfile(req,target/"request.json");(target/"run.stdout").write_bytes(p.stdout);(target/"run.stderr").write_bytes(p.stderr);(target/"run.exit").write_text(str(p.returncode)+"\n")
                subprocess.run([GIT,"bundle","create",target/"source.bundle","--all"],cwd=repo,env=env,check=True)
