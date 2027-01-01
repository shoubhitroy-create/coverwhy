"""Local loopback-only synthetic-capability controls; no real credentials."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import io
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock
from urllib.parse import quote, urlencode

from test_service_http import AUDIT

import coverwhy_service_http as base
import coverwhy_service_scoped as scoped
import coverwhy_service_scoped_http as capability
from test_service_store import StoreCase, evidence, B, HERE

ALLOWED = ('demo', 'org/app')
OTHER = ('demo', 'org/private')
FOREIGN = ('private-project', 'org/app')
CANARY = 'outside-only'


def expires(delta):
    return (datetime.now(timezone.utc) + delta).strftime('%Y-%m-%dT%H:%M:%SZ')


def row(token, scope, expiry=None):
    return {'sha256': hashlib.sha256(token.encode('ascii')).hexdigest(), 'project': scope[0],
            'repository': scope[1], 'expires_at': expiry}


def config(grants):
    return json.dumps({'schema_version': 1, 'grants': grants}).encode('ascii')


class ScopedHttpTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.tokens = tuple(secrets.token_urlsafe(32) for _ in range(5))
        self.good, self.other, self.foreign, self.expired, self.unknown = self.tokens
        self.rows = [row(self.good, ALLOWED, expires(timedelta(hours=1))),
                     row(self.other, OTHER), row(self.foreign, FOREIGN),
                     row(self.expired, ALLOWED, expires(timedelta(hours=-1)))]
        self.config = config(self.rows)
        self.put(evidence('r1', 1), evidence('r2', 2), evidence('r3', 3, native='failed'))
        self.put(evidence('r1', 4, commit=B), evidence('r2', 5, native='failed'), result='conflict')
        for project, repository in (OTHER, FOREIGN):
            self.put(evidence('r1', 1, project=project, repository=repository),
                     evidence(CANARY, 6, project=project, repository=repository))
            self.put(evidence('r1', 7, project=project, repository=repository, commit=B), result='conflict')

    @contextmanager
    def server(self, config_bytes=None, db=None, registry=None):
        config_bytes = self.config if config_bytes is None and registry is None else config_bytes
        server = capability.CapabilityServer(db or self.db, config_bytes, registry=registry)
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

    def assert_no_secrets(self, body, headers=()):
        # Boolean assertions intentionally never print secret bytes on failure.
        self.assertFalse(any(token.encode('ascii') in body for token in self.tokens), 'capability reflected')
        self.assertFalse(any(token in str(headers) for token in self.tokens), 'capability in header')

    def call(self, port, path='/v1/runs', token=None, method='GET', headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        try:
            request_headers = dict(headers or {})
            if token is not None:
                request_headers['Authorization'] = 'Bearer ' + token
            conn.request(method, path, headers=request_headers)
            response = conn.getresponse()
            result = response.status, response.read(), response.getheaders()
            self.assert_no_secrets(result[1], result[2])
            return result
        finally:
            conn.close()

    def raw(self, port, lines, method='GET'):
        with socket.create_connection(('127.0.0.1', port), timeout=10) as peer:
            peer.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode('ascii'))
            response = http.client.HTTPResponse(peer, method=method)
            response.begin()
            result = response.status, response.read(), response.getheaders()
            self.assert_no_secrets(result[1], result[2])
            return result

    def assert_status(self, status, result, code=None):
        self.assertEqual(result[0], status)
        if code is not None:
            self.assertTrue(result[1] == base._error_body(code), 'nonconstant error body')
        headers = {name.lower(): value for name, value in result[2]}
        self.assertEqual(headers.get('cache-control'), 'no-store')
        self.assertFalse(any(name.lower().startswith('access-control-') for name, _ in result[2]))
        if status == 401:
            self.assertEqual(headers.get('www-authenticate'), 'Bearer')

    def cli(self, name, args, scope=ALLOWED):
        result = subprocess.run([sys.executable, '-m', 'coverwhy_service_scoped', '--db', str(self.db),
                                 '--allow-project', scope[0], '--allow-repository', scope[1], name, *args],
                                cwd=HERE, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0)
        self.assert_no_secrets(result.stdout)
        return result.stdout

    def test_scoped_query_budget_refuses_contended_local_read_and_recovers(self):
        before = self.db.read_bytes()
        with self.server() as port:
            prior = self.call(port, token=self.good)
            self.assert_status(200, prior)
            with sqlite3.connect(self.db) as writer:
                writer.execute('BEGIN EXCLUSIVE')
                try:
                    with mock.patch.object(capability, 'QUERY_SECONDS', .075, create=True), \
                            mock.patch.object(scoped.store, 'BUSY_TIMEOUT_SECONDS', 1.0):
                        denied = self.call(port, token=self.good)
                    self.assert_status(503, denied, 'query_timeout')
                finally:
                    writer.rollback()
            restored = self.call(port, token=self.good)
            self.assert_status(200, restored)
            self.assertEqual(prior[1], restored[1])
        self.assertEqual(before, self.db.read_bytes())

    def test_scope_sql_progress_interrupts_and_cleans_transaction(self):
        with mock.patch.object(scoped, '_SQL_PROGRESS_STEPS', 1, create=True):
            reader = scoped._ReadOnlyReader(self.db, deadline=time.monotonic() + 10)
            try:
                with reader._snapshot() as db:
                    reader._deadline = time.monotonic() - 1
                    with self.assertRaisesRegex(sqlite3.OperationalError, 'interrupted'):
                        db.execute('SELECT COUNT(*) FROM runs').fetchone()
                self.assertFalse(reader._db.in_transaction)
            finally:
                reader._db.close()

    def test_query_budget_rechecks_after_python_work_and_preserves_registry_auth(self):
        from coverwhy_service_registry import LiveRegistry, initialize
        candidate = self.root / 'deadline-grants.json'
        candidate.write_bytes(self.config)
        registry_path = self.root / 'deadline-registry.json'
        receipt = initialize(registry_path, candidate)
        live = LiveRegistry(registry_path, startup_pin=(receipt['generation'], receipt['sha256']))
        original = scoped.ScopedLocalQueries.query
        completed = []

        def late(query, name, filters):
            result = original(query, name, filters)
            completed.append(True)
            # Simulate bounded non-preemptible Python work after a healthy
            # read. A completed result must still not escape the deadline.
            time.sleep(.4)
            return result

        with self.server(registry=live) as port:
            baseline = self.call(port, token=self.good)
            self.assert_status(200, baseline)
            with mock.patch.object(capability, 'QUERY_SECONDS', .3), \
                    mock.patch.object(scoped.ScopedLocalQueries, 'query', late):
                self.assert_status(401, self.call(port), 'unauthorized')
                self.assertFalse(completed)
                self.assert_status(503, self.call(port, token=self.good), 'query_timeout')
                self.assertEqual(completed, [True])
            healthy = self.call(port, token=self.good)
            self.assertEqual(healthy[1], baseline[1])
            self.assertEqual(healthy[1], self.cli('runs', []))

    def test_loopback_http_exact_scoped_cli_bytes_all_five_and_head(self):
        before = self.db.read_bytes()
        cases = [('runs', {}), ('runs', {'gate': 'passed'}), ('runs', {'gate': 'native_failed'}),
                 ('run', {'run_id': 'r1'}), ('history', {'branch': 'main', 'scope': 'total'}),
                 ('tests', {'branch': 'main'}), ('conflicts', {})]
        with self.server() as port:
            for name, params in cases:
                path = '/v1/' + name + ('?' + urlencode(params) if params else '')
                result = self.call(port, path, self.good)
                self.assert_status(200, result)
                argv = [item for key, value in params.items() for item in ('--' + key.replace('_', '-'), value)]
                self.assertTrue(result[1] == self.cli(name, argv), 'HTTP/CLI bytes differ')
                self.assertFalse(CANARY.encode() in result[1])
                self.assertFalse(OTHER[1].encode() in result[1])
                self.assertFalse(FOREIGN[0].encode() in result[1])
                head = self.call(port, path, self.good, method='HEAD')
                self.assert_status(200, head)
                self.assertEqual(head[1], b'')
                self.assertEqual(dict(head[2])['Content-Length'], str(len(result[1])))
        self.assertEqual(before, self.db.read_bytes())

    def test_missing_invalid_expired_duplicate_and_query_tokens_never_open_db(self):
        with self.server(db=self.root / 'missing.sqlite') as port, mock.patch.object(scoped, '_ReadOnlyReader') as reader:
            for supplied in (None, '', self.unknown, self.expired, 'not-a-capability'):
                result = self.call(port, token=supplied)
                self.assert_status(401, result, 'unauthorized')
            self.assert_status(401, self.call(port, '/v1/runs?token=' + self.good), 'unauthorized')
            duplicate = self.raw(port, ['GET /v1/runs HTTP/1.1', f'Host: 127.0.0.1:{port}',
                                        'Authorization: Bearer ' + self.good, 'Authorization: Bearer ' + self.good])
            self.assert_status(401, duplicate, 'unauthorized')
            for path in ('/v1/runs?token=' + self.good, '/v1/run?run_id=' + self.good,
                         '/v1/run?run_id=' + ''.join('%{:02X}'.format(ord(c)) for c in self.other),
                         '/v1/run?run_id=prefix' + self.other + 'suffix'):
                self.assert_status(400, self.call(port, path, self.good), 'bad_request')
            reader.assert_not_called()
        self.assertFalse((self.root / 'missing.sqlite').exists())

    def test_constant_time_digest_compare_visits_all_grants_and_expiry_boundary(self):
        grants = capability.parse_config(self.config)
        real = capability.hmac.compare_digest
        for token in (self.good, self.other, self.unknown, self.expired):
            with mock.patch.object(capability.hmac, 'compare_digest', wraps=real) as comparisons:
                if token in (self.unknown, self.expired):
                    with self.assertRaises(base.QueryError):
                        capability._authorized(['Bearer ' + token], grants)
                else:
                    capability._authorized(['Bearer ' + token], grants)
                self.assertEqual(comparisons.call_count, len(grants))
        first = grants[0]
        with mock.patch.object(capability.time, 'time', return_value=first.expires):
            with self.assertRaises(base.QueryError):
                capability._authorized(['Bearer ' + self.good], grants)

    def test_strict_config_no_plaintext_capability_invalid_shapes_or_duplicates(self):
        tests = [b'', b' '*capability.MAX_CONFIG_BYTES + b'x', b'{"schema_version":1,"schema_version":1,"grants":[]}',
                 config(self.rows + self.rows), config([self.rows[0]] * (capability.MAX_GRANTS + 1)),
                 config([{**self.rows[0], 'sha256': self.good}]),
                 config([{**self.rows[0], 'token': self.good}]),
                 config([{**self.rows[0], 'repository': 'prefix' + self.good}]),
                 config([{**self.rows[0], 'expires_at': '2026-02-30T00:00:00Z'}]),
                 config([{**self.rows[0], 'expires_at': 1700000000}]),
                 config([{**self.rows[0], 'project': '*'}]), b'{"schema_version": true, "grants":[]}',
                 b'{"schema_version":1,"grants":NaN}']
        for invalid in tests:
            with self.assertRaisesRegex(capability.CapabilityConfigError, '^Invalid local capability configuration.$'):
                capability.parse_config(invalid)
        self.assertFalse(any(token.encode('ascii') in self.config for token in self.tokens))
        with self.server(config([])) as port, mock.patch.object(scoped, '_ReadOnlyReader') as reader:
            self.assert_status(401, self.call(port, token=self.good), 'unauthorized')
            reader.assert_not_called()

    def test_scope_denials_no_global_list_no_mutation_and_foreign_absence(self):
        with self.server() as port:
            allowed = self.call(port, token=self.good)
            self.assert_status(200, allowed)
            other = self.call(port, token=self.other)
            self.assert_status(200, other)
            self.assertTrue(other[1] == self.cli('runs', [], OTHER))
            self.assertTrue(self.call(port, token=self.foreign)[1] == self.cli('runs', [], FOREIGN))
            with mock.patch.object(scoped, '_ReadOnlyReader') as reader:
                for path in ('/v1/runs?repository=org%2Fprivate', '/v1/run?run_id=r1&project=private-project',
                             '/v1/history?branch=main&scope=total&repository=org%2Fprivate',
                             '/v1/tests?branch=main&repository=org%2Fprivate',
                             '/v1/conflicts?repository=org%2Fprivate'):
                    self.assert_status(403, self.call(port, path, self.good), 'scope_not_allowed')
                for path in ('/v1/projects', '/v1/ingest', '/v1/backup', '/v1/serve', '/'):
                    self.assert_status(404, self.call(port, path, self.good), 'not_found')
                for method in ('POST', 'PUT', 'DELETE', 'OPTIONS'):
                    self.assert_status(405, self.call(port, token=self.good, method=method), 'method_not_allowed')
                reader.assert_not_called()
            outsider = self.call(port, '/v1/run?run_id=' + CANARY, self.good)
            missing = self.call(port, '/v1/run?run_id=absent', self.good)
            self.assertEqual(outsider[1], missing[1])

    def test_cursor_binding_and_malformed_filters(self):
        with self.server() as port:
            permitted = self.call(port, '/v1/runs?limit=1', self.good)
            cursor = json.loads(permitted[1])['next_cursor']
            self.assertTrue(cursor)
            self.assert_status(400, self.call(port, '/v1/runs?cursor=' + quote(cursor), self.other), 'invalid_cursor')
            foreign = json.loads(self.call(port, '/v1/runs?limit=1', self.other)[1])['next_cursor']
            self.assert_status(400, self.call(port, '/v1/runs?cursor=' + quote(foreign), self.good), 'invalid_cursor')
            conflict = json.loads(self.call(port, '/v1/conflicts?limit=1', self.good)[1])['next_cursor']
            self.assertTrue(conflict)
            self.assert_status(400, self.call(port, '/v1/conflicts?cursor=' + quote(conflict), self.other), 'invalid_cursor')
            for query in ('limit=0', 'limit=201', 'order=bad', 'branch=x%27%20OR%201%3D1', 'db=secret', 'sql=x'):
                self.assert_status(400, self.call(port, '/v1/runs?' + query, self.good), 'invalid_parameter')
            self.assert_status(400, self.call(port, '/v1/runs?limit=1&limit=2', self.good), 'repeated_parameter')
            self.assert_status(400, self.call(port, '/v1/runs?cursor=broken', self.good), 'invalid_cursor')
            self.assert_status(200, self.call(port, '/v1/runs?cursor=' + quote(cursor), self.good))

    def test_host_origin_header_and_request_limits_no_cors(self):
        with self.server() as port, mock.patch.object(scoped, '_ReadOnlyReader') as reader:
            for host in ('localhost:' + str(port), '127.0.0.1', 'malicious.invalid:' + str(port)):
                self.assert_status(403, self.call(port, token=self.good, headers={'Host': host}), 'host_not_allowed')
            for origin in ('null', 'http://outside.invalid', 'http://localhost:' + str(port)):
                self.assert_status(403, self.call(port, token=self.good, headers={'Origin': origin}), 'origin_not_allowed')
            self.assert_status(403, self.call(port, token=self.good, headers={'Sec-Fetch-Site': 'cross-site'}), 'origin_not_allowed')
            head = ['GET /v1/runs HTTP/1.1', f'Host: 127.0.0.1:{port}', 'Authorization: Bearer ' + self.good]
            self.assert_status(400, self.raw(port, [*head, f'Host: 127.0.0.1:{port}']), 'bad_request')
            self.assert_status(403, self.raw(port, [*head, f'Origin: http://127.0.0.1:{port}',
                                                   f'Origin: http://127.0.0.1:{port}']), 'origin_not_allowed')
            self.assert_status(400, self.raw(port, [*head, 'Content-Length: 0', 'Content-Length: 0']), 'bad_request')
            self.assert_status(400, self.raw(port, [*head, 'Transfer-Encoding: chunked']), 'bad_request')
            self.assert_status(414, self.raw(port, ['GET /v1/runs?x=' + 'a'*4200 + ' HTTP/1.1', *head[1:]]),
                               'request_line_too_long')
            self.assert_status(431, self.raw(port, [*head, 'X-Large: ' + 'a'*17000]), 'headers_too_large')
            reader.assert_not_called()
        with self.server() as port:
            self.assert_status(200, self.call(port, token=self.good, headers={'Origin': f'http://127.0.0.1:{port}',
                                                                            'Sec-Fetch-Site': 'same-origin'}))

    def test_concurrent_reads_scope_and_no_logs(self):
        one, two = self.cli('runs', []), self.cli('runs', [], OTHER)
        captured = io.StringIO()
        with redirect_stdout(captured), redirect_stderr(captured), self.server() as port:
            tokens = [self.good, self.other, self.unknown] * 8
            with ThreadPoolExecutor(max_workers=8) as pool:
                answers = list(pool.map(lambda token: self.call(port, token=token), tokens))
            for token, answer in zip(tokens, answers):
                if token == self.unknown:
                    self.assert_status(401, answer, 'unauthorized')
                else:
                    self.assert_status(200, answer)
                    self.assertTrue(answer[1] == (one if token == self.good else two))
        self.assertTrue(captured.getvalue() == '', 'server emitted unexpected log output')

    def test_selected_corruption_fails_closed_outside_corruption_does_not_leak(self):
        self.sql("UPDATE runs SET evidence=evidence||' ' WHERE repository='org/private'")
        with self.server() as port:
            self.assert_status(200, self.call(port, token=self.good))
            self.assert_status(503, self.call(port, token=self.other), 'store_unavailable')
        self.sql("UPDATE runs SET evidence=evidence||' ' WHERE project='demo' AND repository='org/app' AND run_id='r1'")
        with self.server() as port:
            self.assert_status(503, self.call(port, '/v1/run?run_id=r1', self.good), 'store_unavailable')
            self.assert_status(503, self.call(port, '/v1/conflicts', self.good), 'store_unavailable')

    def test_known_capability_in_report_label_is_never_reflected(self):
        # Synthetic unwanted data deliberately contains another grant token.
        # The HTTP reader refuses the result, not the unrelated evidence.
        self.put(evidence('prefix' + self.other + 'suffix', 8))
        with self.server() as port:
            self.assert_status(503, self.call(port, token=self.good), 'store_unavailable')

    def test_maximum_grants_and_full_read_page_remain_bounded(self):
        extra = [secrets.token_urlsafe(32) for _ in range(capability.MAX_GRANTS - len(self.rows))]
        rows = [*self.rows, *(row(token, ALLOWED) for token in extra)]
        self.put(*(evidence(f'bulk-{n:03d}', n+10) for n in range(197)))
        expected = self.cli('runs', ['--limit', '200'])
        with self.server(config(rows)) as port:
            result = self.call(port, '/v1/runs?limit=200', self.good)
        self.assert_status(200, result)
        self.assertTrue(result[1] == expected, 'full-page parity failed')
        self.assertFalse(any(token.encode('ascii') in result[1] for token in extra))
        self.assertEqual(len(json.loads(result[1])['items']), 200)

    def test_invalid_cli_config_and_public_bind_option_refused_without_db_open(self):
        config_path = self.root / 'bad-config.json'
        config_path.write_bytes(b'{"schema_version":2,"grants":[]}')
        db = self.root / 'not-created.sqlite'
        command = [sys.executable, '-m', 'coverwhy_service_scoped_http', '--db', str(db),
                   '--config', str(config_path)]
        for extra in ([], ['--host', '0.0.0.0'], ['--port', '65536']):
            result = subprocess.run([*command, *extra], cwd=HERE, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 2)
            self.assert_no_secrets(result.stdout + result.stderr)
            self.assertEqual(result.stdout, b'')
            self.assertFalse(db.exists())

    @unittest.skipUnless(os.name == 'posix', 'subprocess termination control uses POSIX SIGTERM')
    def test_real_source_cli_opens_only_loopback_and_never_prints_token(self):
        config_path = self.root / 'hashed-config.json'
        config_path.write_bytes(self.config)
        command = [sys.executable, '-m', 'coverwhy_service_scoped_http', '--db', str(self.db),
                   '--config', str(config_path)]
        hook = self.root / 'hook'
        hook.mkdir()
        (hook / 'sitecustomize.py').write_text(AUDIT, encoding='utf-8')
        audit = self.root / 'audit.txt'
        env = {**os.environ, 'PYTHONPATH': os.pathsep.join((str(hook), str(HERE))),
               'CW_AUDIT': str(audit), 'PYTHONDONTWRITEBYTECODE': '1'}
        child = subprocess.Popen(command, cwd=HERE, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            line = child.stdout.readline()
            self.assert_no_secrets(line)
            announcement = json.loads(line)
            self.assertEqual(announcement['host'], '127.0.0.1')
            self.assert_status(200, self.call(announcement['port'], token=self.good))
            self.assert_status(401, self.call(announcement['port']), 'unauthorized')
        finally:
            child.terminate()
            out, err = child.communicate(timeout=15)
        self.assertEqual(child.returncode, 0)
        self.assert_no_secrets(out + err)
        self.assertEqual(out + err, b'')
        self.assertEqual(config_path.read_bytes(), self.config)
        self.assertEqual(audit.read_text(), 'socket.bind\n')


if __name__ == '__main__':
    unittest.main()
