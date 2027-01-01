"""Ordinary local grouped JUnit detail rendering controls."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import coverwhy_test_analytics as analytics

ROOT = Path(__file__).resolve().parent
FIX = ROOT / 'tests/fixtures/junit'


class GroupDetailsCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='cw-group-details.')
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.manifest = root / 'runs.json'
        self.groups = []
        for n, when in enumerate(('base', 'head'), 1):
            group = {}
            for name in ('pytest', 'node'):
                report = root / f'{n}-{name}.xml'
                shutil.copyfile(FIX / f'{name}.{when}.junit', report)
                group[name] = report
            self.groups.append(group)
        self.args = ['--same-scope', '--group-manifest', str(self.manifest)]

    def write(self, groups):
        self.manifest.write_text(json.dumps({'expected_shards': ['pytest', 'node'], 'runs':
                                            [{name: str(p) for name, p in g.items()} for g in groups]}))

    def run_cli(self, *args):
        return subprocess.run([sys.executable, '-B', '-m', 'coverwhy_test_analytics', *args],
                              cwd=ROOT, env={**os.environ, 'PYTHONPATH': str(ROOT),
                              'PYTHONDONTWRITEBYTECODE': '1'}, capture_output=True, timeout=30)

    def test_detail_names_missing_shard_while_default_stays_unchanged(self):
        self.write([self.groups[0], {'pytest': self.groups[1]['pytest']}])
        default = self.run_cli(*self.args)
        detail = self.run_cli(*self.args, '--show-shards')
        self.assertEqual((default.returncode, detail.returncode), (0, 0))
        self.assertIn(b'Run 2: partial (missing_shard)', default.stdout)
        self.assertNotIn(b'Run 2 shard', default.stdout)
        self.assertIn(b'Run 2 shard "node": missing', detail.stdout)
        self.assertIn(b'Run 2 shard "pytest": observed', detail.stdout)
        self.assertIn(b'A partial group supplies no trend samples', detail.stdout)
        model = json.loads(self.run_cli(*self.args, '--json').stdout)
        # Human-readable stdout uses the platform's native line endings.
        self.assertEqual(default.stdout.decode().replace('\r\n', '\n'), analytics.render(model)+'\n')
        self.assertEqual(detail.stdout.decode().replace('\r\n', '\n'),
                         analytics.render(model, show_shards=True)+'\n')

    def test_detail_reports_duplicate_and_unavailable_as_report_states(self):
        self.write([self.groups[0], {'pytest': self.groups[0]['pytest'],
                                    'node': self.manifest.parent/'not-collected.xml'}])
        detail = self.run_cli(*self.args, '--show-shards')
        self.assertEqual(detail.returncode, 0, detail.stderr)
        self.assertIn(b'Run 2 shard "pytest": duplicate', detail.stdout)
        self.assertIn(b'Run 2 shard "node": unavailable', detail.stdout)

    def test_details_are_grouped_text_only(self):
        self.write(self.groups)
        for args in ([*self.args, '--json', '--show-shards'],
                     ['--same-scope', '--show-shards', str(self.groups[0]['pytest']),
                      str(self.groups[1]['pytest'])]):
            result = self.run_cli(*args)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(result.stdout)


if __name__ == '__main__':
    unittest.main()
