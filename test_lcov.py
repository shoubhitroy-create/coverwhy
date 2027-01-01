import unittest
from pathlib import Path
from unittest import mock

import coverwhy
import lcov

FIXTURES = Path(__file__).parent / "tests" / "fixtures" / "lcov"


def section(path, *records):
    return "\n".join(("SF:" + path,) + records + ("end_of_record", ""))


def files(text):
    return lcov.parse_lcov(text).files


class ProducerFixtureTests(unittest.TestCase):
    # Counts come from each producer's own summary (see the fixtures README).
    JS = {"src/idle.js": (0, 2), "src/math.js": (3, 5)}
    C = {"/work/c/calc.c": (5, 8), "/work/c/main.c": (2, 2)}
    PY = {"calc.py": (6, 8), "empty.py": (0, 0), "run.py": (4, 4)}
    EXPECTED = {
        "vitest": JS,
        "jest": JS,
        "c8": {"src/idle.js": (0, 4), "src/math.js": (11, 14)},
        "gcc-lcov-2.0": C,
        "gcc-lcov-2.3.1": C,
        "clang-llvm-cov": {"/work/c/calc.c": (8, 12), "/work/c/main.c": (3, 3)},
        "cargo-llvm-cov": {"/work/rs/src/lib.rs": (11, 16)},
        "coveragepy": PY,
        "coveragepy-checksums": PY,
    }

    def test_every_fixture_matches_producer_summary(self):
        self.assertEqual(set(self.EXPECTED), {p.stem for p in FIXTURES.glob("*.info")})
        for name, expected in self.EXPECTED.items():
            with self.subTest(name):
                text = (FIXTURES / f"{name}.info").read_text(encoding="utf-8")
                profile = lcov.parse_lcov(text)
                self.assertEqual(profile.files, expected)
                self.assertEqual(profile.notes, ())
                self.assertEqual(profile.branch_data_present, name != "cargo-llvm-cov")
                self.assertEqual((profile.format, profile.unit), ("lcov", "lines"))
                self.assertEqual(coverwhy.detect_format(text), "lcov")
                self.assertEqual(lcov.parse_lcov(text.replace("\n", "\r\n")), profile)


class FormatDetectionTests(unittest.TestCase):
    def test_detection_does_not_materialize_report_lines(self):
        class NoSplitLines(str):
            def lstrip(self, chars=None):
                return NoSplitLines(super().lstrip(chars))

            def splitlines(self, keepends=False):
                raise AssertionError("format sniff must not split the entire report")

        data = NoSplitLines("TN:run\nSF:src/a.py\n" + "DA:1,1\n" * 100_000)
        self.assertEqual(coverwhy.detect_format(data), "lcov")
        go = NoSplitLines("mode: atomic\n" + "a.go:1.1,1.2 1 1\n" * 100_000)
        self.assertEqual(coverwhy.detect_format(go), "go")

    def test_go_header_keeps_all_splitlines_boundaries(self):
        for terminator in ("", "\n", "\r", "\r\n", "\v", "\f", "\x1c", "\x1d",
                           "\x1e", "\x85", "\u2028", "\u2029"):
            with self.subTest(terminator=repr(terminator)):
                text = "\ufeff \tmode: count  " + terminator
                if terminator:
                    text += "a.go:1.1,1.2 1 1"
                self.assertEqual(coverwhy.detect_format(text), "go")
        for text in ("\nmode: set\n", "\u2028mode: atomic", "mode: count extra", "mode:"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "unrecognized coverage format"):
                coverwhy.detect_format(text)
            self.assertEqual(coverwhy.detect_format(text, path="fallback.out"), "go")


class ParsingTests(unittest.TestCase):
    def test_zero_hit_and_zero_measured(self):
        text = section("a", "DA:1,0", "DA:2,000") + section("empty", "LF:0", "LH:0")
        self.assertEqual(files(text), {"a": (0, 2), "empty": (0, 0)})

    def test_nothing_measured_is_an_error(self):
        for text in ("", "TN:\n", section("a"), section("a", "LF:0")):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "no measurable lines"):
                lcov.parse_lcov(text)

    def test_duplicates_merge_by_line(self):
        text = section("a", "DA:2,0", "DA:1,1", "DA:2,0") + section("b", "DA:1,0") + section("a", "DA:2,7", "DA:1,0")
        self.assertEqual(files(text), {"a": (2, 2), "b": (0, 1)})

    def test_order_blank_lines_comments_bom_and_test_names(self):
        text = "\ufeff# comment\nTN:\n\nSF:a\nLH:1\nLF:1\nVER:1\nDA:3,1,\nend_of_record\nTN:t2\n"
        self.assertEqual(files(text), {"a": (1, 1)})

    def test_paths_are_kept_as_written(self):
        paths = ["C:\\src\\a.js", "src\\a.js", "src/a.js", "/abs/a.js", "../a.js",
                 "dir with space/\u00e9\u6f22\U0001f600.js", "a:b,c.js"]
        text = "".join(section(p, "DA:1,1") for p in paths)
        self.assertEqual(files(text.replace("\n", "\r\n")), {p: (1, 1) for p in paths})

    def test_missing_totals_and_missing_tn(self):
        self.assertEqual(files(section("a", "DA:1,1", "DA:2,0")), {"a": (1, 2)})

    def test_summary_mismatch_adds_note_but_line_records_win(self):
        profile = lcov.parse_lcov(section("a", "DA:1,0", "LF:9", "LH:9"))
        self.assertEqual(profile.files, {"a": (0, 1)})
        self.assertEqual(len(profile.notes), 2)
        self.assertIn("LF says 9 but line records give 1", profile.notes[0])

    def test_summary_without_line_records_is_an_error(self):
        text = section("ok", "DA:1,1") + section("a", "LF:3", "LH:1")
        with self.assertRaisesRegex(ValueError, "no DA records"):
            lcov.parse_lcov(text)

    def test_functions_and_branches_are_never_counted(self):
        text = section("a", "FN:1,f<int, char>", "FN:2,9,g", "FNDA:0,f<int, char>", "FNL:0,1,3", "FNL:1,4",
                       "FNA:0,1,a,b", "FNF:2", "FNH:1", "BRDA:1,0,0,-", "BRDA:1,e0,1,4", "BRDA:1,0,a == (1, 2),0",
                       "BRF:3", "BRH:1", "MCDC:1,2,t,1,0,x", "MCF:1", "MCH:1", "DA:1,1")
        profile = lcov.parse_lcov(text)
        self.assertEqual(profile.files, {"a": (1, 1)})
        self.assertEqual(profile.notes, ())
        self.assertTrue(profile.branch_data_present)
        self.assertFalse(lcov.parse_lcov(section("a", "DA:1,1", "BRF:0", "BRH:0")).branch_data_present)

    def test_malformed_detail_and_unknown_records_are_noted(self):
        profile = lcov.parse_lcov(section("a", "DA:1,1", "BRDA:1,0", "BRDA:x", "FNDA:?,f", "NEW:1"))
        self.assertEqual(profile.files, {"a": (1, 1)})
        self.assertEqual(len(profile.notes), 3)

    def test_notes_are_capped(self):
        text = "".join(section(f"f{i}", "DA:1,1", "LF:2") for i in range(30))
        notes = lcov.parse_lcov(text).notes
        self.assertEqual(len(notes), lcov.MAX_NOTES + 1)
        self.assertEqual(notes[-1], "10 further notes omitted")

    def test_conflicting_checksums_are_noted(self):
        profile = lcov.parse_lcov(section("a", "DA:1,0,abc") + section("a", "DA:1,1,xyz"))
        self.assertEqual(profile.files, {"a": (1, 1)})
        self.assertIn("conflicting checksums", profile.notes[0])

    def test_huge_hit_counts(self):
        self.assertEqual(files(section("a", "DA:1," + "9" * lcov.MAX_COUNT_DIGITS)), {"a": (1, 1)})
        self.assertEqual(files(section("a", f"DA:{lcov.MAX_LINE_NUMBER},1")), {"a": (1, 1)})

    def test_malformed_line_records(self):
        bad = ["DA:", "DA:1", "DA:1,", "DA:,1", "DA:0,1", "DA:-1,1", "DA:1,-1", "DA:1,1.5", "DA:1,1e6",
               "DA: 1,1", "DA:\u0661,1", "DA:1,1,x,y", f"DA:{lcov.MAX_LINE_NUMBER + 1},1",
               "DA:1," + "9" * 5000, "DA:" + "9" * 5000 + ",1", "LF:", "LF:-1", "LH:x", "garbage", "da:1,1"]
        for record in bad:
            with self.subTest(record=record[:30]), self.assertRaisesRegex(ValueError, "line 2"):
                lcov.parse_lcov(section("a", record))

    def test_structure_errors(self):
        cases = {
            "missing end_of_record": "SF:a\nDA:1,1\n",
            "before end_of_record": "SF:a\nDA:1,1\nSF:b\nend_of_record\n",
            "without SF": "end_of_record\n",
            "DA record outside": "TN:\nDA:1,1\n",
            "LF record outside": "LF:1\n",
            "BRDA record outside": "BRDA:1,0,0,1\n",
            "empty or non-printable": "SF:\nend_of_record\n",
            "non-printable SF": "SF:a\x1b[31m\nend_of_record\n",
            "invalid or truncated": section("a", "DA:1,1") + "SF:b\nDA:1,1\nend_of_rec",
        }
        for message, text in cases.items():
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                lcov.parse_lcov(text)

    def test_input_bounds(self):
        text = section("a", "DA:1,1") + section("b", "DA:1,1")
        for target, name, value in ((coverwhy, "MAX_REPORT_BYTES", 10), (lcov, "MAX_RECORDS", 2),
                                    (lcov, "MAX_FILES", 1)):
            with self.subTest(name), mock.patch.object(target, name, value):
                with self.assertRaisesRegex(ValueError, "exceeds"):
                    lcov.parse_lcov(text)
        with self.assertRaises(ValueError):
            lcov.parse_lcov(b"SF:a")


if __name__ == "__main__":
    unittest.main()
