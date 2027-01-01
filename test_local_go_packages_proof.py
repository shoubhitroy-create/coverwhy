"""Actual multi-package native Go success/failure and explicit scope controls."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_local_go_packages_proof as proof
import coverwhy_local_go_run_proof as local
import coverwhy_pr_semantic_replay as semantic

GO=shutil.which("go");GIT=shutil.which("git")


@unittest.skipUnless(os.name=="posix" and GO and GIT,"requires local POSIX Git and genuine Go")
class LocalGoPackagesProof(unittest.TestCase):
    def test_actual_selected_packages_pass_fail_and_missing(self):
        binary=Path(GO).resolve()
        if binary.parent.name!="bin":self.skipTest("requires root Go toolchain executable")
        probe=subprocess.run([binary,"version"],capture_output=True,timeout=10)
        if probe.returncode or not probe.stdout.startswith(b"go version go"):self.skipTest("genuine Go unavailable")
        with tempfile.TemporaryDirectory(prefix="cw-go-packages-fixture.") as temp:
            root=Path(temp).resolve();repo=root/"source";repo.mkdir();out=root/"runs";out.mkdir();logs=root/"logs";logs.mkdir()
            env={**{k:v for k,v in os.environ.items() if not k.startswith("GIT_")},
                 "PYTHONPATH":os.pathsep.join([str(Path(proof.__file__).parent),str(Path(local.__file__).parent),str(Path(semantic.__file__).parent)]+os.environ.get("PYTHONPATH","").split(os.pathsep)),
                 "PYTHONDONTWRITEBYTECODE":"1","GIT_AUTHOR_NAME":"Controlled fixture","GIT_AUTHOR_EMAIL":"fixture@example.invalid",
                 "GIT_COMMITTER_NAME":"Controlled fixture","GIT_COMMITTER_EMAIL":"fixture@example.invalid"}
            def git(*args):return subprocess.check_output([GIT,*args],cwd=repo,env=env).decode().strip()
            def put(path,value):path.write_text(json.dumps(value,sort_keys=True));return path
            def sha(path):return proof.pf._sha(path.read_bytes())
            def cli(tag,*args,expected=0):
                command=list(map(str,[sys.executable,"-B","-m","coverwhy_local_go_packages_proof",*args]));p=subprocess.run(command,cwd=root,env=env,capture_output=True,timeout=300)
                (logs/(tag+".stdout")).write_bytes(p.stdout);(logs/(tag+".stderr")).write_bytes(p.stderr);(logs/(tag+".exit")).write_text(str(p.returncode)+"\n")
                self.assertEqual(p.returncode,expected,(tag,p.stderr,p.stdout[-2000:]));return p.stdout
            module="example.test/packages-proof";git("init","-q");mod=repo/"go.mod";mod.write_text("module "+module+"\n\ngo 1.20\n")
            for name in ("alpha","beta","gamma"):
                package=repo/name;package.mkdir()
                (package/"main.go").write_text(f"package {name}\nfunc Covered() int {{ return 1 }}\nfunc Uncovered() int {{ return 2 }}\n")
                body='if Covered()!=1 { t.Fatal("wrong") }' if name!="gamma" else 't.Fatal("unselected package must not execute")'
                (package/"main_test.go").write_text(f'package {name}\nimport "testing"\nfunc TestNative(t *testing.T) {{ {body} }}\n')
            beta=repo/"beta/main_test.go";git("add","--all");git("-c","commit.gpgsign=false","commit","-qm","reviewed selected pass and excluded fail fixture")
            producer=json.loads(cli("identify","identify","--go-executable",binary));names=[module+"/alpha",module+"/beta"]
            def request(tag,nonce,packages=names):return put(root/(tag+".request.json"),{"schema":proof.SCHEMA,"nonce":nonce,"head":git("rev-parse","HEAD"),"module_path":module,"module_sha256":sha(mod),"producer":producer,"packages":packages})
            def args(req,nonce):return ["--request",req,"--expect-request-sha256",sha(req),"--expect-nonce",nonce,"--output-parent",out]
            def run_args(req,nonce):return ["run",*args(req,nonce),"--source-repo",repo,"--go-executable",binary]
            def verify_args(req,nonce,receipt,native):return ["verify",*args(req,nonce),"--receipt",receipt,"--expect-receipt-sha256",sha(receipt),"--expect-native-exit",native]
            previous=None
            for label,native,nonce in (("pass",0,"a"*64),("fail",1,"b"*64)):
                if native:beta.write_text(beta.read_text().replace("Covered()!=1","Covered()!=2"));git("add","-u");git("-c","commit.gpgsign=false","commit","-qm","reviewed selected beta failure")
                req=request(label,nonce);receipt=root/(label+".receipt.json");receipt.write_bytes(cli(label+"-run",*run_args(req,nonce),expected=native))
                d=json.loads(receipt.read_bytes());self.assertEqual(d["native_exit"],native);self.assertEqual(d["selected_packages"],names)
                cov=d["facts"]["coverage"];events=d["facts"]["events"]
                self.assertEqual((cov["covered"],cov["measured"],cov["observed_files"]),(2,4,2))
                self.assertEqual((events["observed_packages"],events["failed_packages"],events["passed"],events["failed"]),(2,native,2-native,native))
                self.assertEqual(events["packages"][names[0]]["package_terminal"],"pass")
                self.assertEqual(events["packages"][names[1]]["package_terminal"],"fail" if native else "pass")
                self.assertEqual(set(cov["packages"]),set(names));self.assertEqual(set(events["packages"]),set(names))
                self.assertFalse(d["all_module_packages_selected_proven"]);self.assertFalse(d["native_profile_completeness_proven"]);self.assertFalse(d["publisher_authorized"])
                verified=json.loads(cli(label+"-verify",*verify_args(req,nonce,receipt,native),expected=native));self.assertTrue(verified["trusted_local_receipt_pin_matched"])
                self.assertFalse(cli(label+"-reuse",*run_args(req,nonce),expected=2))
                spool=out/("run-"+nonce);coverage=spool/"coverage.out";eventfile=spool/"events.jsonl";raw=coverage.read_bytes();native_events=eventfile.read_bytes()
                lines=raw.splitlines(keepends=True);self.assertEqual(len(lines),5);self.assertTrue(any(b"/beta/" in line for line in lines))
                raw_req=json.loads(req.read_bytes());facts_dir=root/(label+"-controlled");facts_dir.mkdir()
                # Deliberately omit all measured rows for one selected package
                # from the genuine aggregate report; separately omit every
                # actual event of that package. These are not native receipts.
                missing=b"".join(line for line in lines if b"/beta/" not in line);(facts_dir/"missing-package.out").write_bytes(missing)
                with self.assertRaises(ValueError):proof._coverage_facts(missing,raw_req)
                event_missing=b"".join(line for line in native_events.splitlines(keepends=True) if json.loads(line)["Package"]!=names[1]);(facts_dir/"missing-package.jsonl").write_bytes(event_missing)
                with self.assertRaises(ValueError):proof._event_facts(event_missing,raw_req,native)
                # Same-package block omission still has every selected package
                # and observed statement count only, not full instrumentation.
                beta_uncovered=next(line for line in lines if b"/beta/" in line and line.split()[-1]==b"0")
                truncated=b"".join(line for line in lines if line!=beta_uncovered);(facts_dir/"truncated-block.out").write_bytes(truncated)
                self.assertEqual(proof._coverage_facts(truncated,raw_req)["measured"],3)
                coverage.write_bytes(truncated);self.assertFalse(cli(label+"-truncated-proof",*verify_args(req,nonce,receipt,native),expected=native or 2));coverage.write_bytes(raw)
                eventfile.write_bytes(event_missing);self.assertFalse(cli(label+"-missing-events-proof",*verify_args(req,nonce,receipt,native),expected=native or 2));eventfile.write_bytes(native_events)
                coverage.write_bytes(missing);self.assertFalse(cli(label+"-missing-coverage-proof",*verify_args(req,nonce,receipt,native),expected=native or 2));coverage.write_bytes(raw)
                # A wrong aggregate native exit contradicts actual package terminals.
                with self.assertRaises(ValueError):proof._event_facts(native_events,raw_req,1-native)
                if previous is None:previous=(req,receipt)
                else:self.assertFalse(cli("copied-prior-receipt",*verify_args(req,nonce,previous[1],native),expected=1))
            nonce="c"*64
            self.assertFalse(cli("missing-source-package",*run_args(request("missing",nonce,[names[0],module+"/missing"]),nonce),expected=2))
            for tag,packages in (("duplicate",[names[0],names[0]]),("wildcard",[names[0],module+"/..."]),("foreign",[names[0],"other.test/package"]),("unsorted",list(reversed(names)))):
                self.assertFalse(cli(tag,*run_args(request(tag,nonce,packages),nonce),expected=2))
            self.assertFalse((out/("run-"+nonce)).exists())
            # The root-only W19 request parser intentionally refuses the new schema.
            req=request("distinct-schema",nonce)
            with self.assertRaises(ValueError):local._request(req.read_bytes(),sha(req),nonce)
            saved=os.environ.get("CW_GO_PACKAGES_PROOF_RECEIPTS")
            if saved:
                target=Path(saved);target.mkdir(parents=True,exist_ok=True);shutil.copytree(root,target,dirs_exist_ok=True,ignore=shutil.ignore_patterns('.git'))
                subprocess.run([GIT,"bundle","create",target/"source.bundle","--all"],cwd=repo,env=env,check=True)
