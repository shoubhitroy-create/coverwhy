"""Selected local SQLite row size limits before Python materialization."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from unittest import mock

import coverwhy_service_contract as contract
import coverwhy_service_store as store
from test_service_store import HERE, StoreCase, evidence
from test_service_store_junit_gate import counts


class BoundedSelectedEvidence(StoreCase):
    def set_up_rows(self):
        current = evidence('green', tests=counts(passed=1))
        self.put(current, evidence('red', 1, native='failed'))
        self.put(evidence('green', 2, native='failed'), result='conflict')
        return current

    def test_oversized_selected_value_and_fallback_projection(self):
        self.set_up_rows()
        for kind in ('TEXT', 'BLOB'):
            with self.subTest(kind=kind):
                data = self.root / ('bad-' + kind + '.sqlite')
                data.write_bytes(self.db.read_bytes())
                with sqlite3.connect(data) as db:
                    db.execute(f'UPDATE runs SET evidence=CAST(zeroblob({contract.MAX_BYTES+17}) AS {kind}) WHERE run_id=\'green\'')
                    # Actual SQL projection never returns oversized/invalid
                    # selected bytes, including a NUL-filled TEXT value.
                    self.assertEqual(db.execute(f'SELECT {store._bounded_evidence_sql("evidence")} FROM runs WHERE run_id=\'green\'').fetchone(), (None,))
                    with mock.patch.object(sqlite3, 'sqlite_version_info', (3, 42, 0)):
                        # Exercise portable expression on actual SQLite, not
                        # a claim of a native older-library execution.
                        sql = store._bounded_evidence_sql('evidence')
                        self.assertIn('length(CAST(', sql)
                        self.assertEqual(db.execute(f'SELECT {sql} FROM runs WHERE run_id=\'green\'').fetchone(), (None,))
                before = data.read_bytes()
                for query, args, kwargs in (
                    ('run', ('demo','org/app','green'), {}), ('runs', ('demo',), {}),
                    ('runs', ('demo',), {'gate':'passed'}), ('runs', ('demo',), {'gate':'tests_incomplete'}),
                    ('history', ('demo','org/app','main'), {}), ('conflicts', ('demo',), {})):
                    self.refuses('verification', self.ask, query, *args, db=data, **kwargs)
                self.refuses('verification', store.ingest, data, evidence('green', tests=counts(passed=1)))
                self.assertEqual(self.ids('runs','demo',gate='native_failed',db=data), ['red'])
                self.assertEqual(self.ask('run','demo','org/app','red',db=data)['items'][0]['gate'], 'native_failed')
                self.assertEqual(data.read_bytes(), before)

    def test_read_cap_is_contract_not_lowered_write_limit(self):
        current = self.set_up_rows()
        before = self.snapshot()
        with mock.patch.object(store, 'MAX_EVIDENCE_BYTES', 1):
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(self.ids('runs','demo',gate='passed'), ['green'])
        with sqlite3.connect(self.db) as db:
            raw = db.execute(f'SELECT {store._bounded_evidence_sql("evidence")} FROM runs WHERE run_id=\'green\'').fetchone()[0]
        self.assertEqual(raw.encode('ascii'), contract.canonical(current))

    @unittest.skipUnless(sys.platform.startswith('linux'), 'controlled Linux resource limit needed')
    def test_selected_large_local_row_returns_fixed_cli_error_under_memory_limit(self):
        current = self.set_up_rows()
        item = self.root / 'native-fixture.json'
        item.write_text(json.dumps(current))
        code = ('import resource,sys;'
                'resource.setrlimit(resource.RLIMIT_AS,(72*1024*1024,72*1024*1024));'
                'from coverwhy_service import main;raise SystemExit(main(sys.argv[1:]))')
        routes = [
            ['query','run','--db',str(self.db),'--project','demo','--repository','org/app','--run-id','green'],
            ['query','runs','--db',str(self.db),'--project','demo','--gate','passed'],
            ['ingest','--db',str(self.db),str(item)],
        ]
        def invoke(args):
            return subprocess.run([sys.executable,'-B','-c',code,*args], cwd=HERE, capture_output=True, timeout=30,
                                  env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'}, check=False)
        for route in routes:
            self.assertEqual(invoke(route).returncode, 0)
        for kind in ('TEXT','BLOB'):
            with sqlite3.connect(self.db) as db:
                db.execute(f'UPDATE runs SET evidence=CAST(zeroblob(33554432) AS {kind}) WHERE run_id=\'green\'')
            # Streaming hash avoids retaining 32 MiB fixture in this process.
            def digest():
                h=hashlib.sha256()
                with self.db.open('rb') as stream:
                    for chunk in iter(lambda:stream.read(1024*1024),b''):h.update(chunk)
                return h.hexdigest()
            before=digest()
            for route in routes:
                result=invoke(route)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(b'store was altered or damaged',result.stderr)
                self.assertNotIn(b'Traceback',result.stderr)
                if route[0]=='query':self.assertFalse(result.stdout)
                else:self.assertEqual(json.loads(result.stdout)['counts']['error'],1)
            self.assertEqual(digest(),before)
