"""Independent synthetic PHP-oriented safety controls (not native producer fixtures)."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import cobertura
import testhealth


def class_xml(name, filename, hits):
    return (f'<class name="{name}" filename="{filename}"><lines>'
            + ''.join(f'<line number="{i + 1}" hits="{n}"/>' for i, n in enumerate(hits))
            + '</lines></class>')


def coverage_xml(classes, roots, covered, measured):
    return (f'<coverage lines-covered="{covered}" lines-valid="{measured}" '
            f'line-rate="{covered / measured}"><sources>'
            + ''.join(f'<source>{root}</source>' for root in roots)
            + '</sources><packages>'
            + ''.join(f'<package name="{package}"><classes>{cls}</classes></package>'
                      for package, cls in classes)
            + '</packages></coverage>').encode()


class PHPReportIntegrity(unittest.TestCase):
    def test_same_file_multi_classes_preserve_union(self):
        report = coverage_xml(
            [('Calc.php', class_xml('App::Calc', 'Calc.php', [1, 0])),
             ('Calc.php', class_xml('App::Helper', 'Calc.php', [0, 1]))],
            ['/src'], 2, 2)
        profile = cobertura.parse_cobertura(report)
        self.assertEqual(profile.files, {'Calc.php': (2, 2)})
        self.assertFalse(profile.incomplete)

    def test_multi_root_different_class_names_never_false_green(self):
        candidate = coverage_xml(
            [('one', class_xml('App::Calc', 'Calc.php', [1])),
             ('two', class_xml('Other::Calc', 'Calc.php', [0]))],
            ['/one', '/two'], 1, 2)
        baseline = coverage_xml(
            [('one', class_xml('App::Calc', 'Calc.php', [1, 1]))],
            ['/one'], 2, 2)
        # The root totals show that a union would be false green. Either
        # truthful separate counts or incomplete data must fail a 75% gate.
        with tempfile.TemporaryDirectory() as folder:
            base, head = Path(folder) / 'base.xml', Path(folder) / 'head.xml'
            base.write_bytes(baseline)
            head.write_bytes(candidate)
            run = subprocess.run(
                [sys.executable, '-B', str(Path(__file__).parent / 'coverwhy.py'),
                 str(base), str(head), '--format', 'cobertura', '--min-coverage', '75'],
                capture_output=True, text=True, check=False)
            self.assertNotEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_multi_root_consistent_multiclass_still_valid(self):
        report = coverage_xml(
            [('one', class_xml('App::Calc', 'Calc.php', [1, 0])),
             ('one', class_xml('App::Helper', 'Calc.php', [0, 1]))],
            ['/one', '/two'], 2, 2)
        profile = cobertura.parse_cobertura(report)
        self.assertEqual(profile.files, {'Calc.php': (2, 2)})
        self.assertFalse(profile.incomplete)

    def test_multi_root_disjoint_files_still_valid(self):
        report = coverage_xml(
            [('one', class_xml('App::Calc', 'one/Calc.php', [1])),
             ('two', class_xml('Other::Calc', 'two/Calc.php', [0]))],
            ['/one', '/two'], 1, 2)
        profile = cobertura.parse_cobertura(report)
        self.assertEqual(profile.files, {'one/Calc.php': (1, 1), 'two/Calc.php': (0, 1)})
        self.assertFalse(profile.incomplete)

    def test_multi_root_rate_only_and_bad_explicit_summary_are_incomplete(self):
        report = coverage_xml(
            [('one', class_xml('App::Calc', 'Calc.php', [1])),
             ('two', class_xml('Other::Calc', 'Calc.php', [0]))],
            ['/one', '/two'], 1, 2)
        for explicit in (report.replace(b'lines-covered="1" lines-valid="2" ', b''),
                         report.replace(b'lines-valid="2"', b'lines-valid="invalid"')):
            with self.subTest(explicit=explicit), tempfile.TemporaryDirectory() as folder:
                self.assertTrue(cobertura.parse_cobertura(explicit).incomplete)
                head = Path(folder) / 'head.xml'
                head.write_bytes(explicit)
                run = subprocess.run(
                    [sys.executable, '-B', str(Path(__file__).parent / 'coverwhy.py'),
                     str(head), str(head), '--format', 'cobertura', '--min-coverage', '75'],
                    capture_output=True, text=True, check=False)
                self.assertNotEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_anonymous_nested_suite_not_a_false_identity_match(self):
        def doc(outcome):
            return ('<testsuites><testsuite name="outer"><testsuite>'
                    '<testcase classname="CalcTest" file="tests/CalcTest.php" '
                    'name="testAdd with data set #0">' + outcome +
                    '</testcase></testsuite></testsuite></testsuites>')
        with tempfile.TemporaryDirectory() as folder:
            base, head = Path(folder) / 'base.xml', Path(folder) / 'head.xml'
            base.write_text(doc(''), encoding='utf-8')
            head.write_text(doc('<failure/>'), encoding='utf-8')
            reports = [testhealth.read_report(path) for path in (base, head)]
            result = testhealth.compare_reports(*reports, comparable=True)
            self.assertEqual(result['scope']['matched_identities'], 0)
            self.assertEqual(result['change_counts']['ambiguous_identity'], 1)
            self.assertNotEqual(testhealth.gate_result(result, fail_on_regression=True)[0], 0)
            # Advisory and gate paths independently implement matching.
            import coverwhy_triage
            advisory = coverwhy_triage.compare_runs(
                coverwhy_triage.read_run(base), coverwhy_triage.read_run(head))
            self.assertEqual(advisory['matched'], 0)
            self.assertEqual(advisory['counts']['ambiguous'], 1)
            self.assertNotEqual(advisory['status'], 'same')

    def test_junit_conflicting_outcomes_rejected(self):
        doc = ('<testsuites><testsuite name="CalcTest" tests="1">'
               '<testcase name="testAdd with data set #0" classname="CalcTest">'
               '<failure/><skipped/></testcase></testsuite></testsuites>')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'result.xml'
            path.write_text(doc, encoding='utf-8')
            for strict in (True, False):
                with self.subTest(strict=strict), self.assertRaises(testhealth.ReportError):
                    testhealth.read_report(path, strict_totals=strict)

    def test_junit_dtd_rejected(self):
        doc = ('<!DOCTYPE testsuite [<!ENTITY sample "content">]>'
               '<testsuite name="CalcTest"><testcase name="&sample;" classname="CalcTest"/>'
               '</testsuite>')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'result.xml'
            path.write_text(doc, encoding='utf-8')
            with self.assertRaises(testhealth.ReportError):
                testhealth.read_report(path)

    def test_cobertura_internal_subset_rejected(self):
        doc = (b'<!DOCTYPE coverage [<!ENTITY sample "Calc.php">]>'
               b'<coverage><packages><package><classes><class filename="&sample;">'
               b'<lines><line number="1" hits="1"/></lines></class></classes>'
               b'</package></packages></coverage>')
        with self.assertRaises(ValueError):
            cobertura.parse_cobertura(doc)

if __name__ == '__main__':
    unittest.main()
