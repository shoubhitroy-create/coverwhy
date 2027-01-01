"""The advisory history must not hide a known fractional-time ordering conflict."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


def report(stamp, failing=False):
    when = f' timestamp="{stamp}"' if stamp is not None else ''
    return ('<testsuite name="suite" tests="1"' + when + '><testcase classname="C" name="t">'
            + ('<failure/>' if failing else '') + '</testcase></testsuite>')


class HistoryOrderIntegrity(unittest.TestCase):
    def invoke(self, *reports):
        with tempfile.TemporaryDirectory() as folder:
            paths = []
            for i, xml in enumerate(reports):
                p = Path(folder, f'{i}.xml')
                p.write_text(xml, encoding='utf-8')
                paths.append(str(p))
            proc = subprocess.run([sys.executable, '-B', str(ROOT/'testhealth.py'), 'history', *paths, '--json'],
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

    def test_same_zone_fractional_reverse_order_warns_and_preserves_supplied_rows(self):
        early = report('2026-12-31T01:17:05.093782+05:30')
        late = report('2026-12-31T01:17:05.728309+05:30', True)
        result = self.invoke(late, early)
        self.assertIn('order', [n['code'] for n in result['notes']])
        self.assertIn('direction is uncertain', result['headline'])
        self.assertEqual(result['stopped_failing'][0]['outcomes'], 'FP')  # preserve supplied order, not clock-based pairing
        good = self.invoke(early, late)
        self.assertNotIn('order', [n['code'] for n in good['notes']])
        self.assertEqual(good['started_failing'][0]['outcomes'], 'PF')

    def test_equivalent_timestamp_formats_and_ties_do_not_warn(self):
        for a,b in (('2026-12-31T01:17:05.100000+05:30','2026-12-31T01:17:05.1+0530'),
                    ('2026-12-31T01:17:05.1+05:30','2026-12-30T19:47:05.100000Z'),
                    ('2026-12-31T01:17:05','2026-12-31T01:17:05.000000'),
                    ('2026-12-31T01:17:05Z','2026-12-31T01:17:05+00:00')):
            with self.subTest(a=a,b=b):
                for x,y in ((a,b),(b,a)):
                    result = self.invoke(report(x), report(y, True))
                    self.assertNotIn('order', [n['code'] for n in result['notes']])

    def test_timezone_aware_offsets_compared_as_instants(self):
        early = report('2026-12-31T01:17:05.100001+05:30')
        late = report('2026-12-30T19:47:05.100002Z', True)
        self.assertIn('order', [n['code'] for n in self.invoke(late, early)['notes']])
        self.assertNotIn('order', [n['code'] for n in self.invoke(early, late)['notes']])

    def test_absent_naive_mixed_or_invalid_timestamps_do_not_invent_order(self):
        late = report('2026-12-31T01:17:05.8+05:30', True)
        for stamp in (None, '2026-12-31T01:17:05.1', '2026-02-30T01:17:05.1+05:30',
                      '2026-12-31T01:17:05.1-00:00', '2026-12-31T01:17:05.1+05:99'):
            with self.subTest(stamp=stamp):
                self.assertNotIn('order', [n['code'] for n in self.invoke(late, report(stamp))['notes']])
