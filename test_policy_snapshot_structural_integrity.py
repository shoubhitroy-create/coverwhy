"""Snapshot Go coordinates obey the current policy's block invariants."""
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import coverwhy
import coverwhy_policy


@unittest.skipUnless(shutil.which("git"), "Git required for actual baseline diff")
class SnapshotStructureTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.git("init","-q")
        self.write("m.go","package demo\nfunc a() int { return 1 }\nfunc b() int { return 2 }\n")
        self.git("add","m.go")
        self.base=self.commit("base")
        self.write("unit.out","mode: set\nm.go:2.1,2.1 0 0\nm.go:2.16,2.24 1 1\nm.go:3.16,3.24 1 1\n")
        self.write("policy.json",json.dumps({"schema_version":1,"flags":{"u":{"format":"go","reports":["unit.out"]}},
                                           "project":{"max_drop_pp":"0"}}))
        self.snapshot=self.root/"good.snapshot"
        self.call(0,"--advisory","--commit",self.base,"--save-snapshot",self.snapshot)
        self.assertTrue(json.loads(self.snapshot.read_text())["complete"])

    def git(self,*args):
        return subprocess.run(["git",*args],cwd=self.root,check=True,capture_output=True,text=True).stdout.strip()

    def commit(self,msg):
        self.git("-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-qm",msg)
        return self.git("rev-parse","HEAD")

    def write(self,name,text):
        p=self.root/name;p.write_text(text,encoding="utf-8");return p

    def call(self,code,*args):
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            rc=coverwhy_policy.main(["--config",str(self.root/"policy.json"),"--json",*map(str,args)])
        self.assertEqual(rc,code,out.getvalue()+err.getvalue())
        return json.loads(out.getvalue()) if out.getvalue() else err.getvalue()

    def test_valid_zero_statement_empty_span_roundtrip(self):
        r=self.call(0,"--baseline",self.snapshot,"--expect-baseline-commit",self.base)
        self.assertEqual(r["checks"][0]["status"],"pass")

    def test_positive_size_zero_width_cannot_be_a_strict_policy_baseline(self):
        self.write("m.go","package demo\nfunc a() int { return 3 }\nfunc b() int { return 2 }\n")
        self.git("add","m.go");self.commit("head")
        self.write("unit.out","mode: set\nm.go:2.1,2.1 0 0\nm.go:2.16,2.24 1 0\nm.go:3.16,3.24 1 1\n")
        legitimate=self.call(1,"--git-base",self.base,"--baseline",self.snapshot)
        self.assertEqual(legitimate["checks"][0]["actual"],"50.000")
        impossible=json.loads(self.snapshot.read_text())
        cells=impossible["flags"]["u"]["files"]["m.go"]["cells"]
        block=next(c for c in cells if c[0]==2 and c[4]==1)
        block[2],block[3],block[5]=block[0],block[1],0
        bad=self.write("impossible.snapshot",json.dumps(impossible))
        err=self.call(2,"--git-base",self.base,"--expect-baseline-commit",self.base,"--baseline",bad)
        self.assertIn("strict policy requires physical-source mapping",err)


    def test_native_line_directive_logical_block_not_a_strict_snapshot(self):
        # Captured Go 1.22.12 producer output. This is valid native aggregate
        # coverage despite logical positions collapsing the block width.
        self.write("go.mod","module example.org/coverprobe\n\ngo 1.22\n")
        self.write("zero.go","package coverprobe\nvar Counter int\nfunc Zero() {\n"
                   "    Counter++\n//line zero.go:3:12\n}\n")
        profile=self.write("native-zero.out","mode: set\nexample.org/coverprobe/zero.go:3.13,3.13 1 1\n")
        self.assertEqual(coverwhy.read_profile(profile,"go").files, {"example.org/coverprobe/zero.go":(1,1)})
        self.write("policy.json",json.dumps({"schema_version":1,"flags":{"u":{"format":"go","reports":["native-zero.out"]}},
                                           "project":{"min":"100"}}))
        snapshot=self.root/"directive.snapshot"
        report=self.call(1,"--commit",self.base,"--save-snapshot",snapshot)
        self.assertEqual(report["verdict"],"inconclusive")
        self.assertIn("coordinates disagree",json.dumps(report["problems"]))
        self.assertFalse(json.loads(snapshot.read_text())["complete"])
