"""Storage tests for the experimental local aggregate evidence service."""
import base64
from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import json
import os
from pathlib import Path
import random
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

import coverwhy_service_store as store

HERE = Path(__file__).resolve().parent
A, B, C = 'a' * 40, 'b' * 40, 'c' * 40
POSIX = os.name == 'posix'


def when(minute):
    return f'2026-01-01T{minute // 60:02d}:{minute % 60:02d}:00Z'


def sha(text):
    return hashlib.sha256(str(text).encode()).hexdigest()


def scope(covered=None, measured=None, *, name='total', state='observed', unit='lines', origin=None):
    return {'name': name, 'unit': unit, 'state': state, 'covered': covered, 'measured': measured, 'carried_from': origin}


def policy(verdict='pass', mode='strict', passes=1, problems=0):
    checks = {'pass': passes, 'fail': int(verdict == 'fail'), 'inconclusive': int(verdict == 'inconclusive'),
              'not_applicable': 0}
    return {'mode': mode, 'verdict': verdict, 'exit_code': int(verdict != 'pass'), 'checks': checks,
            'problems': problems, 'baseline_commit': A, 'tool_version': '0.8.0'}


def evidence(run='r1', minute=0, scopes=None, *, project='demo', repository='org/app', branch='main', commit=A,
             native='passed', rules='default', shards=('complete', 1, 1), tests=None, source=None):
    if rules == 'default':
        missing = any(row['state'] in ('missing', 'carried') for row in scopes or [])
        rules = policy('inconclusive', problems=1) if missing else policy()
    if scopes is None:
        scopes = [scope(8, 10)] if rules else [scope(state='missing', unit=None)]
    source = source or f'{project}/{repository}/{run}'
    sources = [{'role': 'junit-report', 'sha256': sha(source + 'j'), 'bytes': 5}] if tests else []
    if rules:
        sources.append({'role': 'policy-report', 'sha256': sha(source), 'bytes': 9})
    return {'kind': 'coverwhy-aggregate-evidence', 'schema_version': 1,
            'identity': {'project': project, 'repository': repository, 'branch': branch, 'commit': commit, 'run_id': run},
            'observed_at': when(minute), 'native': {'status': native, 'exit_code': {'passed': 0, 'failed': 1}.get(native)},
            'shards': dict(zip(('state', 'expected', 'received'), shards)), 'scopes': scopes, 'policy': rules,
            'tests': tests, 'sources': sources}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


GONE = [scope(state='missing', unit=None)]


class StoreCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db = self.root / 'store.sqlite'
        store.init_store(self.db)

    def put(self, *items, db=None, result='stored'):
        for item in items:
            self.assertEqual(store.ingest(db or self.db, item), {'result': result, 'digest': digest(item)})

    def ask(self, query, *args, db=None, **kwargs):
        with store.open_reader(db or self.db) as reader:
            return getattr(reader, query)(*args, **kwargs)

    def ids(self, query, *args, **kwargs):
        return [item['run_id'] for item in self.ask(query, *args, **kwargs)['items']]

    def history(self, **kwargs):
        return self.ask('history', 'demo', 'org/app', 'main', **{'scope': 'total', **kwargs})

    def deltas(self, **kwargs):
        return {item['run_id']: item['delta'].get('reason', item['delta']['status'])
                for item in self.history(**kwargs)['items']}

    def refuses(self, pattern, call, *args, **kwargs):
        with self.assertRaisesRegex(store.StoreError, pattern) as caught:
            call(*args, **kwargs)
        self.assertNotIn(str(self.root), str(caught.exception))

    def pages(self, query, *args, limit, **kwargs):
        items, cursor = [], None
        while True:
            page = self.ask(query, *args, limit=limit, cursor=cursor, **kwargs)
            self.assertLessEqual(len(page['items']), limit)
            self.assertTrue(page['items'])
            items += page['items']
            cursor = page['next_cursor']
            if cursor is None:
                return items

    def sql(self, *statements, db=None):
        connection = sqlite3.connect(db or self.db, isolation_level=None)
        try:
            return [connection.execute(statement).fetchall() for statement in statements]
        finally:
            connection.close()

    def snapshot(self, db=None):
        """Every query result, for comparing whole stores."""
        with store.open_reader(db or self.db) as reader:
            projects = reader.projects(200)
            found = [projects]
            for name in sorted({row['project'] for row in projects['items']}):
                found += [reader.runs(name, limit=200), reader.conflicts(name)]
                for run in found[-2]['items']:
                    key = (name, run['repository'])
                    found += [reader.run(*key, run['run_id']), reader.history(*key, run['branch'], 'total'),
                              reader.tests(*key, run['branch'])]
            return found


class FileTests(StoreCase):
    def test_init_is_private_and_never_overwrites(self):
        if POSIX:
            self.assertEqual(stat.S_IMODE(self.db.stat().st_mode), 0o600)
        self.put(evidence())
        before = self.db.read_bytes()
        self.refuses('new path', store.init_store, self.db)
        self.assertEqual(self.db.read_bytes(), before)
        for name in ('x-journal', 'x-wal', 'X-SHM'):
            self.refuses('reserved', store.init_store, self.root / name)
        self.refuses('directory is missing', store.init_store, self.root / 'none' / 'x')
        (self.root / 'y-journal').write_bytes(b'')
        self.refuses('sidecar', store.init_store, self.root / 'y')
        self.assertFalse((self.root / 'y').exists())

    def test_header_identity_is_distinct(self):
        self.assertEqual(self.sql('PRAGMA application_id', 'PRAGMA user_version'), [[(0x43575331,)], [(2,)]])
        import coverwhy_history
        self.assertNotEqual(store.APP_ID, coverwhy_history.APP_ID)

    @unittest.skipUnless(POSIX, 'needs unprivileged links')
    def test_links_are_refused(self):
        (self.root / 'soft').symlink_to(self.db)
        for call in (lambda p: store.ingest(p, evidence()), store.migrate_store, lambda p: self.ask('projects', db=p)):
            self.refuses('symbolic or hard', call, self.root / 'soft')
        (self.root / 'dangling').symlink_to(self.root / 'target')
        self.refuses('new path', store.init_store, self.root / 'dangling')
        self.assertFalse((self.root / 'target').exists())
        os.link(self.db, self.root / 'hard')
        for path in (self.db, self.root / 'hard'):
            self.refuses('symbolic or hard', self.ask, 'projects', db=path)
        (self.root / 'hard').unlink()
        self.refuses('symbolic or hard', self.ask, 'projects', db=self.root)
        victim = self.root / 'victim'
        victim.write_bytes(b'keep')
        (self.root / 'store.sqlite-journal').symlink_to(victim)
        self.refuses('unsafe rollback journal', store.ingest, self.db, evidence())
        self.assertEqual(victim.read_bytes(), b'keep')

    def test_foreign_and_newer_files_are_refused_unchanged(self):
        def make(name, *statements):
            self.sql('CREATE TABLE t(x)', *statements, db=self.root / name)
            return self.root / name
        cases = [(make('foreign'), 'not a CoverWhy service store'),
                 (make('history', f'PRAGMA application_id={0x43574831}'), 'not a CoverWhy service store'),
                 (make('newer', f'PRAGMA application_id={store.APP_ID}', f'PRAGMA user_version={store.INDEXED_VERSION + 1}'), 'newer'),
                 (make('zero', f'PRAGMA application_id={store.APP_ID}'), 'unsupported schema version')]
        (self.root / 'text').write_bytes(b'not a database, but long enough to hold a header ' * 40)
        (self.root / 'empty').write_bytes(b'')
        cases += [(self.root / 'text', 'not a valid SQLite'), (self.root / 'empty', 'not a CoverWhy')]
        for path, message in cases:
            before = path.read_bytes()
            for call in (lambda p: store.ingest(p, evidence()), store.migrate_store,
                         lambda p: self.ask('projects', db=p)):
                with self.subTest(path=path.name):
                    self.refuses(message, call, path)
            self.assertEqual(path.read_bytes(), before)
        self.refuses('missing', self.ask, 'projects', db=self.root / 'absent')
        self.assertFalse((self.root / 'absent').exists())

    def test_a_foreign_hot_journal_is_not_replayed(self):
        path = self.root / 'foreign'
        self.sql('CREATE TABLE t(x)', db=path)
        journal = self.root / 'foreign-journal'
        journal.write_bytes(b'\xd9\xd5\x05\xf9\x20\xa1\x63\xd7' + b'\0' * 2040)
        before = path.read_bytes(), journal.read_bytes()
        self.refuses('not a CoverWhy', store.ingest, path, evidence())
        self.assertEqual((path.read_bytes(), journal.read_bytes()), before)

    def test_structural_changes_are_refused(self):
        for statement in ('CREATE TABLE extra(x)', 'CREATE VIEW v AS SELECT 1', 'DROP INDEX runs_by_time',
                          'ALTER TABLE runs ADD COLUMN x', 'DROP TABLE conflicts',
                          'CREATE TRIGGER t AFTER INSERT ON runs BEGIN DELETE FROM runs; END'):
            with self.subTest(statement):
                path = self.root / sha(statement)
                store.init_store(path)
                self.sql(statement, db=path)
                self.refuses('schema was altered', store.ingest, path, evidence())
                self.refuses('schema was altered', self.ask, 'projects', db=path)
                self.refuses('schema was altered', store.migrate_store, path)

    def test_wal_conversion_is_refused(self):
        self.sql('PRAGMA journal_mode=WAL')
        self.refuses('journal mode|write-ahead', store.ingest, self.db, evidence())
        self.refuses('journal mode|write-ahead', self.ask, 'projects')
        (self.root / 'store.sqlite-wal').write_bytes(b'x')
        self.refuses('write-ahead', store.ingest, self.db, evidence())

    def test_altered_rows_are_not_served(self):
        self.put(evidence())
        original = self.db.read_bytes()
        for change in ("branch='other'", "digest='" + '0' * 64 + "'", "native_status='failed'", "sources_digest=NULL",
                       "shards_state='partial'", "policy_passes=7", "test_failures=7", "evidence=replace(evidence,':8,',':9,')",
                       "evidence='{}'", "evidence=x'00'", "evidence=evidence||' '"):
            with self.subTest(change):
                self.db.write_bytes(original)
                self.sql(f'UPDATE runs SET {change}')
                self.refuses('verification', self.ask, 'run', 'demo', 'org/app', 'r1')
                self.refuses('verification', self.ask, 'runs', 'demo')


class IdentityTests(StoreCase):
    def test_same_evidence_twice_is_a_duplicate(self):
        self.put(evidence())
        before = self.db.read_bytes()
        reordered = json.loads(json.dumps(evidence()), object_pairs_hook=lambda pairs: dict(reversed(pairs)))
        self.put(evidence(), reordered, result='duplicate')
        self.assertEqual(self.db.read_bytes(), before)

    def test_contradictions_keep_the_first_record(self):
        first = evidence(minute=5)
        content = evidence(minute=6)
        other_commit, other_branch = evidence(commit=B, minute=7), evidence(branch='dev', minute=8)
        self.put(first)
        kept = self.ask('run', 'demo', 'org/app', 'r1')['items'][0]
        for _ in range(2):  # A repeated conflict is recorded once.
            self.put(content, other_commit, other_branch, result='conflict')
        self.put(first, result='duplicate')
        run = self.ask('run', 'demo', 'org/app', 'r1')['items'][0]
        self.assertEqual({**run, 'conflicts': 0, 'rejected': []}, kept)
        rejected = [
            {'reason': reason, 'branch': item['identity']['branch'], 'commit': item['identity']['commit'],
             'observed_at': item['observed_at'], 'digest': digest(item)}
            for reason, item in (('identity_mismatch', other_branch), ('identity_mismatch', other_commit),
                                 ('content_mismatch', content))]
        self.assertEqual((run['conflicts'], run['rejected']), (3, rejected))
        stored = {'branch': 'main', 'commit': A, 'observed_at': when(5), 'digest': digest(first)}
        self.assertEqual(self.ask('conflicts', 'demo')['items'], [
            {'project': 'demo', 'repository': 'org/app', 'run_id': 'r1', 'reason': row['reason'], 'stored': stored,
             'rejected': {name: row[name] for name in stored}} for row in rejected])
        self.assertEqual(self.ids('runs', 'demo', branch='dev'), [])
        self.assertEqual(self.ask('projects')['items'][0]['conflicts'], 3)

    def test_projects_and_repositories_are_never_merged(self):
        items = [evidence('same', n, [scope(n + 1, 10)], project=p, repository=r)
                 for n, (p, r) in enumerate([('p1', 'r1'), ('p2', 'r1'), ('p1', 'r2'), ('p2', 'r2')])]
        self.put(*items)
        for item in items:
            who = item['identity']
            row, = self.ask('run', who['project'], who['repository'], 'same')['items']
            self.assertEqual((row['digest'], row['conflicts']), (digest(item), 0))
            row, = self.ask('history', who['project'], who['repository'], 'main', 'total')['items']
            self.assertEqual(row['covered'], item['scopes'][0]['covered'])
            self.assertEqual(row['delta']['reason'], 'no_previous_run_in_window')
        self.assertEqual([(row['project'], row['repository'], row['runs']) for row in self.ask('projects')['items']],
                         [('p1', 'r1', 1), ('p1', 'r2', 1), ('p2', 'r1', 1), ('p2', 'r2', 1)])
        self.assertEqual([row['repository'] for row in self.ask('runs', 'p1')['items']], ['r2', 'r1'])

    def test_two_runs_on_one_commit_are_independent(self):
        self.put(evidence('r1', 0), evidence('r2', 1, [scope(9, 10)]))
        self.assertEqual(self.ids('runs', 'demo', commit=A), ['r2', 'r1'])
        self.assertEqual(self.history()['items'][0]['delta'], {
            'status': 'compared', 'from_run_id': 'r1', 'from_commit': A, 'from_observed_at': when(0),
            'covered': 1, 'measured': 0, 'percent_points': '10.00', 'direction': 'up'})

    def test_arrival_order_does_not_matter(self):
        counts = {'state': 'observed', 'records': 3, 'passed': 2, 'failed': 1, 'error': 0, 'skipped': 0, 'unknown': 0}
        items = [evidence(f'r{n}', n // 2, [scope(n, 20)] if n % 3 else GONE, branch='main' if n % 4 else 'dev',
                          commit=(A, B, C)[n % 3], tests=counts if n % 2 else None, source=f's{n % 5}',
                          repository=f'org/{n % 2}') for n in range(14)]
        self.put(*items)
        expected = self.snapshot()
        for seed in range(3):
            path = self.root / f'other{seed}'
            store.init_store(path)
            shuffled = random.Random(seed).sample(items, len(items))
            self.put(*shuffled, db=path)
            self.assertEqual(self.snapshot(path), expected)
            self.assertEqual(json.dumps(self.snapshot(path)), json.dumps(expected))

    def test_invalid_evidence_is_refused_without_a_write(self):
        before = self.db.read_bytes()
        bad = [{}, None, {**evidence(), 'extra': 1}, evidence(scopes=[scope(11, 10)]), evidence(project='a b')]
        for item in bad:
            with self.assertRaises(store.StoreError):
                store.ingest(self.db, item)
        self.assertEqual(self.db.read_bytes(), before)

    def test_shared_sources(self):
        self.put(evidence('r1', 0, source='x'), evidence('r2', 1, source='x'), evidence('r3', 2, source='y'),
                 evidence('r4', 3, repository='org/other', source='x'),
                 evidence('r5', 4, rules=None), evidence('r6', 5, rules=None))
        expected = {'r1': True, 'r2': True, 'r3': False, 'r4': False, 'r5': False, 'r6': False}
        self.assertEqual({row['run_id']: row['shared_sources'] for row in self.ask('runs', 'demo')['items']}, expected)
        self.assertTrue(all(row['shared_sources'] == expected[row['run_id']] for row in self.history()['items']))


class QueryTests(StoreCase):
    def test_every_gate_filter_matches_the_displayed_gate(self):
        partial, unknown = ('partial', 2, 1), ('unknown', None, 1)
        withheld = [scope(state='incomplete')]
        RED = {'state': 'observed', 'records': 2, 'passed': 1, 'failed': 1, 'error': 0, 'skipped': 0, 'unknown': 0}
        cases = [
            ('failed', dict(native='failed'), 'native_failed'),
            ('failed-strict-partial', dict(native='failed', shards=partial, scopes=withheld), 'native_failed'),
            ('unverified', dict(native='unknown'), 'native_unverified'),
            ('skipped', dict(native='skipped', rules=None, shards=unknown), 'skipped'),
            ('contradicted', dict(tests=RED), 'tests_contradict_native'),
            ('contradicted-no-policy', dict(rules=None, tests=RED), 'tests_contradict_native'),
            ('failed-red', dict(native='failed', tests=RED), 'native_failed'),
            ('no-policy', dict(rules=None), 'policy_unavailable'),
            ('no-policy-partial', dict(rules=None, shards=partial), 'policy_unavailable'),
            ('advisory', dict(rules=policy(mode='advisory')), 'advisory_only'),
            ('advisory-fail', dict(rules=policy('fail', mode='advisory')), 'advisory_only'),
            ('fail', dict(rules=policy('fail')), 'policy_failed'),
            ('inconclusive', dict(rules=policy('inconclusive')), 'policy_inconclusive'),
            ('pass-partial', dict(shards=partial, scopes=withheld), 'policy_inconclusive'),
            ('nothing', dict(rules=policy(passes=0)), 'no_applicable_gate'),
            ('nothing-partial', dict(rules=policy(passes=0), shards=partial, scopes=withheld), 'no_applicable_gate'),
            ('pass', dict(rules=policy(passes=1)), 'passed'),
            ('pass-many', dict(rules=policy(passes=5)), 'passed'),
            ('tests-incomplete', dict(tests={'state': 'incomplete', 'records': 1, 'passed': 1, 'failed': 0,
                                             'error': 0, 'skipped': 0, 'unknown': 0}), 'tests_incomplete'),
            ('tests-unresolved', dict(tests={'state': 'observed', 'records': 1, 'passed': 0, 'failed': 0,
                                             'error': 0, 'skipped': 0, 'unknown': 1}), 'tests_incomplete'),
            ('pass-unknown-shards', dict(shards=unknown), 'passed'),
        ]
        self.put(*(evidence(name, minute, **options) for minute, (name, options, _) in enumerate(cases)))
        shown = {row['run_id']: row['gate'] for row in self.ask('runs', 'demo')['items']}
        self.assertEqual(shown, {name: gate for name, _, gate in cases})
        gates = ('native_failed', 'native_unverified', 'skipped', 'tests_contradict_native',
                 'policy_unavailable', 'advisory_only', 'policy_failed',
                 'policy_inconclusive', 'no_applicable_gate', 'tests_incomplete', 'passed')
        self.assertEqual(set(shown.values()), set(gates))
        for gate in gates:
            expected = [name for name, _, value in reversed(cases) if value == gate]
            self.assertEqual(self.ids('runs', 'demo', gate=gate), expected, gate)
            self.assertEqual([row['run_id'] for row in self.pages('runs', 'demo', gate=gate, limit=1)], expected)
        for bad in ('pass', '', 1):
            self.refuses('unknown gate', self.ask, 'runs', 'demo', gate=bad)

    def test_run_and_runs_content(self):
        counts = {'state': 'incomplete', 'records': 4, 'passed': 1, 'failed': 1, 'error': 1, 'skipped': 0, 'unknown': 1}
        scopes = [scope(1, 3, name='component:api'), scope(name='flag:old', state='carried', origin=C),
                  scope(0, 0, name='flag:zero', unit='statements'), scope(2, 3)]
        item = evidence(scopes=scopes, tests=counts, commit=B)
        self.put(item)
        document = self.ask('runs', 'demo')
        self.assertEqual({key: document[key] for key in ('kind', 'schema_version', 'next_cursor')},
                         {'kind': 'coverwhy-service-runs', 'schema_version': 1, 'next_cursor': None})
        self.assertTrue(document['limits'] and all(isinstance(line, str) for line in document['limits']))
        summary = {**item['identity'], 'observed_at': when(0), 'digest': digest(item), 'gate': 'tests_contradict_native',
                   'conflicts': 0, 'shared_sources': False,
                   **{name: item[name] for name in ('native', 'shards', 'policy')}}
        self.assertEqual(document['items'], [summary])
        percents = ['33.33', None, None, '66.66']
        self.assertEqual(self.ask('run', 'demo', 'org/app', 'r1')['items'], [{
            **summary, 'tests': counts, 'sources': item['sources'], 'rejected': [],
            'scopes': [{**row, 'percent': percent} for row, percent in zip(scopes, percents)]}])
        self.assertEqual(self.ask('run', 'demo', 'org/app', 'nope')['items'], [])

    def test_filters_window_and_order(self):
        self.put(*(evidence(f'r{n}', n, branch='dev' if n % 2 else 'main', commit=(A, B)[n // 3 % 2],
                            repository='org/z' if n == 4 else 'org/app') for n in range(6)))
        for expected, filters in (
                (['r5', 'r4', 'r3', 'r2', 'r1', 'r0'], {}), (['r0', 'r1', 'r2', 'r3', 'r4', 'r5'], {'order': 'asc'}),
                (['r5', 'r3', 'r1'], {'branch': 'dev'}), (['r5', 'r4', 'r3'], {'commit': B}), (['r4'], {'repository': 'org/z'}),
                (['r2'], {'run_id': 'r2'}), (['r3', 'r2'], {'since': when(2), 'until': when(4)}),
                ([], {'branch': "main' OR 1=1--".replace("'", '').replace(' ', '').replace('=', '')})):
            self.assertEqual(self.ids('runs', 'demo', **filters), expected, filters)

    def test_invalid_arguments(self):
        for kwargs in ({'limit': 0}, {'limit': 201}, {'limit': True}, {'limit': '5'}, {'order': 'DESC'}, {'commit': 'A' * 40},
                       {'since': '2026-02-30T00:00:00Z'}, {'since': '2026-01-01'}, {'since': when(2), 'until': when(2)},
                       {'branch': "x' OR '1'='1"}, {'run_id': 'a\n'}, {'repository': 5}):
            with self.subTest(kwargs):
                self.refuses('query', self.ask, 'runs', 'demo', **kwargs)
        for name in ('flag:', 'lines', 'total\n', None, 'component:a b'):
            self.refuses('scope must be', self.history, scope=name)

    def test_tests_query_never_turns_missing_into_zero(self):
        counts = {'state': 'observed', 'records': 0, 'passed': 0, 'failed': 0, 'error': 0, 'skipped': 0, 'unknown': 0}
        self.put(evidence('r1', 0, tests=counts), evidence('r2', 1))
        missing, zero = self.ask('tests', 'demo', 'org/app', 'main')['items']
        self.assertEqual({name: zero[name] for name in counts}, counts)
        self.assertEqual({name: missing[name] for name in counts}, {**dict.fromkeys(counts), 'state': 'missing'})


class HistoryTests(StoreCase):
    def test_states_and_deltas_never_bridge_a_gap(self):
        flag = 'flag:unit'
        rows = [('r0', [scope(1, 3, name=flag)]), ('r1', [scope(2, 3, name=flag)]),
                ('r2', [scope(name=flag, state='missing', unit=None)]), ('r3', [scope(2, 3, name=flag)]),
                ('r4', [scope(name=flag, state='carried', origin=C)]), ('r5', [scope(name=flag, state='incomplete')]),
                ('r6', [scope(3, 3, name=flag)]), ('r7', []), ('r8', [scope(3, 3, name=flag)]),
                ('r9', [scope(1, 6, name=flag)]), ('s0', [scope(1, 6, name=flag, unit='statements')]),
                ('s1', [scope(0, 0, name=flag, unit='statements')])]
        self.put(*(evidence(run, minute, [*scopes, scope(5, 10)]) for minute, (run, scopes) in enumerate(rows)))
        expected = {'r0': 'no_previous_run_in_window', 'r1': 'compared', 'r2': 'current_not_observed',
                    'r3': 'previous_not_observed', 'r4': 'current_not_observed', 'r5': 'current_not_observed',
                    'r6': 'previous_not_observed', 'r7': 'current_not_observed', 'r8': 'previous_not_observed',
                    'r9': 'compared', 's0': 'unit_changed', 's1': 'compared'}
        self.assertEqual(self.deltas(scope=flag), expected)
        items = {row['run_id']: row for row in self.history(scope=flag)['items']}
        self.assertEqual(list(items), sorted(expected, reverse=True))
        fields = ('state', 'covered', 'measured', 'percent', 'unit', 'carried_from', 'recorded')
        for run, values in (('r1', ('observed', 2, 3, '66.66', 'lines', None, True)),
                            ('r2', ('missing', None, None, None, None, None, True)),
                            ('r4', ('carried', None, None, None, 'lines', C, True)),
                            ('r5', ('incomplete', None, None, None, 'lines', None, True)),
                            ('r7', ('missing', None, None, None, None, None, False)),
                            ('s1', ('observed', 0, 0, None, 'statements', None, True))):
            self.assertEqual(tuple(items[run][name] for name in fields), values, run)
        def change(run):
            return tuple(items[run]['delta'][name] for name in ('covered', 'measured', 'percent_points', 'direction'))
        self.assertEqual(change('r1'), (1, 0, '33.33', 'up'))
        self.assertEqual(change('r9'), (-2, 3, '-83.33', 'down'))
        self.assertEqual(change('s1'), (-1, -6, None, None))
        for limit in (1, 2, 5, 11, 12):  # Deltas do not depend on page boundaries.
            self.assertEqual(self.pages('history', 'demo', 'org/app', 'main', 'flag:unit', limit=limit),
                             list(items.values()))

    def test_a_change_too_small_to_print_keeps_its_direction(self):
        self.put(evidence('r1', 0, [scope(10**15 - 1, 10**15)]), evidence('r2', 1, [scope(10**15 - 2, 10**15)]))
        delta = self.history()['items'][0]['delta']
        self.assertEqual((delta['covered'], delta['percent_points'], delta['direction']), (-1, '0.00', 'down'))

    def test_equal_timestamps_are_not_compared(self):
        self.put(evidence('r0', 0), evidence('r1', 1), evidence('r2', 1), evidence('r3', 2), evidence('r4', 3))
        expected = {'r0': 'no_previous_run_in_window', 'r1': 'timestamp_not_unique', 'r2': 'timestamp_not_unique',
                    'r3': 'timestamp_not_unique', 'r4': 'compared'}
        self.assertEqual(self.deltas(), expected)
        for limit in (1, 2, 3):
            self.assertEqual({row['run_id']: row['delta'].get('reason', 'compared') for row in
                              self.pages('history', 'demo', 'org/app', 'main', 'total', limit=limit)}, expected)

    def test_window_and_other_branches_are_not_neighbours(self):
        self.put(evidence('r0', 0), evidence('x1', 1, branch='dev'), evidence('r2', 2), evidence('r3', 3))
        self.assertEqual(self.deltas(since=when(2)), {'r2': 'no_previous_run_in_window', 'r3': 'compared'})
        self.assertEqual(self.deltas(until=when(3)), {'r0': 'no_previous_run_in_window', 'r2': 'compared'})


class PaginationTests(StoreCase):
    def fill(self):
        self.put(*(evidence(f'r{n % 6}', n // 4, repository=f'org/{n // 6}', project=f'p{n % 2}') for n in range(24)))
        self.put(*(evidence('r0', minute, repository='org/0', project='p0') for minute in range(1, 6)), result='conflict')

    def test_every_item_appears_exactly_once(self):
        self.fill()
        for limit in (1, 2, 3, 7, 12):
            for order in ('asc', 'desc'):
                rows = self.pages('runs', 'p0', limit=limit, order=order)
                keys = [(row['observed_at'], row['run_id'], row['repository']) for row in rows]
                expected = sorted((when(n // 4), f'r{n % 6}', f'org/{n // 6}') for n in range(0, 24, 2))
                self.assertEqual(keys, expected if order == 'asc' else expected[::-1])
            self.assertEqual([(row['project'], row['repository']) for row in self.pages('projects', limit=limit)],
                             [(f'p{p}', f'org/{r}') for p in range(2) for r in range(4)])
            self.assertEqual([row['rejected']['observed_at'] for row in self.pages('conflicts', 'p0', limit=limit)],
                             [when(minute) for minute in range(5, 0, -1)])
            self.assertEqual([row['run_id'] for row in self.pages('tests', 'p0', 'org/0', 'main', limit=limit)],
                             ['r4', 'r2', 'r0'])

    def test_rows_added_between_pages_do_not_disturb_earlier_ones(self):
        self.put(*(evidence(f'r{n}', n) for n in range(1, 6)))
        first = self.ask('runs', 'demo', limit=2)
        self.put(evidence('r9', 9), evidence('r0', 0))
        rest = self.ids('runs', 'demo', cursor=first['next_cursor'])
        self.assertEqual([row['run_id'] for row in first['items']] + rest, ['r5', 'r4', 'r3', 'r2', 'r1', 'r0'])

    def test_a_page_ends_early_at_the_byte_budget(self):
        self.put(*(evidence(f'r{n}', n, [scope(n, 10)]) for n in range(7)))
        complete = self.history()['items']
        with mock.patch.object(store, 'MAX_PAGE_EVIDENCE_BYTES', 1500):
            page = self.history()
            self.assertTrue(0 < len(page['items']) < 7 and page['next_cursor'])
            self.assertEqual(self.pages('history', 'demo', 'org/app', 'main', 'total', limit=200), complete)

    def test_cursors_are_bound_to_their_query(self):
        self.fill()
        cursor = self.ask('runs', 'p0', limit=1)['next_cursor']
        self.assertEqual(len(self.ask('runs', 'p0', limit=5, cursor=cursor)['items']), 5)
        for kwargs in ({'order': 'asc'}, {'repository': 'org/0'}, {'branch': 'main'}, {'gate': 'passed'}, {'commit': A},
                       {'since': when(0)}, {'until': when(50)}, {'run_id': 'r0'}):
            self.refuses('^cursor ', self.ask, 'runs', 'p0', cursor=cursor, **kwargs)
        self.refuses('^cursor ', self.ask, 'runs', 'p1', cursor=cursor)
        self.refuses('^cursor ', self.ask, 'projects', cursor=cursor)
        self.refuses('^cursor ', self.ask, 'conflicts', 'p0', cursor=cursor)
        series = self.ask('history', 'p0', 'org/0', 'main', 'total', limit=1)['next_cursor']
        self.refuses('^cursor ', self.ask, 'history', 'p0', 'org/0', 'main', 'flag:x', cursor=series)
        self.refuses('^cursor ', self.ask, 'tests', 'p0', 'org/0', 'main', cursor=series)

    def test_damaged_cursors_are_refused(self):
        self.fill()
        cursor = self.ask('runs', 'p0', limit=1)['next_cursor']
        version, tag, key = json.loads(base64.urlsafe_b64decode(cursor + '=' * (-len(cursor) % 4)))

        def pack(value):
            return base64.urlsafe_b64encode(json.dumps(value, separators=(',', ':')).encode()).decode().rstrip('=')
        self.assertEqual(pack([version, tag, key]), cursor)
        for bad in ('', 'x', '!!!!', cursor + 'A', cursor + '=', cursor[:-2], cursor + '\n', '\u00e9' * 8, 'A' * 5000, 7, b'x',
                    pack([version, tag, [when(1), *key[1:]]]), pack([2, tag, key]), pack([True, tag, key]), pack([version, tag]),
                    pack([version, tag, [key[0], 1, key[2]]]), pack({}), pack('[' * 1000)):
            with self.subTest(str(bad)[:20]):
                self.refuses('^cursor ', self.ask, 'runs', 'p0', cursor=bad)


class LimitTests(StoreCase):
    def test_run_and_conflict_limits(self):
        with mock.patch.multiple(store, MAX_RUNS=2, MAX_CONFLICTS=3, MAX_CONFLICTS_PER_RUN=2):
            self.put(evidence('r1'), evidence('r2'))
            before = self.snapshot()
            self.refuses('run limit', store.ingest, self.db, evidence('r3'))
            self.assertEqual(self.snapshot(), before)
            self.put(evidence('r1'), result='duplicate')
            self.put(evidence('r1', 1), evidence('r1', 2), result='conflict')
            self.refuses('conflict limit', store.ingest, self.db, evidence('r1', 3))
            self.put(evidence('r1', 1), evidence('r2', 1), result='conflict')
            self.refuses('conflict limit', store.ingest, self.db, evidence('r2', 2))
            self.assertEqual(len(self.ask('conflicts', 'demo')['items']), 3)
        with mock.patch.multiple(store, MAX_RUNS=0, MAX_CONFLICTS=0, MAX_STORE_BYTES=0):
            self.assertEqual(self.ids('runs', 'demo'), ['r2', 'r1'])

    def test_byte_limits(self):
        item = evidence()
        size = len(json.dumps(item, separators=(',', ':')))
        with mock.patch.object(store, 'MAX_EVIDENCE_BYTES', size - 1):
            self.refuses('stored size limit', store.ingest, self.db, item)
        bound = self.db.stat().st_size + 200_000
        with mock.patch.object(store, 'MAX_STORE_BYTES', bound):
            stored = 0
            while stored < 1000:
                try:
                    store.ingest(self.db, evidence(f'r{stored}', scopes=[
                        scope(1, 2, name=f'flag:f{n:03d}') for n in range(100)] + [scope(1, 2)]))
                except store.StoreError as error:
                    self.assertRegex(str(error), 'size limit')
                    break
                stored += 1
            self.assertGreater(stored, 2)
            self.assertLessEqual(self.db.stat().st_size, bound)
        self.assertEqual(len(self.ids('runs', 'demo')), stored)

    def test_the_largest_valid_envelope_can_be_read_back(self):
        item = evidence(scopes=[scope(10**15, 10**15, name='flag:' + f'f{n:03d}'.ljust(128, 'x')) for n in range(511)]
                        + [scope(1, 2)])
        spare = 1024 * 1024 - len(json.dumps(item, separators=(',', ':')))
        extra = {'role': 'junit-report', 'sha256': sha(0), 'bytes': 1}
        count = spare // (len(json.dumps(extra, separators=(',', ':'))) + 1) - 2
        item['tests'] = {'state': 'incomplete', **dict.fromkeys(('records', 'passed', 'failed', 'error', 'skipped', 'unknown'), 0)}
        item['sources'] = [{**extra, 'sha256': value} for value in sorted(sha(n) for n in range(count))] + item['sources']
        self.assertGreater(len(json.dumps(item, separators=(',', ':'))), 1024 * 1024 - 1000)
        self.put(item)
        row, = self.ask('run', 'demo', 'org/app', 'r1')['items']
        self.assertEqual((row['sources'], len(row['scopes'])), (item['sources'], 512))


class MigrationTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.old = self.root / 'v1.sqlite'
        store._create(self.old, 1)
        self.items = [evidence(f'r{n}', n, commit=(A, B)[n % 2]) for n in range(150)]
        connection = sqlite3.connect(self.old)
        with connection:
            for item in self.items:
                raw = json.dumps(item, sort_keys=True, separators=(',', ':'))
                connection.execute(f"INSERT INTO runs VALUES ({','.join('?' * len(store._RUN_COLUMNS))})",
                                   (*store._facts(item, digest(item)), raw))
        connection.close()

    def test_old_store_is_never_upgraded_implicitly(self):
        before = self.old.read_bytes()
        self.refuses('explicit migrate', self.ask, 'projects', db=self.old)
        self.refuses('explicit migrate', store.ingest, self.old, self.items[0])
        self.assertEqual(self.old.read_bytes(), before)

    def test_migration_equals_a_fresh_store(self):
        rows = self.sql('SELECT * FROM runs ORDER BY run_id', db=self.old)
        self.assertEqual(store.migrate_store(self.old), {'result': 'migrated', 'from_version': 1, 'schema_version': 2})
        after = self.old.read_bytes()
        self.assertEqual(store.migrate_store(self.old), {'result': 'unchanged', 'from_version': 2, 'schema_version': 2})
        self.assertEqual(self.old.read_bytes(), after)
        self.assertEqual(self.sql('SELECT * FROM runs ORDER BY run_id', db=self.old), rows)
        self.put(*self.items)
        names = 'SELECT type,name,sql FROM sqlite_master ORDER BY name'
        self.assertEqual(self.sql(names, db=self.old), self.sql(names))
        self.assertEqual(self.ask('runs', 'demo', limit=200, db=self.old), self.ask('runs', 'demo', limit=200))
        self.put(evidence('r1', 9), db=self.old, result='conflict')

    def test_a_failing_statement_rolls_back(self):
        before = self.old.read_bytes()
        with mock.patch.object(store, '_MIGRATION_V2', (*store._MIGRATION_V2, ('table', 'x', 'CREATE TABLE runs(x)'))):
            self.refuses('failed', store.migrate_store, self.old)
        self.assertEqual(self.old.read_bytes(), before)
        self.assertEqual(store.migrate_store(self.old)['result'], 'migrated')

    @unittest.skipUnless(sys.platform.startswith('linux'), 'uses a Linux file size limit')
    def test_a_real_write_error_rolls_back(self):
        before = self.old.read_bytes()
        code = '''
            import resource, sys, coverwhy_service_store as store
            resource.setrlimit(resource.RLIMIT_FSIZE, (int(sys.argv[2]),) * 2)
            try: store.migrate_store(sys.argv[1])
            except store.StoreError as error: print(error)
        '''
        done = subprocess.run([sys.executable, '-c', textwrap.dedent(code), str(self.old), str(len(before))],
                              cwd=HERE, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ''))
        self.assertRegex(done.stdout, 'no partial change was kept')
        self.assertEqual(self.old.read_bytes(), before)
        self.assertEqual(store.migrate_store(self.old)['result'], 'migrated')


class ProcessTests(StoreCase):
    def spawn(self, code, *args):
        child = subprocess.Popen([sys.executable, '-c', textwrap.dedent(code), *map(str, args)], cwd=HERE,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

        def close():
            if child.poll() is None:
                child.kill()
            child.communicate()
        self.addCleanup(close)
        return child

    WRITER = '''
        import json, sys, coverwhy_service_store as store
        for line in sys.stdin:
            print(store.ingest(sys.argv[1], json.loads(line))['result'], flush=True)
    '''

    def test_concurrent_writers_and_readers(self):
        items = [[evidence(f'w{w}-{n}', n) for n in range(25)] for w in range(4)]
        shared = evidence('shared', 30)
        writers = [self.spawn(self.WRITER, self.db) for _ in items]
        reader = '''
            import sys, coverwhy_service_store as store
            seen = 0
            while seen < 101:
                with store.open_reader(sys.argv[1]) as reader:
                    rows = reader.projects()['items']
                    page = reader.runs('demo', limit=200)['items']
                count = rows[0]['runs'] if rows else 0
                assert seen <= count <= len(page) <= 101, (seen, count, len(page))
                seen = count
            print(seen)
        '''
        readers = [self.spawn(reader, self.db) for _ in range(2)]
        for writer, mine in zip(writers, items):
            writer.stdin.write(''.join(json.dumps(item) + '\n' for item in [*mine, shared]))
            writer.stdin.close()
            writer.stdin = None
        results = [writer.communicate(timeout=120) for writer in writers]
        self.assertEqual([error for _, error in results], [''] * 4)
        words = ' '.join(out for out, _ in results).split()
        self.assertEqual((words.count('stored'), words.count('duplicate'), len(words)), (101, 3, 104))
        self.assertEqual([child.communicate(timeout=120) for child in readers], [('101\n', '')] * 2)
        expected = {digest(item) for mine in items for item in mine} | {digest(shared)}
        self.assertEqual({row['digest'] for row in self.ask('runs', 'demo', limit=200)['items']}, expected)

    def test_racing_contradictions_keep_exactly_one(self):
        items = [evidence('race', minute) for minute in range(4)]
        writers = [self.spawn(self.WRITER, self.db) for _ in items]
        for writer, item in zip(writers, items):
            writer.stdin.write(json.dumps(item) + '\n')
            writer.stdin.flush()
        results = [writer.stdout.readline().strip() for writer in writers]
        self.assertEqual(sorted(results), ['conflict'] * 3 + ['stored'])
        run, = self.ask('run', 'demo', 'org/app', 'race')['items']
        self.assertEqual(run['digest'], digest(items[results.index('stored')]))
        self.assertEqual({row['digest'] for row in run['rejected']} | {run['digest']}, {digest(item) for item in items})

    def crash_during_transaction(self):
        """Kill a writer whose uncommitted pages already reached the store file."""
        child = self.spawn('''
            import sys, time, coverwhy_service_store as store
            with store._write(sys.argv[1], store.VERSION) as db:
                db.execute('PRAGMA cache_size=1')
                db.execute("UPDATE runs SET evidence='torn'||evidence")
                db.execute("DELETE FROM runs WHERE run_id='r1'")
                print('ready', flush=True)
                time.sleep(120)
        ''', self.db)
        self.assertEqual(child.stdout.readline(), 'ready\n')
        child.kill()
        child.wait(timeout=30)
        self.assertGreater((self.root / 'store.sqlite-journal').stat().st_size, 512)

    @unittest.skipUnless(POSIX, 'kill semantics verified on POSIX only')
    def test_killed_transaction_is_undone_on_the_next_open(self):
        self.put(*(evidence(f'r{n}', n) for n in range(40)))
        before, clean = self.snapshot(), self.db.read_bytes()
        for action in ('read', 'ingest', 'open reader'):
            with self.subTest(action):
                if action == 'open reader':  # Opened before the crash, used after it.
                    with store.open_reader(self.db) as reader:
                        self.crash_during_transaction()
                        self.assertEqual(reader.projects(200), before[0])
                else:
                    self.crash_during_transaction()
                    self.assertNotEqual(self.db.read_bytes(), clean)
                    if action == 'ingest':
                        self.put(evidence('r1', 1), result='duplicate')
                self.assertEqual(self.snapshot(), before)
                self.assertFalse((self.root / 'store.sqlite-journal').exists())
                self.assertEqual(self.sql('PRAGMA integrity_check'), [[('ok',)]])
        self.put(evidence('after', 300))

    @unittest.skipUnless(sys.platform.startswith('linux'), 'uses a Linux file size limit')
    def test_kill_inside_commit(self):
        """SIGXFSZ ends the writer when COMMIT first extends the store file."""
        self.put(*(evidence(f'r{n}', n) for n in range(20)))
        before, size = self.snapshot(), self.db.stat().st_size
        child = self.spawn('''
            import json, resource, signal, sys, coverwhy_service_store as store
            signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            resource.setrlimit(resource.RLIMIT_FSIZE, (int(sys.argv[2]),) * 2)
            store.ingest(sys.argv[1], json.loads(sys.stdin.read()))
        ''', self.db, size)
        big = evidence('big', 30, [scope(1, 2, name=f'flag:f{n:03d}') for n in range(300)] + [scope(1, 2)])
        child.communicate(json.dumps(big), timeout=60)
        self.assertEqual(child.returncode, -signal.SIGXFSZ)
        self.assertTrue((self.root / 'store.sqlite-journal').exists())
        header = self.db.read_bytes()[:100]
        self.assertGreater(int.from_bytes(header[28:32], 'big') * int.from_bytes(header[16:18], 'big'), size)
        self.assertEqual(self.snapshot(), before)
        self.put(big)

    @unittest.skipUnless(POSIX, 'kill semantics verified on POSIX only')
    def test_acknowledged_runs_survive_a_kill(self):
        accepted = 0
        for round_number in range(4):
            child = self.spawn(self.WRITER, self.db)
            batch = [evidence(f'k{round_number}-{n}', n) for n in range(400)]
            child.stdin.write(''.join(json.dumps(item) + '\n' for item in batch))
            child.stdin.flush()
            acknowledged = 5 + round_number
            for _ in range(acknowledged):
                self.assertEqual(child.stdout.readline(), 'stored\n')
            child.kill()
            child.wait(timeout=30)
            for item in batch[:acknowledged]:
                self.put(item, result='duplicate')
            count = self.ask('projects')['items'][0]['runs']
            self.assertGreaterEqual(count, accepted + acknowledged)
            accepted = count
            self.assertEqual(self.sql('PRAGMA integrity_check'), [[('ok',)]])

    def test_opening_a_store_keeps_locks_of_other_threads(self):
        # On POSIX a plain open()/close() of the file would drop them.
        self.put(evidence())
        probe = ('import sqlite3, sys\n'
                 'db = sqlite3.connect(sys.argv[1], timeout=0, isolation_level=None)\n'
                 'try: db.execute("DELETE FROM conflicts"); db.execute("BEGIN EXCLUSIVE"); print("acquired")\n'
                 'except sqlite3.OperationalError: print("locked")\n')

        def attempt():
            return subprocess.run([sys.executable, '-c', probe, str(self.db)], capture_output=True, text=True,
                                  timeout=30).stdout
        with store.open_reader(self.db) as reader, reader._snapshot() as db:
            self.assertEqual(len(db.execute('SELECT run_id FROM runs').fetchall()), 1)
            self.assertEqual(attempt(), 'locked\n')
            with ThreadPoolExecutor(1) as pool:
                pool.submit(self.ask, 'projects').result()
            self.assertEqual(attempt(), 'locked\n')
        self.assertEqual(attempt(), 'acquired\n')

    def test_a_long_transaction_makes_others_report_busy(self):
        self.put(evidence())
        holder = sqlite3.connect(self.db, isolation_level=None)
        self.addCleanup(holder.close)
        holder.execute('BEGIN EXCLUSIVE')
        with mock.patch.object(store, 'BUSY_TIMEOUT_SECONDS', 0.05):
            self.refuses('busy', store.ingest, self.db, evidence('r2'))
            self.refuses('busy', self.ask, 'projects')
        holder.execute('ROLLBACK')
        self.put(copy.deepcopy(evidence('r2')))


if __name__ == '__main__':
    unittest.main()
