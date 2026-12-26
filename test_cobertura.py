import re
import unittest
from pathlib import Path
from unittest import mock

import cobertura
from cobertura import parse_cobertura

FIXTURES = Path(__file__).parent / "tests" / "fixtures" / "cobertura"
DOCTYPE = '<!DOCTYPE coverage SYSTEM "http://cobertura.sourceforge.net/xml/coverage-04.dtd">'


def line(number, hits, extra=""):
    return f'<line number="{number}" hits="{hits}" {extra}/>'


def cls(filename, lines="", methods=""):
    return (f'<class filename="{filename}"><methods>{methods}</methods>'
            f"<lines>{lines}</lines></class>")


def method(lines):
    return f"<method><lines>{lines}</lines></method>"


def report(classes, attrs="", head="", sources=""):
    return (f"{head}<coverage {attrs}>{sources}<packages><package><classes>{classes}"
            "</classes></package></packages></coverage>")


ONE = cls("a.py", line(1, 1) + line(2, 0))


def parse(text, encoding="utf-8"):
    return parse_cobertura(text.encode(encoding))


class RealProducerTests(unittest.TestCase):
    # Expected values come from each producer's own text summary (see the
    # fixtures README), not from this parser.
    EXPECTED = {
        "coveragepy.xml": ({"src1/pkg/__init__.py": (0, 0), "src1/pkg/calc.py": (6, 8),
                            "src2/util.py": (2, 2)}, True),
        "coveragepy-two-sources.xml": ({"/work/py/two/a/util.py": (1, 1),
                                        "/work/py/two/b/util.py": (2, 3)}, False),
        "gcovr.xml": ({"m.c": (4, 6)}, True),
        "jest.xml": ({"src/calc.js": (4, 6)}, True),
        "nyc.xml": ({"src/calc.js": (4, 6)}, True),
        "vitest-istanbul.xml": ({"src/esm.js": (3, 5)}, True),
        "vitest-v8.xml": ({"src/esm.js": (7, 12)}, True),
        "phpunit.xml": ({"Calc.php": (3, 5)}, False),
    }

    def test_every_fixture(self):
        self.assertEqual(sorted(p.name for p in FIXTURES.glob("*.xml")), sorted(self.EXPECTED))
        for name, (files, branches) in self.EXPECTED.items():
            with self.subTest(name):
                profile = parse_cobertura((FIXTURES / name).read_bytes())
                self.assertEqual(profile.files, files)
                self.assertEqual(profile.branch_data_present, branches)
                self.assertEqual(profile.notes, ())
                self.assertEqual((profile.format, profile.unit, profile.excluded),
                                 ("cobertura", "lines", {}))


class AccountingTests(unittest.TestCase):
    def test_method_lines_are_not_counted_twice(self):
        profile = parse(report(cls("a.py", line(1, 1) + line(2, 0), method(line(1, 1) + line(2, 0)))))
        self.assertEqual(profile.files, {"a.py": (1, 2)})

    def test_method_hit_covers_class_line_but_never_adds_one(self):
        profile = parse(report(cls("a.py", line(2, 0), method(line(1, 5) + line(2, 1)))))
        self.assertEqual(profile.files, {"a.py": (1, 1)})

    def test_method_lines_used_when_class_has_none(self):
        profile = parse(report(cls("a.py", "", method(line(1, 1)) + method(line(2, 0)))))
        self.assertEqual(profile.files, {"a.py": (1, 2)})

    def test_classes_sharing_a_file_merge_by_line(self):
        profile = parse(report(cls("a.py", line(1, 0) + line(2, 1)) + cls("a.py", line(1, 3) + line(3, 0))))
        self.assertEqual(profile.files, {"a.py": (2, 3)})
        self.assertEqual(profile.notes, ())

    def test_duplicate_line_in_one_class(self):
        self.assertEqual(parse(report(cls("a.py", line(1, 0) + line(1, 2)))).files, {"a.py": (1, 1)})

    def test_multiple_packages_blocks(self):
        package = "<packages><package><classes>{}</classes></package></packages>"
        text = f"<coverage>{package.format(ONE)}{package.format(cls('b.py', line(1, 1)))}</coverage>"
        self.assertEqual(parse(text).files, {"a.py": (1, 2), "b.py": (1, 1)})

    def test_several_sources_note_only_when_classes_merge(self):
        sources = "<sources><source>/one</source><source>/two</source></sources>"
        self.assertEqual(parse(report(ONE, sources=sources)).notes, ())
        notes = parse(report(ONE + ONE, sources=sources)).notes
        self.assertEqual(len(notes), 1)
        self.assertIn("merged by filename", notes[0])

    def test_filenames_are_kept_as_written(self):
        for name in ("..\\x\\A.cs", "../../etc/passwd", "C:\\w\\A.cs", "file:///etc/passwd", "a &amp; b"):
            with self.subTest(name), mock.patch("builtins.open", side_effect=AssertionError("opened")):
                expected = name.replace("&amp;", "&")
                self.assertEqual(list(parse(report(cls(name, line(1, 1)))).files), [expected])

    def test_branches(self):
        self.assertFalse(parse(report(ONE, 'branches-valid="4"')).branch_data_present)
        self.assertFalse(parse(report(cls("a", line(1, 1, 'branch="false"')))).branch_data_present)
        for extra in ('branch="true"', 'branch="True"', 'condition-coverage="50% (1/2)"'):
            profile = parse(report(cls("a", line(1, 1, extra))))
            self.assertTrue(profile.branch_data_present)
            self.assertEqual(profile.files, {"a": (1, 1)})
        conditions = '<line number="1" hits="0"><conditions><condition coverage="50%"/></conditions></line>'
        self.assertEqual(parse(report(cls("a", conditions))).files, {"a": (0, 1)})

    def test_omitted_optional_attributes(self):
        profile = parse(report(ONE))
        self.assertEqual((profile.files, profile.notes), ({"a.py": (1, 2)}, ()))

    def test_unknown_and_foreign_elements_are_ignored(self):
        text = report(ONE + "<extension><line number='9' hits='1'/></extension>",
                      'xmlns:x="urn:other"').replace("</packages>", "</packages><x:packages/>")
        self.assertEqual(parse(text).files, {"a.py": (1, 2)})

    def test_namespaces(self):
        self.assertEqual(parse(report(ONE, 'xmlns="urn:cobertura"')).files, {"a.py": (1, 2)})
        prefixed = re.sub(r"<(/?)([a-z])", r"<\1c:\2", report(ONE, 'xmlns:c="urn:c"'))
        self.assertEqual(parse(prefixed).files, {"a.py": (1, 2)})


class SummaryTests(unittest.TestCase):
    def test_consistent_summaries(self):
        for rate in ("0.5", "0.50001", "5e-1"):
            profile = parse(report(ONE, f'lines-valid="2" lines-covered="1" line-rate="{rate}"'))
            self.assertEqual(profile.notes, ())

    def test_inconsistencies_are_notes_and_never_override(self):
        profile = parse(report(ONE, 'lines-valid="100" lines-covered="90" line-rate="0.9"'))
        self.assertEqual(profile.files, {"a.py": (1, 2)})
        self.assertEqual([n.split("=")[0] for n in profile.notes],
                         ["lines-valid", "lines-covered", "line-rate"])

    def test_junk_summaries_are_notes(self):
        for attr in ('line-rate="NaN"', 'line-rate="1e999999999"', 'lines-valid="x"',
                     'lines-valid="' + "9" * 5000 + '"'):
            notes = parse(report(ONE, attr)).notes
            self.assertEqual(len(notes), 1)
            self.assertLess(len(notes[0]), 200)

    def test_summary_without_line_records_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "no line records"):
            parse(report(cls("a.py"), 'lines-valid="10" lines-covered="5" line-rate="0.5"'))
        with self.assertRaisesRegex(ValueError, "no line records"):
            parse("<coverage><packages/></coverage>")


class RejectionTests(unittest.TestCase):
    def rejects(self, data, pattern="Cobertura XML"):
        with self.assertRaisesRegex(ValueError, pattern):
            parse_cobertura(data if isinstance(data, bytes) else data.encode())

    def test_empty_malformed_truncated(self):
        self.rejects(b"", "empty")
        self.rejects(b" \n", "empty")
        for data in ("<coverage>", report(ONE)[:-5], report(ONE) + "<coverage/>", "plain text",
                     "<c:coverage/>", report(ONE).replace('hits="1"', 'hits="1" hits="1"')):
            with self.subTest(data[-30:]):
                self.rejects(data, "malformed")

    def test_not_cobertura(self):
        self.rejects("<testsuites/>", "root element")
        self.rejects("<report><package/></report>", "root element")
        clover = ('<coverage generated="1" clover="3.2.0"><project><package><file name="a">'
                  '<line num="1" type="stmt" count="1"/></file></package></project></coverage>')
        self.rejects(clover, "Clover")

    def test_misplaced_records(self):
        self.rejects("<coverage><packages><class/></packages></coverage>", "not allowed")
        self.rejects(report("<class filename='a'><line number='1' hits='1'/></class>"), "not allowed")

    def test_bad_values(self):
        for bad in ('hits="1"', 'number="0" hits="1"', 'number="-1" hits="1"', 'number="1.5" hits="1"',
                    'number="10000001" hits="1"', 'number="1"', 'number="1" hits="-1"',
                    'number="1" hits="1.0"', 'number="1" hits="' + "9" * 5000 + '"',
                    'number="\u0661" hits="1"'):
            with self.subTest(bad[:40]):
                self.rejects(report(cls("a", f"<line {bad}/>")), "<line>")
        for name in ("", "a&#10;b", "x" * 5000):
            self.rejects(report(cls(name, line(1, 1))), "filename")
        self.rejects(report("<class><lines/></class>"), "filename")

    def test_limits(self):
        for name, value, data in (("MAX_BYTES", 10, report(ONE)), ("MAX_ELEMENTS", 5, report(ONE)),
                                  ("MAX_DEPTH", 4, report(ONE)),
                                  ("MAX_FILES", 1, report(ONE + cls("b", line(1, 1))))):
            with self.subTest(name), mock.patch.object(cobertura, name, value):
                self.rejects(data, "limit")


class DtdTests(unittest.TestCase):
    def test_bare_external_doctype_is_accepted(self):
        for doctype in (DOCTYPE, '<!DOCTYPE coverage PUBLIC "-//x" "file:///nonexistent">',
                        "<!DOCTYPE coverage SYSTEM '/dev/zero'>"):
            self.assertEqual(parse(report(ONE, head=doctype)).files, {"a.py": (1, 2)})

    def test_predefined_and_numeric_references_allowed_with_doctype(self):
        data = report(cls("&amp;&lt;&gt;&quot;&apos;&#65;&#x42;", line(1, 1)), head=DOCTYPE)
        self.assertEqual(list(parse(data).files), ["&<>\"'AB"])

    def test_other_dtds_and_entities_are_rejected(self):
        external = 'SYSTEM "file:///etc/passwd"'
        for head in ("<!DOCTYPE coverage>", f"<!DOCTYPE other {external}>",
                     "<!DOCTYPE coverage []>", f"<!DOCTYPE coverage {external} []>",
                     '<!DOCTYPE coverage [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]>',
                     f'<!DOCTYPE coverage [<!ENTITY x {external}>]>',
                     '<!DOCTYPE coverage [<!ENTITY % p SYSTEM "http://x/">%p;]>'):
            with self.subTest(head):
                with self.assertRaisesRegex(ValueError, "Cobertura XML"):
                    parse(report(ONE, head=head))

    def test_undefined_entities_are_never_silently_dropped(self):
        # Without the check expat reads filename="a&x;b" as "ab" here.
        for encoding in ("utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be"):
            for body in (cls("a&x;b", line(1, 1)), ONE + "&x;"):
                with self.subTest(encoding=encoding, body=body[:20]):
                    with self.assertRaisesRegex(ValueError, "entity"):
                        parse(report(body, head=DOCTYPE), encoding)
        with self.assertRaises(ValueError):
            parse(report(cls("a&x;b", line(1, 1))))


class EncodingTests(unittest.TestCase):
    def test_utf8_and_utf16(self):
        body = report(cls("src/\u00e9\u65e5.py", line(1, 1)), head=DOCTYPE)
        cases = [("utf-8", "UTF-8"), ("utf-8-sig", "UTF-8"), ("utf-16", "UTF-16"),
                 ("utf-16-le", "UTF-16LE"), ("utf-16-be", "UTF-16BE")]
        for codec, label in cases:
            with self.subTest(codec):
                text = f'<?xml version="1.0" encoding="{label}"?>{body}'
                self.assertEqual(parse(text, codec).files, {"src/\u00e9\u65e5.py": (1, 1)})

    def test_unsupported_and_bad_encodings(self):
        for label in ("utf-7", "shift_jis", "cp037", "bogus"):
            with self.subTest(label), self.assertRaises(ValueError):
                parse(f'<?xml version="1.0" encoding="{label}"?>{report(ONE)}')
        with self.assertRaises(ValueError):
            parse_cobertura(report(cls("\u00e9", line(1, 1))).encode("latin-1"))


if __name__ == "__main__":
    unittest.main()
