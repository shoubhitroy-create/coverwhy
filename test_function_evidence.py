"""Function/method entry evidence, checked against committed native reports.

Expected counts are derived by hand from tests/fixtures/function-evidence/src;
the producer summary files beside the reports are the second, independent check.
No toolchain is needed to run these tests.
"""
import csv
import re
import unittest
from pathlib import Path

import coverwhy_function_evidence as evidence
from coverwhy_java_line_profiles import parse_java_line_profile
from lcov import parse_lcov_lines

REPORTS = Path(__file__).parent / "tests" / "fixtures" / "function-evidence" / "reports"


def read(name):
    return (REPORTS / name).read_bytes()


def lcov_text(body):
    return evidence.parse_functions(("SF:a.c\nDA:1,1\n" + body + "end_of_record\n").encode(), "lcov")["files"]["a.c"]


def measured(*functions):
    return {"status": "measured", "reason": None, "functions": {(line, name): hit for line, name, hit in functions}}


class NativeTests(unittest.TestCase):
    def totals(self, name, fmt="lcov"):
        files = evidence.parse_functions(read(name), fmt)["files"]
        return {path.rsplit("/", 1)[-1]: evidence.function_totals(ev) if ev["status"] == "measured" else ev["status"]
                for path, ev in files.items()}

    def summary_functions(self, name):
        found = re.search(r"functions\.+: [0-9.]+% \((\d+) of (\d+) functions\)", read(name).decode())
        return int(found.group(1)), int(found.group(2))

    def test_keys_are_the_line_parser_keys(self):
        for path in REPORTS.glob("*.info"):
            with self.subTest(path.name):
                self.assertEqual(list(evidence.parse_functions(path.read_bytes(), "lcov")["files"]),
                                 list(parse_lcov_lines(path.read_text())[1]))
        self.assertEqual(list(evidence.parse_functions(read("jacoco.jacocoxml"), "jacoco")["files"]),
                         list(parse_java_line_profile(read("jacoco.jacocoxml"), "jacoco").lines))

    def test_gcc_c_with_header_in_two_translation_units(self):
        # a.c: called and main run, never does not. b.c: from_b runs, unused_static does not.
        # util.h: twice is one function although two translation units contain it.
        expected = {"a.c": (2, 3), "b.c": (1, 2), "util.h": (1, 1)}
        self.assertEqual(self.totals("gcc.info"), expected)
        self.assertEqual(self.totals("gcc-lcov23.info"), expected)
        for name in ("gcc.summary.txt", "gcc-lcov23.summary.txt"):
            self.assertEqual(self.summary_functions(name), (4, 6))

    def test_gcc_cpp_counts_instantiations_per_name_in_lcov_2_0(self):
        # pick<int>, pick<double>, over(int), over(int,int), Box::Box, Box::get, the lambda, main.
        # Only over(int,int) never runs. Box::unused is never emitted by gcc, so it is absent.
        self.assertEqual(self.totals("gxx.info"), {"main.cpp": (7, 8)})
        self.assertEqual(self.summary_functions("gxx.summary.txt"), (7, 8))
        ev = evidence.parse_functions(read("gxx.info"), "lcov")["files"]["/build/main.cpp"]
        self.assertFalse(ev["functions"][(3, "_Z4overii")])
        self.assertTrue(ev["functions"][(2, "_Z4overi")])
        self.assertEqual(evidence.function_totals(ev, {1}), (2, 2))
        self.assertEqual(evidence.function_totals(ev, {3, 4}), (0, 1))

    def test_lcov_2_2_groups_the_instantiations(self):
        # The same build written as FNL/FNA: the two pick instantiations are one function.
        self.assertEqual(self.totals("gxx-lcov23.info"), {"main.cpp": (6, 7)})
        ev = evidence.parse_functions(read("gxx-lcov23.info"), "lcov")["files"]["/build/main.cpp"]
        self.assertTrue(ev["functions"][(1, "_Z4pickIdET_S0_\n_Z4pickIiET_S0_")])
        # lcov's own summary still counts aliases, while FNF/FNH in the file count groups.
        self.assertEqual(self.summary_functions("gxx-lcov23.summary.txt"), (7, 8))
        old = evidence.parse_functions(read("gxx.info"), "lcov")["files"]["/build/main.cpp"]
        merged, reason = evidence.merge_functions(old, ev)
        self.assertEqual(merged["status"], "invalid")
        self.assertIn("differ", reason)

    def test_jacoco(self):
        # Entered: over(int), pick, main, the q+1 lambda, Inner(), used, Color's <clinit>, Point(int) = 8.
        # Not entered: Shapes(), over(int,int), the q-1 lambda, unused = 4.
        # Point.x(), Color.values() and valueOf() are generated and filtered by JaCoCo.
        self.assertEqual(self.totals("jacoco.jacocoxml", "jacoco"), {"Shapes.java": (8, 12)})
        rows = list(csv.DictReader(read("jacoco.summary.csv").decode().splitlines()))
        covered = sum(int(row["METHOD_COVERED"]) for row in rows)
        self.assertEqual((covered, covered + sum(int(row["METHOD_MISSED"]) for row in rows)), (8, 12))
        ev = evidence.parse_functions(read("jacoco.jacocoxml"), "jacoco")["files"]["demo/Shapes.java"]
        self.assertTrue(ev["functions"][(5, "demo/Shapes.over(I)I")])
        self.assertFalse(ev["functions"][(8, "demo/Shapes.over(II)I")])
        self.assertNotIn("x", {name.split("(")[0].rsplit(".", 1)[-1] for _, name in ev["functions"]})

    def test_jacoco_class_without_debug_information_is_not_silently_dropped(self):
        # q.B (compiled with -g:none) has <init> and f() but no source file, so Main.java alone is not the total.
        self.assertEqual(self.totals("jacoco-nodebug.jacocoxml", "jacoco"), {"Main.java": "invalid"})

    def test_c8_duplicate_method_names_are_ambiguous(self):
        # A.run runs and B.run does not, but LCOV names both "run".
        self.assertEqual(self.totals("c8.info"), {"app.js": "invalid"})
        self.assertEqual(self.totals("c8-unique.info"), {"unique.js": (1, 2)})
        self.assertIn("Functions    : 50% ( 1/2 )", read("c8-unique.summary.txt").decode())

    def test_clang_c_header_in_two_translation_units_disagrees_with_its_own_summary(self):
        # llvm-cov lists a.c:twice and b.c:twice but declares FNF:1, so util.h is not guessed.
        self.assertEqual(self.totals("clang-c.info"), {"a.c": (2, 3), "b.c": (1, 2), "util.h": "invalid"})

    def test_clang_cpp_templates_are_not_accepted(self):
        # Nine FN records, FNF:8, and LF one higher than the DA records.
        self.assertEqual(self.totals("clang-template.llvmcov"), {"main.cpp": "invalid"})
        # A known false refusal: the released LCOV parser also calls this genuine
        # llvm-cov template export incomplete. Kept outside the *.info fixtures,
        # which are all required to read as complete.
        self.assertTrue(parse_lcov_lines(read("clang-template.llvmcov").decode())[0].incomplete)

    def test_coverage_py_lcov(self):
        # used() is called, unused() is not. The reported lines are the body lines 2 and 6, not the def lines.
        ev = evidence.parse_functions(read("coveragepy.info"), "lcov")["files"]["app.py"]
        self.assertEqual(ev, measured((2, "used", True), (6, "unused", False)))


class LcovAdversarialTests(unittest.TestCase):
    def test_invalid_records(self):
        bodies = {
            "fnf": "FN:1,f\nFNDA:1,f\nFNF:2\n",
            "fnh": "FN:1,f\nFNDA:0,f\nFNH:1\n",
            "fnf without records": "FNF:1\n",
            "repeated fnf": "FNF:0\nFNF:0\n",
            "fnda only": "FNDA:1,f\n",
            "fn only": "FN:1,f\n",
            "conflicting lines": "FN:1,f\nFN:2,f\nFNDA:1,f\n",
            "duplicate fnda": "FN:1,f\nFNDA:1,f\nFNDA:0,f\n",
            "line zero": "FN:0,f\nFNDA:1,f\n",
            "end before start": "FN:5,4,f\nFNDA:1,f\n",
            "negative hits": "FN:1,f\nFNDA:-1,f\n",
            "malformed": "FN:x,f\n",
            "fnl without fna": "FNL:0,1\n",
            "fna without fnl": "FNA:0,1,f\n",
            "fna before fnl": "FNA:0,1,f\nFNL:0,1\n",
            "duplicate index": "FNL:0,1\nFNL:0,2\nFNA:0,1,f\n",
            "repeated alias": "FNL:0,1\nFNL:1,2\nFNA:0,1,f\nFNA:1,0,f\n",
            "mixed styles": "FN:1,f\nFNDA:1,f\nFNL:0,2\nFNA:0,1,g\n",
            "alias counted": "FNL:0,1\nFNA:0,1,f\nFNA:0,1,g\nFNF:2\n",
        }
        for label, body in bodies.items():
            with self.subTest(label):
                ev = lcov_text(body)
                self.assertEqual((ev["status"], ev["functions"]), ("invalid", {}))
                self.assertTrue(ev["reason"])

    def test_unavailable_and_empty(self):
        self.assertEqual(lcov_text("")["status"], "unavailable")
        self.assertEqual(lcov_text("FNH:0\n")["status"], "unavailable")
        self.assertEqual(lcov_text("FNF:0\nFNH:0\n"), measured())
        with self.assertRaises(ValueError):
            evidence.function_totals(lcov_text(""))

    def test_records_without_a_declared_total_are_not_a_score(self):
        self.assertEqual(lcov_text("FN:1,f\nFNDA:1,f\n")["status"], "unavailable")

    def test_names_keep_commas_and_end_lines_are_optional(self):
        ev = lcov_text("FN:3,9,f<a, b>\nFNDA:2,f<a, b>\nFN:4,g\nFNDA:000,g\nFNF:2\n")
        self.assertEqual(ev, measured((3, "f<a, b>", True), (4, "g", False)))

    def test_one_alias_entered_enters_the_group(self):
        ev = lcov_text("FNL:0,1,3\nFNA:0,0,b\nFNA:0,4,a\nFNF:1\nFNH:1\n")
        self.assertEqual(ev, measured((1, "a\nb", True)))

    def test_shard_sections_of_one_absolute_path(self):
        def report(second):
            first = "SF:/s/a.c\nFN:1,f\nFNDA:0,f\nFNF:1\nDA:1,0\nend_of_record\n"
            return evidence.parse_functions((first + second).encode(), "lcov")["files"]["/s/a.c"]

        self.assertEqual(report("SF:/s/a.c\nFN:1,f\nFNDA:1,f\nFNF:1\nDA:1,1\nend_of_record\n"), measured((1, "f", True)))
        # Moved, or missing from one section.
        self.assertEqual(report("SF:/s/a.c\nFN:2,f\nFNDA:1,f\nFNF:1\nDA:2,1\nend_of_record\n")["status"], "invalid")
        self.assertEqual(report("SF:/s/a.c\nDA:1,1\nend_of_record\n")["status"], "unavailable")

    @staticmethod
    def versioned_shard(path, version, first_hit, second_hit):
        ver = "" if version is None else f"VER:{version}\n"
        return (f"SF:{path}\n{ver}FN:1,f\nFN:2,g\nFNDA:{first_hit},f\nFNDA:{second_hit},g\n"
                f"FNF:2\nFNH:{first_hit + second_hit}\n"
                "DA:1,1\nDA:2,1\nLF:2\nLH:2\nend_of_record\n").encode()

    def test_repeated_absolute_sections_refuse_conflicting_versions(self):
        first = self.versioned_shard("/repo/a.c", "version-1", 1, 0)
        conflicting = self.versioned_shard("/repo/a.c", "version-2", 0, 1)
        for data in (first + conflicting, conflicting + first,
                     first.replace(b"VER:version-1\n", b"VER:version-1\nVER:version-2\n")):
            with self.subTest(data=data):
                ev = evidence.parse_functions(data, "lcov")["files"]["/repo/a.c"]
                self.assertEqual((ev["status"], ev["functions"]), ("invalid", {}))
                self.assertIn("conflicting declared LCOV source versions", ev["reason"])
        for version in ("version-1", "version-1 \t", None):
            other = self.versioned_shard("/repo/a.c", version, 0, 1)
            ev = evidence.parse_functions(first + other, "lcov")["files"]["/repo/a.c"]
            self.assertEqual(evidence.function_totals(ev), (2, 2))
            self.assertIn("source_version_sha256", ev)

    def test_conflicting_version_slash_aliases_both_refused(self):
        # Preserve report identities; normalize only for detecting a possible
        # same-source conflict, so no order selects a favorable raw alias.
        win = self.versioned_shard(r"C:\repo\a.c", "version-1", 1, 0)
        slash = self.versioned_shard("C:/repo/a.c", "version-2", 0, 1)
        for data in (win + slash, slash + win):
            files = evidence.parse_functions(data, "lcov")["files"]
            self.assertEqual(set(files), {r"C:\repo\a.c", "C:/repo/a.c"})
            self.assertTrue(all(ev["status"] == "invalid" and not ev["functions"] for ev in files.values()))
        controls = win + self.versioned_shard("C:/repo/a.c", "version-1", 0, 1)
        files = evidence.parse_functions(controls, "lcov")["files"]
        self.assertEqual([evidence.function_totals(ev) for ev in files.values()], [(1, 2), (1, 2)])
        distinct = win + self.versioned_shard("C:/other/a.c", "version-2", 0, 1)
        self.assertEqual([evidence.function_totals(ev) for ev in evidence.parse_functions(distinct, "lcov")["files"].values()],
                         [(1, 2), (1, 2)])

    def test_merge_functions_retains_explicit_version_comparison_token(self):
        def parsed(version, h1, h2):
            return evidence.parse_functions(
                self.versioned_shard("/repo/a.c", version, h1, h2), "lcov")["files"]["/repo/a.c"]

        first = parsed("SYNTHETIC_PRIVATE_SOURCE_VERSION_1", 1, 0)
        other = parsed("SYNTHETIC_PRIVATE_SOURCE_VERSION_2", 0, 1)
        unknown = parsed(None, 0, 1)
        same = parsed("SYNTHETIC_PRIVATE_SOURCE_VERSION_1", 0, 1)
        self.assertNotIn("SYNTHETIC_PRIVATE_SOURCE_VERSION", repr(first))
        for pair in ((first, other), (other, first)):
            merged, reason = evidence.merge_functions(*pair)
            self.assertEqual((merged["status"], merged["functions"]), ("invalid", {}))
            self.assertIn("conflicting declared LCOV source versions", reason)
        for pair in ((first, same), (first, unknown), (unknown, first)):
            merged, reason = evidence.merge_functions(*pair)
            self.assertIsNone(reason)
            self.assertEqual(evidence.function_totals(merged), (2, 2))
            self.assertEqual(merged["source_version_sha256"], first["source_version_sha256"])
            invalid, reason = evidence.merge_functions(merged, other)
            self.assertEqual(invalid["status"], "invalid")
            self.assertIn("conflicting declared LCOV source versions", reason)

    def test_explicit_line_checksum_conflict_and_propagation(self):
        first = self.versioned_shard("/repo/a.c", None, 1, 0).replace(b"DA:1,1", b"DA:1,1,one")
        second = self.versioned_shard("/repo/a.c", None, 0, 1)
        different = second.replace(b"DA:1,1", b"DA:1,1,two")
        same = second.replace(b"DA:1,1", b"DA:1,1,one")
        disjoint = second.replace(b"DA:2,1", b"DA:2,1,other")
        def parsed(data):
            return evidence.parse_functions(data, "lcov")["files"]["/repo/a.c"]
        a, b = parsed(first), parsed(different)
        self.assertNotIn("line_checksum_sha256", parsed(second))
        for one, two in ((a, b), (b, a)):
            ev, reason = evidence.merge_functions(one, two)
            self.assertEqual(ev["status"], "invalid")
            self.assertIn("checksums", reason)
            self.assertRaises(ValueError, evidence.function_totals, ev)
        for other in (same, disjoint, second):
            for one, two in ((a, parsed(other)), (parsed(other), a)):
                ev, reason = evidence.merge_functions(one, two)
                self.assertIsNone(reason)
                self.assertEqual(evidence.function_totals(ev), (2, 2))
                self.assertEqual(ev["line_checksum_sha256"][1], a["line_checksum_sha256"][1])
                self.assertEqual(evidence.merge_functions(ev, b)[0]["status"], "invalid")
        windows = first.replace(b"/repo/a.c", rb"C:\repo\a.c")
        slash = different.replace(b"/repo/a.c", b"C:/repo/a.c")
        for report in (windows + slash, slash + windows):
            files = evidence.parse_functions(report, "lcov")["files"]
            self.assertEqual(len(files), 2)
            self.assertTrue(all(e["status"] == "invalid" for e in files.values()))
        files = evidence.parse_functions(windows + slash.replace(b",two", b",one"), "lcov")["files"]
        self.assertEqual([evidence.function_totals(ev) for ev in files.values()], [(1, 2), (1, 2)])

    def test_source_identity_and_completeness(self):
        section = "SF:a.c\nFN:1,f\nFNDA:1,f\nDA:1,1\nend_of_record\n"
        self.assertEqual(evidence.parse_functions((section * 2).encode(), "lcov")["files"]["a.c"]["status"], "invalid")
        self.assertEqual(lcov_text("LF:2\n")["status"], "invalid")

    def test_multiple_source_roots_stay_separate(self):
        data = b"".join(b"SF:/%s/a.c\nFN:1,f\nFNDA:%d,f\nFNF:1\nDA:1,1\nend_of_record\n" % row
                        for row in ((b"one", 1), (b"two", 0)))
        files = evidence.parse_functions(data, "lcov")["files"]
        self.assertEqual([evidence.function_totals(ev) for ev in files.values()], [(1, 1), (0, 1)])

    def test_bom_and_crlf(self):
        data = b"\xef\xbb\xbfSF:a.c\r\nFN:1,f\r\nFNDA:1,f\r\nFNF:1\r\nDA:1,1\r\nend_of_record\r\n"
        self.assertEqual(evidence.parse_functions(data, "lcov")["files"]["a.c"], measured((1, "f", True)))

    def test_whole_report_errors(self):
        for data, fmt in ((b"SF:a\nDA:1,1\nFN:1,f\n", "lcov"), (b"", "lcov"), (b"\xff", "lcov"),
                          (read("gcc.info")[:-20], "lcov"), (read("jacoco.jacocoxml")[:-20], "jacoco"),
                          (read("gcc.info"), "cobertura"), ("text", "lcov")):
            with self.subTest(data=data[:20], fmt=fmt), self.assertRaises(ValueError):
                evidence.parse_functions(data, fmt)


class JacocoAdversarialTests(unittest.TestCase):
    METHOD = ('<method name="f" desc="()V" line="2"><counter type="METHOD" missed="0" covered="1"/></method>'
              '<counter type="METHOD" missed="0" covered="1"/>')

    def report(self, method=None, source='<counter type="METHOD" missed="0" covered="1"/>',
               total='<counter type="METHOD" missed="0" covered="1"/>', classname="p/A",
               filename='sourcefilename="A.java"', grouped=False):
        package = (f'<package name="p"><class name="{classname}" {filename}>{self.METHOD if method is None else method}'
                   f'</class><sourcefile name="A.java"><line nr="2" mi="0" ci="1" mb="0" cb="0"/>{source}'
                   '<counter type="LINE" missed="0" covered="1"/>'
                   '</sourcefile></package>')
        if grouped:
            package = f'<group name="g">{package}</group>'
        return f'<report name="r">{package}{total}</report>'.encode()

    def status(self, data):
        return evidence.parse_functions(data, "jacoco")["files"]["p/A.java"]["status"]

    def test_baseline(self):
        ev = evidence.parse_functions(self.report(), "jacoco")["files"]["p/A.java"]
        self.assertEqual(ev, measured((2, "p/A.f()V", True)))

    def test_no_line_attribute_is_line_zero_and_cannot_be_filtered(self):
        data = self.report(self.METHOD.replace(' line="2"', ""))
        ev = evidence.parse_functions(data, "jacoco")["files"]["p/A.java"]
        self.assertEqual(ev, measured((0, "p/A.f()V", True)))
        self.assertEqual(evidence.function_totals(ev), (1, 1))
        with self.assertRaises(ValueError):
            evidence.function_totals(ev, {2})

    def test_invalid(self):
        one = '<method name="f" desc="()V" line="2"><counter type="METHOD" missed="0" covered="1"/></method>'
        two = '<counter type="METHOD" missed="0" covered="2"/>'
        cases = {
            "no method counter": self.report(self.METHOD.replace(one, '<method name="f" desc="()V"/>'),
                                             total=""),
            "counter of two": self.report(self.METHOD.replace('covered="1"/></method>', 'covered="2"/></method>'),
                                          total=""),
            "duplicate method": self.report(one + one + two, two, two),
            "class counter": self.report(one + two),
            "sourcefile counter": self.report(source=two),
            "no sourcefile counter": self.report(source=""),
            "no report counter": self.report(total=""),
            "class without source": self.report(filename=""),
            "class with other source": self.report(filename='sourcefilename="B.java"'),
            "no descriptor": self.report(self.METHOD.replace(' desc="()V"', "")),
            "grouped": self.report(grouped=True),
        }
        for label, data in cases.items():
            with self.subTest(label):
                self.assertEqual(self.status(data), "invalid")

    def test_debug_line_does_not_make_a_duplicate_jvm_signature_distinct(self):
        one = '<method name="f" desc="()V" line="2"><counter type="METHOD" missed="0" covered="1"/></method>'
        two = '<counter type="METHOD" missed="0" covered="2"/>'
        for variant in (one.replace('line="2"', 'line="3"'), one.replace(' line="2"', "")):
            data = self.report(one + variant + two, two, two)
            ev = evidence.parse_functions(data, "jacoco")["files"]["p/A.java"]
            self.assertEqual(ev["status"], "invalid")
            self.assertIn("duplicate method identity", ev["reason"])
        overload = one.replace('desc="()V"', 'desc="(I)V"')
        data = self.report(one + overload + two, two, two)
        ev = evidence.parse_functions(data, "jacoco")["files"]["p/A.java"]
        self.assertEqual(evidence.function_totals(ev), (2, 2))

    def test_duplicate_or_misnested_class_is_rejected_without_traceback(self):
        malformed = self.report().replace(b'<report name="r">',
                                          b'<report name="r"><class name="p/B"><counter type="METHOD" missed="0" covered="1"/></class>')
        with self.assertRaisesRegex(ValueError, "class outside package"):
            evidence.parse_functions(malformed, "jacoco")
        one = '<method name="f" desc="()V" line="2"><counter type="METHOD" missed="0" covered="1"/></method>'
        counter = '<counter type="METHOD" missed="0" covered="1"/>'
        two = '<counter type="METHOD" missed="0" covered="2"/>'
        contents = one + counter + '</class><class name="p/A" sourcefilename="A.java">' + one.replace('name="f"', 'name="g"') + counter
        with self.assertRaisesRegex(ValueError, "duplicate class identity"):
            evidence.parse_functions(self.report(contents, two, two), "jacoco")

    def test_methods_without_any_source_file_are_not_silently_dropped(self):
        # JaCoCo's output shape for a class compiled with -g:none: no sourcefilename, no sourcefile element.
        stripped = ('<package name="q"><class name="q/B">' + self.METHOD.replace(' line="2"', "")
                    + '</class><counter type="METHOD" missed="0" covered="1"/></package>')
        data = self.report(total=stripped + '<counter type="METHOD" missed="0" covered="2"/>')
        self.assertEqual(self.status(data), "invalid")

    def test_no_counters_is_unavailable(self):
        self.assertEqual(self.status(self.report(method="", source="", total="")), "unavailable")

    def test_whole_report_disagreement_and_unsafe_xml(self):
        for data in (self.report(total='<counter type="METHOD" missed="1" covered="1"/>'),
                     self.report(source='<counter type="METHOD" missed="x" covered="1"/>'),
                     b'<!DOCTYPE report [<!ENTITY a "b">]>' + self.report()):
            with self.subTest(data=data[:40]), self.assertRaises(ValueError):
                evidence.parse_functions(data, "jacoco")


class MergeTests(unittest.TestCase):
    def test_or_over_identical_universe(self):
        a = measured((1, "f", True), (2, "g", False))
        b = measured((1, "f", False), (2, "g", False))
        self.assertEqual(evidence.merge_functions(a, b), (a, None))
        self.assertEqual(evidence.merge_functions(b, a), (a, None))

    def test_never_unions_or_upgrades(self):
        base = measured((1, "f", True))
        for other in (measured((2, "f", True)), measured((1, "g", True)), measured(),
                      {"status": "unavailable", "reason": None, "functions": {}},
                      {"status": "invalid", "reason": "bad", "functions": {}}):
            for pair in ((base, other), (other, base)):
                merged, reason = evidence.merge_functions(*pair)
                self.assertNotEqual(merged["status"], "measured")
                self.assertEqual(merged["functions"], {})
                self.assertTrue(reason)


if __name__ == "__main__":
    unittest.main()
