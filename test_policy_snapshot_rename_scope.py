"""Per-flag baseline scope with actual Git rename/deletion/mode changes."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import coverwhy_policy


@unittest.skipUnless(shutil.which("git"), "Git required for rename scope")
class RenameScopeTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name).resolve()
        self.git("init","-q")
        self.write("alpha.py","a = 1\nb = 2\n")
        self.write("stable.py","c = 3\n")
        self.git("add","alpha.py","stable.py")
        self.base=self.commit("base")
        self.reports("alpha.py","alpha.py")
        self.config={"schema_version":1,"flags":{
            "unit":{"format":"lcov","reports":["unit.info"],"project":{"min":"100","max_drop_pp":"0"}},
            "integration":{"format":"lcov","reports":["integration.info"],"project":{"min":"100"}}},
            "project":{"min":"100","max_drop_pp":"0"},"indirect":{"max_lost_lines":0}}
        self.write("policy.json",json.dumps(self.config))
        self.snapshot=self.root/"base.snapshot"
        self.check("--advisory","--commit",self.base,"--save-snapshot",self.snapshot,code=0)
        self.assertTrue(json.loads(self.snapshot.read_text())["complete"])

    def git(self,*args):
        return subprocess.run(["git",*map(str,args)],cwd=self.root,check=True,
                              capture_output=True,text=True).stdout.strip()

    def commit(self,msg):
        self.git("-c","user.name=Fixture","-c","user.email=fixture@example.invalid","commit","-qm",msg)
        return self.git("rev-parse","HEAD")

    def write(self,name,text):
        p=self.root/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(text,encoding="utf-8")
        return p

    def reports(self,unit,integ, *, unit_subset=False):
        for flag,path in (("unit",unit),("integration",integ)):
            report=f"TN:{flag}\nSF:stable.py\nDA:1,1\nend_of_record\n"
            if path is not None:
                report+=f"SF:{path}\nDA:1,1\n"
                if not (flag=="unit" and unit_subset):
                    report+="DA:2,1\n"
                report+="end_of_record\n"
            self.write(flag+".info",report)

    def check(self,*args,code):
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            rc=coverwhy_policy.main(["--config",str(self.root/"policy.json"),"--json",*map(str,args)])
        self.assertEqual(rc,code,out.getvalue()+err.getvalue())
        return json.loads(out.getvalue())

    def current(self,code,*,rename=False):
        opts=[]
        if rename:
            # --git-base deliberately treats moves as full-destination adds.
            # Use a real saved Git patch with an explicit rename record.
            diff=self.git("diff","--find-renames",self.base,"HEAD")
            self.assertIn("rename from",diff)
            patch=self.write("change.diff",diff+"\n")
            opts=["--diff",patch,"--commit",self.git("rev-parse","HEAD")]
        else:
            opts=["--git-base",self.base]
        return self.check(*opts,"--baseline",self.snapshot,"--expect-baseline-commit",self.base,code=code)

    def rename(self,new="beta.py"):
        (self.root/new).parent.mkdir(parents=True,exist_ok=True)
        self.git("mv","alpha.py",new)
        self.commit("rename")

    def test_renamed_source_missing_from_one_flag_not_hidden_by_other(self):
        self.rename()
        self.reports(None,"beta.py")
        r=self.current(1,rename=True)
        self.assertEqual(r["verdict"],"inconclusive")
        self.assertTrue(any(p["path"]=="beta.py" and p["flag"]=="unit"
                            and "missing" in p["reason"] for p in r["problems"]))
        checks={(c["scope"],c["rule"]):c["status"] for c in r["checks"]}
        self.assertEqual(checks[("flag:unit","min")],"inconclusive")
        self.assertEqual(checks[("flag:integration","min")],"pass")

    def test_renamed_byte_identical_file_cannot_lose_cells_in_one_flag(self):
        self.rename("sub/beta.py")
        self.reports("sub/beta.py","sub/beta.py",unit_subset=True)
        r=self.current(1,rename=True)
        self.assertTrue(any(p["path"]=="sub/beta.py" and p["flag"]=="unit"
                            and "identities" in p["reason"] for p in r["problems"]))

    def test_all_flags_follow_identical_rename(self):
        self.rename("sub/beta.py")
        self.reports("sub/beta.py","sub/beta.py")
        self.assertEqual(self.current(0,rename=True)["verdict"],"pass")

    def test_case_only_rename_preserves_report_scope(self):
        # Two-step mv also works on case-insensitive worktrees.
        self.git("mv","alpha.py","temporary.py")
        self.git("mv","temporary.py","Alpha.py")
        self.commit("case-only rename")
        self.reports("Alpha.py","Alpha.py")
        self.assertEqual(self.current(0,rename=True)["verdict"],"pass")
        self.reports(None,"Alpha.py")
        report=self.current(1,rename=True)
        self.assertTrue(any(p["path"]=="Alpha.py" and p["flag"]=="unit" for p in report["problems"]))

    def test_case_only_rename_with_case_insensitive_source_lookup(self):
        # Exercise a native Git case-only rename even on a case-sensitive
        # filesystem: resolving the former spelling still finds the same file.
        self.git("mv", "alpha.py", "temporary.py")
        self.git("mv", "temporary.py", "Alpha.py")
        self.commit("case-only rename")
        self.reports("Alpha.py", "Alpha.py")
        native_identity = coverwhy_policy.Source.identity

        def case_insensitive_identity(source, path):
            return native_identity(source, "Alpha.py" if path == "alpha.py" else path)

        with patch.object(coverwhy_policy.Source, "identity", case_insensitive_identity):
            result = self.current(0, rename=True)
            self.assertEqual(result["scopes"]["total"]["covered"], 3)
            self.assertEqual(result["scopes"]["total"]["measured"], 3)
            self.assertEqual(result["verdict"], "pass")
            self.reports("Alpha.py", "Alpha.py", unit_subset=True)
            report = self.current(1, rename=True)
            self.assertTrue(any(p["path"] == "Alpha.py" and p["flag"] == "unit"
                                for p in report["problems"]))

    def test_duplicate_explicit_rename_mappings_are_rejected(self):
        self.rename()
        self.reports("beta.py","beta.py")
        actual=self.git("diff","--find-renames",self.base,"HEAD")+"\n"
        for duplicate in (actual, actual.replace("alpha.py","stable.py"), actual.replace("beta.py","gamma.py")):
            with self.subTest(duplicate=duplicate):
                patch=self.write("duplicate.patch",actual+duplicate)
                out,err=io.StringIO(),io.StringIO()
                with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
                    rc=coverwhy_policy.main(["--config",str(self.root/"policy.json"),"--json",
                                             "--baseline",str(self.snapshot),"--expect-baseline-commit",self.base,
                                             "--diff",str(patch),"--commit",self.git("rev-parse","HEAD")])
                self.assertEqual(rc,2,out.getvalue()+err.getvalue())
                self.assertIn("duplicate diff entry",err.getvalue())

    def test_genuinely_deleted_file_not_required_in_flags(self):
        self.git("rm","alpha.py")
        self.commit("delete source")
        self.reports(None,None)
        self.assertEqual(self.current(0)["verdict"],"pass")

    @unittest.skipIf(os.name=="nt","native POSIX executable-bit change")
    def test_mode_change_does_not_make_source_disappear(self):
        self.git("config","core.filemode","true")
        (self.root/"alpha.py").chmod(0o755)
        self.git("add","alpha.py")
        self.commit("mode change")
        self.reports("alpha.py","alpha.py")
        self.assertEqual(self.current(0)["verdict"],"pass")
        self.reports(None,"alpha.py")
        self.assertEqual(self.current(1)["verdict"],"inconclusive")
