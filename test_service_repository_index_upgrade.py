"""Opt-in private repository-time index migration, actual SQLite and CLI controls."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import unittest

import coverwhy_service_backup as backup
import coverwhy_service_store as store
from test_service_store import B, HERE, StoreCase, evidence


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def contents(path):
    with sqlite3.connect(path) as db:
        runs = db.execute('SELECT * FROM runs ORDER BY project,repository,run_id').fetchall()
        conflicts = db.execute('SELECT * FROM conflicts ORDER BY project,repository,run_id,digest').fetchall()
        assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        version = db.execute('PRAGMA user_version').fetchone()[0]
    return version, runs, conflicts


def independent_fingerprint(path):
    h = hashlib.sha256(b'coverwhy-index-upgrade-logical-v1\0')
    with sqlite3.connect(path) as db:
        for raw, digest in db.execute('SELECT evidence,digest FROM runs ORDER BY project,repository,run_id'):
            assert hashlib.sha256(raw.encode('ascii')).hexdigest() == digest
            h.update(b'R' + bytes.fromhex(digest))
        rows = db.execute('SELECT project,repository,run_id,reason,branch,commit_sha,observed_at,digest '
                          'FROM conflicts ORDER BY project,repository,run_id,digest')
        for row in rows:
            data = json.dumps(row, ensure_ascii=True, separators=(',', ':'), sort_keys=True).encode('ascii')
            h.update(b'C' + len(data).to_bytes(4, 'big') + data)
    return h.hexdigest()


class RepositoryIndexUpgrade(StoreCase):
    def cli(self, *args, rc=0):
        p = subprocess.run([sys.executable, '-B', '-m', 'coverwhy_service', *map(str, args)],
                           cwd=HERE, capture_output=True, timeout=40)
        self.assertEqual(p.returncode, rc, p.stderr)
        if rc:
            self.assertFalse(p.stdout)
            self.assertNotIn(str(self.root).encode(), p.stderr)
            return None
        return json.loads(p.stdout)

    def saved(self):
        self.put(evidence('r1'), evidence('r2', 1, repository='org/other'))
        self.put(evidence('r1', 2, commit=B), result='conflict')
        saved = self.root / 'saved-v2.sqlite'
        receipt = self.cli('backup', '--db', self.db, '--out', saved)
        self.assertEqual(receipt['store_schema_version'], 2)
        self.assertEqual(contents(saved)[0], 2)
        return saved, receipt['sha256']

    def upgrade(self, source, pin, destination, rc=0):
        return self.cli('upgrade-repository-index', '--db', source, '--out', destination,
                        '--expect-source-sha256', pin, rc=rc)

    def test_actual_v2_to_v3_pinned_copy_and_query_parity(self):
        saved, pin = self.saved()
        upgraded = self.root / 'indexed.sqlite'
        receipt = self.upgrade(saved, pin, upgraded)
        self.assertEqual(receipt['source_store_schema_version'], 2)
        self.assertEqual(receipt['store_schema_version'], 3)
        self.assertEqual(receipt['source_sha256'], pin)
        self.assertIs(receipt['source_sha256_verified'], True)
        self.assertEqual(receipt['sha256'], sha(upgraded))
        self.assertNotEqual(receipt['sha256'], pin)
        self.assertEqual(sha(saved), pin)
        self.assertEqual((receipt['runs'], receipt['conflicts'], receipt['scopes']), (2, 1, 2))
        self.assertEqual(contents(saved)[1:], contents(upgraded)[1:])
        self.assertEqual(receipt['logical_sha256'], independent_fingerprint(saved))
        self.assertEqual(receipt['logical_sha256'], independent_fingerprint(upgraded))
        for args in (('projects',), ('runs', '--project', 'demo', '--repository', 'org/app'),
                     ('run', '--project', 'demo', '--repository', 'org/app', '--run-id', 'r1'),
                     ('conflicts', '--project', 'demo'),
                     ('history', '--project', 'demo', '--repository', 'org/app', '--branch', 'main', '--scope', 'total')):
            self.assertEqual(self.cli('query', args[0], '--db', saved, *args[1:]),
                             self.cli('query', args[0], '--db', upgraded, *args[1:]))
        # W20's scoped read-only facade inherits the active schema check;
        # the operator-supplied work deadline remains active for both schemas.
        from coverwhy_service_scoped import LocalScope, ScopedLocalQueries
        scope = LocalScope('demo', 'org/app')
        deadline = time.monotonic() + 10
        before_scoped = ScopedLocalQueries(saved, scope, deadline).query('runs', {'limit': '1'})
        after_scoped = ScopedLocalQueries(upgraded, scope, deadline).query('runs', {'limit': '1'})
        self.assertEqual(before_scoped, after_scoped)
        with sqlite3.connect(upgraded) as db:
            sql = db.execute("SELECT sql FROM sqlite_master WHERE name='runs_by_repository_time'").fetchone()[0]
            self.assertEqual(sql, store._MIGRATION_V3[0][2])
        # Both legacy and opt-in schemas remain writable and normal migration
        # never silently upgrades v2 or downgrades v3.
        self.put(evidence('r1'), db=upgraded, result='duplicate')
        self.put(evidence('r3', 3), db=upgraded)
        self.assertEqual(self.cli('migrate', '--db', upgraded)['to_version'], 3)
        self.assertEqual(self.cli('migrate', '--db', saved)['to_version'], 2)
        for cmd, input_path in (('backup', upgraded), ('restore', upgraded)):
            dest = self.root / f'v3-{cmd}.sqlite'
            result = self.cli(cmd, '--db', input_path, '--out', dest)
            self.assertEqual(result['store_schema_version'], 3)
            self.assertEqual(contents(dest), contents(upgraded))
        v3_portable = self.root / 'v3-pinned.sqlite'
        r = self.cli('restore', '--db', upgraded, '--out', v3_portable,
                     '--expect-source-sha256', sha(upgraded))
        self.assertTrue(r['source_sha256_verified'])
        self.assertEqual(sha(upgraded), sha(v3_portable))
        self.assertEqual(contents(v3_portable), contents(upgraded))

    def test_refusals_no_inplace_missing_pin_schema_spoof_and_already_v3(self):
        source, pin = self.saved()
        out = self.root / 'target.sqlite'
        self.cli('upgrade-repository-index', '--db', source, '--out', out, rc=2)
        self.upgrade(source, 'a'*64, out, rc=2)
        self.upgrade(source, pin, source, rc=2)
        self.assertFalse(out.exists())
        self.assertEqual(sha(source), pin)
        out.write_bytes(b'keep')
        self.upgrade(source, pin, out, rc=2)
        self.assertEqual(out.read_bytes(), b'keep')
        out.unlink()
        old = self.root / 'v1.sqlite'
        store._create(old, 1)
        self.upgrade(old, sha(old), out, rc=2)
        self.assertFalse(out.exists())
        self.assertEqual(self.cli('migrate', '--db', old)['to_version'], 2)
        spoof = self.root / 'spoof.sqlite'
        shutil.copyfile(source, spoof)
        with sqlite3.connect(spoof) as db:
            db.execute('PRAGMA user_version=3')
        spoof_sha = sha(spoof)
        self.upgrade(spoof, spoof_sha, out, rc=2)
        self.cli('query', 'projects', '--db', spoof, rc=2)
        self.cli('restore', '--db', spoof, '--out', out, '--expect-source-sha256', spoof_sha, rc=2)
        self.assertEqual(sha(spoof), spoof_sha)
        self.assertFalse(out.exists())
        self.upgrade(source, pin, out)
        other = self.root / 'next.sqlite'
        self.upgrade(out, sha(out), other, rc=2)
        self.assertFalse(other.exists())
        self.assertEqual(sha(source), pin)
        self.assertFalse(list(self.root.glob('.coverwhy-copy-*')))

    @unittest.skipUnless(os.name == 'posix', 'native SIGKILL interruption control requires POSIX')
    def test_interrupted_private_transaction_before_commit(self):
        saved, pin = self.saved()
        dest = self.root / 'interrupted.sqlite'
        code = (
            'import os,signal,sys;import coverwhy_service_store as s;import coverwhy_service_backup as b;'
            'old=s._check_schema;\n'
            'def checked(db, expected):\n'
            ' result=old(db,expected)\n'
            ' if expected==s.INDEXED_VERSION: os.kill(os.getpid(),signal.SIGKILL)\n'
            ' return result\n'
            's._check_schema=checked;'
            'b.copy_verified(sys.argv[1],sys.argv[2],expected_source_sha256=sys.argv[3],upgrade_repository_index=True)')
        p = subprocess.run([sys.executable, '-B', '-c', code, str(saved), str(dest), pin],
                           cwd=HERE, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, -9, p.stderr)
        self.assertFalse(dest.exists())
        self.assertEqual(sha(saved), pin)
        self.assertTrue(list(self.root.glob('.coverwhy-copy-*')))
        receipt = self.upgrade(saved, pin, dest)
        self.assertEqual(receipt['logical_sha256'], independent_fingerprint(saved))
        self.assertEqual(contents(saved)[1:], contents(dest)[1:])

    def test_pinned_corrupted_backup_or_migration_verification_mismatch_refused(self):
        saved, pin = self.saved()
        malformed = self.root / 'bad.sqlite'
        shutil.copyfile(saved, malformed)
        with sqlite3.connect(malformed) as db:
            db.execute("UPDATE runs SET digest=? WHERE run_id='r1'", ('0'*64,))
        out = self.root / 'refused.sqlite'
        self.upgrade(malformed, sha(malformed), out, rc=2)
        self.assertFalse(out.exists())
        original = backup._verify
        def altered(stage, end, **kw):
            receipt = original(stage, end, **kw)
            if receipt['store_schema_version'] == 3:
                receipt['logical_sha256'] = '0'*64
            return receipt
        from unittest import mock
        with mock.patch.object(backup, '_verify', side_effect=altered):
            with self.assertRaisesRegex(store.StoreError, 'damaged'):
                backup.copy_verified(saved, out, expected_source_sha256=pin, upgrade_repository_index=True)
        self.assertFalse(out.exists())
        self.assertFalse(list(self.root.glob('.coverwhy-copy-*')))
        self.assertEqual(sha(saved), pin)
