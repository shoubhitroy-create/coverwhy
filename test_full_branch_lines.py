"""Native mixed line/branch evidence for the branch-complete line metric."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from coverwhy_full_branch_lines import compare_fully_covered_changed_lines

FIX = Path(__file__).resolve().parent/"examples/branch-line-adapters"
JAVA = Path(__file__).resolve().parent/"examples/java-line-adapters"
PATCH = "diff --git a/a.js b/a.js\n--- a/a.js\n+++ b/a.js\n@@ -1 +1,3 @@\n old\n+new1\n+new2\n"


def lcov(details="",totals="BRF:0\nBRH:0\n",lines="DA:1,1\nDA:2,1\nDA:3,1\nLF:3\nLH:3\n"):
    return "SF:a.js\n"+lines+details+totals+"end_of_record\n"


class FullBranchLinesTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        (self.root/"a.js").write_text("old\nnew1\nnew2\n")

    def compare(self,data,**kw):
        return compare_fully_covered_changed_lines(data,"lcov",PATCH,source_root=self.root,**kw)

    def test_native_mixed_python_cobertura_matches_diff_cover_branch_flag(self):
        for fmt,ext in (("coverage-py","json"),("lcov","info"),("cobertura","xml")):
            with self.subTest(fmt=fmt):
                result=compare_fully_covered_changed_lines((FIX/("head."+ext)).read_bytes(),fmt,
                    (FIX/"patch.diff").read_text(),source_root=FIX,minimum="50")
                self.assertEqual(result["status"],"complete")
                self.assertEqual(result["coverage_percent"],"50.00")
                self.assertEqual(result["ordinary_line_coverage"]["coverage_percent"],"100.00")
                self.assertEqual(result["branch_outcome_coverage"]["coverage_percent"],"50.00")
                self.assertEqual(result["counts"]["partial_branch_lines"],1)
                self.assertEqual(result["counts"]["branchless_covered"],1)
                self.assertEqual(result["files"][0]["branchful_not_fully_covered"],[2])
                self.assertEqual(result["fully_covered_line_gate"]["status"],"pass")

    def test_native_java_and_clover_projection_distinct_metrics(self):
        for fmt in ("jacoco","clover"):
            kw={"project_prefix":"src"} if fmt=="jacoco" else {"report_root":"/tmp/diffcover-java-audit/repo"}
            with self.subTest(fmt=fmt):
                x=compare_fully_covered_changed_lines((JAVA/"head"/(fmt+".xml")).read_bytes(),fmt,
                    (JAVA/"patch.diff").read_text(),source_root=JAVA/"candidate",**kw)
                self.assertEqual(x["coverage_percent"],"25.00")
                self.assertEqual(x["ordinary_line_coverage"]["coverage_percent"],"50.00")
                self.assertEqual(x["branch_outcome_coverage"]["coverage_percent"],"50.00")
                self.assertEqual(x["counts"]["branchful_not_fully_covered"],1)
                self.assertEqual(x["counts"]["branchless_covered"],1)
                self.assertEqual(x["counts"]["branchless_uncovered"],2)

    def test_explicit_branchless_lines_use_ordinary_coverage_not_vacuous_100(self):
        x=self.compare(lcov(lines="DA:1,1\nDA:2,1\nDA:3,0\nLF:3\nLH:2\n"),minimum="50")
        self.assertEqual(x["status"],"complete")
        self.assertEqual(x["coverage_percent"],"50.00")
        self.assertEqual(x["counts"]["branchless_covered"],1)
        self.assertEqual(x["counts"]["branchless_uncovered"],1)
        self.assertIsNone(x["branch_outcome_coverage"]["coverage_percent"])
        self.assertEqual(x["fully_covered_line_gate"]["status"],"pass")

    def test_fully_taken_branches_and_mixed_lines(self):
        x=self.compare(lcov("BRDA:2,0,0,1\nBRDA:2,0,1,1\n","BRF:2\nBRH:2\n"),minimum="100")
        self.assertEqual(x["counts"]["branchful_fully_covered"],1)
        self.assertEqual(x["counts"]["branchless_covered"],1)
        self.assertEqual(x["coverage_percent"],"100.00")

    def test_unknown_branch_scope_does_not_become_branchless(self):
        x=self.compare(lcov(totals=""),minimum="0")
        self.assertEqual(x["status"],"inconclusive")
        self.assertEqual(x["counts"]["branchless_covered"],0)
        self.assertIsNone(x["coverage_percent"])
        self.assertEqual(x["fully_covered_line_gate"]["status"],"fail")
        raw=json.loads((FIX/"head.json").read_text())
        raw["meta"]["branch_coverage"]=False
        x=compare_fully_covered_changed_lines(json.dumps(raw),"coverage-py",(FIX/"patch.diff").read_text(),
                                                source_root=FIX,minimum="0")
        self.assertEqual(x["status"],"inconclusive")
        self.assertEqual(x["fully_covered_line_gate"]["status"],"fail")

    def test_branch_only_not_ordinary_line_measurement(self):
        x=self.compare(lcov("BRDA:3,0,0,1\nBRDA:3,0,1,1\n","BRF:2\nBRH:2\n",
                            "DA:1,1\nDA:2,1\nLF:2\nLH:2\n"),minimum="0")
        self.assertEqual(x["status"],"inconclusive")
        self.assertIsNone(x["coverage_percent"])
        self.assertEqual(x["files"][0]["unmeasured_lines"],[3])
        self.assertEqual(x["fully_covered_line_gate"]["status"],"fail")

    def test_missing_source_cannot_pass(self):
        result=compare_fully_covered_changed_lines(lcov(),"lcov",PATCH,minimum="0")
        self.assertEqual(result["status"],"inconclusive")
        self.assertFalse(result["source_verified"])
        self.assertIsNone(result["coverage_percent"])
        self.assertEqual(result["fully_covered_line_gate"]["status"],"fail")

    def test_exact_rational_threshold_does_not_round(self):
        (self.root/"a.js").write_text("old\nnew1\nnew2\nnew3\n")
        patch=PATCH.replace("+1,3","+1,4")+"+new3\n"
        report=lcov("BRDA:2,0,0,1\nBRDA:2,0,1,0\n","BRF:2\nBRH:1\n",
                    "DA:1,1\nDA:2,1\nDA:3,1\nDA:4,1\nLF:4\nLH:4\n")
        for threshold,status in (("66.6666666666666666","pass"),("66.6666666666666667","fail")):
            x=compare_fully_covered_changed_lines(report,"lcov",patch,source_root=self.root,minimum=threshold)
            self.assertEqual(x["coverage_percent"],"66.67")
            self.assertEqual(x["fully_covered_line_gate"]["status"],status)

    def test_cli_native_producer_exact_threshold(self):
        command=[sys.executable,"-B",str(FIX.parents[1]/"coverwhy_full_branch_lines.py"),
                 str(FIX/"head.xml"),"--format","cobertura","--diff",str(FIX/"patch.diff"),
                 "--source-root",str(FIX)]
        for threshold,rc in (("50",0),("50.0001",1)):
            with self.subTest(threshold=threshold):
                run=subprocess.run(command+["--min-fully-covered-changed-lines",threshold],capture_output=True,text=True)
                self.assertEqual(run.returncode,rc,run.stderr)
                self.assertEqual(json.loads(run.stdout)["coverage_percent"],"50.00")
