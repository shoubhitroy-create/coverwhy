"""Exercise explicit local history comparison through the actual CLI."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


KEY = ('--project', 'demo', '--branch', 'main', '--scope', 'python-linux')
TIMES = tuple(f'2026-01-0{i}T00:00:00Z' for i in range(1, 5))


class HistoryEndpointTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / 'history.db'
        self.cli('init', '--flags')
        self.base = self.write('base.info', 'SF:a.py\nDA:1,1\nDA:2,0\nDA:3,0\nDA:4,0\nLF:4\nLH:1\nend_of_record\n')
        self.head = self.write('head.info', 'SF:a.py\nDA:1,1\nDA:2,0\nLF:2\nLH:1\nend_of_record\n')
        self.go = self.write('go.out', 'mode: set\na.go:2.1,4.1 2 1\n')
        self.passed = self.write('passed.xml', '<testsuite name="unit" tests="2" failures="0"><testcase classname="a" name="one"/><testcase classname="a" name="two"/></testsuite>')
        self.failed = self.write('failed.xml', '<testsuite name="unit" tests="2" failures="1"><testcase classname="a" name="one"/><testcase classname="a" name="two"><failure/></testcase></testsuite>')

    def write(self, name, contents):
        path = self.root / name
        path.write_text(contents, encoding='utf-8')
        return path

    def cli(self, command, *options, success=True):
        result = subprocess.run(
            [sys.executable, '-B', '-m', 'coverwhy_history', command,
             '--db', str(self.db), *map(str, options)],
            capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0 if success else 2,
                         result.stdout + result.stderr)
        return json.loads(result.stdout) if success else result.stderr

    def record(self, run, when, *options, key=KEY):
        return self.cli('record', *key, '--run-id', run, '--commit', 'a' * 40,
                        '--observed-at', when, *options)

    def compare(self, base, head, *options, key=KEY, success=True):
        return self.cli('compare', *key, '--base-run-id', base,
                        '--head-run-id', head, *options, success=success)

    def test_nonadjacent_selection_exposes_count_and_denominator_delta(self):
        self.record('first', TIMES[0], '--coverage', self.base, '--tests', self.passed, '--complete')
        self.record('middle', TIMES[1], '--no-reports')
        self.record('last', TIMES[2], '--coverage', self.head, '--tests', self.failed, '--complete')
        before = self.db.read_bytes()
        ordinary = self.cli('trend', *KEY, '--limit', 1)
        self.assertEqual(ordinary['rows'][0]['deltas']['coverage']['status'], 'no_prior_in_window')
        comparison = self.compare('first', 'last')
        self.assertEqual(comparison['schema'], 'coverwhy-history-endpoint-comparison-v1')
        self.assertEqual(comparison['status'], 'selected_endpoints')
        self.assertEqual(comparison['intervening_record_count'], 1)
        self.assertEqual(comparison['base_observation']['run_id'], 'first')
        self.assertEqual(comparison['head_observation']['run_id'], 'last')
        coverage = comparison['deltas']['coverage']
        self.assertEqual(coverage['percentage_points_display'], '25.000000')
        self.assertEqual(coverage['covered'], 0)
        self.assertEqual(coverage['measured'], -2)
        self.assertTrue(coverage['denominator_shrank'])
        self.assertEqual(comparison['deltas']['tests']['failure'], 1)
        self.assertTrue(any('continuous' in limit for limit in comparison['limits']))
        self.assertEqual(self.db.read_bytes(), before)

    def test_exact_selected_series_and_missing_endpoint(self):
        self.record('first', TIMES[0], '--coverage', self.base, '--complete')
        self.record('last', TIMES[2], '--coverage', self.head, '--complete', '--flag', 'unit')
        missing = self.compare('first', 'last')
        self.assertEqual(missing['status'], 'missing_endpoint')
        self.assertIsNone(missing['head_observation'])
        self.assertIsNone(missing['intervening_record_count'])
        self.assertEqual(missing['deltas']['coverage'], {'status': 'missing_endpoint'})
        self.record('first', TIMES[0], '--coverage', self.base, '--complete', '--flag', 'unit')
        comparison = self.compare('first', 'last', '--flag', 'unit')
        self.assertEqual(comparison['status'], 'selected_endpoints')
        self.assertEqual(comparison['flag'], 'unit')
        self.assertEqual(comparison['intervening_record_count'], 0)
        self.assertEqual(comparison['deltas']['coverage']['coverage_fraction_direction'], 'up')

    def test_unordered_endpoints_not_compared(self):
        self.record('first', TIMES[0], '--coverage', self.base, '--complete')
        self.record('same-time', TIMES[0], '--coverage', self.head, '--complete')
        self.record('later', TIMES[1], '--coverage', self.head, '--complete')
        for base, head, status in (
            ('first', 'same-time', 'ambiguous_time'),
            ('later', 'first', 'reverse_time_order'),
        ):
            with self.subTest(base=base, head=head):
                result = self.compare(base, head)
                self.assertEqual(result['status'], status)
                self.assertEqual(result['deltas']['coverage'], {'status': status})
                self.assertIsNone(result['intervening_record_count'])
        self.assertIn('distinct run IDs', self.compare('first', 'first', success=False))

    def test_observed_formats_and_attestations_are_preserved(self):
        self.record('first', TIMES[0], '--coverage', self.base, '--complete')
        self.record('go', TIMES[1], '--coverage', self.go, '--complete')
        self.record('unattested', TIMES[2], '--coverage', self.head)
        self.record('absent', TIMES[3], '--no-reports')
        for head, status in (
            ('go', 'incompatible_coverage_format'),
            ('unattested', 'completeness_not_attested'),
            ('absent', 'no_comparable_observation'),
        ):
            with self.subTest(head=head):
                result = self.compare('first', head)
                self.assertEqual(result['status'], 'selected_endpoints')
                self.assertEqual(result['deltas']['coverage'], {'status': status})
                self.assertEqual(result['deltas']['tests'], {'status': 'no_comparable_observation'})


if __name__ == '__main__':
    unittest.main()
