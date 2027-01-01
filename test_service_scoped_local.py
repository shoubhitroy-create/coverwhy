"""Source-only exact repository query partitioning on generated SQLite data."""
from dataclasses import FrozenInstanceError
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import coverwhy_service_scoped as scoped
import coverwhy_service_store as store
from test_service_store import B, HERE, StoreCase, evidence, scope


ALLOWED = scoped.LocalScope('demo', 'org/app')
NEIGHBOR = scoped.LocalScope('demo', 'org/app-private')
FOREIGN = scoped.LocalScope('secret-project', 'org/app')
CANARY = 'outside-only'
TESTS = {'state': 'observed', 'records': 2, 'passed': 2, 'failed': 0, 'error': 0, 'skipped': 0, 'unknown': 0}


class ScopedLocalTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.twin = self.root / 'permitted-only.sqlite'
        store.init_store(self.twin)
        allowed = [
            evidence('r1', 1, source='shared-across-repositories'),
            evidence('r2', 2, scopes=[scope(3, 4, name='flag:unit'), scope(8, 10)], tests=TESTS),
            evidence('r3', 3, native='failed'),
        ]
        for db in (self.db, self.twin):
            self.put(*allowed, db=db)
            self.put(evidence('r1', 4, commit=B), evidence('r2', 5, native='failed'), db=db, result='conflict')
        for identity in (NEIGHBOR, FOREIGN, scoped.LocalScope('demo', 'org/App')):
            kwargs = {'project': identity.project, 'repository': identity.repository}
            self.put(evidence('r1', 1, source='shared-across-repositories', **kwargs),
                     evidence('r2', 2, tests=TESTS, **kwargs),
                     evidence(CANARY, 8, branch=CANARY, **kwargs))
            self.put(evidence('r1', 4, branch=CANARY, **kwargs),
                     evidence(CANARY, 9, commit=B, branch=CANARY, **kwargs), result='conflict')
        self.facade = scoped.ScopedLocalQueries(self.db, ALLOWED)

    def cli(self, *args, authorized=ALLOWED, db=None, include_scope=True):
        command = [sys.executable, '-m', 'coverwhy_service_scoped', '--db', str(db or self.db)]
        if include_scope:
            command.extend(('--allow-project', authorized.project, '--allow-repository', authorized.repository))
        return subprocess.run([*command, *args], cwd=HERE, capture_output=True, timeout=30)

    def normal_cli(self, query, *args):
        return subprocess.run([sys.executable, '-m', 'coverwhy_service', 'query', query, '--db',
                               str(self.twin), '--project', ALLOWED.project, *args], cwd=HERE,
                              capture_output=True, timeout=30)

    def assert_denied(self, result):
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(result.stdout, b'')
        for sentinel in (CANARY, NEIGHBOR.repository, FOREIGN.project, str(self.root), 'SELECT bogus'):
            self.assertNotIn(sentinel.encode(), result.stderr)

    def test_actual_cli_byte_parity_for_all_five_with_isolated_twin(self):
        before = self.db.read_bytes()
        cases = [
            ('runs', []),
            ('runs', ['--gate', 'passed']),
            ('runs', ['--gate', 'native_failed']),
            ('run', ['--run-id', 'r1']),
            ('history', ['--branch', 'main', '--scope', 'total']),
            ('history', ['--branch', 'main', '--scope', 'flag:unit']),
            ('tests', ['--branch', 'main']),
            ('conflicts', []),
        ]
        for name, args in cases:
            with self.subTest(name=name, args=args):
                actual = self.cli(name, *args)
                # Normal conflicts query is project-wide; the twin really has
                # only the permitted repository. Explicit repo for others.
                normal = self.normal_cli(name, *args, *([] if name == 'conflicts' else
                                                         ['--repository', ALLOWED.repository]))
                self.assertEqual(actual.returncode, 0, actual.stderr)
                self.assertEqual(normal.returncode, 0, normal.stderr)
                self.assertEqual(actual.stdout, normal.stdout)
                for sentinel in (CANARY, NEIGHBOR.repository, FOREIGN.project, 'org/App'):
                    self.assertNotIn(sentinel.encode(), actual.stdout)
        self.assertEqual(self.db.read_bytes(), before)
        r1, = self.facade.query('run', {'run_id': 'r1'})['items']
        self.assertFalse(r1['shared_sources'])  # same source in three outsiders cannot affect it
        self.assertEqual(r1['conflicts'], 1)
        self.assertEqual(len(r1['rejected']), 1)

    def test_foreign_run_is_indistinguishable_from_absent_run(self):
        a = self.cli('run', '--run-id', CANARY)
        b = self.cli('run', '--run-id', 'no-such-run')
        self.assertEqual((a.returncode, b.returncode), (0, 0))
        self.assertEqual(a.stdout, b.stdout)
        self.assertEqual(json.loads(a.stdout)['items'], [])
        self.assertEqual(self.facade.query('history', {'branch': CANARY, 'scope': 'total'})['items'], [])
        self.assertEqual(self.facade.query('tests', {'branch': CANARY})['items'], [])

    def test_default_no_access_and_frozen_operator_scope_before_database_access(self):
        with mock.patch.object(scoped, '_ReadOnlyReader') as reader:
            for query in ('runs', 'run', 'history', 'tests', 'conflicts', 'projects'):
                with self.assertRaisesRegex(scoped.ScopedQueryError, 'No local repository scope'):
                    scoped.ScopedLocalQueries(self.root / 'nonexistent').query(query, {'project': 'demo'})
            reader.assert_not_called()
        with self.assertRaises(FrozenInstanceError):
            self.facade.authorized = NEIGHBOR
        with self.assertRaises(FrozenInstanceError):
            ALLOWED.project = CANARY
        for project, repo in (('', 'org/app'), ('demo', '*'), ('demo', 'org/app '), (None, 'org/app')):
            with self.assertRaisesRegex(scoped.ScopedQueryError, 'Invalid local repository scope'):
                scoped.LocalScope(project, repo)

    def test_explicit_matching_filters_and_cross_scope_denial(self):
        permitted = self.facade.query('runs', {})
        self.assertEqual(permitted, self.facade.query('runs', {'project': 'demo', 'repository': 'org/app'}))
        for name, raw in (('runs', {}), ('run', {'run_id': 'r1'}), ('history', {'branch': 'main', 'scope': 'total'}),
                          ('tests', {'branch': 'main'}), ('conflicts', {})):
            for identity in (NEIGHBOR, FOREIGN, scoped.LocalScope('demo', 'org/App')):
                with self.subTest(name=name, identity=identity), mock.patch.object(scoped, '_ReadOnlyReader') as reader:
                    with self.assertRaisesRegex(scoped.ScopedQueryError, 'outside the configured scope'):
                        self.facade.query(name, {**raw, 'project': identity.project, 'repository': identity.repository})
                    reader.assert_not_called()
        self.assert_denied(self.cli('runs', '--repository', NEIGHBOR.repository))
        self.assert_denied(self.cli('conflicts', '--project', FOREIGN.project))
        self.assert_denied(self.cli('runs', include_scope=False))
        self.assert_denied(self.cli('runs', '--project', 'demo', '--project', FOREIGN.project))
        self.assert_denied(self.cli('runs', '--allow-repository', NEIGHBOR.repository))

    def test_global_listing_mutation_and_arbitrary_query_are_denied(self):
        for name in ('projects', 'ingest', 'serve', 'backup', '__dict__', 'query', 'SELECT bogus'):
            with self.subTest(name=name), mock.patch.object(scoped, '_ReadOnlyReader') as reader:
                with self.assertRaisesRegex(scoped.ScopedQueryError, 'not permitted'):
                    self.facade.query(name, {})
                reader.assert_not_called()
        self.assert_denied(self.cli('projects'))
        self.assert_denied(self.cli('runs', '--db', CANARY))
        for raw in ({'db': CANARY}, {'sql': 'SELECT bogus'}, {'path': CANARY}, {'limit': 2},
                    {'limit': '201'}, {'limit': '0'}, {'order': 'sideways'}, {'gate': CANARY},
                    {'branch': "x' OR 1=1"}, {'cursor': 'x'*2049}, {'since': '2026-02-30T00:00:00Z'},
                    {'since': '2026-01-02T00:00:00Z', 'until': '2026-01-01T00:00:00Z'}):
            with self.subTest(raw=raw), mock.patch.object(scoped, '_ReadOnlyReader') as reader:
                with self.assertRaisesRegex(scoped.ScopedQueryError, 'Invalid local query filters'):
                    self.facade.query('runs', raw)
                reader.assert_not_called()
        self.assert_denied(self.cli('runs', '--branch', "x' OR 1=1"))
        self.assert_denied(self.cli('history', '--branch', 'main', '--scope', CANARY))

    def test_cursor_pagination_scope_binding_and_no_cross_scope_membership(self):
        cases = [('runs', {}), ('history', {'branch': 'main', 'scope': 'total'}),
                 ('tests', {'branch': 'main'}), ('conflicts', {})]
        for name, raw in cases:
            with self.subTest(name=name):
                expected = self.facade.query(name, raw)['items']
                paged, cursor = [], None
                while True:
                    page = self.facade.query(name, {**raw, 'limit': '1', **({'cursor': cursor} if cursor else {})})
                    paged.extend(page['items'])
                    cursor = page['next_cursor']
                    if cursor is None:
                        break
                    self.assertTrue(page['items'])
                    for unauthorized in (NEIGHBOR, FOREIGN):
                        other = scoped.ScopedLocalQueries(self.db, unauthorized)
                        with self.assertRaisesRegex(scoped.ScopedQueryError, 'Invalid local query cursor'):
                            other.query(name, {**raw, 'cursor': cursor})
                        other_cursor = other.query(name, {**raw, 'limit': '1'})['next_cursor']
                        self.assertIsNotNone(other_cursor)
                        with self.assertRaisesRegex(scoped.ScopedQueryError, 'Invalid local query cursor'):
                            self.facade.query(name, {**raw, 'cursor': other_cursor})
                self.assertEqual(paged, expected)
                with self.assertRaisesRegex(scoped.ScopedQueryError, 'Invalid local query cursor'):
                    self.facade.query(name, {**raw, 'cursor': 'broken'})
        with store.open_reader(self.db) as reader:
            unrestricted = reader.conflicts('demo', limit=1)['next_cursor']
            project_runs = reader.runs('demo', limit=1)['next_cursor']
        for name, cursor in [('conflicts', unrestricted), ('runs', project_runs)]:
            with self.assertRaisesRegex(scoped.ScopedQueryError, 'Invalid local query cursor'):
                self.facade.query(name, {'cursor': cursor})

    def test_recomputed_cursor_tag_is_not_authority(self):
        # Hash tags bind position, not authentication. A forged runs cursor
        # with an outsider key can only seek in the already scoped SQL results.
        binding = ['runs', ALLOWED.project, ALLOWED.repository, None, None, None, None, None, None, 'desc']
        cursor = store._encode_cursor(binding, ('2026-01-01T00:09:00Z', CANARY, NEIGHBOR.repository))
        page = self.facade.query('runs', {'cursor': cursor})
        self.assertEqual(page['items'], self.facade.query('runs', {})['items'])
        binding = ['scoped-conflicts', ALLOWED.project, ALLOWED.repository]
        cursor = store._encode_cursor(binding, ('2026-01-01T00:09:00Z', CANARY, NEIGHBOR.repository, 'a'*64))
        with self.assertRaisesRegex(scoped.ScopedQueryError, 'Invalid local query cursor'):
            self.facade.query('conflicts', {'cursor': cursor})

    def test_unrelated_corruption_is_not_a_global_audit_and_selected_damage_fails_closed(self):
        # Outside-scope canonical envelope and conflict damage must not be
        # pulled into a scoped read. Selected corrupt evidence must reject.
        self.sql("UPDATE runs SET evidence=evidence||' ' WHERE repository='org/app-private'",
                 "UPDATE conflicts SET observed_at='invalid' WHERE repository='org/app-private'")
        for name, raw in [('runs', {'gate': 'passed'}), ('run', {'run_id': 'r1'}), ('conflicts', {}),
                          ('history', {'branch': 'main', 'scope': 'total'}), ('tests', {'branch': 'main'})]:
            self.assertTrue(self.facade.query(name, raw)['items'])
        self.sql("UPDATE runs SET evidence=evidence||' ' WHERE repository='org/app' AND project='demo' AND run_id='r1'")
        self.assert_denied(self.cli('run', '--run-id', 'r1'))
        self.assert_denied(self.cli('conflicts'))
        self.assert_denied(self.cli('runs', '--gate', 'passed'))

    def test_copied_identity_moved_into_scope_is_refused_without_exposing_outside_envelope(self):
        self.sql("UPDATE runs SET repository='org/app' WHERE repository='org/app-private' AND run_id='outside-only'")
        self.assert_denied(self.cli('run', '--run-id', CANARY))
        self.assert_denied(self.cli('runs'))

    @unittest.skipUnless(os.name == 'posix', 'hot-journal SIGKILL test uses POSIX kill semantics')
    def test_hot_journal_refused_without_recovery_or_mutation(self):
        self.put(*(evidence(f'r{n+10}', n+10) for n in range(40)))
        code = """import sys,time,coverwhy_service_store as store
with store._write(sys.argv[1], store.VERSION) as db:
    db.execute('PRAGMA cache_size=1')
    db.execute("UPDATE runs SET evidence='torn'||evidence")
    print('ready', flush=True)
    time.sleep(120)
"""
        child = subprocess.Popen([sys.executable, '-c', code, str(self.db)], cwd=HERE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            self.assertEqual(child.stdout.readline(), b'ready\n')
        finally:
            child.kill()
            child.communicate(timeout=30)
        journal = self.root / 'store.sqlite-journal'
        self.assertGreater(journal.stat().st_size, 512)
        before = self.db.read_bytes(), journal.read_bytes()
        self.assert_denied(self.cli('runs'))
        self.assertEqual(before, (self.db.read_bytes(), journal.read_bytes()))
        # Normal read API can explicitly recover under the documented store
        # semantics; confirm it retained the original evidence.
        self.assertEqual(len(self.ids('runs', 'demo', repository='org/app', limit=200)), 43)
        self.assertFalse(journal.exists())
        self.assertEqual(len(self.facade.query('runs', {'limit': '200'})['items']), 43)


if __name__ == '__main__':
    unittest.main()
