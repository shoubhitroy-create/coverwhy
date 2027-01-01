"""Actual CLI restore of independently pinned closed portable backups."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import unittest

import coverwhy_service_backup as backup
from test_service_store import B, HERE, StoreCase, evidence


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PinnedPortableRestore(StoreCase):
    def cli(self, source, destination, pin=None, *extra, expected=0):
        args = [sys.executable, '-m', 'coverwhy_service', 'restore', '--db', str(source), '--out', str(destination)]
        if pin is not None:
            args.extend(['--expect-source-sha256', pin])
        result = subprocess.run([*args, *extra], cwd=HERE, capture_output=True, timeout=30, check=False)
        self.assertEqual(result.returncode, expected, result.stderr)
        if expected:
            self.assertFalse(result.stdout)
            self.assertNotIn(str(self.root).encode(), result.stderr)
            return None
        return json.loads(result.stdout)

    def saved(self):
        self.put(evidence('r1'))
        self.put(evidence('r1', 2, commit=B), result='conflict')
        dest = self.root / 'portable.sqlite'
        receipt = backup.copy_verified(self.db, dest)
        self.assertEqual(receipt['sha256'], sha(dest))
        return dest, receipt['sha256']

    def test_exact_bytes_and_coherent_substitution(self):
        source, pin = self.saved()
        before = source.read_bytes()
        output = self.root / 'restored.sqlite'
        receipt = self.cli(source, output, pin)
        self.assertEqual((receipt['source_sha256'], receipt['sha256']), (pin, pin))
        self.assertIs(receipt['source_sha256_verified'], True)
        self.assertEqual(output.read_bytes(), before)
        self.assertEqual(self.snapshot(db=source), self.snapshot(db=output))
        self.assertEqual(source.read_bytes(), before)
        if os.name == 'posix':
            self.assertEqual(output.stat().st_mode & 0o777, 0o600)
        # A coherent alternate valid state is allowed by the documented
        # unpinned route; a separately saved exact backup pin distinguishes it.
        substituted = self.root / 'alternate.sqlite'
        shutil.copyfile(source, substituted)
        alt = copy.deepcopy(evidence('r1'))
        alt['identity']['branch'] = 'alternate'
        raw = json.dumps(alt, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
        digest = hashlib.sha256(raw.encode('ascii')).hexdigest()
        with sqlite3.connect(substituted) as db:
            db.execute('UPDATE runs SET branch=?,digest=?,evidence=?', ('alternate', digest, raw))
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone(), ('ok',))
        old = self.root / 'unpinned.sqlite'
        self.cli(substituted, old)
        self.assertEqual(self.ask('run', 'demo', 'org/app', 'r1', db=old)['items'][0]['branch'], 'alternate')
        refused = self.root / 'refused.sqlite'
        self.cli(substituted, refused, pin, expected=2)
        self.assertFalse(refused.exists())
        self.assertNotEqual(sha(substituted), pin)

    def test_repin_corruption_and_portable_boundary(self):
        source, pin = self.saved()
        target = self.root / 'target.sqlite'
        for suffix in ('-wal', '-shm', '-journal'):
            side = Path(str(source) + suffix)
            side.write_bytes(b'controlled sidecar')
            self.cli(source, target, pin, expected=2)
            self.assertFalse(target.exists())
            self.assertEqual(side.read_bytes(), b'controlled sidecar')
            side.unlink()
        for malformed in ('', 'a'*63, 'A'*64, 'a'*65, 'abc'):
            self.cli(source, target, malformed, expected=2)
            self.assertFalse(target.exists())
        self.cli(source, target, pin, '--expect-source-sha256', pin, expected=2)
        self.assertFalse(target.exists())
        self.cli(source, target, 'b'*64, expected=2)
        self.assertFalse(target.exists())
        corrupt = self.root / 'corrupt.sqlite'
        shutil.copyfile(source, corrupt)
        with sqlite3.connect(corrupt) as db:
            db.execute('UPDATE runs SET sources_digest=NULL')
        self.cli(corrupt, target, sha(corrupt), expected=2)
        self.assertFalse(target.exists())
        target.write_bytes(b'keep')
        self.cli(source, target, pin, expected=2)
        self.assertEqual(target.read_bytes(), b'keep')

    @unittest.skipUnless(os.name == 'posix', 'link and signal control requires POSIX')
    def test_links_and_killed_private_stage_never_publish(self):
        source, pin = self.saved()
        target = self.root / 'interrupted.sqlite'
        alias = self.root / 'alias.sqlite'
        os.link(source, alias)
        self.cli(alias, target, pin, expected=2)
        alias.unlink()
        alias.symlink_to(source)
        self.cli(alias, target, pin, expected=2)
        alias.unlink()
        before = source.read_bytes()
        code = ('import coverwhy_service_backup as b, sys, os, signal;'
                'b._verify=lambda *args:os.kill(os.getpid(), signal.SIGKILL);'
                'b.copy_verified(sys.argv[1],sys.argv[2],expected_source_sha256=sys.argv[3])')
        child = subprocess.run([sys.executable, '-c', code, str(source), str(target), pin], cwd=HERE,
                               capture_output=True, timeout=30, check=False)
        self.assertEqual(child.returncode, -9)
        self.assertFalse(target.exists())
        self.assertEqual(source.read_bytes(), before)
        # The actual copied, private staged file can remain after SIGKILL.
        self.assertTrue(list(self.root.glob('.coverwhy-copy-*')))
        self.assertEqual(self.cli(source, target, pin)['sha256'], pin)
