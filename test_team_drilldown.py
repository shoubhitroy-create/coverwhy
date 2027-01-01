"""Focused local saved snapshot drilldown controls."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

import coverwhy_policy as policy
import coverwhy_team_dashboard as dashboard
import coverwhy_team_drilldown as detail


class DrilldownTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ctx = ("project-private", "branch-private", "scope-private", None)
        self.commit = "1"*40
        self.key = {"run_id": "run-private", "commit_sha": self.commit, "observed_at": "2026-01-01T00:00:00Z"}
        self.obs = {"complete": True, "coverage": {"format": "coverage-py", "state": "observed",
                                                   "covered": 1, "measured": 2, "files": 1}}
        self.series = [(self.ctx, ([(self.key,self.obs,"matched",{})], "", []))]
        identity = {"flags":{"unit":{"format":"coverage-py","report_spec_sha256":"a"*64,"expected_reports":1}},
                    "ignore_sha256":"b"*64,"path_fixes_sha256":"c"*64,"normalize_separators":False,
                    "source_root_sha256":"d"*64,"effective_source_root_sha256":"e"*64}
        self.snapshot = {"schema_version":2,"kind":"coverwhy-snapshot","commit":self.commit,"complete":True,
                         "config_identity":identity,"config_digest":policy._digest(identity),
                         "flags":{"unit":{"format":"coverage-py","carried":None,
                                          "reports":[{"file":"report-private.json","sha256":"f"*64,"bytes":20}],
                                          "files":{"file-private.py":{"sha":"9"*64,"measured":"9"*64,"cells":[[1,1],[3,0]]}}}}}
        self.path = self.root / "snapshot.json"

    def bind(self, snap=None, run="run-private", flag="unit", ctx=None):
        self.path.write_text(json.dumps(self.snapshot if snap is None else snap))
        selection = list(ctx or self.ctx)
        selection[3] = selection[3] or "-"
        return detail.bind(self.series, [selection+[run,flag,str(self.path)]], dashboard.context)

    def test_bound_coordinates_and_default_privacy(self):
        html = detail.render(self.series,self.bind(),False)
        self.assertIn("1/2 lines, 1 measured uncovered",html)
        self.assertIn("Uncovered",html)
        for secret in ("file-private.py","report-private.json","project-private","branch-private","run-private","9"*64):
            self.assertNotIn(secret,html)
        self.assertIn("file-private.py",detail.render(self.series,self.bind(),True))

    def test_wrong_commit(self):
        bad = copy.deepcopy(self.snapshot);bad["commit"]="2"*40
        with self.assertRaises(ValueError):self.bind(bad)

    def test_aggregate_mismatch(self):
        bad=copy.deepcopy(self.snapshot)
        bad["flags"]["unit"]["files"]["file-private.py"]["cells"][1][1]=1
        with self.assertRaises(ValueError):self.bind(bad)

    def test_unknown_run(self):
        with self.assertRaises(ValueError):self.bind(run="missing")

    def test_missing_run_cannot_attach(self):
        self.series[0][1][0][0]=(self.key,None,"missing",{})
        with self.assertRaises(ValueError):self.bind()

    def test_wrong_flag(self):
        with self.assertRaises(ValueError):self.bind(flag="other")

    def test_incomplete_source_digest_withheld(self):
        bad=copy.deepcopy(self.snapshot);bad["complete"]=False
        file=bad["flags"]["unit"]["files"]["file-private.py"]
        file["sha"]=file["measured"]=None
        html=detail.render(self.series,self.bind(bad),False)
        self.assertIn("coordinate evidence withheld",html)
        self.assertIn("Incomplete or unattested",html)
        self.assertNotIn("<table>",html)

    def test_unattached_run_explicit(self):
        html=detail.render(self.series,{},False)
        self.assertIn("File inventory and missing file counts are unknown",html)

    def test_same_source_coordinate_changes(self):
        a={"sha":"x","measured":"x","cells":{1:False,2:True,3:True}}
        b={"sha":"x","measured":"x","cells":{1:True,2:False,4:True}}
        result=detail.changes(a,b,False)
        self.assertEqual(result[:6],(1,1,1,1,0,2))
        self.assertIn("Absent coordinates are not uncovered",detail.change_html(a,b,False))

    def test_go_weight_incompatible(self):
        a={"sha":"x","measured":"x","cells":{(1,1,2,1):(2,False),(3,1,4,1):(3,True)}}
        b={"sha":"x","measured":"x","cells":{(1,1,2,1):(2,True),(3,1,4,1):(4,False)}}
        self.assertEqual(detail.changes(a,b,True)[:6],(2,0,0,0,1,1))

    def test_source_change_withholds_comparison(self):
        a={"sha":"x","measured":"x","cells":{1:False}}
        b={"sha":"y","measured":"y","cells":{1:True}}
        self.assertIsNone(detail.changes(a,b,False))
        self.assertIn("coordinate changes withheld",detail.change_html(a,b,False))

    def test_comparison_never_bridges_gap_or_config_change(self):
        before=self.bind()
        old=before[(self.ctx,"run-private")]
        key2={**self.key,"run_id":"run-2"}
        row1=(self.key,self.obs,"matched",{})
        row2=(key2,self.obs,"matched",{"status":"observed_delta"})
        series=[(self.ctx,([row1,row2],"",[]))]
        bound={**before,(self.ctx,"run-2"):(*old[:5],"different-config")}
        self.assertNotIn("Adjacent saved file inventory",detail.render(series,bound,False))
        bound[(self.ctx,"run-2")]=old
        self.assertIn("Adjacent saved file inventory",detail.render(series,bound,False))
        gap={**self.key,"run_id":"missing"}
        series=[(self.ctx,([row1,(gap,None,"missing",{}),row2],"",[]))]
        self.assertNotIn("Adjacent saved file inventory",detail.render(series,bound,False))

    def test_script_hash_and_label_safe(self):
        self.assertEqual(len(detail.script_hash()),44)
        html=detail.render(self.series,self.bind(),False)
        self.assertIn('data-label="File 1"',html)
        self.assertNotIn("file-private.py",html)
        self.assertIn("<script>"+detail.SCRIPT+"</script>",html)

    def test_duplicate_selection(self):
        self.bind()
        entry=list(self.ctx[:3])+["-","run-private","unit",str(self.path)]
        with self.assertRaises(ValueError):
            detail.bind(self.series,[entry,entry],dashboard.context)


if __name__ == "__main__":
    unittest.main()
