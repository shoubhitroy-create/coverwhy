"""Local-only synthetic capability rotation/revocation and fail-closed controls."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
import hashlib
import http.client
import json
import os
import secrets
import subprocess
import sys
import threading
import unittest
from unittest import mock

import coverwhy_service_http as base
import coverwhy_service_registry as registry
import coverwhy_service_scoped as scoped
import coverwhy_service_scoped_http as capability
from test_service_scoped_http import config, row, expires
from test_service_store import StoreCase, evidence, HERE

A = ('demo', 'org/app')
B = ('demo', 'org/private')


class RegistryTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.old, self.new, self.other, self.extra = [secrets.token_urlsafe(32) for _ in range(4)]
        self.tokens = (self.old, self.new, self.other, self.extra)
        self.original_rows = [row(self.old, A, expires(timedelta(hours=1))), row(self.other, B)]
        self.candidate = self.root / 'candidate.json'
        self.candidate.write_bytes(config(self.original_rows))
        self.path = self.root / 'registry.json'
        self.receipt = registry.initialize(self.path, self.candidate)
        self.old_bytes = self.path.read_bytes()
        self.put(evidence('r1'))
        self.put(evidence('other-only', project=B[0], repository=B[1]))

    def change(self, rows, receipt=None):
        self.candidate.write_bytes(config(rows))
        before = receipt or self.receipt
        return registry.update(self.path, self.candidate, before['generation'], before['sha256'])

    def rotated_rows(self):
        return [row(self.new, A), self.original_rows[1]]

    def assert_no_tokens(self, content):
        self.assertFalse(any(token.encode('ascii') in content for token in self.tokens), 'capability was reflected')

    @contextmanager
    def server(self, live=None):
        server = capability.CapabilityServer(self.db, registry=live or registry.LiveRegistry(self.path))
        self.assertEqual(server.server_address[0], '127.0.0.1')
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            server.drain()
            server.server_close()
            thread.join(5)

    def request(self, port, token, path='/v1/runs'):
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=15)
        try:
            conn.request('GET', path, headers={'Authorization': 'Bearer ' + token})
            response = conn.getresponse()
            body = response.read()
            self.assert_no_tokens(body + str(response.getheaders()).encode('ascii'))
            return response.status, body
        finally:
            conn.close()

    def denied(self, port, token, path='/v1/runs', code='unauthorized'):
        status, body = self.request(port, token, path)
        expected = {'unauthorized': 401, 'bad_request': 400, 'scope_not_allowed': 403, 'store_unavailable': 503}
        self.assertEqual(status, expected[code])
        self.assertTrue(body == base._error_body(code), 'nonconstant denial body')

    def cli(self, command, *args, rc=0):
        result = subprocess.run([sys.executable, '-m', 'coverwhy_service_registry', command, '--registry',
                                 str(self.path), *map(str, args)], cwd=HERE, capture_output=True, timeout=30)
        self.assert_no_tokens(result.stdout + result.stderr)
        self.assertEqual(result.returncode, rc)
        if rc:
            self.assertEqual(result.stdout, b'')
            return None
        self.assertEqual(result.stderr, b'')
        return json.loads(result.stdout)

    def cli_update(self, receipt, rc=0):
        return self.cli('update', '--config', self.candidate, '--expect-generation', receipt['generation'],
                        '--expect-sha256', receipt['sha256'], rc=rc)

    @unittest.skipUnless(os.name == 'posix', 'source CLI shutdown control uses POSIX SIGTERM')
    def test_actual_server_cli_rotation_revocation_no_restart_and_same_scope(self):
        self.assertEqual(self.cli('status'), self.receipt)
        proc = subprocess.Popen([sys.executable, '-m', 'coverwhy_service_scoped_http',
                                 '--db', str(self.db), '--registry', str(self.path)],
                                cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        before = self.db.read_bytes()
        try:
            announce = proc.stdout.readline()
            self.assert_no_tokens(announce)
            ready = json.loads(announce)
            self.assertEqual(ready['host'], '127.0.0.1')
            port = ready['port']
            original = self.request(port, self.old)
            other = self.request(port, self.other)
            self.assertEqual((original[0], other[0]), (200, 200))
            self.denied(port, self.new)
            self.candidate.write_bytes(config(self.rotated_rows()))
            next_receipt = self.cli_update(self.receipt)
            self.assertEqual((next_receipt['generation'], next_receipt['active'], next_receipt['revoked']), (2, 2, 1))
            self.denied(port, self.old)
            self.assertTrue(self.request(port, self.new) == original)
            self.assertTrue(self.request(port, self.other) == other)
            self.denied(port, self.new, '/v1/runs?repository=org%2Fprivate', 'scope_not_allowed')
            self.candidate.write_bytes(config([]))
            final = self.cli_update(next_receipt)
            self.assertEqual((final['generation'], final['active'], final['revoked']), (3, 0, 3))
            for token in self.tokens:
                self.denied(port, token)
        finally:
            proc.terminate()
            out, err = proc.communicate(timeout=15)
        self.assertEqual(proc.returncode, 0)
        self.assert_no_tokens(out + err + self.path.read_bytes())
        self.assertTrue(not out and not err)
        self.assertEqual(before, self.db.read_bytes())

    def test_stale_cas_and_existing_init_refuse_without_overwrite(self):
        self.cli('init', '--config', self.candidate, rc=2)
        self.assertEqual(self.path.read_bytes(), self.old_bytes)
        self.candidate.write_bytes(config(self.rotated_rows()))
        self.cli_update({**self.receipt, 'sha256': '0'*64}, rc=2)
        self.assertEqual(self.path.read_bytes(), self.old_bytes)
        receipt = self.cli_update(self.receipt)
        after = self.path.read_bytes()
        self.cli_update(self.receipt, rc=2)
        self.assertEqual(self.path.read_bytes(), after)
        self.assertEqual(self.cli('status'), receipt)

    def test_retained_scope_change_expiry_extension_and_revoked_reuse_refused(self):
        for rows in ([row(self.old, B), self.original_rows[1]],
                     [row(self.old, A, expires(timedelta(hours=2))), self.original_rows[1]],
                     [row(self.old, A), self.original_rows[1]]):
            with self.assertRaisesRegex(registry.RegistryError, '^Local capability registry'):
                self.change(rows)
            self.assertEqual(self.path.read_bytes(), self.old_bytes)
        next_receipt = self.change(self.rotated_rows())
        after = self.path.read_bytes()
        for rows in ([row(self.old, A), self.original_rows[1]], [row(self.old, B), row(self.new, A)]):
            with self.assertRaises(registry.RegistryError):
                self.change(rows, next_receipt)
            self.assertEqual(self.path.read_bytes(), after)

    def test_expiry_may_shorten_and_denies_next_request_but_never_extend(self):
        with self.server() as port:
            self.assertEqual(self.request(port, self.old)[0], 200)
            receipt = self.change([row(self.old, A, expires(timedelta(seconds=-1))), self.original_rows[1]])
            self.denied(port, self.old)
            self.assertEqual(self.request(port, self.other)[0], 200)
            after = self.path.read_bytes()
            with self.assertRaises(registry.RegistryError):
                self.change(self.original_rows, receipt)
            self.assertEqual(self.path.read_bytes(), after)

    def test_corrupt_missing_and_same_generation_mutation_deny_before_db_open(self):
        live = registry.LiveRegistry(self.path)
        with self.server(live) as port:
            self.assertEqual(self.request(port, self.old)[0], 200)
            bad = [b'{', b'{}', self.old_bytes + b' ', self.old_bytes.replace(b'"generation":1', b'"generation":0')]
            with mock.patch.object(scoped, '_ReadOnlyReader') as reader:
                for value in bad:
                    self.path.write_bytes(value)
                    self.denied(port, self.old)
                    self.denied(port, self.other)
                self.path.unlink()
                self.denied(port, self.old)
                reader.assert_not_called()
            self.path.write_bytes(self.old_bytes)
            self.assertEqual(self.request(port, self.old)[0], 200)

    def test_in_memory_high_water_rejects_rollback_tombstone_loss_and_scope_change(self):
        live = registry.LiveRegistry(self.path)
        with self.server(live) as port:
            self.change(self.rotated_rows())
            self.assertEqual(self.request(port, self.new)[0], 200)
            current = self.path.read_bytes()
            # Deliberately simulate a noncooperating operator replacing the
            # local file with stale or widened contents. No source DB edits.
            parsed = json.loads(current)
            lost = {**parsed, 'generation': 3, 'revoked': []}
            widened = {**parsed, 'generation': 3, 'grants': [row(self.new, B), self.original_rows[1]]}
            for bad in (self.old_bytes, registry._json(lost), registry._json(widened)):
                self.path.write_bytes(bad)
                with mock.patch.object(scoped, '_ReadOnlyReader') as reader:
                    self.denied(port, self.old)
                    self.denied(port, self.new)
                    reader.assert_not_called()
            self.path.write_bytes(current)
            self.assertEqual(self.request(port, self.new)[0], 200)
            self.denied(port, self.old)
        # Ordinary restart from a valid current file preserves tombstones;
        # it does not provide an external durable anti-rollback authority.
        with self.server(registry.LiveRegistry(self.path)) as restarted:
            self.denied(restarted, self.old)
            self.assertEqual(self.request(restarted, self.new)[0], 200)

    def test_inflight_query_superseded_generation_refuses_response(self):
        entered, release = threading.Event(), threading.Event()
        original = scoped.ScopedLocalQueries.query
        def blocked(obj, name, raw):
            document = original(obj, name, raw)
            entered.set()
            if not release.wait(10):
                raise RuntimeError('test synchronization failed')
            return document
        with self.server() as port, ThreadPoolExecutor(max_workers=1) as pool:
            with mock.patch.object(scoped.ScopedLocalQueries, 'query', blocked):
                future = pool.submit(self.request, port, self.old)
                try:
                    self.assertTrue(entered.wait(10))
                    self.change(self.rotated_rows())
                finally:
                    release.set()
                status, body = future.result(15)
                self.assertEqual(status, 401)
                self.assertTrue(body == base._error_body('unauthorized'))
            self.denied(port, self.old)
            self.assertEqual(self.request(port, self.new)[0], 200)

    def test_unchanged_grant_inflight_rotation_is_also_refused_and_retry_works(self):
        # Policy deliberately refuses a success prepared under *any*
        # superseded generation, even if the same grant survived rotation.
        entered, release = threading.Event(), threading.Event()
        original = scoped.ScopedLocalQueries.query
        def blocked(obj, name, raw):
            result = original(obj, name, raw)
            entered.set()
            if not release.wait(10):
                raise RuntimeError('test synchronization failed')
            return result
        with self.server() as port, ThreadPoolExecutor(max_workers=1) as pool:
            with mock.patch.object(scoped.ScopedLocalQueries, 'query', blocked):
                future = pool.submit(self.request, port, self.other)
                try:
                    self.assertTrue(entered.wait(10))
                    self.change(self.rotated_rows())
                finally:
                    release.set()
                self.assertEqual(future.result(15)[0], 401)
            self.assertEqual(self.request(port, self.other)[0], 200)

    def test_two_cooperating_process_updates_same_receipt_exactly_one_wins(self):
        first, second = self.root / 'first.json', self.root / 'second.json'
        first.write_bytes(config(self.rotated_rows()))
        second.write_bytes(config([row(self.extra, A), self.original_rows[1]]))
        def command(candidate):
            return subprocess.run([sys.executable, '-m', 'coverwhy_service_registry', 'update',
                                   '--registry', str(self.path), '--config', str(candidate),
                                   '--expect-generation', str(self.receipt['generation']),
                                   '--expect-sha256', self.receipt['sha256']], cwd=HERE, capture_output=True, timeout=30)
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(command, (first, second)))
        self.assertEqual(sorted(result.returncode for result in replies), [0, 2])
        for result in replies:
            self.assert_no_tokens(result.stdout + result.stderr)
        current = registry.parse_registry(self.path.read_bytes())
        self.assertEqual(current.generation, 2)
        self.assertEqual(len(current.revoked), 1)
        self.assertFalse(list(self.root.glob('.coverwhy-registry-*')))
        with self.server() as port:
            self.denied(port, self.old)
            self.assertEqual(sorted(self.request(port, token)[0] for token in (self.new, self.extra)), [200, 401])
            self.assertEqual(self.request(port, self.other)[0], 200)

    def test_atomic_replace_failure_keeps_old_file_and_cleans_owned_stage(self):
        with mock.patch.object(registry.os, 'replace', side_effect=OSError('injected publication failure')):
            with self.assertRaises(registry.RegistryError):
                self.change(self.rotated_rows())
        self.assertEqual(self.path.read_bytes(), self.old_bytes)
        self.assertFalse(list(self.root.glob('.coverwhy-registry-*')))
        with self.server() as port:
            self.assertEqual(self.request(port, self.old)[0], 200)
            self.denied(port, self.new)

    @unittest.skipUnless(os.name == 'posix', 'interrupted atomic publication uses POSIX SIGKILL')
    def test_killed_updater_before_publication_keeps_prior_registry_and_never_removes_old_lock(self):
        self.candidate.write_bytes(config(self.rotated_rows()))
        code = ("import coverwhy_service_registry as r,os,signal,sys;"
                "r.os.replace=lambda *a,**k:os.kill(os.getpid(),signal.SIGKILL);"
                "r.update(sys.argv[1],sys.argv[2],int(sys.argv[3]),sys.argv[4])")
        killed = subprocess.run([sys.executable, '-c', code, str(self.path), str(self.candidate),
                                 str(self.receipt['generation']), self.receipt['sha256']],
                                cwd=HERE, capture_output=True, timeout=30)
        self.assertEqual(killed.returncode, -9)
        self.assert_no_tokens(killed.stdout + killed.stderr)
        self.assertEqual(self.path.read_bytes(), self.old_bytes)
        debris = list(self.root.glob('.coverwhy-registry-*'))
        self.assertEqual(len(debris), 2)
        # Cooperating operator must inspect the interrupted update; no
        # automatic cleanup or update through possibly active writer lock.
        with self.assertRaises(registry.RegistryError):
            registry.update(self.path, self.candidate, self.receipt['generation'], self.receipt['sha256'])
        self.assertEqual(set(debris), set(self.root.glob('.coverwhy-registry-*')))
        with self.server() as port:
            self.assertEqual(self.request(port, self.old)[0], 200)
            self.denied(port, self.new)

    def test_invalid_registry_startup_and_conflicting_static_option_are_refused(self):
        bad = self.root / 'invalid.json'
        bad.write_bytes(b'{}')
        existing = self.root / 'not-created.sqlite'
        command = [sys.executable, '-m', 'coverwhy_service_scoped_http', '--db', str(existing)]
        for options in (['--registry', str(bad)], ['--registry', str(self.path), '--config', str(self.candidate)]):
            result = subprocess.run([*command, *options], cwd=HERE, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, b'')
            self.assert_no_tokens(result.stderr)
            self.assertFalse(existing.exists())

    def test_operator_pinned_startup_rejects_stale_mismatch_and_missing_registry(self):
        next_receipt = self.change(self.rotated_rows())
        latest = self.path.read_bytes()
        pin = (next_receipt['generation'], next_receipt['sha256'])
        with self.assertRaises(registry.RegistryError):
            registry.LiveRegistry(self.path, startup_pin=(self.receipt['generation'], self.receipt['sha256']))
        self.path.write_bytes(self.old_bytes)
        with self.assertRaises(registry.RegistryError):
            registry.LiveRegistry(self.path, startup_pin=pin)
        self.path.write_bytes(latest)
        self.assertEqual(registry.LiveRegistry(self.path, startup_pin=pin).current().digest, pin[1])
        self.path.unlink()
        with self.assertRaises(registry.RegistryError):
            registry.LiveRegistry(self.path, startup_pin=pin)

    @unittest.skipUnless(os.name == 'posix', 'source CLI shutdown control uses POSIX SIGTERM')
    def test_actual_pinned_startup_rotation_restart_and_cli_refusals(self):
        command = [sys.executable, '-m', 'coverwhy_service_scoped_http', '--db', str(self.db)]
        options = ['--registry', str(self.path)]
        def pins(receipt):
            return ['--expect-generation', str(receipt['generation']), '--expect-sha256', receipt['sha256']]
        def refuse(args):
            result = subprocess.run([*command, *args], cwd=HERE, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, b'')
            self.assert_no_tokens(result.stderr)
        @contextmanager
        def pinned_server(receipt):
            proc = subprocess.Popen([*command, *options, *pins(receipt)], cwd=HERE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                ready = json.loads(proc.stdout.readline())
                self.assertEqual(ready['host'], '127.0.0.1')
                yield ready['port']
            finally:
                if proc.poll() is None:
                    proc.terminate()
                out, err = proc.communicate(timeout=15)
                self.assertEqual(proc.returncode, 0)
                self.assert_no_tokens(out + err)
                self.assertFalse(out or err)
        before = self.db.read_bytes()
        with pinned_server(self.receipt) as port:
            initial = self.request(port, self.old)
            self.assertEqual(initial[0], 200)
            newer = self.change(self.rotated_rows())
            self.denied(port, self.old)
            self.assertEqual(self.request(port, self.new), initial)
        current_bytes = self.path.read_bytes()
        refuse(options + pins(self.receipt))
        self.path.write_bytes(self.old_bytes)
        refuse(options + pins(newer))
        self.path.write_bytes(current_bytes)
        refuse(options + pins({**newer, 'sha256': '0'*64}))
        refuse(options + ['--expect-generation', '2'])
        refuse(options + ['--expect-sha256', newer['sha256']])
        refuse(['--config', str(self.candidate), *pins(newer)])
        refuse(options + pins(newer) + ['--expect-generation', '2'])
        self.path.unlink()
        refuse(options + pins(newer))
        self.path.write_bytes(current_bytes)
        with pinned_server(newer) as port:
            self.denied(port, self.old)
            self.assertEqual(self.request(port, self.new), initial)
        self.assertEqual(before, self.db.read_bytes())

    def test_registry_shape_limits_tombstone_reuse_and_known_retired_label_rejected(self):
        top = json.loads(self.old_bytes)
        digest = hashlib.sha256(self.old.encode('ascii')).hexdigest()
        values = [
            {**top, 'generation': True}, {**top, 'generation': 0}, {**top, 'revoked': [digest]},
            {**top, 'revoked': ['0'*64, '0'*64]}, {**top, 'revoked': ['not-a-digest']},
            {**top, 'revoked': [f'{i:064x}' for i in range(registry.MAX_REVOKED+1)]},
            {**top, 'grants': [row(self.new, (A[0], 'prefix'+self.old))], 'revoked': [digest]},
        ]
        for item in values:
            with self.assertRaises(registry.RegistryError):
                registry.parse_registry(registry._json(item))
        with self.assertRaises(registry.RegistryError):
            registry.parse_registry(b' '*(registry.MAX_REGISTRY_BYTES+1))
        with self.assertRaises(registry.RegistryError):
            registry.parse_registry(self.old_bytes.replace(b'"generation":1', b'"generation":1,"generation":1'))

    def test_revoked_capability_cannot_be_reflected_in_queries_or_report_labels(self):
        self.change(self.rotated_rows())
        with self.server() as port:
            self.denied(port, self.new, '/v1/run?run_id=' + self.old, 'bad_request')
        # Adversarial generated evidence includes a retired token; no output
        # body or receipt may print it even though it is no longer active.
        self.put(evidence('prefix-' + self.old, 5))
        with self.server() as port:
            self.denied(port, self.new, code='store_unavailable')

    @unittest.skipUnless(os.name == 'posix', 'link controls require POSIX')
    def test_linked_registry_is_not_authority_or_update_target(self):
        alias = self.root / 'registry-alias.json'
        alias.symlink_to(self.path)
        with self.assertRaises(registry.RegistryError):
            registry.LiveRegistry(alias)
        with self.assertRaises(registry.RegistryError):
            registry.update(alias, self.candidate, self.receipt['generation'], self.receipt['sha256'])
        hard = self.root / 'registry-hard.json'
        os.link(self.path, hard)
        with self.assertRaises(registry.RegistryError):
            registry.LiveRegistry(self.path)
        with self.assertRaises(registry.RegistryError):
            registry.update(self.path, self.candidate, self.receipt['generation'], self.receipt['sha256'])
        self.assertEqual(self.path.read_bytes(), self.old_bytes)


if __name__ == '__main__':
    unittest.main()
