"""Resolved-source alias collisions must not inflate project or component scores."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

import coverwhy_policy


class SourceAliasTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.write("good.py","def good():\n    return 1\n")
        self.write("bad.py","def bad():\n    return 2\n")
        try:
            (self.root/"alias.py").symlink_to("good.py")
        except (OSError,NotImplementedError):
            self.skipTest("internal symlink unavailable")

    def write(self,name,text):
        path=self.root/name
        path.write_text(text,encoding="utf-8")
        return path

    def section(self,name,hits):
        return "SF:"+name+"\n"+"".join(f"DA:{n},{hit}\n" for n,hit in enumerate(hits,1))+"end_of_record\n"

    def report(self,name,**sections):
        return self.write(name,"".join(self.section(path,hits) for path,hits in sections.items()))

    def flag(self,*reports,**extra):
        return {"format":"lcov","reports":list(reports),**extra}

    def check(self,flags,extra,code,*args):
        self.write("policy.json",json.dumps({"schema_version":1,"flags":flags,**extra}))
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            rc=coverwhy_policy.main(["--config",str(self.root/"policy.json"),"--json",*map(str,args)])
        self.assertEqual(rc,code,out.getvalue()+err.getvalue())
        return json.loads(out.getvalue())

    def test_duplicate_labels_inflate_project_score(self):
        self.report("native.info",**{"good.py":[1,1],"bad.py":[1,0]})
        self.report("duplicated.info",**{"good.py":[1,1],"alias.py":[1,1],"bad.py":[1,0]})
        gate={"project":{"min":"80"}}
        clean=self.check({"unit":self.flag("native.info")},gate,1)
        self.assertEqual(clean["checks"][0]["actual"],"75.00")
        r=self.check({"unit":self.flag("duplicated.info")},gate,1)
        self.assertEqual(r["checks"][0]["status"],"inconclusive")
        self.assertIsNone(r["checks"][0]["actual"])
        self.assertEqual({p["path"] for p in r["problems"]},{"good.py","alias.py"})

    def test_alias_paths_across_flags_and_overlapping_components(self):
        self.report("one.info",**{"good.py":[1,1],"bad.py":[1,0]})
        self.report("two.info",**{"alias.py":[1,1]})
        gate={"project":{"min":"80"}}
        comps={n:{"paths":[path],"project":{"min":"0"}} for n,path in
               (("good","good.py"),("alias","alias.py"),("bad","bad.py"))}
        r=self.check({"unit":self.flag("one.info",**gate),"integration":self.flag("two.info",**gate)},
                     {**gate,"components":comps},1)
        scopes={c["scope"]:c["status"] for c in r["checks"]}
        self.assertEqual(scopes["total"],"inconclusive")
        self.assertEqual(scopes["flag:unit"],"inconclusive")
        self.assertEqual(scopes["flag:integration"],"inconclusive")
        self.assertEqual(scopes["component:good"],"inconclusive")
        self.assertEqual(scopes["component:alias"],"inconclusive")
        self.assertEqual(scopes["component:bad"],"pass")

    def test_single_internal_alias_remains_valid(self):
        self.report("one.info",**{"alias.py":[1,1]})
        r=self.check({"unit":self.flag("one.info")},{"project":{"min":"100"}},0)
        self.assertEqual(r["checks"][0]["actual"],"100.00")

    def test_same_reported_label_can_union_across_flags(self):
        self.report("one.info",**{"alias.py":[1,0]})
        self.report("two.info",**{"alias.py":[0,1]})
        r=self.check({"unit":self.flag("one.info"),"integration":self.flag("two.info")},
                     {"project":{"min":"100"}},0)
        self.assertEqual(r["checks"][0]["actual"],"100.00")

    def test_distinct_hardlinked_repository_paths_not_guessed_as_aliases(self):
        # Hardlink inode equality is not report-path identity (Git tracks paths).
        try:
            os.link(self.root/"good.py",self.root/"other.py")
        except (OSError,NotImplementedError):
            self.skipTest("hardlinks unavailable")
        self.report("one.info",**{"good.py":[1,1],"other.py":[1,1],"bad.py":[1,0]})
        r=self.check({"unit":self.flag("one.info")},{"project":{"min":"80"}},0)
        self.assertEqual(r["checks"][0]["actual"],"83.33")

    def test_ambiguous_alias_report_cannot_be_complete_snapshot(self):
        self.report("one.info",**{"good.py":[1,1],"alias.py":[1,1]})
        snap=self.root/"snapshot.json"
        r=self.check({"unit":self.flag("one.info")},{"project":{"min":"100"}},0,
                     "--advisory","--commit","a"*40,"--save-snapshot",snap)
        self.assertEqual(r["verdict"],"inconclusive")
        self.assertFalse(json.loads(snap.read_text())["complete"])
