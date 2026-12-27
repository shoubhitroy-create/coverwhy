"""Independent changed-branch metric tests; source-aware and no network."""
from pathlib import Path
import tempfile
import unittest
from xml.etree import ElementTree as ET

from coverwhy_branch_diff import compare_changed_branches, evaluate_changed_branch_threshold

FIX = Path(__file__).parent / "examples/branch-line-adapters"
JAVA = Path(__file__).parent / "examples/java-line-adapters"


def patch(path="a.js"):
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1,3 @@\n old\n+new1\n+new2\n"


def lc(details, summary="BRF:2\nBRH:1\n", lines="DA:1,1\nDA:2,1\nDA:3,1\nLF:3\nLH:3\n", path="a.js"):
    return "SF:" + path + "\n" + lines + details + summary + "end_of_record\n"


class BranchDiffTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        (self.root / "a.js").write_text("old\nnew1\nnew2\n", encoding="utf-8")

    def compare(self, data, **kw):
        return compare_changed_branches(data, "lcov", patch(), source_root=self.root, **kw)

    def test_native_coveragepy_expression_records(self):
        r = compare_changed_branches((FIX / "head.info").read_bytes(), "lcov", (FIX / "patch.diff").read_text(), source_root=FIX)
        self.assertEqual(r["status"], "complete")
        self.assertEqual(r["counts"], dict(covered=1, missed=1, branchless_lines=1,
                                          unmeasured_lines=0, unknown_lines=0, opaque_files=0))
        self.assertEqual(evaluate_changed_branch_threshold(r, "50"), "passed")
        self.assertEqual(evaluate_changed_branch_threshold(r, "50.00001"), "failed")

    def test_native_java_and_clover_metric_separation(self):
        for fmt in ("jacoco", "clover"):
            with self.subTest(fmt=fmt):
                kw = dict(project_prefix="src") if fmt == "jacoco" else dict(report_root="/tmp/diffcover-java-audit/repo")
                r = compare_changed_branches((JAVA/"head"/(fmt+".xml")).read_bytes(), fmt,
                                             (JAVA/"patch.diff").read_text(), source_root=JAVA/"candidate", **kw)
                self.assertEqual(r["counts"], dict(covered=1, missed=1, branchless_lines=3,
                                                   unmeasured_lines=0, unknown_lines=0, opaque_files=0))
                self.assertEqual(r["files"][0]["branches"], [dict(line=4, covered=1, missed=1)])
                self.assertEqual(r["status"], "complete")
                self.assertEqual(evaluate_changed_branch_threshold(r, "50"), "passed")
                self.assertEqual(evaluate_changed_branch_threshold(r, "50.001"), "failed")

    def test_explicit_never_evaluated_is_missed(self):
        r = self.compare(lc("BRDA:2,0,0,1\nBRDA:2,0,1,-\n"))
        self.assertEqual(r["counts"]["missed"], 1)
        self.assertEqual(r["status"], "complete")

    def test_missing_summary_is_unknown_zero_has_no_percentage(self):
        no_summary = self.compare(lc("", summary=""))
        self.assertEqual(no_summary["counts"]["unknown_lines"], 2)
        self.assertEqual(no_summary["status"], "inconclusive")
        zero = self.compare(lc("", summary="BRF:0\nBRH:0\n"))
        self.assertEqual(zero["counts"]["branchless_lines"], 2)
        self.assertEqual(zero["status"], "no_measured_changed_branches")
        self.assertIsNone(zero["coverage_percent"])
        self.assertEqual(evaluate_changed_branch_threshold(zero, "0"), "inconclusive")

    def test_exact_rational_threshold_not_rounded_display(self):
        r = self.compare(lc("BRDA:2,0,0,1\nBRDA:2,0,1,1\nBRDA:2,0,2,0\n",
                            summary="BRF:3\nBRH:2\n"))
        self.assertEqual(r["coverage_percent"], "66.67")
        self.assertEqual(evaluate_changed_branch_threshold(r, "66.67"), "failed")
        self.assertEqual(evaluate_changed_branch_threshold(r, "200/3"), "passed")

    def test_duplicate_identity_rejected_including_numeric_alias(self):
        for lines in ("BRDA:2,0,1,1\nBRDA:2,0,1,1\n", "BRDA:2,0,01,1\nBRDA:2,00,1,0\n"):
            with self.assertRaisesRegex(ValueError, "duplicate LCOV branch identity"):
                self.compare(lc(lines))

    def test_repeated_source_sections_refuse_branch_union(self):
        data = lc("BRDA:2,0,0,1\nBRDA:2,0,1,0\n")
        r = self.compare(data + data)
        self.assertEqual(r["status"], "inconclusive")
        self.assertEqual(r["counts"]["unknown_lines"], 2)

    def test_contradictory_or_aggregate_only_counts_withheld(self):
        for detail, summary in (("BRDA:2,0,0,1\n", "BRF:2\nBRH:1\n"),
                                ("", "BRF:2\nBRH:1\n"),
                                ("BRDA:2,0,0,1\n", "BRF:1\n"),
                                ("BRDA:2,0,0,1\n", "BRF:1\nBRH:0\n")):
            r = self.compare(lc(detail, summary=summary))
            self.assertEqual(r["status"], "inconclusive")
            self.assertIsNone(r["coverage_percent"])

    def test_malformed_ids_counts_lines_fail_closed(self):
        for detail in ("BRDA:0,0,0,1\n", "BRDA:2,-1,0,1\n", "BRDA:2,0,,1\n",
                       "BRDA:2,0,0,-3\n", "BRDA:2,0,0,1" + "0"*101 + "\n"):
            with self.subTest(detail=detail), self.assertRaises(ValueError):
                self.compare(lc(detail))
        with self.assertRaises(ValueError):
            self.compare(lc("BRDA:2,0,0,1\n", summary="BRF:1\nBRF:1\nBRH:1\n"))

    def test_branch_at_unmeasured_line_valid_but_explicit_missed_contradiction_withheld(self):
        details = "BRDA:2,0,0,1\nBRDA:2,0,1,0\n"
        only_branch = self.compare(lc(details, lines="DA:1,1\nDA:3,1\nLF:2\nLH:2\n"))
        self.assertEqual(only_branch["status"], "complete")
        self.assertEqual(only_branch["counts"]["covered"], 1)
        self.assertEqual(only_branch["counts"]["missed"], 1)
        conflict = self.compare(lc(details, lines="DA:1,1\nDA:2,0\nDA:3,1\nLF:3\nLH:2\n"))
        self.assertEqual(conflict["status"], "inconclusive")
        self.assertEqual(conflict["counts"]["unknown_lines"], 2)

    def test_unmeasured_branchless_distinct_and_refused(self):
        r = self.compare(lc("BRDA:2,0,0,1\nBRDA:2,0,1,0\n", lines="DA:1,1\nDA:2,1\nLF:2\nLH:2\n"))
        self.assertEqual(r["counts"]["unmeasured_lines"], 1)
        self.assertEqual(r["counts"]["branchless_lines"], 0)
        self.assertEqual(r["status"], "inconclusive")
        self.assertIsNone(r["coverage_percent"])
        self.assertEqual(r["observed_coverage_percent"], "50.00")
        self.assertEqual(evaluate_changed_branch_threshold(r, "0"), "inconclusive")

    def test_missing_path_and_source_no_gate(self):
        data = lc("BRDA:2,0,0,1\nBRDA:2,0,1,0\n")
        r = compare_changed_branches(data, "lcov", patch())
        self.assertEqual(r["status"], "inconclusive")
        self.assertFalse(r["source_verified"])
        r = self.compare(lc("BRDA:2,0,0,1\nBRDA:2,0,1,0\n",path="else/a.js"))
        self.assertEqual(r["counts"]["unknown_lines"], 2)
        self.assertEqual(r["status"], "inconclusive")
        (self.root/"a.js").write_text("old\nwrong\nnew2\n")
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.compare(data)

    def test_java_missing_branch_summary_distinct_from_zero(self):
        for fmt in ("jacoco", "clover"):
            tree = ET.fromstring((JAVA/"head"/(fmt+".xml")).read_bytes())
            if fmt == "jacoco":
                f = tree.find(".//package[@name='fixtures']/sourcefile")
                f.remove(f.find("counter[@type='BRANCH']"))
            else:
                m = tree.find(".//project/package[@name='fixtures']/file/metrics")
                m.attrib.pop("conditionals")
                m.attrib.pop("coveredconditionals")
            kw = dict(project_prefix="src") if fmt == "jacoco" else dict(report_root="/tmp/diffcover-java-audit/repo")
            r = compare_changed_branches(ET.tostring(tree),fmt,(JAVA/"patch.diff").read_text(),source_root=JAVA/"candidate",**kw)
            self.assertEqual(r["status"],"inconclusive")
            self.assertEqual(r["counts"]["unknown_lines"],3)

    def test_unsupported_format_not_silently_branch_supported(self):
        with self.assertRaisesRegex(ValueError, "explicit branch metrics"):
            compare_changed_branches(b"<coverage/>","go","")

    def test_zero_or_invalid_counts_do_not_gate(self):
        zero = self.compare(lc("",summary="BRF:0\nBRH:0\n"))
        self.assertEqual(evaluate_changed_branch_threshold(zero,"0"),"inconclusive")
        with self.assertRaises(ValueError):
            evaluate_changed_branch_threshold(zero,"101")
        zero["counts"]["covered"] = True
        with self.assertRaises(ValueError):
            evaluate_changed_branch_threshold(zero,"1")
