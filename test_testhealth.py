"""Independent outcome and safety oracles for the JUnit interchange subset."""
from collections import Counter
import itertools
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape, quoteattr

import testhealth as th


def case(name, status="passed", *, classname="C", time="1", file=None):
    attrs = " name=" + quoteattr(name)
    if classname is not None:
        attrs += " classname=" + quoteattr(classname)
    if time is not None:
        attrs += " time=" + quoteattr(time)
    if file is not None:
        attrs += " file=" + quoteattr(file)
    outcome = "" if status == "passed" else f"<{status}/>"
    return f"<testcase{attrs}>{outcome}</testcase>"


def suite(cases, **attrs):
    attributes = "".join(" " + k + "=" + quoteattr(str(v)) for k, v in attrs.items())
    return '<testsuite name="S"' + attributes + ">" + "".join(cases) + "</testsuite>"


class TestHealth(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def parse(self, xml, **kwargs):
        p = self.root / "report.xml"
        p.write_bytes(xml.encode() if isinstance(xml, str) else xml)
        return th.read_report(p, **kwargs)

    def compare(self, base, head, **kwargs):
        return th.compare_reports(self.parse(base), self.parse(head), **kwargs)

    def run_cli(self, base, head, *args):
        left, right = self.root / "base.xml", self.root / "head.xml"
        left.write_text(base, encoding="utf-8")
        right.write_text(head, encoding="utf-8")
        return subprocess.run([sys.executable, str(Path(th.__file__)), str(left), str(right), *args],
                              capture_output=True, text=True, timeout=10)

    def test_all_transitions(self):
        statuses = ("passed", "failure", "error", "skipped")
        expected = {
            ("passed", "failure"): "regression", ("passed", "error"): "regression",
            ("failure", "passed"): "recovered", ("error", "passed"): "recovered",
            ("passed", "skipped"): "newly_skipped", ("failure", "skipped"): "newly_skipped",
            ("error", "skipped"): "newly_skipped", ("skipped", "passed"): "resumed",
            ("skipped", "failure"): "resumed", ("skipped", "error"): "resumed",
            ("failure", "error"): "failure_kind_changed", ("error", "failure"): "failure_kind_changed",
            ("failure", "failure"): "persistent_failure", ("error", "error"): "persistent_failure",
            ("passed", "passed"): "unchanged", ("skipped", "skipped"): "unchanged"
        }
        for before, after in itertools.product(statuses, repeat=2):
            with self.subTest(before=before, after=after):
                result = self.compare(suite([case("t", before)]), suite([case("t", after)]))
                self.assertEqual(result["change_counts"][expected[before, after]], 1)
                self.assertEqual(sum(result["change_counts"].values()), 1)

    def test_incident(self):
        b = suite([case("fail"), case("skip"), case("removed"), case("slow", time="0.5"),
                   case("fixed", "error"), case("p[1]"), case("p[2]")], tests=7, errors=1)
        h = suite([case("fail", "failure"), case("skip", "skipped"), case("new"),
                   case("slow", time="0.9"), case("fixed"), case("p[1]"), case("p[2]")],
                  tests=7, failures=1, skipped=1)
        r = self.compare(b, h, comparable=True, comparable_timing=True)
        for category in ("regression", "recovered", "newly_skipped", "baseline_only", "candidate_only"):
            self.assertEqual(r["change_counts"][category], 1)
        self.assertEqual(r["scope"]["matched_identities"], 6)
        self.assertEqual(r["timing"]["changes"][0]["change_pct"], "80.000")
        self.assertEqual(th.gate_result(r, fail_on_regression=True)[0], 1)
        self.assertEqual(th.gate_result(r, fail_on_skip=True)[0], 1)
        self.assertEqual(th.gate_result(r, fail_on_slowdown=True)[0], 1)
        self.assertEqual(th.gate_result(r)[0], 0)

    def test_identity_hierarchy_class_file_parameters_and_order(self):
        left = [case("same", classname="A"), case("same", classname="B"),
                case("same", file="file"), case("p[1]"), case("p[2]")]
        b = '<testsuites tests="6">' + suite(left) + '<testsuite name="Other">' + case("same") + '</testsuite></testsuites>'
        h = '<testsuites tests="6"><testsuite name="Other">' + case("same") + '</testsuite>' + suite(list(reversed(left))) + '</testsuites>'
        r = self.compare(b, h, comparable=True)
        self.assertEqual(r["scope"]["matched_identities"], 6)
        self.assertEqual(r["change_counts"]["unchanged"], 6)
        self.assertEqual(r["changes"], [])

    def test_duplicates_missing_identity_and_retry_never_match(self):
        b = suite([case("dup"), case("dup", "failure"), case("no-class", classname=None),
                   '<testcase name="retry" classname="C"><flakyFailure/></testcase>'])
        h = suite([case("dup"), case("no-class", classname=None), case("retry")])
        r = self.compare(b, h, comparable=True)
        self.assertEqual(r["change_counts"]["ambiguous_identity"], 2)
        self.assertEqual(r["change_counts"]["unknown_outcome"], 1)
        self.assertEqual(r["change_counts"]["regression"], 0)
        self.assertEqual(th.gate_result(r, fail_on_regression=True)[0], 2)
        dup = next(x for x in r["changes"] if x["identity"]["name"] == "dup")
        self.assertEqual([c["status"] for c in dup["base_records"]], ["failure", "passed"])

    def test_explicit_root_remapping_and_collision(self):
        b = self.parse('<testsuites>' + case("a", file="/base/a.js") + '</testsuites>', file_root="/base")
        h = self.parse('<testsuites>' + case("a", "failure", file="/head/a.js") + '</testsuites>', file_root="/head")
        self.assertEqual(th.compare_reports(b, h)["change_counts"]["regression"], 1)
        with self.assertRaises(th.ReportError):
            self.parse(suite([case("a", file="/base/a.js"), case("b", file="a.js")]), file_root="/base")
        with self.assertRaises(th.ReportError):
            self.parse(suite([case("a", file="/base/../a.js")]), file_root="/base")
        x = self.parse(suite([case("a", file=r"a\b")]))
        y = self.parse(suite([case("a", file="a/b")]))
        self.assertEqual(th.compare_reports(x, y)["scope"]["matched_identities"], 0)

    def test_counts_nested_and_invalid(self):
        xml = '<testsuites tests="2" failures="1" errors="0" skipped="0"><testsuite name="Outer" tests="2">' + case("A") + suite([case("B", "failure")], tests=1) + '</testsuite></testsuites>'
        r = self.parse(xml)
        self.assertEqual(len(r.cases), 2)
        self.assertEqual(r.aggregate_checks, 6)
        for x in (suite([case("a")], tests=2), suite([case("a")], failures=1),
                  suite([case("a")], tests="-1"), suite([case("a")], tests="1.0"), suite([case("a")], disabled=1),
                  suite([case("a"), '<testcase name="u" classname="C" status="unknown"/>'], failures=1, errors=1)):
            with self.subTest(xml=x), self.assertRaises(th.ReportError):
                self.parse(x)

    def test_invalid_structural_and_explicit_status(self):
        for c in ('<testcase classname="C"/>',
                  '<testcase name="a" classname="C"><failure/><error/></testcase>',
                  '<testcase name="a" classname="C" status="pass"/>',
                  '<testcase name="a" classname="C" status="passed"><error/></testcase>',
                  '<testcase name="a" classname="C" failure="foo"/>',
                  '<testcase name="a" classname="C"><unknown/></testcase>',
                  '<testcase name="a" classname="C" result="pass"/>'):
            with self.subTest(c=c), self.assertRaises(th.ReportError):
                self.parse(suite([c]))
        self.assertEqual(self.parse(suite(['<testcase name="a" classname="C" status="unknown"/>'])).cases[0].status, "unknown")

    def test_empty_missing_truncated_and_incomparable_gates(self):
        good = suite([case("t")])
        empty = '<testsuites tests="0"/>'
        r = self.compare(good, empty, comparable=True)
        self.assertEqual(r["candidate"]["records"], 0)
        self.assertEqual(th.gate_result(r, fail_on_regression=True)[0], 2)
        for x in ("", "<testsuite>", "<TestRun/>", '<testsuites xmlns="urn:other"/>', "<testsuites>bad text</testsuites>"):
            with self.subTest(x=x), self.assertRaises(th.ReportError):
                self.parse(x)
        with self.assertRaises(th.ReportError):
            th.read_report(self.root / "absent.xml")
        self.assertEqual(th.gate_result(self.compare(good, good), fail_on_regression=True)[0], 2)
        self.assertEqual(th.gate_result(self.compare(good, suite([case("other")]), comparable=True),
                                        fail_on_regression=True)[0], 2)

    def test_timing_exact_boundary_missing_zero_and_tiny(self):
        a = suite([case("boundary", time="0.2"), case("below", time="0.2"),
                   case("tiny", time="0.001"), case("zero", time="0"), case("missing", time=None),
                   case("faster", time="0.4")])
        b = suite([case("boundary", time="0.3"), case("below", time="0.299999999999"),
                   case("tiny", time="0.2"), case("zero", time="1"), case("missing", time="1"),
                   case("faster", time="0.2")])
        r = self.compare(a, b, comparable=True, comparable_timing=True)
        changes = r["timing"]["changes"]
        self.assertEqual([(x["identity"]["name"], x["category"]) for x in changes],
                         [("boundary", "slower"), ("faster", "faster")])
        self.assertEqual(changes[0]["delta_seconds"], "0.1")
        self.assertEqual(changes[0]["change_pct"], "50.000")
        self.assertEqual(r["timing"]["matched_passing_missing_duration"], 1)
        self.assertEqual(th.gate_result(r, fail_on_slowdown=True)[0], 2)
        for time in ("-1", "NaN", "inf", "Infinity", "1e10000", "0.1234567890123", "12345678901"):
            with self.subTest(time=time), self.assertRaises(th.ReportError):
                self.parse(suite([case("a", time=time)]))

    def test_untrusted_xml_and_privacy(self):
        for x in ('<!DOCTYPE testsuites [<!ENTITY x "bad">]><testsuites/>',
                  '<!DOCTYPE testsuites SYSTEM "file:///etc/passwd"><testsuites/>',
                  '<?my-pi foo?><testsuites/>',
                  b'<?xml version="1.0" encoding="UTF-8"?><testsuites>\xff</testsuites>',
                  '<testsuites>' + '<testsuite name="S">' * 33 + '</testsuite>' * 33 + '</testsuites>'):
            with self.subTest(x=str(x)[:60]), self.assertRaises(th.ReportError):
                self.parse(x)
        # UTF-16 entity declaration must also be rejected, not just an ASCII prefilter.
        with self.assertRaises(th.ReportError):
            self.parse(('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE testsuites [<!ENTITY x "bad">]><testsuites/>').encode("utf-16"))
        xml = suite([f'<testcase name="&lt;script&gt;\u202e" classname="C" file="../../private.txt">'
                     f'<failure message="SECRET">{escape("SECRET")}</failure><system-out>{"Z"*100000}</system-out></testcase>'])
        result = self.run_cli(suite([case("a")]), xml, "--json")
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("SECRET", result.stdout)
        self.assertNotIn("Z"*30, result.stdout)
        self.assertNotIn("\u202e", result.stdout)
        self.assertIn(r"\u202e", result.stdout)
        self.assertIn("../../private.txt", result.stdout)
        self.assertEqual(json.loads(result.stdout)["candidate"]["outcomes"]["failure"], 1)

    def test_limits_without_large_allocations(self):
        with patch.object(th, "MAX_BYTES", 40), self.assertRaises(th.ReportError):
            self.parse(suite([case("a")]))
        with patch.object(th, "MAX_CASES", 1), self.assertRaises(th.ReportError):
            self.parse(suite([case("a"), case("b")]))
        with patch.object(th, "MAX_ELEMENTS", 2), self.assertRaises(th.ReportError):
            self.parse(suite([case("a"), case("b")]))
        with self.assertRaises(th.ReportError):
            self.parse(suite([case("a"*2049)]))

    def test_seeded_independent_oracle(self):
        rng = random.Random(14821)
        statuses = ("passed", "failure", "error", "skipped")
        for size in (10, 100, 1000):
            b = {f"T{i}": rng.choice(statuses) for i in range(size)}
            h = {f"T{i}": rng.choice(statuses) for i in range(size//4, size+size//4)}
            expected_regressions = sum(b[k] == "passed" and h[k] in ("failure", "error") for k in b.keys() & h.keys())
            expected_recoveries = sum(h[k] == "passed" and b[k] in ("failure", "error") for k in b.keys() & h.keys())
            l = [case(k, v) for k, v in b.items()]
            r = [case(k, v) for k, v in h.items()]
            first = self.compare(suite(l), suite(r))
            rng.shuffle(l)
            rng.shuffle(r)
            second = self.compare(suite(l), suite(r))
            self.assertEqual(first, second)
            self.assertEqual(first["change_counts"]["regression"], expected_regressions)
            self.assertEqual(first["change_counts"]["recovered"], expected_recoveries)
            self.assertEqual(first["change_counts"]["candidate_only"], len(h.keys()-b.keys()))
            self.assertEqual(first["change_counts"]["baseline_only"], len(b.keys()-h.keys()))
            self.assertEqual(first["baseline"]["outcomes"], dict(Counter(b.values()), unknown=0))
            self.assertEqual(sum(first["change_counts"].values()), len(b.keys() | h.keys()))

    def test_cli_gate_exit_and_serialization(self):
        b, h = suite([case("a")]), suite([case("a", "error")])
        for opts, code in [((), 0), (("--fail-on-regression",), 2),
                           (("--comparable", "--fail-on-regression"), 1)]:
            result = self.run_cli(b, h, "--json", *opts)
            self.assertEqual(result.returncode, code, result.stderr)
            parsed = json.loads(result.stdout)
            self.assertEqual(parsed["decision"]["exit_code"], code)
            self.assertEqual(parsed["schema_version"], 1)
        result = self.run_cli(b, "<broken", "--json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        good = self.run_cli(b, b, "--comparable", "--fail-on-regression")
        self.assertEqual(good.returncode, 0)
        self.assertIn("not a passing-test verdict", good.stdout)

    def test_executed_retry_duplicate_and_unchecked_counts(self):
        xml = suite([case("p"), case("f", "failure"), case("e", "error"), case("s", "skipped"),
                     case("d"), case("d"), '<testcase name="r" classname="C"><rerunFailure/></testcase>'])
        r = self.compare(xml, suite([case("p")], tests=1))
        b = r["baseline"]
        self.assertEqual((b["records"], b["executed_records"], b["retry_marked_records"]), (7, 5, 1))
        self.assertEqual((b["duplicate_identities"], b["duplicate_records"]), (1, 2))
        self.assertEqual((b["suites_without_tests_count"], r["candidate"]["suites_without_tests_count"]), (1, 0))

    def test_presence_includes_ambiguous_and_record_count_changes(self):
        b = suite([case("keep"), case("gone", "skipped"), case("dup"), case("dup"), case("twice"), case("twice")])
        h = suite([case("keep"), case("fresh"), case("twice")])
        r = self.compare(b, h)
        self.assertEqual(r["presence"]["newly_absent_identities"], 2)
        self.assertEqual(r["presence"]["new_identities"], 1)
        self.assertEqual(r["presence"]["newly_absent_by_baseline_outcome"],
                         {"passed": 2, "failure": 0, "error": 0, "skipped": 1, "unknown": 0})
        self.assertEqual(r["presence"]["record_count_changed_identities"], 1)
        self.assertEqual(r["change_counts"]["baseline_only"], 1)
        self.assertNotIn("delet", json.dumps(r).lower())

    def test_possible_identity_change_is_advisory(self):
        names = ("a", "b", "c")
        for field, old, new in (("classname", "pkg.Old", "pkg.New"), ("file", "old.py", "new.py")):
            with self.subTest(field=field):
                r = self.compare(suite([case(n, **{field: old}) for n in names]),
                                 suite([case(n, **{field: new}) for n in names]), comparable=True)
                [row] = r["possible_identity_changes"]
                self.assertEqual((row["assessment"], row["differs"], row["matching_names"]),
                                 ("possible_identity_change", [field], 3))
                self.assertEqual(r["change_counts"]["baseline_only"], 3)
                self.assertEqual(r["change_counts"]["candidate_only"], 3)
                self.assertEqual(r["scope"]["matched_identities"], 0)
                self.assertEqual(th.gate_result(r, fail_on_regression=True)[0], 2)

    def test_identity_change_with_suite_and_class_and_shared_names(self):
        def report(prefix, classes):
            return "<testsuites>" + "".join(
                f'<testsuite name="{prefix}.{c}">' + "".join(case(n, classname=f"{prefix}.{c}") for n in names)
                + "</testsuite>" for c, names in classes) + "</testsuites>"

        classes = [("A", ("init", "close", "read")), ("B", ("init", "close", "write"))]
        r = self.compare(report("old", classes), report("new", classes))
        self.assertEqual([(x["differs"], x["matching_names"]) for x in r["possible_identity_changes"]],
                         [(["suite", "classname"], 3)] * 2)
        for row in r["possible_identity_changes"]:
            self.assertEqual(row["baseline_scope"]["classname"].split(".")[1],
                             row["candidate_scope"]["classname"].split(".")[1])

    def test_identity_change_not_guessed_when_weak_or_ambiguous(self):
        one = self.compare(suite([case("t", classname="A")]), suite([case("t", classname="B")]))
        self.assertEqual(one["possible_identity_changes"], [])
        two_targets = self.compare(suite([case("x", classname="A"), case("y", classname="A")]),
                                   suite([case(n, classname=c) for c in "BC" for n in "xy"]))
        self.assertEqual(two_targets["possible_identity_changes"], [])
        unrelated = self.compare(suite([case("x"), case("y")]), suite([case("u"), case("v")]))
        self.assertEqual(unrelated["possible_identity_changes"], [])

    def test_identity_change_rows_are_bounded_and_rendered(self):
        b = suite([case(f"{i}-{n}", classname=f"O{i}") for i in range(3) for n in "xy"])
        h = suite([case(f"{i}-{n}", classname=f"N{i}") for i in range(3) for n in "xy"])
        with patch.object(th, "MAX_SHIFT_ROWS", 2):
            r = self.compare(b, h)
        self.assertEqual(len(r["possible_identity_changes"]), 2)
        self.assertEqual(r["possible_identity_changes_omitted"], 1)
        out = self.run_cli(b, h).stdout
        self.assertIn("possible_identity_change (unverified)", out)
        self.assertIn("Newly absent identities: 6; new: 6", out)


if __name__ == "__main__":
    unittest.main()
