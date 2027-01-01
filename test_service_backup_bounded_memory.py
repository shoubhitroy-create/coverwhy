"""Controlled local resource cap acceptance for full SQLite snapshot verification."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import unittest

from test_service_store import HERE, POSIX, StoreCase, evidence


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


@unittest.skipUnless(POSIX and sys.platform.startswith('linux'), 'Linux native address-space limit required')
class BoundedBackup(StoreCase):
    def test_backup_and_pinned_restore_damage_without_traceback(self):
        self.put(evidence('r1'), evidence('r2', 1, native='failed'))
        sources = {'clean': self.db}
        for kind in ('text', 'blob'):
            source = self.root / (kind + '.sqlite')
            shutil.copyfile(self.db, source)
            with sqlite3.connect(source) as conn:
                value = 'CAST(zeroblob(33554432) AS TEXT)' if kind == 'text' else 'zeroblob(33554432)'
                conn.execute(f"UPDATE runs SET evidence={value} WHERE run_id='r1'")
                self.assertEqual(conn.execute("SELECT typeof(evidence) FROM runs WHERE run_id='r1'").fetchone(), (kind,))
            sources[kind] = source
        for fallback in (False, True):
            code = ('import resource,sqlite3,sys;'
                    'resource.setrlimit(resource.RLIMIT_AS,(72*1024*1024,72*1024*1024));'
                    + ('sqlite3.sqlite_version_info=(3,42,0);' if fallback else '')
                    + 'from coverwhy_service import main;raise SystemExit(main(sys.argv[1:]))')
            for kind, source in sources.items():
                pin = sha(source)
                for command in ('backup', 'restore'):
                    with self.subTest(fallback=fallback, kind=kind, command=command):
                        destination = self.root / f'{fallback}-{kind}-{command}.sqlite'
                        args = [command, '--db', str(source), '--out', str(destination)]
                        if command == 'restore':
                            args.extend(['--expect-source-sha256', pin])
                        result = subprocess.run([sys.executable, '-B', '-c', code, *args],
                                                cwd=HERE, capture_output=True, timeout=40)
                        self.assertEqual(sha(source), pin)
                        self.assertFalse(list(self.root.glob('.coverwhy-copy-*')))
                        if kind == 'clean':
                            self.assertEqual(result.returncode, 0, result.stderr)
                            self.assertEqual(json.loads(result.stdout)['runs'], 2)
                            if command == 'restore':
                                self.assertEqual(sha(destination), pin)
                        else:
                            self.assertEqual(result.returncode, 2, result.stderr)
                            self.assertIn(b'backup exceeds the verification size, row or time limit', result.stderr)
                            self.assertNotIn(b'Traceback', result.stderr)
                            self.assertFalse(result.stdout)
                            self.assertFalse(destination.exists())
