"""Independent policy CLI false-green regression tests for actual report scope."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent


class PolicyMergeIntegrity(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.write("src/a.py", "x=1\ny=2\n")
        self.write("src/b.py", "z=3\n")
        self.write("src/g.go", "package main\nfunc f() {}\nfunc g() {}\n")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def lcov(self, name, files):
        out = []
        for path, rows in files.items():
            out += [f"SF:{path}", *(f"DA:{n},{hit}" for n, hit in rows.items()),
                    f"LF:{len(rows)}", f"LH:{sum(int(str(h).split(',')[0]) > 0 for h in rows.values())}", "end_of_record"]
        return self.write(name, "\n".join(out) + "\n")

    def conf(self, flags, **settings):
        return self.write("coverwhy.json", json.dumps({"schema_version": 1, "flags": flags, **settings}))

    def flag(self, fmt, *names, **settings):
        return {"format": fmt, "reports": list(names), **settings}

    def check(self, expected, *args):
        result = subprocess.run([sys.executable, "-B", "-m", "coverwhy_policy", "--config", str(self.root/"coverwhy.json"),
                                 "--json", *map(str,args)], cwd=ROOT, capture_output=True, text=True, timeout=25)
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        return json.loads(result.stdout)

    def reasons(self, report):
        return " | ".join(p["reason"] for p in report["problems"])

    def test_carried_hit_never_turns_current_project_component_or_flag_green(self):
        self.lcov("unit.info", {"src/a.py": {1:0,2:1}})
        integration=self.lcov("integration.info", {"src/a.py": {1:1,2:0}})
        self.conf({"unit":self.flag("lcov","unit.info"),
                   "integration":self.flag("lcov","integration.info",carryforward=True,project={"min":"50"})},
                  project={"min":"100"}, components={"overlap":{"paths":["src/**","src/a.py"],"project":{"min":"100"}}})
        base=self.root/"base.json";next_snapshot=self.root/"next.json"
        old=self.check(0,"--commit","a"*40,"--save-snapshot",base)
        self.assertEqual(old["scopes"]["total"]["covered"],2)
        self.assertEqual(old["scopes"]["component:overlap"]["measured"],2)
        integration.unlink()
        r=self.check(1,"--baseline",base,"--commit","b"*40,"--save-snapshot",next_snapshot)
        for name in ("total","component:overlap","flag:integration"):
            self.assertIsNone(r["scopes"][name]["percent"])
            self.assertEqual(r["scopes"][name]["status"],"inconclusive")
        self.assertEqual((r["scopes"]["total"]["covered"],r["scopes"]["total"]["measured"]),(1,2))
        self.assertEqual(r["scopes"]["flag:integration"]["measured"],0)
        self.assertEqual(r["flags"]["integration"]["reports"],[])
        self.assertEqual(r["flags"]["integration"]["historical_reference_only"]["covered"],1)
        self.assertEqual(r["flags"]["integration"]["historical_reference_only"]["from_commit"],"a"*40)
        self.assertTrue(all(check["status"]=="inconclusive" for check in r["checks"]))
        self.assertFalse(json.loads(next_snapshot.read_text(encoding="utf-8"))["complete"])
        again=self.check(1,"--baseline",next_snapshot,"--commit","c"*40)
        self.assertIsNone(again["flags"]["integration"]["carried"])

    def test_same_file_different_go_blocks_and_statement_weights_withheld(self):
        self.write("a.out", "mode: set\nsrc/g.go:2.1,2.10 1 1\n")
        for rows in ("src/g.go:3.1,3.10 1 1\n", "src/g.go:2.1,2.10 2 1\n"):
            self.write("b.out", "mode: set\n"+rows)
            self.conf({"go":self.flag("go","a.out","b.out")},project={"min":"100"})
            report=self.check(1)
            self.assertIsNone(report["scopes"]["total"]["percent"])
            self.assertEqual(report["checks"][0]["status"],"inconclusive")
            self.assertIn("statement",self.reasons(report))

    def test_equal_go_lexically_overlapping_blocks_are_not_conflicts(self):
        rows = "src/g.go:2.1,3.10 2 {a}\nsrc/g.go:2.3,2.9 1 {b}\n"
        self.write("a.out", "mode: set\n"+rows.format(a=1,b=0))
        self.write("b.out", "mode: set\n"+rows.format(a=0,b=1))
        self.conf({"go":self.flag("go","a.out","b.out")},project={"min":"100"})
        report=self.check(0)
        self.assertEqual((report["scopes"]["total"]["covered"],report["scopes"]["total"]["measured"]),(3,3))

    def test_lcov_checksum_conflicts_within_and_across_flags_withhold_path(self):
        self.lcov("a.info",{"src/a.py":{1:"1,AAAAAAAAAAAAAAAAAAAAAA",2:"0,CCCCCCCCCCCCCCCCCCCCCC"}})
        self.lcov("b.info",{"src/a.py":{1:"0,BBBBBBBBBBBBBBBBBBBBBB",2:"1,CCCCCCCCCCCCCCCCCCCCCC"}})
        for flags in ({"suite":self.flag("lcov","a.info","b.info")},
                      {"unit":self.flag("lcov","a.info"),"integration":self.flag("lcov","b.info")}):
            self.conf(flags,project={"min":"100"})
            report=self.check(1)
            self.assertIn("conflicting LCOV line checksums",self.reasons(report))
            self.assertIsNone(report["scopes"]["total"]["percent"])
            self.assertEqual(report["scopes"]["total"]["measured"],0)
            self.assertNotIn("AAAAAAAAAAAAAAAAAAAAAA",json.dumps(report))
        # Optional/matching checksums do not independently prove provenance,
        # but no explicit contradiction is present and compatible hits OR.
        self.lcov("b.info",{"src/a.py":{1:0,2:"1,CCCCCCCCCCCCCCCCCCCCCC"}})
        self.conf({"unit":self.flag("lcov","a.info"),"integration":self.flag("lcov","b.info")},project={"min":"100"})
        self.assertEqual(self.check(0)["scopes"]["total"]["covered"],2)

    def test_mixed_statement_and_line_metrics_not_invented_in_json(self):
        self.write("a.out","mode: set\nsrc/g.go:2.1,2.10 1 1\n")
        self.lcov("a.info",{"src/a.py":{1:1,2:1}})
        flags={"go":self.flag("go","a.out",project={"min":"100"}),"line":self.flag("lcov","a.info",project={"min":"100"})}
        self.conf(flags,components={"both":{"paths":["src/**"]}})
        report=self.check(0)
        for name in ("total","component:both"):
            row=report["scopes"][name]
            self.assertEqual(row["status"],"mixed_units")
            for key in ("covered","measured","unit","percent"):
                self.assertIsNone(row[key])
        self.assertEqual(report["scopes"]["flag:go"]["percent"],"100.00")
        self.conf(flags,project={"min":"0"})
        report=self.check(1)
        self.assertEqual(next(c for c in report["checks"] if c["scope"]=="total")["status"],"inconclusive")

    def test_physical_report_reused_in_one_or_multiple_flags_cannot_pass(self):
        a=self.lcov("a.info",{"src/a.py":{1:1,2:1}})
        for flags in ({"suite":self.flag("lcov","a.info","a.info")},
                      {"unit":self.flag("lcov","a.info",project={"min":"100"}),"integration":self.flag("lcov","a.info",project={"min":"100"})}):
            self.conf(flags,project={"min":"100"})
            report=self.check(1)
            self.assertIn("same physical report file",self.reasons(report))
            self.assertTrue(all(c["status"]=="inconclusive" for c in report["checks"]))
        try:
            os.link(a,self.root/"hardlink.info")
        except (OSError,NotImplementedError):
            return
        self.conf({"unit":self.flag("lcov","a.info"),"integration":self.flag("lcov","hardlink.info")},project={"min":"100"})
        self.assertIn("multiple flags",self.reasons(self.check(1)))

    def test_unmatched_glob_cannot_be_masked_by_other_pattern_cardinality(self):
        self.lcov("a-1.info",{"src/a.py":{1:1,2:0}})
        self.lcov("a-2.info",{"src/a.py":{1:0,2:1}})
        self.conf({"suite":self.flag("lcov","a-*.info","b-*.info",expected_reports=2)},project={"min":"100"})
        report=self.check(1)
        self.assertIn("expected report is missing: b-*.info",self.reasons(report))
        self.assertIsNone(report["scopes"]["total"]["percent"])

    def test_other_flag_cannot_hide_disappearing_reported_source(self):
        self.lcov("unit.info",{"src/a.py":{1:0,2:0},"src/b.py":{1:1}})
        self.lcov("integration.info",{"src/a.py":{1:1,2:1},"src/b.py":{1:1}})
        self.conf({"unit":self.flag("lcov","unit.info"),"integration":self.flag("lcov","integration.info")},project={"min":"100"})
        base=self.root/"base.json";head=self.root/"head.json"
        self.check(0,"--commit","a"*40,"--save-snapshot",base)
        self.lcov("unit.info",{"src/b.py":{1:1}})
        report=self.check(1,"--baseline",base,"--commit","b"*40,"--save-snapshot",head)
        self.assertIn("file measured by this flag",self.reasons(report))
        self.assertIsNone(report["scopes"]["flag:unit"]["percent"])
        self.assertIsNone(report["scopes"]["total"]["percent"])
        self.assertFalse(json.loads(head.read_text(encoding="utf-8"))["complete"])

    def test_all_ignored_or_zero_measured_report_cannot_be_complete(self):
        self.lcov("a.info",{"src/a.py":{1:1,2:1}})
        self.conf({"suite":self.flag("lcov","a.info")},ignore=["src/**"])
        snapshot=self.root/"empty.json"
        r=self.check(1,"--commit","a"*40,"--save-snapshot",snapshot)
        self.assertIn("no measured source coverage",self.reasons(r))
        self.assertFalse(json.loads(snapshot.read_text(encoding="utf-8"))["complete"])

    def test_flag_patch_threshold_cannot_borrow_other_flags_changed_file(self):
        self.write("src/a.py","x=1\ny=2\n")
        self.lcov("unit.info",{"src/b.py":{1:1}})
        self.lcov("integration.info",{"src/a.py":{1:1,2:1}})
        diff=self.write("change.patch","diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1,2 @@\n x=1\n+y=2\n")
        flags={"unit":self.flag("lcov","unit.info",patch={"min":"0"}),"integration":self.flag("lcov","integration.info")}
        self.conf(flags,patch={"min":"100"})
        snapshot=self.root/"patch-gap.json"
        r=self.check(1,"--diff",diff,"--commit","a"*40,"--save-snapshot",snapshot)
        self.assertFalse(json.loads(snapshot.read_text(encoding="utf-8"))["complete"])
        self.assertEqual(next(c for c in r["checks"] if c["scope"]=="flag:unit")["status"],"inconclusive")
        self.assertIsNone(r["scopes"]["flag:unit"]["patch"]["percent"])
        self.assertTrue(any(q["flag"]=="unit" and q["path"]=="src/a.py" for q in r["problems"]))
        # Not every intentionally disjoint flag must cover every changed file
        # when there is no threshold for that individual flag.
        del flags["unit"]["patch"]
        self.conf(flags,patch={"min":"100"})
        self.check(0,"--diff",diff)
        # A baseline capture has no diff to evaluate. Fresh actual reports can
        # still form a complete snapshot even if the patch gate is inconclusive.
        base_snapshot=self.root/"capture.json"
        self.check(1,"--commit","b"*40,"--save-snapshot",base_snapshot)
        self.assertTrue(json.loads(base_snapshot.read_text(encoding="utf-8"))["complete"])


if __name__ == "__main__":
    unittest.main()
