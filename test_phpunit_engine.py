"""Regression checks for PHP producer-shaped evidence and root alias ambiguity."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import cobertura
import testhealth


class PhpUnitEngine(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def report(self, filename, *, class_attr=True, inner='Tests\\CalcTest',
               duplicate=False, outcome=''):
        attrs = 'class="Tests\\CalcTest" assertions="2"' if class_attr else ''
        case = f'<testcase name="testCalc with data set &quot;one&quot;" {attrs} classname="Tests.CalcTest" file="/src/tests/CalcTest.php">{outcome}</testcase>'
        records = case * (2 if duplicate else 1)
        path = self.root / filename
        path.write_text(f'<testsuites><testsuite name=""><testsuite name="{inner}">{records}</testsuite></testsuite></testsuites>')
        return path

    def test_phpunit_wrapper_matches_not_removes(self):
        old = self.report('old.xml')
        new = self.report('new.xml', outcome='<failure/>')
        before, after = map(testhealth.read_report, (old, new))
        self.assertEqual(before.cases[0].identity[0][0], ('testsuite', '', ''))
        self.assertTrue(before.cases[0].identifiable)
        result = testhealth.compare_reports(before, after, comparable=True)
        self.assertEqual(result['change_counts']['regression'], 1)
        self.assertEqual(testhealth.gate_result(result, fail_on_regression=True)[0], 1)
        for args in (['--comparable', '--fail-on-regression'], ['--json']):
            proc = subprocess.run([sys.executable, '-B', '-m', 'testhealth', str(old), str(new), *args],
                                  capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0 if '--json' in args else 1)
        self.assertEqual(json.loads(proc.stdout)['change_counts']['regression'], 1)

    def test_generic_blank_nested_mismatch_and_duplicates_remain_ambiguous(self):
        for opts in ({'class_attr': False}, {'inner': 'different'}, {'duplicate': True}):
            with self.subTest(opts=opts):
                path = self.report('case.xml', **opts)
                parsed = testhealth.read_report(path)
                result = testhealth.compare_reports(parsed, parsed, comparable=True)
                self.assertEqual(result['change_counts']['ambiguous_identity'], 1)
                self.assertEqual(testhealth.gate_result(result, fail_on_regression=True)[0], 2)

    def test_cobertura_different_class_names_do_not_hide_lost_scope(self):
        report = b"""<coverage lines-covered="1" lines-valid="2" line-rate="0.5">
<sources><source>/one</source><source>/two</source></sources><packages>
<package name="App"><classes><class name="App::Calc" filename="Calc.php"><lines><line number="1" hits="1"/></lines></class></classes></package>
<package name="Other"><classes><class name="Other::Calc" filename="Calc.php"><lines><line number="1" hits="0"/></lines></class></classes></package>
</packages></coverage>"""
        profile = cobertura.parse_cobertura(report)
        self.assertEqual(profile.files['Calc.php'], (1, 1))
        self.assertEqual(profile.incomplete[0][0], 'Calc.php')
        self.assertIn('totals disagree', profile.incomplete[0][1])
        same_file = cobertura.parse_cobertura(report.replace(b'lines-valid="2" line-rate="0.5"', b'lines-valid="1" line-rate="1"'))
        self.assertFalse(same_file.incomplete)
        for attrs in (b'lines-covered="0" lines-valid="1"',
                      b'line-rate="0.5"', b'lines-covered="1" lines-valid="bad"',
                      b'lines-covered="1" line-rate="0.5"'):
            with self.subTest(attrs=attrs):
                candidate = report.replace(b'lines-covered="1" lines-valid="2" line-rate="0.5"', attrs)
                self.assertTrue(cobertura.parse_cobertura(candidate).incomplete)
                base, head = self.root / "base.xml", self.root / "head.xml"
                base.write_bytes(report.replace(b'lines-valid="2" line-rate="0.5"',
                                                b'lines-valid="1" line-rate="1"'))
                head.write_bytes(candidate)
                proc = subprocess.run(
                    [sys.executable, "-B", "-m", "coverwhy", str(base), str(head),
                     "--format", "cobertura", "--min-coverage", "75"],
                    capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        missing = report.replace(b'lines-covered="1" lines-valid="2" line-rate="0.5"', b'')
        self.assertFalse(cobertura.parse_cobertura(missing).incomplete)
