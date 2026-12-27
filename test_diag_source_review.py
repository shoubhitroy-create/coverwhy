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



class ClassMarkers(Review):
    BODY = "class {}:\n    def test_a(self): assert 1\n"

    def test_class_decorators_are_visible(self):
        for workflow, line in (("test-selection-markers", '@pytest.mark.skip(reason="x")'),
                               ("test-selection-markers", "@unittest.expectedFailure"),
                               ("test-parametrized-inputs", '@pytest.mark.parametrize("n", [1, 2])'),
                               ("test-fixture-markers", '@pytest.mark.usefixtures("db")'),
                               ("test-warning-filters", '@pytest.mark.filterwarnings("ignore")'),
                               ("test-mock-targets", '@unittest.mock.patch("pkg.send")')):
            for header in ("TestPay", "PayCase(unittest.TestCase)"):
                with self.subTest(line=line, header=header):
                    body = self.BODY.format(header)
                    self.counts(workflow, body, line + "\n" + body, status="changes_observed", after_only=1)

    def test_adding_a_test_does_not_alter_the_class_record(self):
        before = "@pytest.mark.skip\n" + self.BODY.format("TestPay")
        after = "\n# moved\n" + before + "    def test_b(self): assert 2\n"
        self.counts("test-selection-markers", before, after, status="no_selected_change_observed", same=1)

    def test_marker_moved_from_test_to_class_is_a_change(self):
        before = "class TestPay:\n    @pytest.mark.skip\n    def test_a(self): pass\n    def test_b(self): pass\n"
        after = "@pytest.mark.skip\nclass TestPay:\n    def test_a(self): pass\n    def test_b(self): pass\n"
        self.counts("test-selection-markers", before, after, before_only=1, after_only=1)

    def test_duplicate_class_is_ambiguous(self):
        body = "@pytest.mark.skip\nclass TestPay:\n    pass\n"
        self.counts("test-selection-markers", body * 2, body * 2, status="limited_evidence")

    def test_decorated_ordinary_class_is_not_a_test(self):
        body = "class Pay:\n    def pay(self): pass\n"
        self.counts("test-mock-targets", body, '@mock.patch("pkg.send")\n' + body, status="no_selected_change_observed")



class UnlistedScopes(Review):
    def test_nested_function_lambda_and_class_body(self):
        call = "subprocess.run(c, shell=True)"
        for text in ("def f(c):\n    def g():\n        return {}\n    return g\n", "def f(c):\n    return lambda: {}\n",
                     "class C:\n    value = {}\n", "def f(c):\n    class D:\n        def m(self): {}\n    return D\n"):
            with self.subTest(text):
                self.counts("subprocess-shell-keyword", text.format("None"), text.format(call),
                            status="limited_evidence", unresolved_before=0, unresolved_after=1)

    def test_lambda_and_declaration_header_outside_functions(self):
        call = "subprocess.run(c, shell=True)"
        for text in ("run = lambda c: {}\n", "class C:\n    run = lambda c: {}\n", "if x:\n    run = [lambda c: {}]\n",
                     "def f(a={}): pass\n", "@register({})\ndef f(): pass\n", "class C(make({})): pass\n",
                     "class C:\n    @register(lambda c: {})\n    def f(self): pass\n"):
            with self.subTest(text):
                self.counts("subprocess-shell-keyword", text.format("None"), text.format(call),
                            status="limited_evidence", unresolved_before=0, unresolved_after=1)

    def test_nested_handlers_and_mutable_defaults(self):
        text = "def deco(fn):\n    def inner(x={}):\n        try: fn()\n        except {}\n    return inner\n"
        for workflow, before, after in (("empty-exception-handlers", ("None", "ValueError: raise"), ("None", "ValueError: pass")),
                                        ("broad-exception-handlers", ("None", "ValueError: raise"), ("None", "Exception: raise")),
                                        ("literal-mutable-defaults", ("None", "ValueError: raise"), ("[]", "ValueError: raise"))):
            with self.subTest(workflow):
                self.counts(workflow, text.format(*before), text.format(*after), status="limited_evidence", unresolved_after=1)

    def test_module_level_handler_is_a_module_record(self):
        text = "try:\n    import fast\nexcept {}:\n    fast = None\n"
        self.counts("broad-exception-handlers", text.format("ImportError"), text.format("Exception"),
                    status="changes_observed", after_only=1, unresolved_after=0)

    def test_nested_code_without_a_finding_stays_clean(self):
        text = "class C:\n    limit = 1\n    def f(self):\n        def g(): return subprocess.run(c, timeout={})\n        return lambda: g()\n"
        for workflow in ("empty-exception-handlers", "text-file-encoding", "branch-structure", "literal-mutable-defaults"):
            with self.subTest(workflow):
                self.counts(workflow, text.format(1), text.format(2), status="no_selected_change_observed")

    def test_module_dictionary_keeps_the_stated_limit(self):
        self.counts("duplicate-literal-keys", "X = {}\n", "X = {1: 2, 1: 3}\n", status="no_selected_change_observed")


class SwappedFindings(Review):
    def test_equal_counts_of_different_findings_differ(self):
        for workflow, before, after in (
                ("duplicate-literal-keys", "def f():\n    return {'a': 1, 'a': 2, 'b': 3}\n", "def f():\n    return {'a': 1, 'b': 2, 'b': 3}\n"),
                ("literal-mutable-defaults", "def f(a=[], b=None): pass\n", "def f(a=None, b=[]): pass\n"),
                ("literal-mutable-defaults", "def f(a, *, b={}, c=1): pass\n", "def f(a, *, b=1, c={}): pass\n"),
                ("module-executable-calls", "app.configure()\n", "app.drop_all_tables()\n"),
                ("module-executable-calls", "x = f()\ng()\n", "x = f()\ng(1)\n")):
            with self.subTest(before):
                result = self.counts(workflow, before, after, status="changes_observed", changed=1, same=0)
                self.assertNotIn("drop_all", json.dumps(result))

    def test_formatting_position_and_values_stay_the_same(self):
        for workflow, before, after in (
                ("duplicate-literal-keys", "def f():\n    return {'a': 1, 'a': 2, 1: 3, True: 4}\n",
                 "# note\n\ndef f():\n    x = 1\n    return {\n        \"a\": 5,\n        \"a\": 6, 1: 3, True: 9,\n    }\n"),
                ("literal-mutable-defaults", "def f(a=[], *, b={}): pass\n", "\n\ndef f(\n    z=0, a = [1],\n    *, b={},\n):\n    return 1\n"),
                ("module-executable-calls", "app.configure('x')\n", "import os\n\napp.configure(\n    \"x\",  # why\n)\n")):
            with self.subTest(workflow):
                self.counts(workflow, before, after, status="no_selected_change_observed", same=1)


class DataclassOrder(Review):
    TEXT = "@dataclass{}\nclass P:\n    lat: float{}\n    lon: float\n"

    def swapped(self, text, **expected):
        first, second = [line for line in text.splitlines() if ": float" in line]
        after = "\n".join({first: second, second: first}.get(line, line) for line in text.splitlines()) + "\n"
        return self.counts("dataclass-fields", text, after, **expected)

    def test_reordered_positional_fields_are_a_change(self):
        for marker, value in (("", ""), ("(frozen=True)", ""), ("(kw_only=False)", " = field()")):
            with self.subTest(marker=marker):
                self.swapped(self.TEXT.format(marker, value), status="changes_observed", changed=1, same=2)

    def test_keyword_only_order_is_not_a_change(self):
        self.swapped(self.TEXT.format("(kw_only=True)", ""), status="no_selected_change_observed")
        self.swapped("@dataclass\nclass P:\n    a: int\n    _: KW_ONLY\n    lat: float\n    lon: float\n",
                     status="no_selected_change_observed")
        self.swapped("@dataclass\nclass P:\n    lat: float = field(kw_only=True)\n    lon: float\n",
                     status="no_selected_change_observed")

    def test_field_outside_init_does_not_bind_positionally(self):
        self.swapped("@dataclass\nclass P:\n    lat: float = field(init=False)\n    lon: float\n",
                     status="no_selected_change_observed")
        self.swapped(self.TEXT.format("(init=False, match_args=False)", ""), status="no_selected_change_observed")
        # Without a generated __init__ the order still decides `case P(1, 2)`.
        self.swapped(self.TEXT.format("(init=False)", ""), status="changes_observed", changed=1)

    def test_field_becoming_keyword_only_changes_the_order_record(self):
        text = self.TEXT.format("", "")
        self.counts("dataclass-fields", text, self.TEXT.format("(kw_only=True)", ""), status="changes_observed", changed=1)

    def test_nonliteral_setting_is_unresolved(self):
        text = self.TEXT.format("(**options)", "")
        self.counts("dataclass-fields", text, text, status="limited_evidence", unresolved_before=1)


class OtherAssertSpellings(Review):
    TEXT = "class TestX(TestCase):\n    def test_a(self):\n        self.{}(f(), int)\n        assert f()\n"

    def test_removed_or_added_call_is_a_change(self):
        for name in ("assertIsInstance", "assertAlmostEqual", "assertContains", "assert_shape"):
            with self.subTest(name):
                result = self.counts("test-assertion-sites", self.TEXT.format(name), self.TEXT.format("call"), changed=1)
                self.assertEqual(result["rows"][0]["before"]["other_self_assert_spelling"], 1)
                self.assertNotIn("known_self_assertion_spelling", result["rows"][0]["before"])

    def test_helper_names_are_not_assertions(self):
        for name in ("assertion_helper", "asserts", "assert_", "reassertAll"):
            with self.subTest(name):
                self.counts("test-assertion-sites", self.TEXT.format(name), self.TEXT.format("call"), same=1)


class NewerSyntax(Review):
    @unittest.skipUnless(sys.version_info >= (3, 10), "match needs Python 3.10")
    def test_match_counts_like_the_equal_if_chain(self):
        before = "def f(x):\n    if x == 1: return 1\n    elif x == 2: return 2\n    else: return 3\n"
        after = "def f(x):\n    match x:\n        case 1: return 1\n        case 2: return 2\n        case _: return 3\n"
        self.counts("branch-structure", before, after, status="no_selected_change_observed", same=1)
        result = self.counts("branch-structure", after, after.replace("case _:", "case _ if g():"), changed=1)
        self.assertEqual(result["rows"][0]["after"]["branch_constructs"], 3)

    @unittest.skipUnless(sys.version_info >= (3, 11), "except* needs Python 3.11")
    def test_exit_in_finally_after_except_star(self):
        text = "def f():\n    try: g()\n    except* ValueError: pass\n    finally: {}\n"
        self.counts("finally-control-exits", text.format("h()"), text.format("return 1"), after_only=1)

    def test_expected_regex_keyword(self):
        text = "class TestX(TestCase):\n    def test_a(self):\n        with self.assertRaisesRegex(ValueError, expected_regex={}): f()\n"
        self.counts("test-exception-expectations", text.format("'bad id'"), text.format("''"), before_only=1, after_only=1)
        self.counts("test-exception-expectations", text.format("'bad id'"), text.format('"bad id"'), same=1)


if __name__ == "__main__":
    unittest.main()
