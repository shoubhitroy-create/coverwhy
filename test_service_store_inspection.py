"""Ordinary local schema inspection and opt-in index upgrade workflow."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys

import coverwhy_service_store as store
from test_service_store import B, HERE, StoreCase, evidence


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class StoreInspection(StoreCase):
    def cli(self, *args):
        result = subprocess.run([sys.executable, '-B', '-m', 'coverwhy_service', *map(str, args)],
                                cwd=HERE, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(result.stderr)
        return json.loads(result.stdout)

    def inspect(self, db):
        before = sha(db)
        report = self.cli('inspect-store', '--db', db)
        self.assertEqual(sha(db), before)
        self.assertFalse(db.with_name(db.name + '-journal').exists())
        self.assertEqual(report['kind'], 'coverwhy-service-inspect-store')
        self.assertEqual(report['schema_version'], 1)
        self.assertEqual(report['default_store_schema_version'], 2)
        self.assertEqual(report['opt_in_index_store_schema_version'], 3)
        self.assertIs(report['metadata_only'], True)
        self.assertIs(report['full_snapshot_verified'], False)
        self.assertIs(report['source_sha256_verified'], False)
        self.assertEqual(report['database_bytes'], db.stat().st_size)
        return report

    def test_v1_preview_does_not_migrate_and_legacy_migrate_stays_explicit(self):
        old = self.root / 'legacy.sqlite'
        store._create(old, 1)
        report = self.inspect(old)
        self.assertEqual((report['store_schema_version'], report['runs'], report['conflicts']), (1, 0, None))
        self.assertIs(report['repository_time_index'], False)
        self.assertEqual(set(report['schema_choices'].values()), {'requires_legacy_migrate'})
        migrated = self.cli('migrate', '--db', old)
        self.assertEqual((migrated['from_version'], migrated['to_version']), (1, 2))
        current = self.inspect(old)
        self.assertEqual((current['store_schema_version'], current['runs'], current['conflicts']), (2, 0, 0))

    def test_v2_to_v3_choices_and_real_counts_without_writes(self):
        self.put(evidence('r1'), evidence('r2', 1, repository='org/other'))
        self.put(evidence('r1', 2, commit=B), result='conflict')
        report = self.inspect(self.db)
        self.assertEqual((report['store_schema_version'], report['runs'], report['conflicts']), (2, 2, 1))
        self.assertIs(report['repository_time_index'], False)
        self.assertEqual(report['schema_choices'], {
            'ordinary_read_write': 'supported_schema',
            'backup_restore': 'supported_schema',
            'repository_index_upgrade': 'requires_closed_pinned_v2_backup',
        })
        portable = self.root / 'saved.sqlite'
        saved = self.cli('backup', '--db', self.db, '--out', portable)
        upgraded = self.root / 'indexed.sqlite'
        self.cli('upgrade-repository-index', '--db', portable, '--out', upgraded,
                 '--expect-source-sha256', saved['sha256'])
        indexed = self.inspect(upgraded)
        self.assertEqual((indexed['store_schema_version'], indexed['runs'], indexed['conflicts']), (3, 2, 1))
        self.assertIs(indexed['repository_time_index'], True)
        self.assertEqual(indexed['schema_choices'], {
            'ordinary_read_write': 'supported_schema',
            'backup_restore': 'supported_schema',
            'repository_index_upgrade': 'already_indexed',
        })
        self.assertEqual(self.inspect(portable)['store_schema_version'], 2)
        self.assertEqual(self.inspect(upgraded), indexed)
        self.assertEqual(self.inspect(self.db), report)
