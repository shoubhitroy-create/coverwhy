"""Source-review changes that must never be reported as an unqualified "no change"."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


def review(workflow, before, after, source=ROOT):
    with tempfile.TemporaryDirectory() as folder:
        paths = [Path(folder) / name for name in ("before.py", "after.py")]
        for path, text in zip(paths, (before, after)):
            path.write_text(text, encoding="utf-8")
        out = subprocess.run([sys.executable, "-B", "-m", "coverwhy_source_review", workflow, *map(str, paths),
                              "--same-scope", "--json"], cwd=source, text=True, capture_output=True, check=False)
    if out.returncode:
        raise AssertionError(out.stderr)
    return json.loads(out.stdout)


class Review(unittest.TestCase):
    def counts(self, workflow, before, after, **expected):
        result = review(workflow, before, after)
        for name, value in expected.items():
            actual = result[name] if name in result else result["counts"][name]
            self.assertEqual(actual, value, (name, result["status"], result["counts"]))
        return result


CASE = "class {}:\n    def {}(self):\n        self.assertEqual(f(), {})\n"


class CollectedTests(Review):
    def gutted(self, header, name="test_a", prefix=""):
        before = prefix + CASE.format(header, name, 1)
        return review("test-assertion-sites", before, before.replace("self.assertEqual(f(), 1)", "f()"))

    def test_unittest_class_with_any_name(self):
        for header in ("ParserTestCase(unittest.TestCase)", "Parser(TestCase)", "Async(unittest.IsolatedAsyncioTestCase)",
                       "Page(django.test.TransactionTestCase)"):
            with self.subTest(header):
                result = self.gutted(header)
                self.assertEqual((result["status"], result["counts"]["before_only"]), ("changes_observed", 1))

    def test_indirect_base_in_same_file(self):
        prefix = "class Base(unittest.TestCase):\n    pass\nclass Middle(Base):\n    pass\n"
        self.assertEqual(self.gutted("Parser(Middle)", prefix=prefix)["counts"]["before_only"], 1)

    def test_prefix_is_test_without_underscore(self):
        self.assertEqual(self.gutted("TestParser", "testParse")["counts"]["before_only"], 1)

    def test_nested_plain_test_class(self):
        before = "class TestA:\n    class TestB:\n        def test_a(self):\n            assert f()\n"
        self.counts("test-assertion-sites", before, before.replace("assert f()", "f()"), before_only=1)

    def test_unrecognised_class_is_unresolved(self):
        for header in ("ParserMixin", "Parser(project.Base)", "Parser(Parser)", "Parser(make_base())"):
            with self.subTest(header):
                result = self.gutted(header)
                self.assertEqual((result["status"], result["unresolved_before"]), ("limited_evidence", 1))

    def test_class_without_tests_stays_clean(self):
        text = "class Parser(Base):\n    def parse(self):\n        assert self.latest\n    def latest(self): pass\n"
        self.counts("test-assertion-sites", text, text.replace("assert ", ""), status="no_selected_change_observed", same=0)


if __name__ == "__main__":
    unittest.main()
