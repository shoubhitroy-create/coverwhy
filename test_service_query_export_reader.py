"""Ordinary offline metadata, saved query page and ordered row extraction."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys

from test_service_store import HERE, StoreCase, evidence, scope


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class QueryExportReader(StoreCase):
    def cli(self, *args, rc=0):
        p = subprocess.run([sys.executable, '-B', '-m', 'coverwhy_service', *map(str, args)],
                           cwd=HERE, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, rc, p.stderr)
        if rc == 0:
            self.assertFalse(p.stderr)
        else:
            self.assertFalse(p.stdout)
        return p.stdout

    def make_archive(self, name, *filters):
        source = self.root / 'portable.sqlite'
        receipt = json.loads(self.cli('backup', '--db', self.db, '--out', source))
        portable = self.root / 'archive.jsonl'
        exported = json.loads(self.cli('export-query', name, '--db', source, '--out', portable,
                                       '--expect-source-sha256', receipt['sha256'], *filters))
        return portable, source, exported

    def test_offline_metadata_original_page_and_ordered_mixed_units(self):
        for n in range(7):
            self.put(evidence(f'r{n}', n, scopes=[scope(1, 2, unit='lines' if n % 2 else 'statements')]))
        archive, source, exported = self.make_archive(
            'history', '--project', 'demo', '--repository', 'org/app', '--branch', 'main', '--scope', 'total',
            '--limit', '3')
        lines = archive.read_bytes().splitlines(keepends=True)
        self.assertEqual(len(lines), 5)
        pin = sha(archive)
        # Read only the saved export; the original two SQLite files are not
        # available at their previous locations during the offline workflow.
        self.db.rename(self.root / 'retained-original')
        source.rename(self.root / 'retained-backup')
        metadata = json.loads(self.cli('read-query-export', '--archive', archive))
        self.assertEqual((metadata['page_count'], metadata['row_count']), (3, 7))
        self.assertEqual(metadata['source_store_schema_version'], 2)
        self.assertEqual(metadata['archive_sha256'], exported['sha256'])
        self.assertEqual(metadata['recorded_source_sha256'], exported['source_sha256'])
        self.assertIs(metadata['recorded_source_sha256_verified'], True)
        self.assertIs(metadata['source_snapshot_reverified'], False)
        self.assertEqual(metadata['pages_sha256'], exported['pages_sha256'])
        for p in (1, 2, 3):
            self.assertEqual(self.cli('read-query-export', '--archive', archive, '--page', p), lines[p])
        rows = json.loads(self.cli('read-query-export', '--archive', archive, '--rows'))
        expected = [item for line in lines[1:-1] for item in json.loads(line)['items']]
        self.assertEqual(rows['items'], expected)
        self.assertEqual(rows['metadata'], metadata)
        self.assertEqual({x['unit'] for x in rows['items']}, {'lines', 'statements'})
        self.assertEqual(sha(archive), pin)

    def test_empty_query_and_out_of_range_page(self):
        archive, _, _ = self.make_archive('runs', '--project', 'empty', '--limit', '2')
        lines = archive.read_bytes().splitlines(keepends=True)
        metadata = json.loads(self.cli('read-query-export', '--archive', archive))
        self.assertEqual((metadata['page_count'], metadata['row_count']), (1, 0))
        self.assertEqual(self.cli('read-query-export', '--archive', archive, '--page', 1), lines[1])
        self.assertEqual(json.loads(self.cli('read-query-export', '--archive', archive, '--rows'))['items'], [])
        self.cli('read-query-export', '--archive', archive, '--page', 2, rc=2)
        self.cli('read-query-export', '--archive', archive, '--page', 0, rc=2)

    def test_incomplete_ordinary_export_has_no_readable_complete_archive(self):
        self.put(evidence())
        archive, _, _ = self.make_archive('runs', '--project', 'demo')
        # Model an interrupted file copy with the final line not yet present.
        unfinished = self.root / 'unfinished.jsonl'
        unfinished.write_bytes(b''.join(archive.read_bytes().splitlines(keepends=True)[:-1]))
        before = sha(unfinished)
        self.cli('read-query-export', '--archive', unfinished, rc=2)
        self.assertEqual(sha(unfinished), before)
