"""EXPERIMENTAL local-only HTTP capability facade for scoped aggregate reads.

Operator-controlled config contains SHA-256 capability digests, not tokens.
Loopback plaintext HTTP is for isolated synthetic trials, not production auth.
"""
from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import json
import re
import signal
import sys
import threading
import time
from typing import Any, Optional, TYPE_CHECKING
from urllib.parse import parse_qsl

from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, MAX_OUTPUT_BYTES, emit_stdout, read_selected_bytes
import coverwhy_service_http as http
import coverwhy_service_scoped as scoped
import coverwhy_service_store as store

if TYPE_CHECKING:
    from coverwhy_service_registry import LiveRegistry, RegistrySnapshot

MAX_CONFIG_BYTES = 16 * 1024
MAX_GRANTS = 32
QUERY_SECONDS = 15.0  # cooperative validated query work budget, separate from socket deadlines
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43}\Z', re.ASCII)
_TOKEN_RUN = re.compile(r'[A-Za-z0-9_-]{43,}', re.ASCII)
_HASH = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)
_ERRORS = {**http.ERRORS, 'unauthorized': 401, 'scope_not_allowed': 403, 'query_timeout': 503}
_CONFIG_ERROR = 'Invalid local capability configuration.'


class CapabilityConfigError(ValueError):
    """Fixed config error, never the input contents."""


@dataclass(frozen=True)
class _Grant:
    digest: bytes
    scope: scoped.LocalScope
    expires: Optional[float]


def _unique(pairs: list[tuple[str, Any]]) -> dict:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CapabilityConfigError(_CONFIG_ERROR)
        result[key] = value
    return result


def _reject_constant(_: str) -> Any:
    raise CapabilityConfigError(_CONFIG_ERROR)


def parse_config(data: bytes) -> tuple[_Grant, ...]:
    """Validate exact schema and hashed grants; no database/network access."""
    try:
        if type(data) is not bytes or not 0 < len(data) <= MAX_CONFIG_BYTES:
            raise CapabilityConfigError(_CONFIG_ERROR)
        top = json.loads(data.decode('utf-8'), object_pairs_hook=_unique, parse_constant=_reject_constant)
        if (type(top) is not dict or set(top) != {'schema_version', 'grants'} or type(top['schema_version']) is not int
                or top['schema_version'] != 1 or type(top['grants']) is not list or len(top['grants']) > MAX_GRANTS):
            raise CapabilityConfigError(_CONFIG_ERROR)
        grants = []
        seen = set()
        for row in top['grants']:
            if (type(row) is not dict or set(row) != {'sha256', 'project', 'repository', 'expires_at'}
                    or type(row['sha256']) is not str or not _HASH.fullmatch(row['sha256'])):
                raise CapabilityConfigError(_CONFIG_ERROR)
            digest = bytes.fromhex(row['sha256'])
            if digest in seen:
                raise CapabilityConfigError(_CONFIG_ERROR)
            seen.add(digest)
            scope = scoped.LocalScope(row['project'], row['repository'])
            expires = row['expires_at']
            if expires is not None:
                if type(expires) is not str or not store._TIME.fullmatch(expires):
                    raise CapabilityConfigError(_CONFIG_ERROR)
                expires = datetime.strptime(expires, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc).timestamp()
            grants.append(_Grant(digest, scope, expires))
        result = tuple(grants)
        if any(_contains_capability(label, result) for grant in result
               for label in (grant.scope.project, grant.scope.repository)):
            raise CapabilityConfigError(_CONFIG_ERROR)
        return result
    except (ValueError, TypeError, UnicodeError, RecursionError, OverflowError, OSError):
        raise CapabilityConfigError(_CONFIG_ERROR) from None


def _canonical_token(token: str) -> bool:
    # Canonical unpadded base64url representation of 32 random bytes.
    return bool(_TOKEN.fullmatch(token) and
                base64.urlsafe_b64encode(base64.urlsafe_b64decode(token + '=')).decode('ascii').rstrip('=') == token)


def _match(token: str, grants: tuple[_Grant, ...]) -> Optional[_Grant]:
    candidate = hashlib.sha256(token.encode('ascii')).digest()
    matched = None
    # Compare every configured digest, even after finding a match. This is a
    # bounded constant-time digest comparison, not a timing-safe whole HTTP API.
    for grant in grants:
        if hmac.compare_digest(candidate, grant.digest):
            matched = grant
    return matched


def _contains_capability(value: str, grants: tuple[_Grant, ...], revoked: frozenset[bytes] = frozenset()) -> bool:
    # The input is bounded by config, request-line, or service output limits.
    # Check substrings too so a capability embedded in a label is not echoed.
    for run in _TOKEN_RUN.finditer(value):
        chars = run.group()
        for index in range(len(chars) - 42):
            part = chars[index:index + 43]
            if _canonical_token(part) and (_match(part, grants) is not None
                                           or hashlib.sha256(part.encode('ascii')).digest() in revoked):
                return True
    return False


def _document_contains_capability(value: Any, grants: tuple[_Grant, ...],
                                  revoked: frozenset[bytes] = frozenset()) -> bool:
    if type(value) is str:
        return _contains_capability(value, grants, revoked)
    if type(value) is list:
        return any(_document_contains_capability(item, grants, revoked) for item in value)
    if type(value) is dict:
        return any(_contains_capability(key, grants, revoked) or _document_contains_capability(item, grants, revoked)
                   for key, item in value.items())
    return False


def _authorized(headers: list[str], grants: tuple[_Grant, ...]) -> tuple[str, scoped.LocalScope]:
    if len(headers) != 1 or not headers[0].startswith('Bearer '):
        raise http.QueryError('unauthorized')
    token = headers[0][7:]
    if not _canonical_token(token):
        raise http.QueryError('unauthorized')
    grant = _match(token, grants)
    if grant is None or (grant.expires is not None and time.time() >= grant.expires):
        raise http.QueryError('unauthorized')
    return token, grant.scope


class _CapabilityHandler(http._Handler):
    server: 'CapabilityServer'

    def version_string(self) -> str:
        return 'coverwhy-scoped-service'

    def _answer(self) -> bytes:
        lines = self._head().split(b'\r\n')
        start = http._START.fullmatch(lines[0])
        if not start:
            raise http.QueryError('bad_request')
        self.command = start.group(1).decode('ascii')
        if len(lines) - 1 > http.MAX_HEADERS:
            raise http.QueryError('headers_too_large')
        headers: dict[str, list[str]] = {}
        for line in lines[1:]:
            header = http._HEADER.fullmatch(line)
            if not header:
                raise http.QueryError('bad_request')
            headers.setdefault(header.group(1).decode('ascii').lower(), []).append(
                header.group(2).decode('latin-1').strip(' \t'))
        host = f'{http.HOST}:{self.server.server_port}'
        hosts = headers.get('host', [])
        if len(hosts) != 1:
            raise http.QueryError('bad_request')
        if hosts[0] != host:
            raise http.QueryError('host_not_allowed')
        origins, sites = headers.get('origin', []), headers.get('sec-fetch-site', [])
        if (len(origins) > 1 or any(origin != 'http://' + host for origin in origins)
                or len(sites) > 1 or any(site not in ('same-origin', 'none') for site in sites)):
            raise http.QueryError('origin_not_allowed')
        snapshot = self.server.registry_snapshot()
        grants = snapshot.grants if snapshot is not None else self.server.grants
        revoked = snapshot.revoked if snapshot is not None else frozenset()
        token, scope = _authorized(headers.get('authorization', []), grants)
        if self.command not in ('GET', 'HEAD'):
            raise http.QueryError('method_not_allowed')
        lengths = headers.get('content-length', [])
        if 'transfer-encoding' in headers or len(lengths) > 1 or any(v != '0' for v in lengths):
            raise http.QueryError('bad_request')
        target = start.group(2).decode('ascii')
        if not target.startswith('/') or '#' in target or token in target:
            raise http.QueryError('bad_request')
        path, _, query = target.partition('?')
        name = path[len('/v1/'):]
        if not path.startswith('/v1/') or name not in scoped._QUERIES:
            raise http.QueryError('not_found')
        filters: dict[str, str] = {}
        if query:
            try:
                pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True, errors='strict',
                                  max_num_fields=16)
            except ValueError:
                raise http.QueryError('bad_request') from None
            for key, value in pairs:
                if key in filters:
                    raise http.QueryError('repeated_parameter')
                # Never accept a capability transport in the URL. Also refuse
                # the presented header token if percent encoded or embedded,
                # and known complete grant tokens in any decoded filter.
                if (key.lower() in ('token', 'capability', 'authorization', 'access_token')
                        or any(_contains_capability(field, grants, revoked) for field in (key, value))):
                    raise http.QueryError('bad_request')
                filters[key] = value
        deadline = time.monotonic() + QUERY_SECONDS
        try:
            document = scoped.ScopedLocalQueries(self.server.store_path, scope, deadline=deadline).query(name, filters)
        except scoped.ScopedQueryError as error:
            code = {
                scoped._TIMEOUT_MESSAGE: 'query_timeout',
                'Requested repository is outside the configured scope.': 'scope_not_allowed',
                'Invalid local query cursor.': 'invalid_cursor',
                'Unable to read scoped local evidence.': 'store_unavailable',
            }.get(str(error), 'invalid_parameter')
            raise http.QueryError(code) from None
        if time.monotonic() >= deadline:
            raise http.QueryError('query_timeout')
        body = (http.render(document) + '\n').encode('ascii')
        if len(body) > MAX_OUTPUT_BYTES:
            raise http.QueryError('result_too_large')
        # Never reflect a configured bearer in returned report labels, even
        # when a controlled fixture deliberately stored one. This is not
        # general secret redaction; operators must keep secrets out of evidence.
        if token.encode('ascii') in body or _document_contains_capability(document, grants, revoked):
            raise http.QueryError('store_unavailable')
        if snapshot is not None:
            # An in-flight request must not use an authorization snapshot
            # superseded while it queried SQLite or rendered its output.
            latest = self.server.registry_snapshot()
            if latest is None or latest.digest != snapshot.digest:
                raise http.QueryError('unauthorized')
            _authorized(headers.get('authorization', []), latest.grants)
        if time.monotonic() >= deadline:
            raise http.QueryError('query_timeout')
        return body

    def send_response(self, code: int, message: Optional[str] = None) -> None:
        super().send_response(code, message)
        if code == 401:
            self.send_header('WWW-Authenticate', 'Bearer')

    def handle(self) -> None:
        self.command = ''
        self.request_version = self.protocol_version
        try:
            try:
                status, body = 200, self._answer()
            except http.QueryError as error:
                status, body = _ERRORS[error.code], http._error_body(error.code)
            except ConnectionError:
                return
            except Exception:
                status, body = 500, http._error_body('internal_error')
            self._respond(status, body)
            if status >= 400:
                self._discard_input()
        except OSError:
            pass


class CapabilityServer(http.LoopbackServer):
    """Controlled loopback read prototype; no source DB open until an authorized query."""

    def __init__(self, store_path: store.StorePath, config: Optional[bytes] = None, port: int = 0,
                 *, registry: Optional['LiveRegistry'] = None) -> None:
        if (config is None) == (registry is None):
            raise CapabilityConfigError(_CONFIG_ERROR)
        self.grants = parse_config(config) if config is not None else ()
        self.registry = registry
        super().__init__(store_path, port)
        # The base constructor only binds, it does not start serving.
        self.RequestHandlerClass = _CapabilityHandler

    def registry_snapshot(self) -> Optional['RegistrySnapshot']:
        if self.registry is None:
            return None
        try:
            return self.registry.current()
        except (ValueError, OSError):
            raise http.QueryError('unauthorized') from None


class _Once(argparse.Action):
    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace,
                 values: Any, option_string: Optional[str] = None) -> None:
        if getattr(namespace, self.dest) is not None:
            parser.error('repeated option')
        setattr(namespace, self.dest, values)


def _port(value: str) -> int:
    if not re.fullmatch(r'[0-9]{1,5}', value, re.ASCII) or int(value) > 65535:
        raise ValueError
    return int(value)


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(prog='python -m coverwhy_service_scoped_http', description=__doc__)
    parser.add_argument('--db', required=True, action=_Once, metavar='FILE')
    configuration = parser.add_mutually_exclusive_group(required=True)
    configuration.add_argument('--config', action=_Once, metavar='HASHED-GRANTS-JSON')
    configuration.add_argument('--registry', action=_Once, metavar='LOCAL-REGISTRY-JSON')
    parser.add_argument('--port', action=_Once, type=_port, metavar='N')
    parser.add_argument('--expect-generation', action=_Once, metavar='N')
    parser.add_argument('--expect-sha256', action=_Once, metavar='REGISTRY-FILE-SHA256')
    args = parser.parse_args(argv)
    try:
        startup_pin = None
        if args.expect_generation is not None or args.expect_sha256 is not None:
            if (args.registry is None or args.expect_generation is None or args.expect_sha256 is None
                    or not re.fullmatch(r'[0-9]{1,13}', args.expect_generation, re.ASCII)):
                raise ValueError
            startup_pin = (int(args.expect_generation), args.expect_sha256)
        if args.registry is not None:
            from coverwhy_service_registry import LiveRegistry
            server = CapabilityServer(args.db, port=args.port or 0,
                                      registry=LiveRegistry(args.registry, startup_pin=startup_pin))
        else:
            config = read_selected_bytes(args.config, MAX_CONFIG_BYTES)
            server = CapabilityServer(args.db, config, args.port or 0)
    except (CapabilityConfigError, EvidenceIOError, OSError, ValueError):
        print('Unable to start local scoped HTTP service.', file=sys.stderr)
        return 2
    stop = threading.Event()
    previous = {number: signal.signal(number, lambda *_: stop.set())
                for number in (signal.SIGINT, signal.SIGTERM, getattr(signal, 'SIGBREAK', None)) if number is not None}
    worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .1}, daemon=True)
    try:
        worker.start()
        result = emit_stdout(http.render({'kind': 'coverwhy-scoped-service-listening', 'schema_version': 1,
                                          'host': http.HOST, 'port': server.server_port}))
        while not result and not stop.wait(.5):
            if not worker.is_alive():
                result = 2
        server.shutdown()
        server.drain()
        return result
    finally:
        server.server_close()
        for number, handler in previous.items():
            signal.signal(number, handler)


if __name__ == '__main__':
    raise SystemExit(main())
