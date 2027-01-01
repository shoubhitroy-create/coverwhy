"""Experimental operator-only local hashed-capability rotation and revocation."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading
from typing import Any, Iterator, Optional, Union

from coverwhy_evidence_io import (EvidenceArgumentParser, EvidenceIOError, _check_windows_drive, _lexical_path,
                                  emit_stdout, read_selected_bytes)
import coverwhy_service_scoped_http as capability
from coverwhy_workspace import safeio

StorePath = Union[str, Path]

MAX_REGISTRY_BYTES = 64 * 1024
MAX_REVOKED = 512
MAX_GENERATION = 10**12
_ERROR = 'Local capability registry is invalid, unavailable or stale.'


class RegistryError(ValueError):
    """Fixed public error. Never includes a config path, digest or token."""


@dataclass(frozen=True)
class RegistrySnapshot:
    generation: int
    digest: str
    grants: tuple[capability._Grant, ...]
    revoked: frozenset[bytes]


def _json(data: Any) -> bytes:
    return (json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=True) + '\n').encode('ascii')


def parse_registry(data: bytes) -> RegistrySnapshot:
    try:
        if type(data) is not bytes or not 0 < len(data) <= MAX_REGISTRY_BYTES:
            raise RegistryError(_ERROR)
        top = json.loads(data.decode('utf-8'), object_pairs_hook=capability._unique,
                         parse_constant=capability._reject_constant)
        if (type(top) is not dict or set(top) != {'schema_version', 'generation', 'grants', 'revoked'}
                or type(top['schema_version']) is not int or top['schema_version'] != 2
                or type(top['generation']) is not int or not 1 <= top['generation'] <= MAX_GENERATION
                or type(top['revoked']) is not list or len(top['revoked']) > MAX_REVOKED):
            raise RegistryError(_ERROR)
        retired = top['revoked']
        if (not all(type(value) is str and capability._HASH.fullmatch(value) for value in retired)
                or retired != sorted(set(retired))):
            raise RegistryError(_ERROR)
        revoked = frozenset(bytes.fromhex(value) for value in retired)
        grants = capability.parse_config(_json({'schema_version': 1, 'grants': top['grants']}))
        if any(grant.digest in revoked or any(capability._contains_capability(label, (), revoked)
                                             for label in (grant.scope.project, grant.scope.repository))
               for grant in grants):
            raise RegistryError(_ERROR)
        return RegistrySnapshot(top['generation'], hashlib.sha256(data).hexdigest(), grants, revoked)
    except (ValueError, TypeError, RecursionError, OverflowError, OSError):
        raise RegistryError(_ERROR) from None


def _check_transition(previous: RegistrySnapshot, current: RegistrySnapshot) -> None:
    if current.generation <= previous.generation or not previous.revoked <= current.revoked:
        raise RegistryError(_ERROR)
    old = {grant.digest: grant for grant in previous.grants}
    new = {grant.digest: grant for grant in current.grants}
    if not set(old) - set(new) <= current.revoked:
        raise RegistryError(_ERROR)
    for key in set(old) & set(new):
        a, b = old[key], new[key]
        if a.scope != b.scope or (a.expires is not None and (b.expires is None or b.expires > a.expires)):
            raise RegistryError(_ERROR)


class LiveRegistry:
    """Read each request under a lock; never authorize from a cached fallback."""

    def __init__(self, path: StorePath, *, startup_pin: Optional[tuple[int, str]] = None) -> None:
        if startup_pin is not None and (type(startup_pin) is not tuple or len(startup_pin) != 2
                or type(startup_pin[0]) is not int or not 1 <= startup_pin[0] <= MAX_GENERATION
                or type(startup_pin[1]) is not str or not capability._HASH.fullmatch(startup_pin[1])):
            raise RegistryError(_ERROR)
        try:
            self.path = _target(path)
        except (ValueError, OSError):
            raise RegistryError(_ERROR) from None
        self._lock = threading.Lock()
        self._seen: Optional[RegistrySnapshot] = None
        initial = self.current()
        if startup_pin is not None and (initial.generation, initial.digest) != startup_pin:
            raise RegistryError(_ERROR)

    def current(self) -> RegistrySnapshot:
        with self._lock:
            try:
                now = parse_registry(read_selected_bytes(self.path, MAX_REGISTRY_BYTES))
                prior = self._seen
                if prior is not None:
                    if now.generation == prior.generation:
                        if now.digest != prior.digest:
                            raise RegistryError(_ERROR)
                    else:
                        _check_transition(prior, now)
                self._seen = now
                return now
            except (EvidenceIOError, RegistryError):
                # Keep the high-water mark solely to detect rollback after a
                # repair, never as fallback authority after a failed read.
                raise RegistryError(_ERROR) from None


def _candidate(path: StorePath) -> tuple[list[dict], tuple[capability._Grant, ...]]:
    data = read_selected_bytes(path, capability.MAX_CONFIG_BYTES)
    grants = capability.parse_config(data)
    top = json.loads(data.decode('utf-8'))
    return top['grants'], grants


def _receipt(snapshot: RegistrySnapshot) -> dict:
    return {'kind': 'coverwhy-local-capability-registry', 'schema_version': 1,
            'generation': snapshot.generation, 'sha256': snapshot.digest, 'active': len(snapshot.grants),
            'revoked': len(snapshot.revoked)}


def _target(path: StorePath) -> Path:
    windows = os.name == 'nt'
    _lexical_path(path, windows=windows)
    target = safeio.validate_root(path)
    _lexical_path(target, windows=windows)
    if windows:
        _check_windows_drive(target)
    return target


def _unlink(parent: Any, name: str, original: os.stat_result) -> None:
    # Remove only an entry still identifying our own temporary file; never
    # clean a replacement or an old lock left by another process.
    try:
        if os.path.samestat(original, parent.stat(name)):
            if os.name == 'nt':
                os.unlink(parent.path / name)
            else:
                os.unlink(name, dir_fd=parent.fd)
    except FileNotFoundError:
        pass


@contextmanager
def _owned_file(parent: Any, name: str, data: bytes) -> Iterator[os.stat_result]:
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if os.name == 'nt':
        fd = os.open(parent.path / name, flags | getattr(os, 'O_BINARY', 0), 0o600)
    else:
        fd = os.open(name, flags | os.O_NOFOLLOW, 0o600, dir_fd=parent.fd)
    info = os.fstat(fd)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        yield info
    finally:
        _unlink(parent, name, info)


def _directory_sync(parent: Any) -> None:
    if os.name == 'posix':
        os.fsync(parent.fd)


def initialize(path: StorePath, candidate: StorePath) -> dict:
    """Create a new registry; never overwrite an existing file."""
    try:
        raw, _ = _candidate(candidate)
        data = _json({'schema_version': 2, 'generation': 1, 'grants': raw, 'revoked': []})
        snapshot = parse_registry(data)
        target = _target(path)
        stage = '.coverwhy-registry-' + secrets.token_hex(16) + '.tmp'
        with safeio.directory(target.parent) as parent:
            with _owned_file(parent, stage, data):
                if os.name == 'nt':
                    os.link(parent.path / stage, target)
                else:
                    os.link(stage, target.name, src_dir_fd=parent.fd, dst_dir_fd=parent.fd, follow_symlinks=False)
            _directory_sync(parent)
        return _receipt(snapshot)
    except (ValueError, OSError):
        raise RegistryError(_ERROR) from None


def update(path: StorePath, candidate: StorePath, expected_generation: int, expected_sha: str) -> dict:
    """Rotate/revoke through one validated, cooperating-writer atomic update."""
    try:
        if (type(expected_generation) is not int or not 1 <= expected_generation < MAX_GENERATION
                or type(expected_sha) is not str or not capability._HASH.fullmatch(expected_sha)):
            raise RegistryError(_ERROR)
        raw, grants = _candidate(candidate)
        target = _target(path)
        lock_name = '.coverwhy-registry-' + hashlib.sha256(
            (target.name.casefold() if os.name == 'nt' else target.name).encode('utf-8')).hexdigest() + '.lock'
        stage = '.coverwhy-registry-' + secrets.token_hex(16) + '.tmp'
        with safeio.directory(target.parent) as parent:
            with _owned_file(parent, lock_name, b''):
                old_bytes = parent.read(target.name, parent.stat(target.name), MAX_REGISTRY_BYTES)
                old = parse_registry(old_bytes)
                if (old.generation, old.digest) != (expected_generation, expected_sha):
                    raise RegistryError(_ERROR)
                retired = old.revoked | ({grant.digest for grant in old.grants} - {grant.digest for grant in grants})
                data = _json({'schema_version': 2, 'generation': old.generation + 1, 'grants': raw,
                              'revoked': sorted(value.hex() for value in retired)})
                new = parse_registry(data)
                _check_transition(old, new)
                with _owned_file(parent, stage, data):
                    # Validate the exact current file again before publishing.
                    # The lock serializes cooperating local updater processes;
                    # a malicious noncooperating directory owner is out of scope.
                    if parent.read(target.name, parent.stat(target.name), MAX_REGISTRY_BYTES) != old_bytes:
                        raise RegistryError(_ERROR)
                    if os.name == 'nt':
                        os.replace(parent.path / stage, target)
                    else:
                        os.replace(stage, target.name, src_dir_fd=parent.fd, dst_dir_fd=parent.fd)
                _directory_sync(parent)
            _directory_sync(parent)
        return _receipt(new)
    except (ValueError, OSError):
        raise RegistryError(_ERROR) from None


def main(argv: Optional[list[str]] = None) -> int:
    parser = EvidenceArgumentParser(prog='python -m coverwhy_service_registry', description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('init', 'status', 'update'):
        command = commands.add_parser(name)
        command.add_argument('--registry', required=True, action=capability._Once, metavar='FILE')
        if name != 'status':
            command.add_argument('--config', required=True, action=capability._Once, metavar='HASHED-V1-JSON')
        if name == 'update':
            command.add_argument('--expect-generation', required=True, action=capability._Once)
            command.add_argument('--expect-sha256', required=True, action=capability._Once)
    args = parser.parse_args(argv)
    try:
        if args.command == 'init':
            receipt = initialize(args.registry, args.config)
        elif args.command == 'status':
            receipt = _receipt(parse_registry(read_selected_bytes(args.registry, MAX_REGISTRY_BYTES)))
        else:
            if not re.fullmatch(r'[0-9]{1,13}', args.expect_generation, re.ASCII):
                raise RegistryError(_ERROR)
            receipt = update(args.registry, args.config, int(args.expect_generation), args.expect_sha256)
        return emit_stdout(capability.http.render(receipt))
    except (ValueError, OSError):
        try:
            print(_ERROR, file=sys.stderr)
        except OSError:
            pass
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
