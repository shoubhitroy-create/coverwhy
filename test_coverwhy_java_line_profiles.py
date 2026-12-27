"""Offline Java producer replay and conservative XML/identity controls."""
from copy import deepcopy
from pathlib import Path
import unittest
from xml.etree import ElementTree as ET

from coverwhy_java_line_profiles import compare_java_changed_lines, parse_java_line_profile

FIX = Path(__file__).parent / "examples/java-line-adapters"
NATIVE_ROOT = "/tmp/diffcover-java-audit/repo"


def report(fmt, side="head"):
    return (FIX / side / (fmt + ".xml")).read_bytes()


def modified(fmt, operation):
    tree = ET.fromstring(report(fmt))
    operation(tree)
    return ET.tostring(tree, encoding="utf-8")


class JavaLineTests(unittest.TestCase):
    def compare(self, fmt, data=None, diff=None, **kwargs):
        options = dict(project_prefix="src") if fmt == "jacoco" else dict(report_root=NATIVE_ROOT)
        options.update(kwargs)
        return compare_java_changed_lines(report(fmt) if data is None else data, fmt,
                    (FIX / "patch.diff").read_text() if diff is None else diff,
                    source_root=FIX / "candidate", **options)

    def test_native_changed_line_replay(self):
        for fmt in ("jacoco", "clover"):
            with self.subTest(fmt=fmt):
                r = self.compare(fmt)
                self.assertEqual(r["status"], "complete")
                self.assertEqual(r["coverage_percent"], "50.00")
                self.assertEqual(r["counts"], dict(covered=2, uncovered=2, unmeasured=0, unknown=0, opaque_files=0))
                self.assertEqual(r["files"][0]["covered"], [4, 5])
                self.assertEqual(r["files"][0]["uncovered"], [10])
                self.assertEqual(r["files"][1]["uncovered"], [3])
                self.assertTrue(r["source_verified"])

    def test_native_separate_branches_and_instructions_or_statements(self):
        j = parse_java_line_profile(report("jacoco"), "jacoco")
        c = parse_java_line_profile(report("clover"), "clover")
        self.assertEqual(j.branches["fixtures/A.java"][4], (1, 1))
        self.assertEqual(j.detail["fixtures/A.java"][4], (2, 0))
        path = NATIVE_ROOT + "/src/fixtures/A.java"
        self.assertEqual(c.branches[path][4], (1, 1))
        self.assertEqual(c.detail[path][16], (1, 1))
        self.assertFalse(c.lines[path][16])
        self.assertNotIn(3, c.lines[path])  # method-only record
        self.assertTrue(j.lines["fixtures/A.java"][16])  # at least one instruction executed
        self.assertNotEqual(j.metric, c.metric)

    def test_jaCoCo_base_and_head_totals(self):
        for side in ("base","head"):
            j = parse_java_line_profile(report("jacoco", side), "jacoco")
            self.assertEqual(j.profile.files["fixtures/A.java"], (6, 10))
            self.assertEqual(j.profile.files["other/A.java"], (0, 2))
            self.assertEqual(j.profile.incomplete, ())
            self.assertEqual(j.profile.notes, ())

    def test_clover_partial_statement_line_not_promoted(self):
        diff = ("diff --git a/src/fixtures/A.java b/src/fixtures/A.java\n--- a/src/fixtures/A.java\n"
                "+++ b/src/fixtures/A.java\n@@ -16 +16 @@\n-        old code;\n"
                "+        if (f(1) < 0) throw new AssertionError();\n")
        r = self.compare("clover", diff=diff)
        self.assertEqual(r["counts"]["covered"], 0)
        self.assertEqual(r["counts"]["uncovered"], 1)

    def test_wrong_prefix_no_suffix_mapping(self):
        r = self.compare("jacoco", project_prefix="")
        self.assertEqual(r["counts"]["unknown"], 4)
        self.assertEqual(r["status"], "inconclusive")
        r = self.compare("clover", report_root="/missing")
        self.assertEqual(r["counts"]["unknown"], 4)
        with self.assertRaisesRegex(ValueError, "explicit project prefix"):
            self.compare("jacoco", project_prefix=None)
        with self.assertRaisesRegex(ValueError, "report root mapping"):
            self.compare("clover", project_prefix="src")

    def test_duplicate_jacoco_source_or_line_rejects(self):
        def duplicate_line(r):
            s = r.find(".//sourcefile")
            s.append(deepcopy(s.find("line")))
        def duplicate_package(r):
            r.append(deepcopy(r.find("package")))
        for mutate in (duplicate_line, duplicate_package):
            with self.subTest(mutate=mutate), self.assertRaisesRegex(ValueError, "duplicate"):
                parse_java_line_profile(modified("jacoco", mutate), "jacoco")

    def test_jacoco_invalid_line_and_branch_only_reject(self):
        def zero(r): r.find(".//sourcefile/line").set("nr", "0")
        def branch_only(r):
            x = r.find(".//sourcefile/line")
            x.set("mi", "0")
            x.set("ci", "0")
            x.set("cb", "1")
        def traversal(r): r.find("package").set("name", "../outside")
        def bad_name(r): r.find(".//sourcefile").set("name", "../outside")
        for mutate in (zero, branch_only, traversal, bad_name):
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                parse_java_line_profile(modified("jacoco", mutate), "jacoco")

    def test_jacoco_summary_mismatch_withholds_file(self):
        def bad(r):
            r.find(".//package[@name='fixtures']/sourcefile/counter[@type='LINE']").set("covered", "99")
        r = self.compare("jacoco", modified("jacoco", bad))
        self.assertEqual(r["status"], "inconclusive")
        self.assertEqual(r["counts"]["unknown"], 3)

    def test_jacoco_root_counter_mismatch_prevents_complete(self):
        def bad(r): r.find("counter[@type='LINE']").set("covered", "99")
        r = self.compare("jacoco", modified("jacoco", bad))
        self.assertEqual(r["status"], "inconclusive")
        self.assertGreater(r["report_note_count"], 0)

    def test_grouped_source_identity_unresolved(self):
        def grouped(r):
            group = ET.SubElement(r, "group", {"name":"module"})
            p = r.find("package")
            r.remove(p)
            group.append(p)
        r = self.compare("jacoco", modified("jacoco", grouped))
        self.assertEqual(r["status"], "inconclusive")
        self.assertEqual(r["counts"]["unknown"], 1)

    def test_clover_duplicate_file_missing_counts_unknown_type(self):
        def duplicate(r):
            p = r.find(".//project/package")
            p.append(deepcopy(p.find("file")))
        def missing(r): r.find(".//project/package/file/line[@type='cond']").attrib.pop("falsecount")
        def unknown(r): r.find(".//project/package/file/line").set("type","unexpected")
        def traversal(r): r.find(".//project/package/file").set("path","/repo/../outside/A.java")
        for mutate in (duplicate, missing, unknown, traversal):
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                parse_java_line_profile(modified("clover", mutate), "clover")

    def test_clover_summary_mismatch_withholds(self):
        def mismatch(r):
            r.find(".//project/package[@name='fixtures']/file/metrics").set("statements","99")
        r = self.compare("clover", modified("clover", mismatch))
        self.assertEqual(r["status"], "inconclusive")
        self.assertEqual(r["counts"]["unknown"], 3)

    def test_clover_metrics_only_not_line_evidence(self):
        def no_lines(r):
            for f in r.findall(".//project/package/file"):
                for line in list(f.findall("line")):
                    f.remove(line)
        with self.assertRaisesRegex(ValueError, "no measurable"):
            parse_java_line_profile(modified("clover", no_lines), "clover")

    def test_clover_condition_only_not_measured_as_line(self):
        def condition_only(r):
            f = r.find(".//project/package[@name='fixtures']/file")
            stmt = f.find("line[@type='stmt'][@num='4']")
            f.remove(stmt)
            m = f.find("metrics")
            m.set("statements", "7")
            m.set("coveredstatements", "4")
        p = parse_java_line_profile(modified("clover", condition_only), "clover")
        path = NATIVE_ROOT + "/src/fixtures/A.java"
        self.assertNotIn(4, p.lines[path])
        self.assertEqual(p.branches[path][4], (1, 1))

    def test_xml_doctype_and_entities_fail_closed(self):
        for fmt, data in (
            ("jacoco", b'<!DOCTYPE report [<!ENTITY injected SYSTEM "file:///etc/passwd">]><report/>'),
            ("jacoco", b'<!DOCTYPE report SYSTEM "https://example.invalid/evil.dtd"><report/>'),
            ("clover", b'<!DOCTYPE coverage SYSTEM "https://example.invalid/evil.dtd"><coverage clover="5"/>'),
            ("jacoco", report("jacoco").replace(b'A.java', b'&unrecognized;', 1)),
            ("clover", b'<coverage clover="5"><project>'),
        ):
            with self.subTest(fmt=fmt), self.assertRaises(ValueError):
                parse_java_line_profile(data, fmt)
