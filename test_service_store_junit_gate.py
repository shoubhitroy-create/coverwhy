"""Actual SQL, CLI and loopback parity for unresolved supplied JUnit evidence."""
import sqlite3
import subprocess
import sys
import unittest
from urllib.parse import urlencode
from unittest import mock

import coverwhy_service_contract as contract
import coverwhy_service_http as service
import test_service_cli as cli
from test_service_http import HttpCase
from test_service_store import StoreCase, evidence, policy, scope


def counts(state='observed', passed=0, failed=0, error=0, skipped=0, unknown=0):
    return {'state': state, 'records': passed + failed + error + skipped + unknown,
            'passed': passed, 'failed': failed, 'error': error, 'skipped': skipped, 'unknown': unknown}


class GateFilters(StoreCase):
    def test_supplied_test_uncertainty_never_passes_a_strict_current_gate(self):
        incomplete = counts('incomplete', passed=2)
        unresolved = counts(passed=1, unknown=1)
        partial = [scope(state='incomplete')]
        cases = [
            ('missing', {}, 'passed'),
            ('explicit-zero', {'tests': counts()}, 'passed'),
            ('healthy', {'tests': counts(passed=2, skipped=1)}, 'passed'),
            ('incomplete', {'tests': incomplete}, 'tests_incomplete'),
            ('unresolved', {'tests': unresolved}, 'tests_incomplete'),
            ('native-failure', {'tests': incomplete, 'native': 'failed'}, 'native_failed'),
            ('known-failure', {'tests': counts('incomplete', failed=1)}, 'tests_contradict_native'),
            ('advisory', {'tests': incomplete, 'rules': policy(mode='advisory')}, 'advisory_only'),
            ('policy-failed', {'tests': unresolved, 'rules': policy('fail')}, 'policy_failed'),
            ('policy-inconclusive', {'tests': unresolved, 'rules': policy('inconclusive')}, 'policy_inconclusive'),
            ('partial', {'tests': incomplete, 'shards': ('partial', 2, 1), 'scopes': partial}, 'policy_inconclusive'),
            ('not-applicable', {'tests': incomplete, 'rules': policy(passes=0)}, 'no_applicable_gate'),
            ('unknown-shards', {'tests': counts(passed=1), 'shards': ('unknown', None, 0)}, 'passed'),
        ]
        items = [evidence(name, minute, **options) for minute, (name, options, _) in enumerate(cases)]
        self.put(*items)
        before = self.db.read_bytes()
        expected = {name: gate for name, _, gate in cases}
        self.assertEqual({row['run_id']: row['gate'] for row in self.ask('runs', 'demo')['items']}, expected)
        for gate in contract.GATES:
            ids = [name for name, _, value in reversed(cases) if value == gate]
            self.assertEqual(self.ids('runs', 'demo', gate=gate), ids)
            if ids:
                self.assertEqual([row['run_id'] for row in self.pages('runs', 'demo', gate=gate, limit=1)], ids)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.sql('PRAGMA user_version'), [[(2,)]])

    def test_corrupt_otherwise_passed_junit_filter_is_a_fixed_store_error(self):
        self.put(evidence(tests=counts(passed=1)))
        self.sql("UPDATE runs SET policy_passes=2")
        original = self.db.read_bytes()
        # The candidate would otherwise vanish when filtering for tests_incomplete.
        self.refuses('verification', self.ask, 'runs', 'demo', gate='tests_incomplete')
        self.assertEqual(self.db.read_bytes(), original)

    def test_filter_avoids_parsing_envelopes_when_base_gate_not_ambiguous(self):
        self.put(evidence('red', native='failed', tests=counts('incomplete', unknown=1)),
                 evidence('no-junit'), evidence('green', tests=counts(passed=1)))
        with mock.patch.object(contract, 'parse_evidence', wraps=contract.parse_evidence) as parse:
            self.assertEqual(self.ids('runs', 'demo', gate='tests_incomplete'), [])
            # Only one otherwise-passed record has supplied JUnit; not the failed/absent records.
            self.assertEqual(parse.call_count, 1)


class JUnitArtifactHttpTests(HttpCase):
    def policy_args(self):
        (self.root / 'src').mkdir()
        self.put('src/app.py', b'def f(x):\n    return x\n')
        self.put('unit.info', b'TN:\nSF:src/app.py\nDA:1,1\nDA:2,1\nLF:2\nLH:2\nend_of_record\n')
        self.put('coverwhy.json', {'schema_version': 1, 'project': {'min': '80'},
                                 'flags': {'unit': {'format': 'lcov', 'reports': ['unit.info']}}})
        result = subprocess.run([sys.executable, '-m', 'coverwhy_policy', '--json', '--commit', cli.A],
                                cwd=self.root, env=cli.environment(), capture_output=True, timeout=60)
        self.assertEqual((result.returncode, result.stderr), (0, b''))
        self.put('policy.json', result.stdout)
        return ('--policy-report', 'policy.json', '--policy-exit', '0', '--policy-mode', 'strict')

    def test_real_build_ingest_filter_and_http_agree_on_supplied_junit(self):
        policy_args = self.policy_args()
        self.store()
        cases = (
            ('absent', None, 'passed'),
            ('explicit-zero', b'<testsuite tests="0"/>', 'passed'),
            ('healthy', b'<testsuite tests="1"><testcase classname="c" name="a"/></testsuite>', 'passed'),
            ('incomplete', b'<testsuite tests="3" failures="1"><testcase classname="c" name="a"/></testsuite>',
             'tests_incomplete'),
            ('unknown', b'<testsuite tests="1"><testcase classname="c" name="a" status="unknown"/></testsuite>',
             'tests_incomplete'),
            ('known-failure', b'<testsuite tests="1"><testcase classname="c" name="a"><failure/></testcase></testsuite>',
             'tests_contradict_native'),
        )
        for day, (name, junit, gate) in enumerate(cases, 1):
            args = (*policy_args, '--project', 'shop', '--repository', 'org/web', '--branch', 'main', '--commit', cli.A,
                    '--run-id', name, '--observed-at', f'2026-01-{day:02d}T00:00:00Z', '--native-status', 'passed',
                    '--native-exit', '0', '--shards-expected', '1', '--shards-received', '1')
            path = self.put(f'{name}.xml', junit) if junit is not None else None
            if path is not None:
                args = (*args, '--junit', path)
            receipt = self.ok('build', *args, '--out', f'{name}.json')
            self.assertEqual(receipt['gate'], gate, name)
            row = self.ok('ingest', '--db', self.db, self.root / f'{name}.json')['items'][0]
            self.assertEqual(row['gate'], gate, name)
            required = cli.run('query', 'run', '--db', self.db, '--project', 'shop', '--repository', 'org/web',
                               '--run-id', name, '--require-gate')
            self.assertEqual(required.returncode, int(gate != 'passed'))
            self.assertEqual(required.stderr, (f'Required gate is not passed: {gate}\n'.encode()
                                               if gate != 'passed' else b''))
        self.assertIs(service.GATES, contract.GATES)
        _, port = self.serve()
        for gate in ('passed', 'tests_incomplete', 'tests_contradict_native'):
            params = {'project': 'shop', 'gate': gate, 'limit': '1'}
            seen = []
            while True:
                path = '/v1/runs?' + urlencode(params)
                status, _, body = self.request(port, path)
                matches = self.query('runs', *[part for k, v in params.items() for part in (f'--{k}', v)])
                self.assertEqual((status, body), (200, cli.compact(matches) + b'\n'))
                seen.extend(item['run_id'] for item in matches['items'])
                if matches['next_cursor'] is None:
                    break
                params['cursor'] = matches['next_cursor']
            self.assertEqual(seen, [name for name, _, expected in reversed(cases) if expected == gate])
        # A malformed retained record in the ambiguity branch must fail closed, not vanish for a filter.
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE runs SET evidence='{}' WHERE run_id='unknown'")
        self.assert_error(self.request(port, '/v1/runs?project=shop&gate=tests_incomplete'), 503, 'store_unavailable')
        self.assertRegex(self.refused('query', 'runs', '--db', self.db, '--project', 'shop',
                                      '--gate', 'tests_incomplete'), 'verification')


if __name__ == '__main__':
    unittest.main()
