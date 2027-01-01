"""Real Go reporter block inventory controls, including complete-reference limitations."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_go_inventory as inventory

ROOT = Path(__file__).resolve().parent
COMMIT = "a" * 40  # controlled caller selection; not a proof of provenance


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class NativeGoInventoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        go=shutil.which("go")
        if not go:raise unittest.SkipTest("Go toolchain unavailable")
        probe=subprocess.run([go,"version"],capture_output=True,text=True,timeout=10)
        if probe.returncode or not probe.stdout.startswith("go version go"):raise unittest.SkipTest("No genuine Go compiler on PATH")
        temp=tempfile.TemporaryDirectory(prefix="cw-go-inventory.");cls.addClassCleanup(temp.cleanup);cls.root=Path(temp.name)
        for path,text in {"go.mod":"module example.test/truncation\n\ngo 1.20\n",
                          "a.go":"package truncation\n\nfunc First() int { return 1 }\n",
                          "z.go":"package truncation\n\nfunc Second() int { return 2 }\nfunc Untested() int { return 3 }\n",
                          "coverage_test.go":'package truncation\nimport "testing"\nfunc TestFirst(t *testing.T) { if First()!=1 { t.Fatal("bad") } }\nfunc TestSecond(t *testing.T) { if Second()!=2 { t.Fatal("bad") } }\n'}.items():
            (cls.root/path).write_text(text)
        env={**os.environ,"GOTOOLCHAIN":"local","GOPROXY":"off","GOSUMDB":"off","GOFLAGS":"-mod=mod"}
        for name,extra in (("full",()),("different-hits",("-run","TestFirst")),("different-mode",("-covermode=count",))):
            p=subprocess.run([go,"test","-count=1","-coverprofile="+name+".out",*extra,"./..."],cwd=cls.root,env=env,capture_output=True,timeout=90)
            if p.returncode:raise AssertionError((name,p.stderr,p.stdout))
        cls.full=cls.root/"full.out";lines=cls.full.read_bytes().splitlines(keepends=True)
        assert len(lines)==4 and lines[-1].split()[-1]==b"0",lines
        (cls.root/"missing-block.out").write_bytes(b"".join(lines[:-1]))
        (cls.root/"missing-file.out").write_bytes(b"".join(lines[:2]))
        cls.manifest=cls.root/"manifest.json";cls.manifest.write_text(json.dumps({"schema":inventory.SCHEMA,"tested_commit":COMMIT,"reference_sha256":sha(cls.full)}))
        saved=os.environ.get("CW_GO_INVENTORY_RECEIPTS")
        if saved:
            target=Path(saved);target.mkdir(parents=True,exist_ok=True)
            for name in ('go.mod','a.go','z.go','coverage_test.go','full.out','different-hits.out','different-mode.out','missing-block.out','missing-file.out','manifest.json'):
                shutil.copyfile(cls.root/name,target/name)
            (target/'go-version.txt').write_text(probe.stdout)

    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.scratch=Path(temp.name);self.counter=0

    def cli(self,candidate,rc,*,reference=None,manifest=None,changes=None,extra=()):
        ref=reference or self.full;m=manifest or self.manifest
        values={"reference-manifest":m,"expect-manifest-sha256":sha(m),"reference":ref,"candidate":candidate,
                "expect-candidate-sha256":sha(candidate),"expect-tested-commit":COMMIT}
        values.update(changes or {})
        p=subprocess.run([sys.executable,"-B","-m","coverwhy_go_inventory",*[arg for k,v in values.items() for arg in ('--'+k,str(v))],*extra],cwd=ROOT,capture_output=True,timeout=30)
        self.assertEqual(p.returncode,rc,p.stderr);self.counter+=1
        saved=os.environ.get("CW_GO_INVENTORY_RECEIPTS")
        if saved:
            sub=Path(saved)/self._testMethodName/f'{self.counter:02}';sub.mkdir(parents=True)
            (sub/'stdout.json').write_bytes(p.stdout);(sub/'stderr.txt').write_bytes(p.stderr);(sub/'exit.txt').write_text(str(rc)+'\n')
        if rc==2:
            self.assertFalse(p.stdout);self.assertNotIn(str(self.scratch).encode(),p.stderr);return None
        self.assertFalse(p.stderr);d=json.loads(p.stdout);self.assertIs(d['selected_reference_inventory_matched'],rc==0)
        for flag in ('native_profile_completeness_proven','report_to_commit_provenance_verified','native_execution_verified','remote_freshness_verified'):
            self.assertIs(d[flag],False)
        return d

    def test_actual_native_profile_and_changed_hits_mode(self):
        d=self.cli(self.full,0);self.assertEqual((d['reference_blocks'],d['reference_files']),(3,2))
        candidate=self.root/'different-hits.out';self.assertNotEqual(candidate.read_bytes(),self.full.read_bytes());self.cli(candidate,0)
        d=self.cli(self.root/'different-mode.out',1);self.assertEqual((d['reference_mode'],d['candidate_mode']),('set','count'))
        self.assertEqual(d['missing_blocks']+d['extra_blocks']+d['changed_statement_count_blocks'],0)

    def test_actual_truncation_report_only_vs_independent_reference(self):
        for name,missing_files,missing_blocks in (("missing-block",0,1),("missing-file",1,2)):
            path=self.root/(name+'.out')
            old=subprocess.run([sys.executable,"-B","-m","coverwhy","--format","go","--json","--min-coverage","100",path.as_posix()],cwd=ROOT,capture_output=True,timeout=30)
            self.assertEqual(old.returncode,0);self.assertEqual(json.loads(old.stdout)['pct'],100.0)
            receipt=self.cli(path,1);self.assertEqual((receipt['missing_files'],receipt['missing_blocks']),(missing_files,missing_blocks))
        # Duplicate a retained row rather than the missing native zero-hit
        # row: raw line count alone would match, exact inventory still not.
        path=self.scratch/'duplicate-retained.out';partial=(self.root/'missing-block.out').read_bytes();path.write_bytes(partial+partial.splitlines(keepends=True)[-1]);self.assertEqual(self.cli(path,1)['missing_blocks'],1)
        saved=os.environ.get('CW_GO_INVENTORY_RECEIPTS')
        if saved:(Path(saved)/'report-only-green.json').write_bytes(old.stdout)

    def test_mutated_block_size_extra_file_and_pin_errors(self):
        raw=self.full.read_bytes();lines=raw.splitlines(keepends=True)
        changed=self.scratch/'changed-size.out';changed.write_bytes(b''.join(lines[:-1])+lines[-1].replace(b' 1 0',b' 2 0'));self.assertEqual(self.cli(changed,1)['changed_statement_count_blocks'],1)
        extra=self.scratch/'extra-file.out';extra.write_bytes(raw+lines[-1].replace(b'/z.go:',b'/other.go:'));d=self.cli(extra,1);self.assertEqual((d['extra_files'],d['extra_blocks']),(1,1))
        invalid=self.scratch/'malformed.out';invalid.write_bytes(raw+b'broken');self.cli(invalid,2)
        conflicting=self.scratch/'conflicting.out';conflicting.write_bytes(raw+lines[-1].replace(b' 1 0',b' 2 0'));self.cli(conflicting,2)
        for changes in ({'expect-tested-commit':'b'*40},{'expect-manifest-sha256':'c'*64},{'expect-candidate-sha256':'d'*64},{'reference':self.root/'missing-block.out'}):
            self.cli(self.full,2,changes=changes)
        self.cli(self.full,2,extra=('--expect-tested-commit',COMMIT))
        altered=self.scratch/'duplicate-manifest.json';altered.write_text(self.manifest.read_text().rstrip('}')+',"tested_commit":"'+COMMIT+'"}');self.cli(self.full,2,manifest=altered)

    def test_incomplete_reference_is_not_proof_of_completeness(self):
        # A mistaken operator independently pins an incomplete reference. The
        # check can establish equality only, never discover omitted evidence.
        partial=self.root/'missing-block.out';m=self.scratch/'partial-reference.json';m.write_text(json.dumps({"schema":inventory.SCHEMA,"tested_commit":COMMIT,"reference_sha256":sha(partial)}))
        d=self.cli(partial,0,reference=partial,manifest=m);self.assertEqual(d['reference_blocks'],2);self.assertFalse(d['native_profile_completeness_proven'])
        d=self.cli(self.full,1,reference=partial,manifest=m);self.assertEqual(d['extra_blocks'],1)
