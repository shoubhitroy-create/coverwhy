"""Ordinary native policy report explanations and pinned baseline receipt."""
import hashlib
import json
import shutil
import sys
import unittest

import test_policy_required_shard_native as fixtures


class NativeReporting(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.NativeRequiredShards()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.root = self.fixture.root

    def test_ignored_native_json_and_lcov_explain_scope(self):
        for fmt in ('coverage-py', 'lcov'):
            with self.subTest(fmt=fmt):
                self.fixture.python_reports(fmt)
                cfg = self.fixture.config(fmt)
                self.fixture.check(cfg, 0)
                shutil.copyfile(self.root/'ignored.out', self.root/'two.out')
                got = self.fixture.check(cfg, 1)
                reason = next(p['reason'] for p in got['problems'] if 'two.out:' in p['reason'])
                self.assertIn('all 1 reported source path(s) matched ignore', reason)
                self.assertIn('check shard selection or ignore configuration', reason)
                self.assertEqual(got['verdict'], 'inconclusive')
                shutil.copyfile(self.root/'zero-hit.out', self.root/'two.out')
                got = self.fixture.check(cfg, 1)
                self.assertEqual(got['verdict'], 'fail')
                self.assertFalse(got['problems'])

    def test_native_zero_measured_file_explains_export_scope(self):
        self.fixture.python_reports()
        self.fixture.run_tool([sys.executable, '-m', 'coverage', 'json',
                               '--include=src/__init__.py', '-o', 'two.out'])
        raw = json.loads((self.root/'two.out').read_text())['files']['src/__init__.py']
        self.assertEqual(raw['summary']['num_statements'], 0)
        got = self.fixture.check(self.fixture.config(), 1)
        reason = next(p['reason'] for p in got['problems'] if 'two.out:' in p['reason'])
        self.assertIn('check exporter scope', reason)
        self.assertNotIn('matched ignore', reason)
        self.assertEqual(got['verdict'], 'inconclusive')

    def test_native_pin_receipt_is_opt_in_and_describes_byte_identity(self):
        self.fixture.python_reports()
        cfg = self.fixture.config()
        self.fixture.check(cfg, 0, '--save-snapshot', 'base.json')
        pin = hashlib.sha256((self.root/'base.json').read_bytes()).hexdigest()
        unpinned = self.fixture.check(cfg, 0, '--baseline', 'base.json')
        self.assertNotIn('baseline_snapshot_sha256', unpinned)
        pinned = self.fixture.check(cfg, 0, '--baseline', 'base.json', '--expect-baseline-sha256', pin)
        self.assertEqual(pinned.pop('baseline_snapshot_sha256'), pin)
        self.assertEqual(pinned, unpinned)
        cmd = [sys.executable, '-B', '-m', 'coverwhy_policy', '--config', 'coverwhy.json',
               '--baseline', 'base.json', '--expect-baseline-sha256', pin]
        text = self.fixture.run_tool(cmd).stdout
        self.assertIn('Baseline snapshot SHA-256 matched (byte identity only): ' + pin, text)
        self.fixture.write('base-pretty.json', json.dumps(json.loads((self.root/'base.json').read_text()),indent=2))
        rejected = self.fixture.check(cfg, 2, '--baseline', 'base-pretty.json','--expect-baseline-sha256',pin)
        self.assertIn('use the independently recorded baseline snapshot', rejected)
        self.assertNotIn('matched (byte identity only)', rejected)
        # A gate can fail independently of successful baseline byte verification.
        shutil.copyfile(self.root/'zero-hit.out', self.root/'two.out')
        failed = self.fixture.check(cfg, 1, '--baseline', 'base.json', '--expect-baseline-sha256', pin)
        self.assertEqual(failed['verdict'], 'fail')
        self.assertEqual(failed['baseline_snapshot_sha256'], pin)
