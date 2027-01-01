"""Unrelated nonpass filters never need the JUnit certainty classification."""
import json
import sqlite3
import unittest
from unittest import mock

import coverwhy_service_contract as contract
import test_service_cli as cli
from test_service_http import HttpCase
from test_service_store import StoreCase, evidence, policy
from test_service_store_junit_gate import counts


class FilterScopeTests(StoreCase):
    def fill(self):
        self.put(evidence('healthy', tests=counts(passed=1)),
                 evidence('incomplete', tests=counts('incomplete', passed=1)),
                 evidence('unknown', tests=counts(unknown=1)),
                 evidence('red', native='failed', tests=counts('incomplete', passed=1)),
                 evidence('policy-red', rules=policy('fail'), tests=counts('incomplete', passed=1)))

    def test_unrelated_gate_filters_parse_only_selected_rows(self):
        self.fill()
        for gate, ids in [('native_failed', ['red']), ('policy_failed', ['policy-red']),
                          ('advisory_only', []), ('skipped', [])]:
            with self.subTest(gate=gate), mock.patch.object(contract, 'parse_evidence', wraps=contract.parse_evidence) as parse:
                self.assertEqual(self.ids('runs', 'demo', gate=gate), ids)
                self.assertEqual(parse.call_count, len(ids))

    def test_valid_results_still_partition_by_the_displayed_gate(self):
        self.fill()
        rows = self.ask('runs', 'demo')['items']
        for gate in contract.GATES:
            self.assertEqual(self.ask('runs', 'demo', gate=gate)['items'], [row for row in rows if row['gate'] == gate])
        self.assertEqual(self.ids('runs', 'demo', gate='passed'), ['healthy'])
        self.assertEqual(self.ids('runs', 'demo', gate='tests_incomplete'), ['unknown', 'incomplete'])

    def test_unrelated_gate_filter_keeps_live_cursor_semantics(self):
        self.put(*(evidence(f'r{n}', n * 10, native='failed') for n in range(2, 6)))
        first = self.ask('runs', 'demo', gate='native_failed', limit=2)
        self.assertEqual([row['run_id'] for row in first['items']], ['r5', 'r4'])
        self.put(evidence('newer', 60, native='failed'), evidence('backfill', 25, native='failed'))
        cursor = first['next_cursor']
        self.assertEqual(self.ids('runs', 'demo', gate='native_failed', cursor=cursor), ['r3', 'backfill', 'r2'])
        self.refuses('^cursor ', self.ask, 'runs', 'demo', gate='tests_incomplete', cursor=cursor)
        self.assertEqual(self.ids('runs', 'demo', gate='native_failed'),
                         ['newer', 'r5', 'r4', 'r3', 'backfill', 'r2'])

    def test_both_certainty_filters_refuse_changed_test_state_with_stale_digest(self):
        # Only the test summary state changes; all six copied gate facts and
        # the retained digest are deliberately left as they were at ingest.
        for original, changed in (('incomplete', 'observed'), ('observed', 'incomplete')):
            with self.subTest(original=original, changed=changed):
                db_path = self.root / f'{original}.sqlite'
                import coverwhy_service_store as store
                store.init_store(db_path)
                self.put(evidence('changed', tests=counts(original, passed=1)), db=db_path)
                db = sqlite3.connect(db_path)
                try:
                    stored = db.execute('SELECT native_status,policy_mode,policy_verdict,policy_passes,'
                                        'shards_state,test_failures,digest,evidence FROM runs').fetchone()
                    row = json.loads(stored[-1])
                    row['tests']['state'] = changed
                    raw = contract.canonical(row).decode('ascii')
                    self.assertNotEqual(raw, stored[-1])
                    with db:
                        db.execute('UPDATE runs SET evidence=?', (raw,))
                    edited = db.execute('SELECT native_status,policy_mode,policy_verdict,policy_passes,'
                                        'shards_state,test_failures,digest,evidence FROM runs').fetchone()
                    self.assertEqual(stored[:-1], edited[:-1])
                finally:
                    db.close()
                before = db_path.read_bytes()
                for gate in ('passed', 'tests_incomplete'):
                    self.refuses('verification', self.ask, 'runs', 'demo', gate=gate, db=db_path)
                self.refuses('verification', self.ask, 'runs', 'demo', db=db_path)
                self.assertEqual(db_path.read_bytes(), before)

    def test_selected_corruption_is_not_hidden_by_fast_filter(self):
        self.fill()
        self.sql("UPDATE runs SET evidence='{}' WHERE run_id='red'")
        self.refuses('verification', self.ask, 'runs', 'demo', gate='native_failed')
        self.refuses('verification', self.ask, 'run', 'demo', 'org/app', 'red')

    def test_unrelated_corruption_is_not_a_storewide_filter_audit(self):
        self.fill()
        expected = self.ask('runs', 'demo', gate='native_failed')
        self.sql("UPDATE runs SET evidence='{}' WHERE run_id='healthy'")
        before = self.db.read_bytes()
        self.assertEqual(self.ask('runs', 'demo', gate='native_failed'), expected)
        self.assertEqual(self.ids('runs', 'demo', gate='policy_failed'), ['policy-red'])
        # Both certainty-sensitive filters still inspect otherwise-passed supplied JUnit.
        self.refuses('verification', self.ask, 'runs', 'demo', gate='passed')
        self.refuses('verification', self.ask, 'runs', 'demo', gate='tests_incomplete')
        self.refuses('verification', self.ask, 'run', 'demo', 'org/app', 'healthy')
        self.refuses('verification', self.ask, 'runs', 'demo')
        self.assertEqual(self.db.read_bytes(), before)


class FilterHttpTests(HttpCase):
    def sql(self, statement):
        connection = sqlite3.connect(self.db)
        try:
            with connection:
                connection.execute(statement)
        finally:
            connection.close()

    def test_real_cli_http_both_certainty_directions_detect_stale_digest(self):
        observed, incomplete = cli.evidence('observed'), cli.evidence('incomplete')
        for index, (item, state) in enumerate(((observed, 'observed'), (incomplete, 'incomplete'))):
            item['tests'] = counts(state, passed=1)
            item['sources'].insert(0, {'role': 'junit-report', 'sha256': str(index + 7) * 64, 'bytes': 33})
        self.store(observed, incomplete)
        _, port = self.serve()
        for item, changed in ((observed, 'incomplete'), (incomplete, 'observed')):
            with self.subTest(changed=changed):
                db = sqlite3.connect(self.db)
                raw = None
                run_id = item['identity']['run_id']
                try:
                    raw = db.execute('SELECT evidence FROM runs WHERE run_id=?', (run_id,)).fetchone()[0]
                    edited = json.loads(raw)
                    edited['tests']['state'] = changed
                    with db:
                        db.execute('UPDATE runs SET evidence=? WHERE run_id=?', (contract.canonical(edited).decode('ascii'), run_id))
                    for gate in ('passed', 'tests_incomplete'):
                        self.assertRegex(self.refused('query', 'runs', '--db', self.db, '--project', 'shop', '--gate', gate),
                                         'verification')
                        self.assert_error(self.request(port, f'/v1/runs?project=shop&gate={gate}'), 503, 'store_unavailable')
                finally:
                    if raw is not None:
                        with db:
                            db.execute('UPDATE runs SET evidence=? WHERE run_id=?', (raw, run_id))
                    db.close()
                for gate in ('passed', 'tests_incomplete'):
                    self.assertEqual(self.request(port, f'/v1/runs?project=shop&gate={gate}')[0], 200)

    def test_real_cli_http_selected_corruption_and_unrelated_filter(self):
        healthy = cli.evidence('healthy')
        healthy['tests'] = counts(passed=1)
        healthy['sources'].insert(0, {'role': 'junit-report', 'sha256': 'f' * 64, 'bytes': 33})
        red = cli.evidence('red', native='failed')
        self.store(healthy, red)
        _, port = self.serve()
        target = '/v1/runs?project=shop&gate=native_failed'
        args = ('query', 'runs', '--db', self.db, '--project', 'shop', '--gate', 'native_failed')
        expected = self.request(port, target)[2]
        self.assertEqual(cli.run(*args).stdout, expected)
        self.sql("UPDATE runs SET evidence='{}' WHERE run_id='healthy'")
        status, _, body = self.request(port, target)
        self.assertEqual((status, body), (200, expected))
        passed = cli.run(*args[:-1], 'passed')
        self.assertEqual(passed.returncode, 2)
        self.assert_error(self.request(port, '/v1/runs?project=shop&gate=tests_incomplete'), 503, 'store_unavailable')
        self.sql("UPDATE runs SET evidence='{}' WHERE run_id='red'")
        self.assertRegex(self.refused(*args), 'verification')
        self.assert_error(self.request(port, target), 503, 'store_unavailable')


if __name__ == '__main__':
    unittest.main()
