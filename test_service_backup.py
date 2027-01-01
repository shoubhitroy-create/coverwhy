"""Actual local SQLite copy, whole-snapshot and CLI acceptance controls."""
from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import unittest
from unittest import mock

import coverwhy_service_backup as backup
import coverwhy_service_contract as contract
import coverwhy_service_store as store
from test_service_store import B, HERE, StoreCase, evidence, scope


class BackupTests(StoreCase):
    def cli(self, command, source, destination):
        return subprocess.run([sys.executable, '-m', 'coverwhy_service', command, '--db', str(source),
                               '--out', str(destination)], cwd=HERE, capture_output=True, timeout=30)

    def assert_refused(self, source, destination, command='backup'):
        result = self.cli(command, source, destination)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, b'')
        self.assertNotIn(str(self.root).encode(), result.stderr)

    def test_backup_restore_real_cli_all_query_bytes(self):
        self.put(evidence('r1'), evidence('r2', 1, scopes=[scope(3, 4, name='flag:unit'), scope(10, 12)]),
                 evidence('r3', 3, project='second', native='failed'))
        self.put(evidence('r2', 2, commit=B), result='conflict')
        self.put(evidence('r2', 2, native='failed'), result='conflict')
        before = self.db.read_bytes()
        exported, restored = self.root / 'saved.sqlite', self.root / 'restored.sqlite'
        for command, source, destination in [('backup', self.db, exported), ('restore', exported, restored)]:
            result = self.cli(command, source, destination)
            self.assertEqual(result.returncode, 0, result.stderr)
            receipt = json.loads(result.stdout)
            self.assertEqual((receipt['runs'], receipt['conflicts'], receipt['scopes']), (3, 2, 4))
            self.assertEqual(receipt['store_schema_version'], 2)
            self.assertEqual(receipt['sha256'], hashlib.sha256(destination.read_bytes()).hexdigest())
            self.assertEqual(receipt['database_bytes'], destination.stat().st_size)
            self.assertEqual(destination.stat().st_nlink, 1)
            if os.name == 'posix':
                self.assertEqual(destination.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.snapshot(), self.snapshot(db=exported))
        self.assertEqual(self.snapshot(), self.snapshot(db=restored))
        cases = [
            ['projects'], ['runs', '--project', 'demo'], ['runs', '--project', 'demo', '--gate', 'passed'],
            ['run', '--project', 'demo', '--repository', 'org/app', '--run-id', 'r2'],
            ['history', '--project', 'demo', '--repository', 'org/app', '--branch', 'main', '--scope', 'total'],
            ['tests', '--project', 'demo', '--repository', 'org/app', '--branch', 'main'],
            ['conflicts', '--project', 'demo'],
        ]
        for query in cases:
            replies = [subprocess.run([sys.executable, '-m', 'coverwhy_service', 'query', query[0], '--db',
                                      str(db), *query[1:]], cwd=HERE, capture_output=True, timeout=30)
                       for db in (self.db, exported, restored)]
            self.assertEqual([reply.returncode for reply in replies], [0, 0, 0], replies[0].stderr)
            self.assertEqual(replies[0].stdout, replies[1].stdout)
            self.assertEqual(replies[0].stdout, replies[2].stdout)
        self.assertFalse(list(self.root.glob('.coverwhy-copy-*')))

    def test_empty_store(self):
        destination = self.root / 'empty.sqlite'
        result = backup.copy_verified(self.db, destination)
        self.assertEqual((result['runs'], result['conflicts'], result['scopes']), (0, 0, 0))

    def test_refuse_existing_and_sidecar_paths(self):
        self.put(evidence())
        before = self.db.read_bytes()
        self.assert_refused(self.db, self.db)
        other = self.root / 'other'
        other.write_bytes(b'keep this')
        self.assert_refused(self.db, other, 'restore')
        self.assertEqual(other.read_bytes(), b'keep this')
        self.assertEqual(self.db.read_bytes(), before)
        for suffix in ('-wal', '-shm', '-journal'):
            destination = self.root / ('new' + suffix)
            sidecar = self.root / ('x' + suffix)
            sidecar.write_bytes(b'keep')
            self.assert_refused(self.db, destination)
            self.assert_refused(self.db, self.root / 'x')
            self.assertEqual(sidecar.read_bytes(), b'keep')
            self.assertFalse((self.root / 'x').exists())

    @unittest.skipUnless(os.name == 'posix', 'native symlink controls require POSIX')
    def test_symlink_hardlink_and_dangling_paths(self):
        self.put(evidence())
        link = self.root / 'link'
        link.symlink_to(self.db)
        self.assert_refused(self.db, link)
        self.assert_refused(link, self.root / 'copy')
        self.assertFalse((self.root / 'copy').exists())
        dangling = self.root / 'dangling'
        dangling.symlink_to(self.root / 'missing')
        self.assert_refused(self.db, dangling)
        self.assertTrue(dangling.is_symlink())
        self.assertFalse((self.root / 'missing').exists())
        hard = self.root / 'hard'
        os.link(self.db, hard)
        self.assert_refused(hard, self.root / 'copy')
        self.assert_refused(self.db, hard)
        self.assertEqual(self.db.stat().st_nlink, 2)

    def test_schema_versions_and_unrelated_database_are_not_migrated(self):
        old = self.root / 'old'
        store._create(old, 1)
        before = old.read_bytes()
        self.assert_refused(old, self.root / 'old-copy')
        self.assertEqual(old.read_bytes(), before)
        for name, sql in [('future', 'PRAGMA user_version=99'),
                          ('extra', 'CREATE TABLE surprise(x)'), ('wrong', 'PRAGMA application_id=99')]:
            source = self.root / name
            store.init_store(source)
            self.sql(sql, db=source)
            before = source.read_bytes()
            dest = self.root / (name + '-copy')
            self.assert_refused(source, dest)
            self.assert_refused(source, dest, 'restore')
            self.assertEqual(source.read_bytes(), before)
            self.assertFalse(dest.exists())

    def test_whole_store_corrupt_evidence_and_conflicts_fail_before_publishing(self):
        self.put(evidence('r1'), evidence('r2', 1))
        self.put(evidence('r2', 2, commit=B), result='conflict')
        mutations = {
            'digest': "UPDATE runs SET digest='" + '0'*64 + "' WHERE run_id='r2'",
            'copied_identity': "UPDATE runs SET branch='elsewhere' WHERE run_id='r2'",
            'copied_gate': "UPDATE runs SET policy_passes=7 WHERE run_id='r2'",
            'copied_sources': "UPDATE runs SET sources_digest=NULL WHERE run_id='r2'",
            'canonical_bytes': "UPDATE runs SET evidence=evidence || ' ' WHERE run_id='r2'",
            'orphan': "DELETE FROM runs WHERE run_id='r2'",
            'reason': "UPDATE conflicts SET reason='content_mismatch'",
            'rejected_digest': "UPDATE conflicts SET digest=(SELECT digest FROM runs WHERE run_id='r2')",
            'rejected_time': "UPDATE conflicts SET observed_at='impossible'",
        }
        initial = self.db.read_bytes()
        for name, mutation in mutations.items():
            with self.subTest(name=name):
                source = self.root / name
                source.write_bytes(initial)  # controlled closed fixture only
                self.sql(mutation, db=source)
                before = source.read_bytes()
                dest = self.root / (name + '-copy')
                self.assert_refused(source, dest)
                self.assert_refused(source, dest, 'restore')
                self.assertFalse(dest.exists())
                self.assertEqual(source.read_bytes(), before)
        source = self.root / 'invalid-child'
        source.write_bytes(initial)
        body = copy.deepcopy(evidence('r1'))
        body['scopes'][0]['covered'] = 11
        raw = contract.canonical(body)
        with sqlite3.connect(source) as db:
            db.execute('UPDATE runs SET evidence=?,digest=? WHERE run_id=?',
                       (raw.decode('ascii'), hashlib.sha256(raw).hexdigest(), 'r1'))
        self.assert_refused(source, self.root / 'child-copy')
        self.assertFalse((self.root / 'child-copy').exists())

    def test_index_damage_refused_even_when_schema_text_matches(self):
        self.put(evidence('r1'), evidence('r2', 1))
        # Deliberately alias two different index root pages. Schema text and
        # all canonical envelopes stay unchanged, but SQLite integrity fails.
        with sqlite3.connect(self.db) as db:
            db.execute('PRAGMA writable_schema=ON')
            db.execute("UPDATE sqlite_master SET rootpage=(SELECT rootpage FROM sqlite_master "
                       "WHERE name='runs_by_branch') WHERE name='runs_by_time'")
        before = self.db.read_bytes()
        destination = self.root / 'damaged'
        self.assert_refused(self.db, destination)
        self.assertFalse(destination.exists())
        self.assertEqual(self.db.read_bytes(), before)

    def test_bounded_validation_and_interrupted_backup_leave_no_destination(self):
        self.put(evidence())
        self.put(evidence(commit=B), result='conflict')
        before = self.db.read_bytes()
        target = self.root / 'target'
        for option, value in [('MAX_RUNS', 0), ('MAX_STORE_BYTES', 1), ('MAX_EVIDENCE_BYTES', 10),
                              ('MAX_CONFLICTS', 0), ('MAX_CONFLICTS_PER_RUN', 0)]:
            with self.subTest(option=option), mock.patch.object(store, option, value):
                with self.assertRaisesRegex(store.StoreError, 'limit'):
                    backup.copy_verified(self.db, target)
                self.assertFalse(target.exists())
        with mock.patch.object(backup, 'MAX_SECONDS', 0):
            with self.assertRaisesRegex(store.StoreError, 'limit'):
                backup.copy_verified(self.db, target)
        with mock.patch.object(backup, '_verify', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                backup.copy_verified(self.db, target)
        with mock.patch.object(backup.os, 'link', side_effect=OSError('injected')):
            with self.assertRaises(store.StoreError):
                backup.copy_verified(self.db, target)
        self.assertFalse(target.exists())
        self.assertFalse(list(self.root.glob('.coverwhy-copy-*')))
        self.assertEqual(self.db.read_bytes(), before)

    @unittest.skipUnless(os.name == 'posix', 'SIGKILL interruption control requires POSIX')
    def test_killed_child_mid_backup_never_publishes(self):
        self.put(evidence())
        destination = self.root / 'killed'
        before = self.db.read_bytes()
        code = ("import coverwhy_service_backup as b, coverwhy_service_store as s, sys, os, signal;"
                "original=s.init_store;"
                "s.init_store=lambda p:(original(p), os.kill(os.getpid(), signal.SIGKILL));"
                "b.copy_verified(sys.argv[1],sys.argv[2])")
        proc = subprocess.run([sys.executable, '-c', code, str(self.db), str(destination)],
                              cwd=HERE, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, -9)
        self.assertFalse(destination.exists())
        self.assertEqual(before, self.db.read_bytes())
        # Killed staging debris is deliberately not cleaned automatically.
        self.assertTrue(list(self.root.glob('.coverwhy-copy-*')))
        self.assertEqual(self.ids('runs', 'demo'), ['r1'])
        self.assertEqual(backup.copy_verified(self.db, destination)['runs'], 1)

    def test_publication_race_never_replaces_another_file(self):
        actual_link = os.link
        destination = self.root / 'target'
        def wins_race(source, target):
            Path(target).write_bytes(b'other creator won')
            return actual_link(source, target)
        with mock.patch.object(backup.os, 'link', side_effect=wins_race):
            with self.assertRaises(store.StoreError):
                backup.copy_verified(self.db, destination)
        self.assertEqual(destination.read_bytes(), b'other creator won')
        self.assertEqual(self.snapshot()[0]['items'], [])

    def test_concurrent_ingest_is_a_complete_before_or_after_snapshot(self):
        # Real separate-process writer starts while the source is copied.
        # The read-lock snapshot is pinned before destination setup.
        self.put(evidence('r1'))
        destination = self.root / 'copy'
        actual_init = store.init_store
        started = threading.Event()
        def writer():
            started.wait(10)
            code = ('import coverwhy_service_store as s; from test_service_store import evidence; '
                    'import sys; s.ingest(sys.argv[1], evidence("r2",1))')
            return subprocess.run([sys.executable, '-c', code, str(self.db)],
                                  cwd=HERE, capture_output=True, timeout=30)
        def start_writer(path):
            actual_init(path)
            started.set()
            # Wait for SQLite writer's rollback journal, which occurs before
            # its transaction can commit against the pinned shared lock.
            import time
            for _ in range(200):
                if (self.root / 'store.sqlite-journal').exists():
                    return
                time.sleep(.02)
            self.fail('concurrent writer did not enter transaction')
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(writer)
            with mock.patch.object(store, 'init_store', side_effect=start_writer):
                receipt = backup.copy_verified(self.db, destination)
            result = future.result(35)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(receipt['runs'], 1)
        self.assertEqual(self.ids('runs', 'demo'), ['r2', 'r1'])
        self.assertEqual(self.ids('runs', 'demo', db=destination), ['r1'])


if __name__ == '__main__':
    unittest.main()
