"""Ordinary local repository-specific conflict review and page export."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys

from test_service_store import B, HERE, StoreCase, evidence


class RepositoryConflictExport(StoreCase):
    def cli(self, *args):
        result = subprocess.run([sys.executable, '-B', '-m', 'coverwhy_service', *map(str, args)],
                                cwd=HERE, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(result.stderr)
        return result.stdout

    def test_repository_selected_conflict_pages_and_archive(self):
        for n in range(2):
            self.put(evidence(f'r{n}', n))
            self.put(evidence(f'r{n}', n+5, commit=B), result='conflict')
        self.put(evidence('foreign', 2, repository='org/other'))
        self.put(evidence('foreign', 7, repository='org/other', commit=B), result='conflict')
        saved = self.root / 'snapshot.sqlite'
        backup = json.loads(self.cli('backup', '--db', self.db, '--out', saved))
        project_args = ('--project', 'demo', '--limit', '1')
        repo_args = (*project_args, '--repository', 'org/app')
        pages = []
        for args, count in ((project_args, 3), (repo_args, 2)):
            cursor = None
            docs = []
            items = []
            for _ in range(count):
                command = ('query', 'conflicts', '--db', saved, *args)
                if cursor is not None:
                    command += ('--cursor', cursor)
                body = self.cli(*command)
                page = json.loads(body)
                docs.append(body)
                items.extend(page['items'])
                cursor = page['next_cursor']
            self.assertIsNone(cursor)
            self.assertEqual(len(items), count)
            pages.append((docs, items))
        self.assertEqual(pages[1][1], [x for x in pages[0][1] if x['repository'] == 'org/app'])
        out = self.root / 'repo-conflicts.jsonl'
        receipt = json.loads(self.cli('export-query', 'conflicts', '--db', saved, '--out', out,
                                      '--expect-source-sha256', backup['sha256'], *repo_args))
        lines = out.read_bytes().splitlines(keepends=True)
        self.assertEqual(lines[1:-1], pages[1][0])
        self.assertEqual(json.loads(lines[0])['filters']['repository'], 'org/app')
        self.assertEqual((receipt['page_count'], receipt['row_count']), (2, 2))
        flat = json.loads(self.cli('read-query-export', '--archive', out, '--rows'))
        self.assertEqual(flat['items'], pages[1][1])
        self.assertEqual(hashlib.sha256(saved.read_bytes()).hexdigest(), backup['sha256'])
