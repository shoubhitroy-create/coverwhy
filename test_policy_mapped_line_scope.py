"""A changed file cannot hide missing mapped coverage identities in a flag."""
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import coverwhy_policy


@unittest.skipUnless(shutil.which("git"), "Git required for actual diff")
class MappedLineScopeTests(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name).resolve()
        self.git("init","-q")
        self.write("m.py","a = 1\nb = 2\nc = 3\n")
        self.git("add","m.py")
        self.base=self.commit("base")
        self.flags={"unit":{"format":"lcov","reports":["unit.info"],"project":{"max_drop_pp":"0"}}}
        self.write("unit.info",self.report(((1,1),(2,1),(3,1))))

    def git(self,*args):
        return subprocess.run(["git",*map(str,args)],cwd=self.root,check=True,
                              capture_output=True,text=True).stdout.strip()

    def commit(self,label):
        self.git("-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-qm",label)
        return self.git("rev-parse","HEAD")

    def write(self,name,text):
        p=self.root/name;p.write_text(text,encoding="utf-8");return p

    def report(self,hits):
        return "SF:m.py\n"+"".join(f"DA:{n},{hit}\n" for n,hit in hits)+"end_of_record\n"

    def snapshot(self):
        conf={"schema_version":1,"flags":self.flags,"project":{"min":"100","max_drop_pp":"0"},
              "patch":{"min":"100"},"indirect":{"max_lost_lines":0}}
        self.write("policy.json",json.dumps(conf))
        self.check(0,"--advisory","--commit",self.base,"--save-snapshot",self.root/"base.snapshot")
        self.assertTrue(json.loads((self.root/"base.snapshot").read_text())["complete"])

    def check(self,code,*args):
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            rc=coverwhy_policy.main(["--config",str(self.root/"policy.json"),"--json",*map(str,args)])
        self.assertEqual(rc,code,out.getvalue()+err.getvalue())
        return json.loads(out.getvalue())

    def current(self,code):
        return self.check(code,"--git-base",self.base,"--baseline",self.root/"base.snapshot",
                          "--expect-baseline-commit",self.base)

    def change(self,text,hits):
        self.write("m.py",text);self.git("add","m.py");self.commit("head")
        self.write("unit.info",self.report(hits))

    def test_append_cannot_hide_missing_unchanged_measured_line(self):
        self.snapshot()
        self.change("a = 1\nb = 2\nc = 3\nd = 4\n",((1,1),(3,1),(4,1)))
        r=self.current(1)
        self.assertEqual(r["verdict"],"inconclusive")
        self.assertTrue(any(p["flag"]=="unit" and "unchanged" in p["reason"] and "missing" in p["reason"]
                            for p in r["problems"]))
        self.assertEqual(next(c for c in r["checks"] if c["kind"]=="indirect")["status"],"inconclusive")

    def test_insert_checks_mapped_identity_not_raw_line_number(self):
        self.snapshot()
        self.change("d = 4\na = 1\nb = 2\nc = 3\n",((1,1),(2,1),(4,1)))
        self.assertEqual(self.current(1)["verdict"],"inconclusive")

    def test_actual_modified_line_may_stop_being_measured(self):
        self.snapshot()
        self.change("a = 1\n# no longer executable\nc = 3\n",((1,1),(3,1)))
        self.assertEqual(self.current(0)["verdict"],"pass")

    def test_all_preserved_mapped_lines_are_comparable(self):
        self.snapshot()
        self.change("d = 4\na = 1\nb = 2\nc = 3\n",((1,1),(2,1),(3,1),(4,1)))
        self.assertEqual(self.current(0)["verdict"],"pass")

    def test_compatible_overlapping_flags_cannot_all_drop_same_unchanged_line(self):
        self.flags["integration"]={"format":"lcov","reports":["integration.info"]}
        self.write("unit.info",self.report(((1,1),(2,0),(3,1))))
        self.write("integration.info",self.report(((1,1),(2,1),(3,1))))
        self.snapshot()
        current=((1,1),(3,1),(4,1))
        self.change("a = 1\nb = 2\nc = 3\nd = 4\n",current)
        self.write("integration.info",self.report(current))
        report=self.current(1)
        self.assertTrue(any(p["flag"]=="unit" for p in report["problems"]))
        self.assertTrue(any(p["flag"]=="integration" for p in report["problems"]))
