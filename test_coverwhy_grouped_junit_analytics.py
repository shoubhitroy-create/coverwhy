"""Ordinary local native pytest shard grouping for ordered advisory analytics."""
from __future__ import annotations

import hashlib
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

import coverwhy_test_analytics as analytics


@unittest.skipUnless(importlib.util.find_spec('pytest') is not None, 'native pytest producer required')
class NativeGroupedAnalytics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix='cw-native-junit-shards.')
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        outputs = root / 'reports'
        outputs.mkdir()
        (root / 'test_left.py').write_text(
            'import os\n\ndef test_same_name():\n    assert os.environ["CW_LOCAL_SAMPLE"] != "failure"\n')
        (root / 'test_right.py').write_text('def test_same_name():\n    assert True\n')
        cls.groups = []
        all_digests = set()

        def produce(shard, slot, outcome):
            path = outputs / f'{slot}-{shard}.xml'
            env = {**os.environ, 'CW_LOCAL_SAMPLE': outcome,
                   'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1', 'PYTHONDONTWRITEBYTECODE': '1'}
            result = subprocess.run(
                [sys.executable, '-B', '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                 '-o', 'junit_suite_name=unit', f'test_{shard}.py', '--junitxml', str(path)],
                cwd=root, env=env, capture_output=True, timeout=30)
            expected = int(outcome == 'failure' and shard == 'left')
            if result.returncode != expected:
                raise AssertionError((result.returncode, expected, result.stdout, result.stderr))
            tree = ET.parse(path)
            cases = tree.findall('.//testcase')
            assert len(cases) == 1 and cases[0].attrib['name'] == 'test_same_name'
            assert (cases[0].find('failure') is not None) == bool(expected)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            assert digest not in all_digests, 'native fixture reports unexpectedly byte-identical'
            all_digests.add(digest)
            return path

        for run, outcome in enumerate(('passed', 'failure', 'passed'), 1):
            group = {name: produce(name, run, outcome if name == 'left' else 'passed')
                     for name in ('left', 'right')}
            cls.groups.append(group)
        # A second ordinary execution of the same exact testcase on another
        # shard is deliberately not a new longitudinal identity.
        cls.overlap_report = produce('left', 'extra', 'passed')

    def analyze(self, groups):
        return analytics.analyze_shards(groups, expected_shards=['right', 'left'], same_scope=True)

    def test_native_disjoint_same_test_name_ordered_trends(self):
        result = self.analyze(self.groups)
        self.assertEqual(result, self.analyze([dict(reversed(list(g.items()))) for g in self.groups]))
        self.assertEqual(result['schema'], analytics.SHARD_SCHEMA)
        self.assertEqual(result['expected_shards'], ['left', 'right'])
        self.assertEqual(result['run_counts']['observed'], 3)
        self.assertEqual(result['summary']['test_identities'], 2)
        self.assertEqual(result['summary']['alternation_candidates'], 1)
        self.assertEqual([sum(s['recorded']['records'] for s in run['shards'].values())
                          for run in result['runs']], [2, 2, 2])
        rows = {row['display_identity']['classname']: row for row in result['tests']}
        self.assertEqual(set(rows), {'test_left', 'test_right'})
        self.assertEqual(rows['test_left']['states_in_supplied_run_order'], ['passed', 'failure', 'passed'])
        self.assertEqual(rows['test_right']['states_in_supplied_run_order'], ['passed'] * 3)
        self.assertFalse(result['scope_verified'])
        self.assertFalse(result['independent_executions_verified'])
        self.assertTrue(result['advisory_only'])
        self.assertIn('Parallel shards per run: 2', analytics.render(result))

    def test_missing_shard_withholds_entire_group_and_breaks_trend(self):
        groups = [dict(g) for g in self.groups]
        del groups[1]['right']
        result = self.analyze(groups)
        self.assertEqual(result['runs'][1]['shards']['right'], {'state': 'missing'})
        self.assertIn('missing_shard', result['runs'][1]['issues'])
        self.assertEqual(result['run_counts']['partial'], 1)
        self.assertEqual(result['summary']['alternation_candidates'], 0)
        for row in result['tests']:
            self.assertEqual(row['states_in_supplied_run_order'], ['passed', 'partial', 'passed'])
            self.assertEqual(row['known_pass_or_adverse_observations'], 2)

    def test_overlapping_native_exact_identity_is_not_a_retry_or_parallel_sample(self):
        groups = [dict(g) for g in self.groups]
        groups[1]['right'] = self.overlap_report
        result = self.analyze(groups)
        self.assertIn('overlapping_shard_identities', result['runs'][1]['issues'])
        self.assertEqual(result['runs'][1]['state'], 'partial')
        self.assertEqual(result['summary']['alternation_candidates'], 0)
        self.assertTrue(all(row['states_in_supplied_run_order'][1] == 'partial' for row in result['tests']))

    def test_copied_native_shard_is_not_new_evidence(self):
        groups = [dict(g) for g in self.groups]
        groups[1]['right'] = groups[0]['right']
        result = self.analyze(groups)
        self.assertEqual(result['runs'][1]['shards']['right']['state'], 'duplicate')
        self.assertEqual(result['runs'][1]['state'], 'partial')
        self.assertEqual(result['summary']['alternation_candidates'], 0)


class GroupedInventoryTests(unittest.TestCase):
    def test_explicit_expected_shards_and_shared_slot_bound(self):
        groups = [{'one': Path('one.xml'), 'two': Path('two.xml')}]*2
        for expected in ([], ['one'], ['one', 'one'], ['one', 'two']*9):
            with self.subTest(expected=expected), self.assertRaises(ValueError):
                analytics.analyze_shards(groups, expected_shards=expected, same_scope=True)
        with self.assertRaises(ValueError):
            analytics.analyze_shards(groups, expected_shards=['one', 'two'])
