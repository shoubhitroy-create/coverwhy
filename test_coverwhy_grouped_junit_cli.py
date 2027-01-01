"""Ordinary source CLI replay of explicit saved native JUnit groups."""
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


class GroupManifestCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='cw-group-manifest.')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.manifest = self.root / 'runs.json'
        self.groups = []
        for n, when in enumerate(('base', 'head'), 1):
            group = {}
            for name in ('pytest', 'node'):
                rel = f'{n}-{name}.xml'
                shutil.copyfile(FIX / f'{name}.{when}.junit', self.root / rel)
                group[name] = rel
            self.groups.append(group)

    def write(self, groups):
        self.manifest.write_text(json.dumps({'expected_shards': ['pytest', 'node'], 'runs': groups}))

    def run_cli(self, *args):
        return subprocess.run([sys.executable, '-B', '-m', 'coverwhy_test_analytics', *args],
                              cwd=ROOT, env={**os.environ, 'PYTHONPATH': str(ROOT),
                              'PYTHONDONTWRITEBYTECODE': '1'}, capture_output=True, timeout=30)

    def test_manifest_relative_paths_matches_grouped_api_json_and_text(self):
        self.write(self.groups)
        expected = analytics.analyze_shards([{n: self.root / p for n, p in g.items()} for g in self.groups],
                                            expected_shards=['pytest', 'node'], same_scope=True, limit=2)
        args = ['--same-scope', '--group-manifest', str(self.manifest), '--limit', '2']
        p = self.run_cli(*args, '--json')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout), expected)
        # Human-readable stdout uses the platform's native line endings.
        self.assertEqual(self.run_cli(*args).stdout.decode().replace('\r\n', '\n'),
                         analytics.render(expected)+'\n')

    def test_missing_report_and_empty_group_are_not_pass_samples(self):
        self.write([self.groups[0], {'pytest': self.groups[1]['pytest']}, {}])
        p = self.run_cli('--same-scope', '--group-manifest', str(self.manifest), '--json')
        self.assertEqual(p.returncode, 0, p.stderr)
        result = json.loads(p.stdout)
        self.assertEqual([r['state'] for r in result['runs']], ['observed', 'partial', 'partial'])
        self.assertEqual(result['run_counts']['observed'], 1)
        self.assertEqual(result['runs'][1]['shards']['node'], {'state': 'missing'})
        self.assertTrue(all(r['states_in_supplied_run_order'][1:] == ['partial', 'partial']
                            for r in result['tests']))

    def test_no_complete_group_returns_two_with_explicit_advisory(self):
        self.write([{'pytest': self.groups[0]['pytest']}, {}])
        p = self.run_cli('--same-scope', '--group-manifest', str(self.manifest), '--json')
        self.assertEqual(p.returncode, 2)
        result = json.loads(p.stdout)
        self.assertEqual(result['run_counts']['observed'], 0)
        self.assertEqual(result['run_counts']['partial'], 2)
        self.assertTrue(result['advisory_only'])

    def test_invalid_manifest_shape_or_mixed_mode_is_an_argument_error(self):
        self.manifest.write_text(json.dumps({'expected_shards': ['pytest']}))
        args = ['--same-scope', '--group-manifest', str(self.manifest)]
        for suffix in ([], [self.groups[0]['pytest']]):
            p = self.run_cli(*args, *suffix)
            self.assertEqual(p.returncode, 2)
            self.assertFalse(p.stdout)
        self.write(self.groups)
        p = self.run_cli('--group-manifest', str(self.manifest))
        self.assertEqual(p.returncode, 2)
        self.assertFalse(p.stdout)


if __name__ == '__main__':
    unittest.main()
