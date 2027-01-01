"""Regressions for bounded advisory identity and evidence direction."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


def report(*cases, suite='suite', package='', stamp=''):
    attributes = (f' timestamp="{stamp}"' if stamp else '')
    return (f'<testsuite name="{suite}" package="{package}" tests="{len(cases)}"{attributes}>'
            + ''.join(cases) + '</testsuite>')


def case(name='subject', outcome='', classname='C', file=''):
    return (f'<testcase name="{name}" classname="{classname}" file="{file}">'
            + outcome + '</testcase>')


class AdvisoryIdentity(unittest.TestCase):
    def invoke(self, command, *reports):
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for i, xml in enumerate(reports):
                path = Path(folder, f'{i}.xml')
                path.write_text(xml, encoding='utf-8')
                paths.append(str(path))
            proc = subprocess.run([sys.executable, '-B', str(ROOT / 'testhealth.py'),
                                   command, *paths, '--json'], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

    def assert_uncertain_pair(self, left, right, note_code):
        result = self.invoke('compare', left, right)
        self.assertEqual(result['status'], 'caution')
        self.assertEqual(result['counts']['fixed'], 0)
        self.assertEqual(result['counts']['newly_failing'], 0)
        self.assertGreater(result['counts']['ambiguous'], 0)
        self.assertIn(note_code, [row['code'] for row in result['integrity']])
        trend = self.invoke('history', left, right)
        self.assertEqual(trend['started_failing'], [])
        self.assertEqual(trend['stopped_failing'], [])
        self.assertGreater(trend['ambiguous_tests'], 0)
        self.assertEqual(trend['observed_failure_frequency'], [])

    def test_long_suite_prefix_collision_does_not_pair(self):
        prefix = 'X' * 2048
        for b in (prefix + 'B', prefix):
            with self.subTest(candidate_length=len(b)):
                self.assert_uncertain_pair(report(case(outcome='<failure/>'), suite=prefix+'A'),
                                           report(case(), suite=b), 'long_name')

    def test_long_ancestor_package_marks_descendants_incomplete(self):
        prefix = 'P' * 2048
        for wrapper in ('', '<extra>'):
            with self.subTest(wrapper=wrapper):
                close = '</extra>' if wrapper else ''
                a = f'<testsuite name="outer" package="{prefix}A">{wrapper}' + report(case(outcome='<failure/>')) + close + '</testsuite>'
                b = f'<testsuite name="outer" package="{prefix}B">{wrapper}' + report(case()) + close + '</testsuite>'
                self.assert_uncertain_pair(a, b, 'long_name')

    def test_escaped_control_vs_literal_backslash_never_pairs(self):
        for field in ('name', 'classname', 'file', 'suite', 'package'):
            for physical, literal in (('part&#10;end', r'part\nend'), ('part&#9;end', r'part\tend')):
                with self.subTest(field=field, value=physical):
                    def make(value, outcome, field=field):
                        if field in ('suite', 'package'):
                            return report(case(outcome=outcome), **{field: value})
                        return report(case(outcome=outcome, **{field: value}))
                    self.assert_uncertain_pair(make(physical, '<failure/>'), make(literal, ''), 'escaped_name')

    def test_unmodified_exact_length_and_literal_backslash_remain_comparable(self):
        for suite, name in (('X'*2048, 'subject'), ('suite', r'case\nname')):
            with self.subTest(suite_length=len(suite)):
                result = self.invoke('compare', report(case(name, '<failure/>'), suite=suite),
                                     report(case(name), suite=suite))
                self.assertEqual(result['status'], 'better')
                self.assertEqual(result['counts']['fixed'], 1)
                self.assertEqual(result['counts']['ambiguous'], 0)
                self.assertFalse(any(n['code'] in ('long_name', 'escaped_name') for n in result['integrity']))

    def test_case_name_truncation_remains_ambiguous(self):
        self.assert_uncertain_pair(report(case('C'*2048+'A', '<failure/>')),
                                   report(case('C'*2048+'B')), 'long_name')

    def test_newly_listed_unknown_outcome_withholds_better_verdict(self):
        base = report(case('anchor'), case('old', '<failure/>'))
        head = report(case('anchor'), case('old'), case('retry', '<flakyFailure/>'))
        result = self.invoke('compare', base, head)
        self.assertEqual(result['after']['unknown'], 1)
        self.assertEqual(result['counts']['fixed'], 1)  # real matched recovery remains visible
        self.assertEqual(result['counts']['added'], 1)
        self.assertEqual(result['status'], 'caution')
        self.assertIn('unknown outcome', result['headline'])
        self.assertTrue(any('unknown outcome' in step for step in result['next_steps']))
        only_new = self.invoke('compare', report(case('anchor')), report(case('anchor'), case('retry', '<flakyFailure/>')))
        self.assertEqual(only_new['status'], 'caution')
        self.assertIn('unknown outcome', only_new['headline'])
        control = self.invoke('compare', base, report(case('anchor'), case('old'), case('new')))
        self.assertEqual(control['status'], 'better')
        self.assertEqual(control['after']['unknown'], 0)
