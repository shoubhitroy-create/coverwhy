"""Source-only verified snapshot/export to a new local SQLite file.

Both backup and restore use this primitive. Never raw-copy a live database.
The source is read only; verification is performed after releasing its lock.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from typing import Any, Dict, Optional

import coverwhy_service_store as store


# Bound the operation, including verification of every retained envelope.
MAX_SECONDS = 180
_PUBLISH_ERROR = 'backup destination must be a new path in an existing writable directory'
_LIMIT_ERROR = 'backup exceeds the verification size, row or time limit'
_DAMAGED = 'backup verification failed; the store was altered or damaged'
_PIN_MISMATCH = 'portable backup bytes do not match the independently pinned source SHA-256'
_PORTABLE_ERROR = 'pinned restore requires a closed regular portable backup without SQLite sidecars'


def _deadline(end: float) -> None:
    if time.monotonic() >= end:
        raise store.StoreError(_LIMIT_ERROR)


def _progress(db: sqlite3.Connection, end: float) -> None:
    db.set_progress_handler(lambda: int(time.monotonic() >= end), 1000)


def _size(db: sqlite3.Connection) -> int:
    size = store._count(db, 'PRAGMA page_count') * store._count(db, 'PRAGMA page_size')
    if not 0 < size <= store.MAX_STORE_BYTES:
        raise store.StoreError(_LIMIT_ERROR)
    return size


def _new_destination(path: Path) -> None:
    # lstat also refuses dangling links; reject any pre-existing sidecar.
    try:
        path.lstat()
    except FileNotFoundError:
        pass
    else:
        raise store.StoreError(_PUBLISH_ERROR)
    if any(store._sidecar(path, suffix) is not None for suffix in store._RESERVED_SUFFIXES):
        raise store.StoreError(_PUBLISH_ERROR)


def _copy_snapshot(source: store.StorePath, stage: Path, end: float) -> None:
    with closing(store._connect(source, readonly=True)) as src:
        _progress(src, end)
        src.execute('BEGIN')
        store._check_schema(src, store.ACTIVE_VERSIONS)  # pins the read snapshot
        store._check_journal_mode(src)
        _size(src)
        page_size = store._count(src, 'PRAGMA page_size')
        # Stage is inside a private newly created directory. Do not use a
        # read-write connection to the source, even to recover a hot journal.
        store.init_store(stage)
        with closing(sqlite3.connect(stage, isolation_level=None, timeout=store.BUSY_TIMEOUT_SECONDS)) as dst:
            dst.execute('PRAGMA synchronous=EXTRA')
            dst.execute('PRAGMA trusted_schema=OFF')

            def progress(status: int, remaining: int, total: int) -> None:
                _deadline(end)
                if total * page_size > store.MAX_STORE_BYTES:
                    raise store.StoreError(_LIMIT_ERROR)

            src.backup(dst, pages=128, progress=progress, sleep=0.05)
        src.execute('ROLLBACK')



def _portable_info(path: Path) -> os.stat_result:
    info = store._check_files(path)
    if any(store._sidecar(path, suffix) is not None for suffix in store._RESERVED_SUFFIXES):
        raise store.StoreError(_PORTABLE_ERROR)
    if not 0 < info.st_size <= store.MAX_STORE_BYTES:
        raise store.StoreError(_LIMIT_ERROR)
    return info


def _same_portable(before: os.stat_result, after: os.stat_result) -> bool:
    return (os.path.samestat(before, after) and store._plain_file(after) and after.st_nlink == 1
            and (before.st_size, before.st_mtime_ns, before.st_ctime_ns, before.st_mode)
            == (after.st_size, after.st_mtime_ns, after.st_ctime_ns, after.st_mode))


def _copy_pinned_portable(source: store.StorePath, stage: Path, expected: str, end: float) -> None:
    """Copy a caller-pinned, closed portable file, not a live SQLite snapshot.

    No SQLite connection is held on this input: opening/closing a raw file
    descriptor in a process holding SQLite locks can release those locks.
    Exact independent byte pin and private full verification are mandatory.
    """
    path = store._resolve(source)
    before = _portable_info(path)
    flags = (os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
             | getattr(os, 'O_BINARY', 0))
    digest = hashlib.sha256()
    total = 0
    with os.fdopen(os.open(path, flags), 'rb') as src:
        if not _same_portable(before, os.fstat(src.fileno())):
            raise store.StoreError(_PORTABLE_ERROR)
        with os.fdopen(os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600), 'wb') as out:
            for chunk in iter(lambda: src.read(1024 * 1024), b''):
                _deadline(end)
                total += len(chunk)
                if total > before.st_size or total > store.MAX_STORE_BYTES:
                    raise store.StoreError(_PORTABLE_ERROR)
                digest.update(chunk)
                out.write(chunk)
        if total != before.st_size or not _same_portable(before, os.fstat(src.fileno())):
            raise store.StoreError(_PORTABLE_ERROR)
    if not _same_portable(before, _portable_info(path)):
        raise store.StoreError(_PORTABLE_ERROR)
    if digest.hexdigest() != expected:
        raise store.StoreError(_PIN_MISMATCH)


def _verify(stage: Path, end: float, *, logical: bool = False) -> Dict[str, Any]:
    with closing(store._connect(stage, readonly=True)) as db:
        _progress(db, end)
        db.execute('BEGIN')
        version = store._check_schema(db, store.ACTIVE_VERSIONS)
        store._check_journal_mode(db)
        size = _size(db)
        if db.execute('PRAGMA integrity_check(1)').fetchone() != ('ok',):
            raise store.StoreError(_DAMAGED)
        runs = store._count(db, 'SELECT COUNT(*) FROM runs')
        conflicts = store._count(db, 'SELECT COUNT(*) FROM conflicts')
        if runs > store.MAX_RUNS or conflicts > store.MAX_CONFLICTS:
            raise store.StoreError(_LIMIT_ERROR)
        if db.execute('SELECT 1 FROM conflicts GROUP BY project,repository,run_id HAVING COUNT(*)>? LIMIT 1',
                      (store.MAX_CONFLICTS_PER_RUN,)).fetchone():
            raise store.StoreError(_LIMIT_ERROR)
        # Fail before materializing oversized TEXT/BLOB. Valid canonical
        # envelope bytes are ASCII; all copied facts are much shorter.
        # SQLite 3.43+ can obtain TEXT/BLOB octet length from column
        # metadata rather than allocating an entire damaged stored value.
        # Older supported versions still need the portable CAST fallback.
        def byte_length(name: str) -> str:
            if sqlite3.sqlite_version_info >= (3, 43, 0):
                return f'octet_length({name})'
            return f'length(CAST({name} AS BLOB))'

        for table, columns in (('runs', store._RUN_COLUMNS), ('conflicts', (
                'project', 'repository', 'run_id', 'digest', 'branch', 'commit_sha', 'observed_at', 'reason'))):
            predicate = ' OR '.join(f'{byte_length(name)}>{store.MAX_EVIDENCE_BYTES if name == "evidence" else 128}'
                                    for name in columns)
            if db.execute(f'SELECT 1 FROM {table} WHERE {predicate} LIMIT 1').fetchone():
                raise store.StoreError(_LIMIT_ERROR)
        scopes = 0
        # Only an explicitly requested index migration needs the deterministic
        # digest of all validated logical rows (not the SQLite file bytes).
        fingerprint = hashlib.sha256(b'coverwhy-index-upgrade-logical-v1\0') if logical else None
        ordered_runs = ' ORDER BY project,repository,run_id' if logical else ''
        for row in db.execute(f'SELECT {",".join(store._RUN_COLUMNS)} FROM runs' + ordered_runs):
            _deadline(end)
            evidence, digest = store._verified_evidence(row)
            if fingerprint is not None:
                fingerprint.update(b'R' + bytes.fromhex(digest))
            scopes += len(evidence['scopes'])
        # Every retained row was verified above. Stream conflict metadata with
        # its corresponding retained identity, rejecting orphan rows too.
        rows = db.execute(
            'SELECT c.project,c.repository,c.run_id,c.reason,c.branch,c.commit_sha,c.observed_at,c.digest,'
            'r.branch,r.commit_sha,r.digest FROM conflicts c LEFT JOIN runs r '
            'ON c.project=r.project AND c.repository=r.repository AND c.run_id=r.run_id'
            + (' ORDER BY c.project,c.repository,c.run_id,c.digest' if logical else ''))
        for row in rows:
            _deadline(end)
            try:
                for label in row[:3]:
                    store._label(label)
                branch = store._label(row[4])
                sha = store._match(store._SHA, row[5], '')
                store._time(row[6])
                digest = store._match(store._DIGEST, row[7], '')
            except store.StoreError:
                raise store.StoreError(_DAMAGED) from None
            if row[10] is None or digest == row[10] or row[3] != store._conflict_reason(row[8:10], (branch, sha)):
                raise store.StoreError(_DAMAGED)
            if fingerprint is not None:
                record = store._json(row[:8])
                fingerprint.update(b'C' + len(record).to_bytes(4, 'big') + record)
        _deadline(end)
        receipt = {'runs': runs, 'conflicts': conflicts, 'scopes': scopes,
                   'database_bytes': size, 'store_schema_version': version}
        if fingerprint is not None:
            receipt['logical_sha256'] = fingerprint.hexdigest()
        return receipt


def _upgrade_repository_index(stage: Path, end: float) -> Dict[str, Any]:
    # Stage is already a caller-pinned v2 portable copy. Verify its complete
    # contents before mutation, then only create the additive index and header.
    before = _verify(stage, end, logical=True)
    if before['store_schema_version'] != store.VERSION:
        raise store.StoreError('repository index upgrade requires a closed verified version 2 backup')
    try:
        with store._write(stage, store.VERSION) as db:
            _progress(db, end)
            _deadline(end)
            page_size = store._count(db, 'PRAGMA page_size')
            db.execute(f'PRAGMA max_page_count={store.MAX_STORE_BYTES // page_size}')
            for _, _, sql in store._MIGRATION_V3:
                db.execute(sql)
            db.execute(f'PRAGMA user_version={store.INDEXED_VERSION}')
            store._check_schema(db, store.INDEXED_VERSION)
            _size(db)
            _deadline(end)
    except store.StoreError:
        if time.monotonic() >= end:
            raise store.StoreError(_LIMIT_ERROR) from None
        raise
    after = _verify(stage, end, logical=True)
    if after['store_schema_version'] != store.INDEXED_VERSION or any(
            before[name] != after[name] for name in ('runs', 'conflicts', 'scopes', 'logical_sha256')):
        raise store.StoreError(_DAMAGED)
    return {**after, 'source_store_schema_version': store.VERSION}



def copy_verified(source: store.StorePath, destination: store.StorePath, *,
                  expected_source_sha256: Optional[str] = None,
                  upgrade_repository_index: bool = False) -> Dict[str, Any]:
    """Return full verification receipt; never overwrite a destination.

    Only existing writable local directories are supported. A killed process
    may leave its private staging directory; no successfully reported result
    depends on it. The caller must control the destination directory.
    """
    end = time.monotonic() + MAX_SECONDS
    if upgrade_repository_index and expected_source_sha256 is None:
        raise store.StoreError('repository index upgrade requires an independently pinned source SHA-256')
    if expected_source_sha256 is not None:
        store._match(store._DIGEST, expected_source_sha256, 'expected source SHA-256 must be 64 lowercase hexadecimal digits')
    path = store._resolve(destination)
    try:
        _new_destination(path)
        with tempfile.TemporaryDirectory(prefix='.coverwhy-copy-', dir=path.parent) as temporary:
            stage = Path(temporary) / 'snapshot.sqlite'
            try:
                if expected_source_sha256 is None:
                    _copy_snapshot(source, stage, end)
                else:
                    _copy_pinned_portable(source, stage, expected_source_sha256, end)
                receipt = (_upgrade_repository_index(stage, end) if upgrade_repository_index
                           else _verify(stage, end))
            except MemoryError:
                # The portable SQLite byte-length fallback (or validation of
                # a large legal envelope) can exhaust a constrained process.
                # Nothing is published; retain the fixed resource limit error.
                raise store.StoreError(_LIMIT_ERROR) from None
            digest = hashlib.sha256()
            with stage.open('r+b') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    _deadline(end)
                    digest.update(chunk)
                os.fsync(stream.fileno())
            if (not upgrade_repository_index and expected_source_sha256 is not None
                    and digest.hexdigest() != expected_source_sha256):
                raise store.StoreError(_PIN_MISMATCH)
            _new_destination(path)
            _deadline(end)
            # Publish the already-verified file with an atomic create-if-absent
            # hardlink (not replace/rename-overwrite). Both names are within
            # the same local filesystem. The private alias is then removed.
            os.link(stage, path)
            stage.unlink()
            result = {'result': 'verified', 'sha256': digest.hexdigest(), **receipt}
            if expected_source_sha256 is not None:
                result.update(source_sha256=expected_source_sha256, source_sha256_verified=True)
        if os.name == 'posix':
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        return result
    except sqlite3.Error as error:
        if time.monotonic() >= end:
            raise store.StoreError(_LIMIT_ERROR) from None
        raise store._public(error) from None
    except OSError:
        raise store.StoreError('unable to create verified backup at a new path; inspect before retrying') from None
