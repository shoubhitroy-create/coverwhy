"""Ordinary local pinned snapshot page archives, preserving exact query JSON."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from unittest import mock

import coverwhy_service_export as query_export
import coverwhy_service_http as service
from test_service_store import B, HERE, StoreCase, evidence


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class QueryExport(StoreCase):
    def cli(self, *args, rc=0):
        p = subprocess.run([sys.executable, '-B', '-m', 'coverwhy_service', *map(str, args)],
                           cwd=HERE, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, rc, p.stderr)
        if not rc:
            self.assertFalse(p.stderr)
        return p

    def saved(self):
        source = self.root / 'portable.sqlite'
        receipt = json.loads(self.cli('backup', '--db', self.db, '--out', source).stdout)
        self.assertEqual(sha(source), receipt['sha256'])
        return source, receipt['sha256']

    def export(self, source, pin, name, out, *filters):
        before = sha(source)
        receipt = json.loads(self.cli('export-query', name, '--db', source, '--out', out,
                                      '--expect-source-sha256', pin, *filters).stdout)
        self.assertEqual(sha(source), before)
        lines = out.read_bytes().splitlines(keepends=True)
        header, footer = json.loads(lines[0]), json.loads(lines[-1])
        self.assertEqual((header['query'], header['source_sha256']), (name, pin))
        self.assertIs(header['source_sha256_verified'], True)
        cursor = None
        count = 0
        for line in lines[1:-1]:
            args = ['query', name, '--db', source, *filters]
            if cursor is not None:
                args.extend(['--cursor', cursor])
            response = self.cli(*args).stdout
            self.assertEqual(line, response)
            page = json.loads(line)
            cursor = page['next_cursor']
            count += len(page['items'])
        self.assertIsNone(cursor)
        self.assertEqual((footer['page_count'], footer['row_count']), (len(lines)-2, count))
        self.assertIs(footer['complete'], True)
        self.assertEqual(footer['pages_sha256'], hashlib.sha256(b''.join(lines[1:-1])).hexdigest())
        self.assertEqual(receipt['pages_sha256'], footer['pages_sha256'])
        self.assertEqual(receipt['sha256'], sha(out))
        self.assertEqual(receipt['output_bytes'], out.stat().st_size)
        self.assertEqual((receipt['page_count'], receipt['row_count']), (len(lines)-2, count))
        return receipt, header

    def test_complete_history_archive_equals_manual_cursor_pages(self):
        self.put(*(evidence(f'r{n:02}', n) for n in range(13)))
        source, pin = self.saved()
        args = ('--project', 'demo', '--repository', 'org/app', '--branch', 'main', '--scope', 'total', '--limit', '5')
        out = self.root / 'history.jsonl'
        receipt, header = self.export(source, pin, 'history', out, *args)
        self.assertEqual((receipt['page_count'], receipt['row_count']), (3, 13))
        self.assertEqual(header['filters']['limit'], 5)
        self.assertIsNone(header['filters']['cursor'])
        twin = self.root / 'history-copy.jsonl'
        self.export(source, pin, 'history', twin, *args)
        self.assertEqual(out.read_bytes(), twin.read_bytes())
        before = out.read_bytes()
        self.cli('export-query', 'history', '--db', source, '--out', out,
                 '--expect-source-sha256', pin, *args, rc=2)
        self.assertEqual(out.read_bytes(), before)
        self.assertEqual(sha(source), pin)

    def test_other_paginated_queries_and_empty_selection(self):
        for n in range(3):
            self.put(evidence(f'r{n}', n, repository='org/app'),
                     evidence(f'foreign{n}', n, repository='org/other'))
        self.put(evidence('r0', 3, commit=B), result='conflict')
        self.put(evidence('r1', 4, commit=B), result='conflict')
        source, pin = self.saved()
        # Exact v3 portable copy is supported without an implicit upgrade.
        indexed = self.root / 'indexed.sqlite'
        upgraded = json.loads(self.cli('upgrade-repository-index', '--db', source, '--out', indexed,
                                       '--expect-source-sha256', pin).stdout)
        cases = [
            ('projects', ['--limit', '1'], 2, 2),
            ('runs', ['--project', 'demo', '--repository', 'org/app', '--limit', '2'], 2, 3),
            ('tests', ['--project', 'demo', '--repository', 'org/app', '--branch', 'main', '--limit', '2'], 2, 3),
            ('conflicts', ['--project', 'demo', '--limit', '1'], 2, 2),
            ('runs', ['--project', 'empty', '--limit', '2'], 1, 0),
        ]
        for i, (name, args, pages, rows) in enumerate(cases):
            with self.subTest(name=name, rows=rows):
                out = self.root / f'export-{i}.jsonl'
                receipt, header = self.export(indexed, upgraded['sha256'], name, out, *args)
                self.assertEqual((receipt['page_count'], receipt['row_count']), (pages, rows))
                self.assertEqual(header['source_store_schema_version'], 3)
        self.assertEqual(sha(source), pin)

    def test_normal_export_limits_leave_no_output(self):
        self.put(evidence('r1'), evidence('r2', 1))
        source, pin = self.saved()
        filters = service.parse_filters('runs', {'project': 'demo', 'limit': '1'})
        for name, value in [('MAX_PAGES', 1), ('MAX_ROWS', 1), ('MAX_BYTES', 10)]:
            with self.subTest(limit=name), mock.patch.object(query_export, name, value):
                out = self.root / (name + '.jsonl')
                with self.assertRaisesRegex(query_export.ExportError, 'limit'):
                    query_export.export_query(str(source), str(out), pin, 'runs', filters)
                self.assertFalse(out.exists())
                self.assertEqual(sha(source), pin)
