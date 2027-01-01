"""Revalidate persisted records at the actual local service boundaries."""
import json
import sqlite3
import unittest
from unittest import mock

import coverwhy_service_store as store
import test_service_cli as cli
from test_service_http import HttpCase
from test_service_store import StoreCase, evidence


class StoredEvidenceIntegrityTests(StoreCase):
    def test_retry_does_not_acknowledge_corrupt_existing_run(self):
        item = evidence()
        self.put(item)
        self.sql("UPDATE runs SET evidence='{}'")
        before = self.db.read_bytes()
        self.refuses('verification', store.ingest, self.db, item)
        self.refuses('verification', store.ingest, self.db, evidence(minute=1))
        self.assertEqual(self.db.read_bytes(), before)

    def test_repeat_conflict_verifies_persisted_rejection(self):
        item, changed = evidence(), evidence(minute=1)
        self.put(item)
        self.put(changed, result='conflict')
        self.sql("UPDATE conflicts SET reason='identity_mismatch'")
        before = self.db.read_bytes()
        self.refuses('verification', store.ingest, self.db, changed)
        self.assertEqual(self.db.read_bytes(), before)

    def test_conflicts_does_not_return_tampered_retained_record(self):
        self.put(evidence())
        self.put(evidence(minute=1), result='conflict')
        original = self.db.read_bytes()
        for change in ("branch='different'", "digest='" + '0' * 64 + "'", "evidence='{}'", "native_status='failed'"):
            with self.subTest(change=change):
                self.db.write_bytes(original)
                self.sql(f'UPDATE runs SET {change}')
                self.refuses('verification', self.ask, 'conflicts', 'demo')
                self.refuses('verification', self.ask, 'run', 'demo', 'org/app', 'r1')

    def test_conflicts_refuses_impossible_reasons_and_equal_stored_digest(self):
        self.put(evidence())
        self.put(evidence(minute=1), result='conflict')
        original = self.db.read_bytes()
        for change in ("reason='identity_mismatch'", "branch='different'", "digest=(SELECT digest FROM runs)"):
            with self.subTest(change=change):
                self.db.write_bytes(original)
                self.sql(f'UPDATE conflicts SET {change}')
                self.refuses('verification', self.ask, 'conflicts', 'demo')
                self.refuses('verification', self.ask, 'run', 'demo', 'org/app', 'r1')

    def test_conflicts_page_budget_preserves_all_items(self):
        for number in range(1, 7):
            self.put(evidence(f'r{number}'))
            self.put(evidence(f'r{number}', minute=number), result='conflict')
        all_rows = self.pages('conflicts', 'demo', limit=200)
        with mock.patch.object(store, 'MAX_PAGE_EVIDENCE_BYTES', 1500):
            page = self.ask('conflicts', 'demo', limit=200)
            self.assertTrue(0 < len(page['items']) < len(all_rows) and page['next_cursor'])
            self.assertEqual(self.pages('conflicts', 'demo', limit=200), all_rows)

    def test_repeat_conflicts_for_same_run_need_only_one_envelope(self):
        self.put(evidence())
        self.put(*(evidence(minute=n) for n in range(1, 6)), result='conflict')
        with mock.patch.object(store, 'MAX_PAGE_EVIDENCE_BYTES', 1):
            page = self.ask('conflicts', 'demo', limit=200)
            self.assertEqual((len(page['items']), page['next_cursor']), (5, None))
            detail = self.ask('run', 'demo', 'org/app', 'r1')['items'][0]
            self.assertEqual((detail['conflicts'], len(detail['rejected'])), (5, 5))


class CliAndLoopbackIntegrityTests(HttpCase):
    def sql(self, statement):
        db = sqlite3.connect(self.db)
        try:
            with db:
                db.execute(statement)
        finally:
            db.close()

    def test_cli_retry_and_loopback_conflicts_refuse_corrupt_record(self):
        first, changed = cli.evidence(), cli.evidence(covered=4)
        self.store(first)
        self.ok('ingest', '--db', self.db, self.put('changed.json', changed), code=3)
        _, port = self.serve()
        self.assertEqual(self.request(port, '/v1/conflicts?project=shop')[0], 200)
        self.sql("UPDATE runs SET evidence='{}'")
        self.assertRegex(self.refused('ingest', '--db', self.db, self.put('retry.json', first)), 'verification')
        self.assertRegex(self.refused('query', 'conflicts', '--db', self.db, '--project', 'shop'), 'verification')
        self.assert_error(self.request(port, '/v1/conflicts?project=shop'), 503, 'store_unavailable')

    def test_cli_first_partial_and_later_complete_keep_original_across_restart(self):
        incomplete = cli.evidence(partial=True)
        complete = cli.evidence()
        self.store(incomplete)
        first_process, port = self.serve()
        query = '/v1/run?project=shop&repository=org%2Fweb&run_id=1'
        page = json.loads(self.request(port, query)[2])['items'][0]
        self.assertEqual((page['gate'], page['conflicts'], page['scopes'][0]['state']),
                         ('policy_inconclusive', 0, 'incomplete'))
        changed = self.put('complete.json', complete)
        self.ok('ingest', '--db', self.db, changed, code=3)
        self.ok('ingest', '--db', self.db, changed, code=3)
        page_after = self.request(port, query)[2]
        self.finish(first_process)
        _, port = self.serve()
        self.assertEqual(self.request(port, query)[2], page_after)
        retained = json.loads(page_after)['items'][0]
        self.assertEqual((retained['digest'], retained['gate'], retained['conflicts']),
                         (cli.digest(incomplete), 'policy_inconclusive', 1))
        self.assertEqual(retained['rejected'][0]['digest'], cli.digest(complete))
        self.assertRegex(self.refused('query', 'run', '--db', self.db, '--project', 'shop',
                                      '--repository', 'org/web', '--run-id', '1', '--require-gate', code=1),
                         'Required gate is not passed')


if __name__ == '__main__':
    unittest.main()
