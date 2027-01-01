"""SQLite store for the experimental local aggregate evidence service.

The store keeps one immutable canonical evidence envelope per run, plus the
digest of anything later rejected for the same run identity. It is a trusted
local file, not a tamper-evident log: see docs/service-storage.md for the
journal mode, locking, recovery and limit decisions.

Never open the database file directly in a process that uses this module.
On POSIX, closing any descriptor for a file drops every lock the process holds
on it, including those of SQLite connections in other threads.
"""
from __future__ import annotations

import base64
import binascii
from contextlib import closing, contextmanager
from datetime import datetime
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple, Union

import coverwhy_service_contract as contract

APP_ID = 0x43575331  # CWS1; coverwhy_history uses CWH1
VERSION = 2  # default creation and legacy in-place v1 migration
INDEXED_VERSION = 3  # opt-in, separately pinned portable copy upgrade
ACTIVE_VERSIONS = (VERSION, INDEXED_VERSION)

# Growth limits. Each is checked inside the write transaction, before the
# write. Lowering one below the present size stops writes, never reads.
MAX_RUNS = 100_000
MAX_CONFLICTS = 10_000
MAX_CONFLICTS_PER_RUN = 100
MAX_EVIDENCE_BYTES = 1024 * 1024
MAX_STORE_BYTES = 1024 * 1024 * 1024
WRITE_RESERVE_BYTES = 64 * 1024  # index and page overhead of one ingest

MAX_LIMIT = 200
# A page stops early (with a cursor) once this much stored evidence was read.
MAX_PAGE_EVIDENCE_BYTES = 16 * 1024 * 1024
MAX_CURSOR_CHARS = 2048
BUSY_TIMEOUT_SECONDS = 15.0

LIMITS = (
    'Identity, observation time, native status and shard completeness are caller assertions, not authenticated facts.',
    'Digests show equality of bytes only; they do not authenticate execution.',
    'Missing, incomplete and carried evidence is never zero and never current.',
    'Only the gate value "passed" is a pass; the gate is derived when queried and is not stored.',
    'The first evidence stored for a run is kept; later contradictory evidence is rejected and only its identity and digest are recorded.',
    'shared_sources marks runs of one repository with identical source digests, which can be copied evidence.',
)

_LABEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\Z', re.ASCII)
_SCOPE = re.compile(r'(?:total|(?:flag|component):[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127})\Z', re.ASCII)
_SHA = re.compile(r'(?:[0-9a-f]{40}|[0-9a-f]{64})\Z', re.ASCII)
_DIGEST = re.compile(r'[0-9a-f]{64}\Z', re.ASCII)
_TIME = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z', re.ASCII)
_TESTS = ('records', 'passed', 'failed', 'error', 'skipped', 'unknown')
_RESERVED_SUFFIXES = ('-journal', '-wal', '-shm')

# Columns other than evidence repeat facts from the envelope for keys and
# filters. They are compared with the envelope whenever a row is returned.
_CREATE_RUNS = '''CREATE TABLE runs (
 project TEXT NOT NULL, repository TEXT NOT NULL, run_id TEXT NOT NULL,
 branch TEXT NOT NULL, commit_sha TEXT NOT NULL, observed_at TEXT NOT NULL,
 native_status TEXT NOT NULL, policy_mode TEXT, policy_verdict TEXT, policy_passes INTEGER,
 shards_state TEXT NOT NULL, test_failures INTEGER, digest TEXT NOT NULL, sources_digest TEXT, evidence TEXT NOT NULL,
 PRIMARY KEY(project,repository,run_id)
)'''
_RUN_COLUMNS = ('project', 'repository', 'run_id', 'branch', 'commit_sha', 'observed_at', 'native_status',
                'policy_mode', 'policy_verdict', 'policy_passes', 'shards_state',
                'test_failures', 'digest', 'sources_digest', 'evidence')
_CREATE_CONFLICTS = '''CREATE TABLE conflicts (
 project TEXT NOT NULL, repository TEXT NOT NULL, run_id TEXT NOT NULL,
 digest TEXT NOT NULL, branch TEXT NOT NULL, commit_sha TEXT NOT NULL, observed_at TEXT NOT NULL,
 reason TEXT NOT NULL CHECK(reason IN ('identity_mismatch','content_mismatch')),
 PRIMARY KEY(project,repository,run_id,digest)
)'''
# (type, name, sql), in creation order. A migration adds objects only.
_SCHEMA_V1 = (('table', 'runs', _CREATE_RUNS),)
_MIGRATION_V2 = (
    ('table', 'conflicts', _CREATE_CONFLICTS),
    ('index', 'conflicts_by_time',
     'CREATE INDEX conflicts_by_time ON conflicts(project,observed_at,run_id,repository,digest)'),
    ('index', 'runs_by_time', 'CREATE INDEX runs_by_time ON runs(project,observed_at,run_id,repository)'),
    ('index', 'runs_by_branch',
     'CREATE INDEX runs_by_branch ON runs(project,repository,branch,observed_at,run_id)'),
    ('index', 'runs_by_sources',
     'CREATE INDEX runs_by_sources ON runs(project,repository,sources_digest,run_id)'),
)
_MIGRATION_V3 = (
    ('index', 'runs_by_repository_time',
     'CREATE INDEX runs_by_repository_time ON runs(project,repository,observed_at,run_id)'),
)
_SCHEMAS = {1: _SCHEMA_V1, 2: _SCHEMA_V1 + _MIGRATION_V2,
            3: _SCHEMA_V1 + _MIGRATION_V2 + _MIGRATION_V3}

_ALTERED = 'a stored record failed verification; the store was altered or damaged'

StorePath = Union[str, Path]
Item = Dict[str, Any]


class StoreError(ValueError):
    """Fixed public failure; never contains input values, paths or SQL."""


# --- argument checks -------------------------------------------------------

def _match(pattern: 're.Pattern[str]', value: object, message: str) -> str:
    if not isinstance(value, str) or not pattern.match(value):
        raise StoreError(message)
    return value


def _label(value: object) -> str:
    return _match(_LABEL, value, 'invalid label in query')


def _time(value: object) -> str:
    text = _match(_TIME, value, 'query time must be YYYY-MM-DDTHH:MM:SSZ')
    try:
        datetime.strptime(text, '%Y-%m-%dT%H:%M:%SZ')
    except ValueError:
        raise StoreError('query time must be YYYY-MM-DDTHH:MM:SSZ') from None
    return text


def _window(since: Optional[str], until: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    since = None if since is None else _time(since)
    until = None if until is None else _time(until)
    if since is not None and until is not None and since >= until:
        raise StoreError('query window must start before its end')
    return since, until


def _limit(value: object) -> int:
    if type(value) is not int or not 1 <= value <= MAX_LIMIT:
        raise StoreError('query limit must be 1 to 200')
    return value


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')


def _cursor_tag(binding: Sequence[object], key: Sequence[str]) -> str:
    return hashlib.sha256(_json([list(binding), list(key)])).hexdigest()


def _encode_cursor(binding: Sequence[object], key: Sequence[str]) -> str:
    raw = _json([1, _cursor_tag(binding, key), list(key)])
    return base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')


def _decode_cursor(binding: Sequence[object], cursor: Optional[str],
                   patterns: Sequence['re.Pattern[str]']) -> Optional[List[str]]:
    """Return the keyset position, or fail unless this exact query issued it.

    The tag detects misuse and damage. It is not a signature: a cursor only
    selects a position in results the caller may already read.
    """
    if cursor is None:
        return None
    message = 'cursor is invalid or belongs to a different query'
    if not isinstance(cursor, str) or not 0 < len(cursor) <= MAX_CURSOR_CHARS:
        raise StoreError(message)
    try:
        raw = base64.b64decode(cursor.encode('ascii') + b'=' * (-len(cursor) % 4), altchars=b'-_', validate=True)
        value = json.loads(raw.decode('ascii'))
    except (ValueError, binascii.Error, RecursionError):
        raise StoreError(message) from None
    if (not isinstance(value, list) or len(value) != 3 or type(value[0]) is not int
            or not isinstance(value[2], list) or len(value[2]) != len(patterns)
            or not all(isinstance(part, str) and pattern.match(part) for part, pattern in zip(value[2], patterns))
            or _encode_cursor(binding, value[2]) != cursor):
        raise StoreError(message)
    return value[2]


# --- files and connections -------------------------------------------------

def _resolve(raw: StorePath) -> Path:
    """Resolve parent aliases, but never a final symbolic link."""
    try:
        path = Path(raw)
        if not path.name or path.name == '..' or path.name.lower().endswith(_RESERVED_SUFFIXES):
            raise StoreError('store path must not be empty or use a reserved SQLite suffix')
        return path.parent.resolve(strict=True) / path.name
    except StoreError:
        raise
    except (OSError, RuntimeError, ValueError, TypeError):
        raise StoreError('store directory is missing or inaccessible') from None


def _plain_file(info: os.stat_result) -> bool:
    return (stat.S_ISREG(info.st_mode) and info.st_nlink <= 1
            and not getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))


def _sidecar(path: Path, suffix: str) -> Optional[os.stat_result]:
    try:
        return path.with_name(path.name + suffix).lstat()
    except FileNotFoundError:
        return None
    except OSError:
        raise StoreError('store sidecar files cannot be checked') from None


def _check_files(path: Path) -> os.stat_result:
    try:
        info = path.lstat()
    except (OSError, ValueError):
        raise StoreError('store is missing or inaccessible') from None
    if not _plain_file(info) or info.st_nlink != 1:
        raise StoreError('store must be a regular file without symbolic or hard links')
    if _sidecar(path, '-wal') or _sidecar(path, '-shm'):
        raise StoreError('unexpected write-ahead-log files beside the store; nothing was changed')
    # A regular -journal is normal: a live writer's, or one left by a crash
    # that SQLite must replay. A linked one was not created by SQLite.
    journal = _sidecar(path, '-journal')
    if journal is not None and not _plain_file(journal):
        raise StoreError('unsafe rollback journal beside the store; nothing was changed')
    return info


def _check_header(db: sqlite3.Connection) -> int:
    if db.execute('PRAGMA application_id').fetchone()[0] != APP_ID:
        raise StoreError('file is not a CoverWhy service store')
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version > INDEXED_VERSION:
        raise StoreError('store was written by a newer CoverWhy version')
    if version not in _SCHEMAS:
        raise StoreError('store has an unsupported schema version')
    return version


def _check_schema(db: sqlite3.Connection, expected: Optional[Union[int, Tuple[int, ...]]]) -> int:
    """Refuse any object we did not create, and any version not asked for."""
    version = _check_header(db)
    actual = db.execute("SELECT type,name,sql FROM sqlite_master "
                        "WHERE name NOT GLOB 'sqlite_autoindex_*' ORDER BY name").fetchall()
    if actual != sorted(_SCHEMAS[version], key=lambda entry: entry[1]):
        raise StoreError('store schema was altered; refusing to use it')
    if expected is not None and version not in (expected if isinstance(expected, tuple) else (expected,)):
        if version < VERSION:
            raise StoreError('store uses an older schema; run the explicit migrate command')
        raise StoreError('store schema is not supported for this operation')
    return version


def _connect(raw: StorePath, readonly: bool) -> sqlite3.Connection:
    path = _resolve(raw)
    before = _check_files(path)
    uri = path.as_uri()
    db = None
    try:
        # Identify the file before SQLite may replay a journal into it. An
        # immutable connection ignores journals and takes no locks, and unlike
        # open() its close does not drop locks held by other threads. While a
        # commit is being written the header can name pages that are not there
        # yet; writable_schema makes SQLite tolerate that (nothing is written).
        db = sqlite3.connect(uri + '?mode=ro&immutable=1', uri=True, isolation_level=None)
        db.execute('PRAGMA writable_schema=ON')
        _check_header(db)
        db.close()
        db = sqlite3.connect(uri + ('?mode=ro' if readonly else '?mode=rw'), uri=True,
                             timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None)
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA cell_size_check=ON')
        # EXTRA also syncs the directory after the journal is removed, so a
        # reported result is not rolled back by a power failure.
        db.execute('PRAGMA query_only=ON' if readonly else 'PRAGMA synchronous=EXTRA')
        if not os.path.samestat(before, _check_files(path)):
            raise StoreError('store was replaced while it was being opened')
        return db
    except (sqlite3.Error, StoreError) as error:
        if db is not None:
            db.close()
        raise _public(error) from None


def _public(error: Exception) -> StoreError:
    if isinstance(error, StoreError):
        return error
    if isinstance(error, sqlite3.OperationalError) and 'locked' in str(error):
        return StoreError('store is busy; retry later')
    if isinstance(error, sqlite3.OperationalError) and str(error) == 'user-defined function raised exception':
        return StoreError(_ALTERED)  # the gate function could not verify the supplied row
    if isinstance(error, sqlite3.DatabaseError) and not isinstance(error, sqlite3.OperationalError):
        return StoreError('store is not a valid SQLite database or is damaged')
    return StoreError('store operation failed; no partial change was kept')


def _check_journal_mode(db: sqlite3.Connection) -> None:
    if db.execute('PRAGMA journal_mode').fetchone()[0] != 'delete':
        raise StoreError('store journal mode was changed; refusing to use it')


@contextmanager
def _write(raw: StorePath, expected: Optional[Union[int, Tuple[int, ...]]]) -> Iterator[sqlite3.Connection]:
    """One BEGIN IMMEDIATE transaction: commits on success, else rolls back.

    Opening read-write also replays a journal left by a killed writer.
    """
    db = _connect(raw, readonly=False)
    try:
        db.execute('BEGIN IMMEDIATE')
        _check_journal_mode(db)
        _check_schema(db, expected)
        yield db
        db.execute('COMMIT')
    except (sqlite3.Error, StoreError) as error:
        raise _public(error) from None
    finally:
        try:
            if db.in_transaction:
                db.execute('ROLLBACK')
        except sqlite3.Error:
            pass  # Closing discards the transaction; a journal is replayed on the next open.
        finally:
            db.close()


# --- create and migrate ----------------------------------------------------

def _create(raw: StorePath, version: int) -> None:
    path = _resolve(raw)
    if any(_sidecar(path, suffix) for suffix in _RESERVED_SUFFIXES):
        raise StoreError('SQLite sidecar files already exist at the new store path')
    try:
        # O_EXCL never follows or replaces an existing name, link or not.
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except (OSError, ValueError):
        raise StoreError('store must be a new path in an existing writable directory') from None
    db = None
    try:
        db = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None)
        db.execute('PRAGMA synchronous=EXTRA')
        db.execute('PRAGMA journal_mode=DELETE')
        db.execute('BEGIN IMMEDIATE')
        for _, _, sql in _SCHEMAS[version]:
            db.execute(sql)
        db.execute(f'PRAGMA application_id={APP_ID}')
        db.execute(f'PRAGMA user_version={version}')
        db.execute('COMMIT')
    except sqlite3.Error:
        # The incomplete file is left alone: the name may no longer be ours.
        raise StoreError('store creation failed; inspect the incomplete file and use a new path') from None
    finally:
        if db is not None:
            db.close()


def init_store(path: StorePath) -> None:
    """Create a store at a path that does not exist yet. Never overwrites."""
    _create(path, VERSION)


def migrate_store(path: StorePath) -> dict:
    """Upgrade an older store in one transaction, or leave it unchanged."""
    with _write(path, None) as db:
        found = _check_schema(db, None)
        if found in ACTIVE_VERSIONS:
            result = 'unchanged'
            target = found
        else:
            if db.execute('PRAGMA quick_check(1)').fetchone()[0] != 'ok':
                raise StoreError('store is damaged; migration was not started')
            for _, _, sql in _MIGRATION_V2:
                db.execute(sql)
            db.execute(f'PRAGMA user_version={VERSION}')
            _check_schema(db, VERSION)
            result = 'migrated'
            target = VERSION
    return {'result': result, 'from_version': found, 'schema_version': target}


def inspect_store(path: StorePath) -> Item:
    """Inspect schema and snapshot counts only; never migrate or recover a journal."""
    with closing(_connect(path, readonly=True)) as db:
        try:
            db.execute('BEGIN')  # exact schema and counts use one read snapshot
            version = _check_schema(db, None)
            _check_journal_mode(db)
            runs = _count(db, 'SELECT COUNT(*) FROM runs')
            conflicts = None if version == 1 else _count(db, 'SELECT COUNT(*) FROM conflicts')
            size = _count(db, 'PRAGMA page_count') * _count(db, 'PRAGMA page_size')
        except sqlite3.Error as error:
            raise _public(error) from None
        finally:
            if db.in_transaction:
                db.execute('ROLLBACK')
    # These choices describe schema compatibility, not verification of data,
    # disk space, or whether a source is a closed independently pinned backup.
    if version == 1:
        choices = {
            'ordinary_read_write': 'requires_legacy_migrate',
            'backup_restore': 'requires_legacy_migrate',
            'repository_index_upgrade': 'requires_legacy_migrate',
        }
    else:
        choices = {
            'ordinary_read_write': 'supported_schema',
            'backup_restore': 'supported_schema',
            'repository_index_upgrade': (
                'requires_closed_pinned_v2_backup' if version == VERSION else 'already_indexed'),
        }
    return {
        'store_schema_version': version,
        'default_store_schema_version': VERSION,
        'opt_in_index_store_schema_version': INDEXED_VERSION,
        'repository_time_index': version == INDEXED_VERSION,
        'runs': runs,
        'conflicts': conflicts,
        'database_bytes': size,
        'schema_choices': choices,
        'metadata_only': True,
        'full_snapshot_verified': False,
        'source_sha256_verified': False,
    }


# --- ingest ----------------------------------------------------------------

def _gate_facts(evidence: dict) -> Tuple[object, ...]:
    policy, tests = evidence['policy'], evidence['tests']
    policy_facts = ((None, None, None) if policy is None
                    else (policy['mode'], policy['verdict'], policy['checks']['pass']))
    return (evidence['native']['status'], *policy_facts, evidence['shards']['state'],
            None if tests is None else tests['failed'] + tests['error'])


def _facts(evidence: dict, digest: str) -> Tuple[object, ...]:
    """Column values of an envelope, in _RUN_COLUMNS order without evidence."""
    who, sources = evidence['identity'], evidence['sources']
    return (who['project'], who['repository'], who['run_id'], who['branch'], who['commit'],
            evidence['observed_at'], *_gate_facts(evidence), digest,
            None if not sources else hashlib.sha256(
                _json(sorted([source['role'], source['sha256']] for source in sources))).hexdigest())


def _bounded_evidence_sql(column: str) -> str:
    """Return only a bounded selected TEXT envelope, never a large value to Python.

    column is an internal SQL identifier, not a query argument. SQLite 3.43+
    can determine a stored column's byte length from metadata without loading
    a large TEXT value. Older SQLite uses the portable byte-length fallback;
    invalid storage types are short-circuited by CASE on every version.
    Reading uses the immutable contract cap, not a lowered write-only limit.
    """
    byte_length = (f'octet_length({column})' if sqlite3.sqlite_version_info >= (3, 43, 0)
                   else f'length(CAST({column} AS BLOB))')
    return (f"CASE WHEN typeof({column})!='text' THEN NULL "
            f"WHEN {byte_length}>{contract.MAX_BYTES} THEN NULL ELSE {column} END")


def _selected_run_columns(prefix: str = '') -> str:
    return ','.join([*(prefix + name for name in _RUN_COLUMNS[:-1]),
                     _bounded_evidence_sql(prefix + 'evidence')])


@contextmanager
def _selected_rows(db: sqlite3.Connection, sql: str, params: Sequence[object]) -> Iterator[sqlite3.Cursor]:
    # Older SQLite may need to load a damaged TEXT value to obtain its byte
    # length. Resource exhaustion must still fail closed via the fixed store
    # error, rather than escaping as a Python MemoryError/traceback.
    try:
        with closing(db.execute(sql, tuple(params))) as cursor:
            yield cursor
    except MemoryError:
        raise StoreError(_ALTERED) from None


def _verified_evidence(row: Sequence[Any]) -> Tuple[Item, str]:
    """Revalidate the canonical stored envelope and all copied facts."""
    raw = row[-1]
    if not isinstance(raw, str) or len(raw) > contract.MAX_BYTES:
        raise StoreError(_ALTERED)
    try:
        data = raw.encode('ascii')
        evidence = contract.parse_evidence(data)
        digest = hashlib.sha256(data).hexdigest()
        valid = contract.canonical(evidence) == data and _facts(evidence, digest) == tuple(row[:-1])
    except (contract.ContractError, UnicodeError):
        valid = False
    if not valid:
        raise StoreError(_ALTERED)
    return evidence, digest


def _conflict_reason(stored: Sequence[object], rejected: Sequence[object]) -> str:
    return 'content_mismatch' if tuple(stored[:2]) == tuple(rejected[:2]) else 'identity_mismatch'


def _count(db: sqlite3.Connection, sql: str, params: Sequence[object] = ()) -> int:
    return db.execute(sql, tuple(params)).fetchone()[0]


def _check_space(db: sqlite3.Connection, payload: int) -> None:
    used = _count(db, 'PRAGMA page_count') * _count(db, 'PRAGMA page_size')
    if used + payload + WRITE_RESERVE_BYTES > MAX_STORE_BYTES:
        raise StoreError('store has reached its size limit; nothing was written')


def ingest(path: StorePath, evidence: dict) -> Dict[str, str]:
    """Store one run, or report why the stored first record stays."""
    try:
        raw = contract.canonical(contract.validate_evidence(evidence))
        if len(raw) > MAX_EVIDENCE_BYTES:
            raise StoreError('evidence exceeds the stored size limit')
        # Validate the exact bytes that readers will have to parse.
        evidence = contract.parse_evidence(raw)
    except contract.ContractError as error:
        raise StoreError(str(error)) from None
    digest = contract.evidence_digest(evidence)
    facts = _facts(evidence, digest)
    project, repository, run_id, branch, commit, observed_at = facts[:6]
    key = (project, repository, run_id)
    where = ' WHERE project=? AND repository=? AND run_id=?'
    with _write(path, ACTIVE_VERSIONS) as db:
        with _selected_rows(db, f'SELECT {_selected_run_columns()} FROM runs' + where, key) as rows:
            first = rows.fetchone()
        if first is None:
            if _count(db, 'SELECT COUNT(*) FROM runs') >= MAX_RUNS:
                raise StoreError('store has reached its run limit; nothing was written')
            _check_space(db, len(raw))
            db.execute(f"INSERT INTO runs({','.join(_RUN_COLUMNS)}) VALUES ({','.join('?' * len(_RUN_COLUMNS))})",
                       (*facts, raw.decode('ascii')))
            result = 'stored'
        else:
            # A retry must not acknowledge an envelope that cannot be read
            # back, nor append a conflict to an invalid retained record.
            _, first_digest = _verified_evidence(first)
            if first_digest == digest:
                result = 'duplicate'
            else:
                result = 'conflict'
                reason = _conflict_reason(first[3:5], (branch, commit))
                rejected = db.execute('SELECT branch,commit_sha,observed_at,reason FROM conflicts'
                                      + where + ' AND digest=?', (*key, digest)).fetchone()
                if rejected is not None:
                    if rejected != (branch, commit, observed_at, reason):
                        raise StoreError(_ALTERED)
                else:
                    if (_count(db, 'SELECT COUNT(*) FROM conflicts') >= MAX_CONFLICTS
                            or _count(db, 'SELECT COUNT(*) FROM conflicts' + where, key) >= MAX_CONFLICTS_PER_RUN):
                        raise StoreError('conflicting evidence was rejected but the conflict limit prevents recording it')
                    _check_space(db, 0)
                    db.execute('INSERT INTO conflicts(project,repository,run_id,digest,branch,commit_sha,observed_at,reason)'
                               ' VALUES (?,?,?,?,?,?,?,?)', (*key, digest, branch, commit, observed_at, reason))
    return {'result': result, 'digest': digest}


# --- queries ---------------------------------------------------------------

@lru_cache(maxsize=1024)
def _gate(status: str, mode: Optional[str], verdict: Optional[str], passes: Optional[int], shards: str,
          failures: Optional[int]) -> str:
    return contract.gate_from_facts(status, mode, verdict, passes, shards, failures)


def _gate_with_tests(status: str, mode: Optional[str], verdict: Optional[str], passes: Optional[int],
                     shards: str, failures: Optional[int], raw: str, expected_digest: str) -> str:
    """Only otherwise-passing supplied JUnit needs the saved certainty fact.

    SQLite v2 already stores the envelope, not its derived gate. Check the
    exact canonical evidence, retained digest and copied gate facts before
    using its test certainty. A stale digest must not change filtered
    membership before _Run gets a chance to read the row. Do not put raw
    envelopes in the small facts-only LRU cache.
    """
    base = _gate(status, mode, verdict, passes, shards, failures)
    if base != 'passed' or failures != 0:
        return base
    if not isinstance(raw, str) or len(raw) > contract.MAX_BYTES:
        raise StoreError(_ALTERED)
    try:
        data = raw.encode('ascii')
        if hashlib.sha256(data).hexdigest() != expected_digest:
            raise StoreError(_ALTERED)
        evidence = contract.parse_evidence(data)
        valid = (contract.canonical(evidence) == data
                 and _gate_facts(evidence) == (status, mode, verdict, passes, shards, failures))
    except (contract.ContractError, UnicodeError):
        valid = False
    if not valid:
        raise StoreError(_ALTERED)
    return contract.gate_from_facts(status, mode, verdict, passes, shards, failures,
                                    contract.has_incomplete_tests(evidence['tests']))


_ROW = _selected_run_columns('r.') + ''',
 (SELECT COUNT(*) FROM conflicts c WHERE c.project=r.project AND c.repository=r.repository AND c.run_id=r.run_id),
 r.sources_digest IS NOT NULL AND EXISTS(SELECT 1 FROM runs s WHERE s.project=r.project
  AND s.repository=r.repository AND s.sources_digest=r.sources_digest AND s.run_id<>r.run_id),
 EXISTS(SELECT 1 FROM runs t WHERE t.project=r.project AND t.repository=r.repository AND t.branch=r.branch
  AND t.observed_at=r.observed_at AND t.run_id<>r.run_id)'''


class _Run:
    """One stored run, fully revalidated against its envelope."""

    def __init__(self, row: Sequence[Any]) -> None:
        self.evidence, self.digest = _verified_evidence(row[:len(_RUN_COLUMNS)])
        self.gate = contract.gate(self.evidence)
        conflicts, shared, tied = row[len(_RUN_COLUMNS):]
        self.conflicts, self.shared, self.tied = conflicts, bool(shared), bool(tied)

    def base(self) -> Item:
        who = self.evidence['identity']
        return {**{name: who[name] for name in ('project', 'repository', 'branch', 'commit', 'run_id')},
                'observed_at': self.evidence['observed_at'], 'digest': self.digest,
                'gate': self.gate, 'conflicts': self.conflicts, 'shared_sources': self.shared}

    def summary(self) -> Item:
        return {**self.base(), **{name: self.evidence[name] for name in ('native', 'shards', 'policy')}}

    def scope(self, name: str) -> Item:
        for scope in self.evidence['scopes']:
            if scope['name'] == name:
                return {**_scope_item(scope), 'recorded': True}
        # The run says nothing about this scope: a visible gap, not a skip.
        return {'unit': None, 'state': 'missing', 'covered': None, 'measured': None, 'percent': None,
                'carried_from': None, 'recorded': False}


def _scope_item(scope: Item) -> Item:
    item = {name: scope[name] for name in ('unit', 'state', 'covered', 'measured', 'carried_from')}
    item['percent'] = (contract.percent(scope['covered'], scope['measured'])
                       if scope['state'] == 'observed' else None)
    return item


def _delta(older: Optional[_Run], old: Optional[Item], newer: _Run, new: Item) -> Item:
    """Compare with the immediately preceding run only; never look past it."""
    reason = None
    if new['state'] != 'observed':
        reason = 'current_not_observed'
    elif older is None or old is None:
        reason = 'no_previous_run_in_window'
    elif older.tied or newer.tied:
        reason = 'timestamp_not_unique'
    elif old['state'] != 'observed':
        reason = 'previous_not_observed'
    elif old['unit'] != new['unit'] or new['unit'] is None:
        reason = 'unit_changed'
    # The retained envelope's raw counts stay visible, but a known rejected
    # contradictory envelope means neither incident count comparison should
    # be presented as an ordinary compared edge. The same look-ahead run is
    # used at a page boundary; never bridge past the contested observation.
    elif newer.conflicts:
        reason = 'current_has_conflicts'
    elif older.conflicts:
        reason = 'previous_has_conflicts'
    if reason is not None or older is None or old is None:
        return {'status': 'withheld', 'reason': reason}
    points = direction = None
    if old['measured'] and new['measured']:
        # Exact fractions; hundredths of a point, truncated toward zero.
        change = new['covered'] * old['measured'] - old['covered'] * new['measured']
        size = abs(change) * 10000 // (old['measured'] * new['measured'])
        points = f"{'-' if change < 0 and size else ''}{size // 100}.{size % 100:02d}"
        direction = 'up' if change > 0 else 'down' if change < 0 else 'unchanged'
    return {'status': 'compared', 'from_run_id': older.evidence['identity']['run_id'],
            'from_commit': older.evidence['identity']['commit'], 'from_observed_at': older.evidence['observed_at'],
            'covered': new['covered'] - old['covered'], 'measured': new['measured'] - old['measured'],
            'percent_points': points, 'direction': direction}


def _document(query: str, items: List[Item], cursor: Optional[str]) -> dict:
    return {'kind': 'coverwhy-service-' + query, 'schema_version': 1, 'items': items,
            'next_cursor': cursor, 'limits': list(LIMITS)}


class Reader:
    """Read-only queries. Each call sees one consistent snapshot.

    No lock is held between calls. Use a Reader only in the thread that
    opened it; open one per request.
    """

    def __init__(self, path: StorePath, *, recover_journal: bool = True) -> None:
        self._path = _resolve(path)
        self._recover_journal = recover_journal
        self._db = _connect(path, readonly=True)
        try:
            self._db.create_function('cw_gate', 6, _gate)
            self._db.create_function('cw_gate_with_tests', 8, _gate_with_tests)
            with self._snapshot():
                pass
        except BaseException:
            self._db.close()
            raise

    def _begin(self) -> None:
        self._db.execute('BEGIN')
        _check_schema(self._db, ACTIVE_VERSIONS)  # The first read takes the shared lock.
        _check_journal_mode(self._db)

    @contextmanager
    def _snapshot(self) -> Iterator[sqlite3.Connection]:
        try:
            try:
                self._begin()
            except sqlite3.OperationalError as error:
                # A read-only connection may not replay a killed writer's
                # journal. Let a read-write connection do it, then retry once.
                if self._db.in_transaction:
                    self._db.execute('ROLLBACK')
                if (not self._recover_journal or 'locked' in str(error)
                        or _sidecar(self._path, '-journal') is None):
                    raise
                with _write(self._path, None):
                    pass
                self._begin()
            yield self._db
        except sqlite3.Error as error:
            raise _public(error) from None
        finally:
            try:
                if self._db.in_transaction:
                    self._db.execute('ROLLBACK')
            except sqlite3.Error:
                pass

    def _runs(self, where: List[str], params: List[object], order: str, limit: int) -> Tuple[List[_Run], bool]:
        """Up to limit runs plus one look-ahead run when more exist."""
        with self._snapshot() as db:
            rows: List[Sequence[Any]] = []
            size = 0
            sql = f"SELECT {_ROW} FROM runs r WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?"
            with _selected_rows(db, sql, (*params, limit + 1)) as selected:
                for row in selected:
                    raw = row[len(_RUN_COLUMNS) - 1]
                    if not isinstance(raw, str):
                        raise StoreError(_ALTERED)
                    rows.append(row)
                    size += len(raw)
                    if len(rows) > limit or (len(rows) > 1 and size > MAX_PAGE_EVIDENCE_BYTES):
                        more = True
                        break
                else:
                    more = False
        # Parsing happens after the shared lock is released.
        return [_Run(row) for row in rows], more

    def projects(self, limit: int = 50, cursor: Optional[str] = None) -> dict:
        limit, binding = _limit(limit), ['projects']
        after = _decode_cursor(binding, cursor, (_LABEL, _LABEL))
        with self._snapshot() as db:
            rows = db.execute(
                'SELECT r.project,r.repository,COUNT(*),COUNT(DISTINCT r.branch),MIN(r.observed_at),MAX(r.observed_at),'
                '(SELECT COUNT(*) FROM conflicts c WHERE c.project=r.project AND c.repository=r.repository)'
                ' FROM runs r' + ('' if after is None else ' WHERE (r.project,r.repository)>(?,?)') +
                ' GROUP BY r.project,r.repository ORDER BY r.project,r.repository LIMIT ?',
                (*(after or ()), limit + 1)).fetchall()
        names = ('project', 'repository', 'runs', 'branches', 'first_observed_at', 'last_observed_at', 'conflicts')
        items = [dict(zip(names, row)) for row in rows[:limit]]
        return _document('projects', items, _encode_cursor(binding, rows[limit - 1][:2]) if len(rows) > limit else None)

    def runs(self, project: str, repository: Optional[str] = None, branch: Optional[str] = None,
             commit: Optional[str] = None, run_id: Optional[str] = None, gate: Optional[str] = None,
             since: Optional[str] = None, until: Optional[str] = None, order: str = 'desc',
             limit: int = 50, cursor: Optional[str] = None) -> dict:
        limit = _limit(limit)
        since, until = _window(since, until)
        if order not in ('asc', 'desc'):
            raise StoreError('query order must be asc or desc')
        if gate is not None and gate not in contract.GATES:
            raise StoreError('unknown gate in query')
        where, params = ['r.project=?'], [_label(project)]  # type: List[str], List[object]
        for column, value in (('repository', repository), ('branch', branch), ('run_id', run_id)):
            if value is not None:
                where.append(f'r.{column}=?')
                params.append(_label(value))
        if commit is not None:
            where.append('r.commit_sha=?')
            params.append(_match(_SHA, commit, 'query commit must be 40 or 64 lowercase hexadecimal digits'))
        if gate is not None:
            facts = ('r.native_status,r.policy_mode,r.policy_verdict,r.policy_passes,'
                     'r.shards_state,r.test_failures')
            # Certainty only splits the otherwise-passed class. All other
            # gates can use the original facts-only filter; returned rows
            # still go through _Run's exact envelope verification. A filter
            # does not audit unrelated rows that cannot match it.
            if gate in ('passed', 'tests_incomplete'):
                # A lazy CASE avoids reading the envelope for earlier
                # nonpasses or absent JUnit, where certainty cannot change it.
                where.append(f"(CASE WHEN r.test_failures=0 AND cw_gate({facts})='passed'"
                             f" THEN cw_gate_with_tests({facts},{_bounded_evidence_sql('r.evidence')},r.digest) ELSE cw_gate({facts}) END)=?")
            else:
                where.append(f'cw_gate({facts})=?')
            params.append(gate)
        self._add_window(where, params, since, until)
        binding = ['runs', project, repository, branch, commit, run_id, gate, since, until, order]
        after = _decode_cursor(binding, cursor, (_TIME, _LABEL, _LABEL))
        if after is not None:
            where.append(f"(r.observed_at,r.run_id,r.repository){'>' if order == 'asc' else '<'}(?,?,?)")
            params.extend(after)
        rows, more = self._runs(where, params, f'r.observed_at {order},r.run_id {order},r.repository {order}', limit)
        page = [run.summary() for run in (rows[:-1] if more else rows)]
        return _document('runs', page, self._next(binding, page, ('observed_at', 'run_id', 'repository'), more))

    def run(self, project: str, repository: str, run_id: str) -> dict:
        key = (_label(project), _label(repository), _label(run_id))
        with self._snapshot() as db:
            with _selected_rows(db, f'SELECT {_ROW} FROM runs r WHERE r.project=? AND r.repository=? AND r.run_id=?', key) as rows:
                row = rows.fetchone()
            rejected, _ = self._conflicts(db, ['c.project=?', 'c.repository=?', 'c.run_id=?'], key,
                                       'c.observed_at DESC,c.digest DESC', -1)
        if row is None:
            return _document('run', [], None)
        run = _Run(row)
        item = {**run.summary(), 'tests': run.evidence['tests'], 'sources': run.evidence['sources'],
                'scopes': [{'name': scope['name'], **_scope_item(scope)} for scope in run.evidence['scopes']],
                'rejected': [{'reason': conflict['reason'], **conflict['rejected']} for conflict in rejected]}
        return _document('run', [item], None)

    def _series(self, query: str, project: str, repository: str, branch: str, scope: Optional[str],
                since: Optional[str], until: Optional[str], limit: int,
                cursor: Optional[str]) -> Tuple[List[object], List[_Run], bool]:
        """Newest-first runs of one branch, shared by history and tests."""
        limit = _limit(limit)
        since, until = _window(since, until)
        where = ['r.project=?', 'r.repository=?', 'r.branch=?']
        params: List[object] = [_label(project), _label(repository), _label(branch)]
        self._add_window(where, params, since, until)
        binding: List[object] = [query, project, repository, branch, scope, since, until]
        after = _decode_cursor(binding, cursor, (_TIME, _LABEL))
        if after is not None:
            where.append('(r.observed_at,r.run_id)<(?,?)')
            params.extend(after)
        rows, more = self._runs(where, params, 'r.observed_at DESC,r.run_id DESC', limit)
        return binding, rows, more

    def history(self, project: str, repository: str, branch: str, scope: str = 'total',
                since: Optional[str] = None, until: Optional[str] = None,
                limit: int = 50, cursor: Optional[str] = None) -> dict:
        """One scope over a branch, newest first, including every gap."""
        _match(_SCOPE, scope, 'scope must be total, flag:LABEL or component:LABEL')
        binding, runs, more = self._series('history', project, repository, branch, scope, since, until, limit, cursor)
        points = [run.scope(scope) for run in runs]
        page = []
        for index in range(len(runs) - 1 if more else len(runs)):
            # The look-ahead run is the predecessor of the last item, so a
            # delta does not depend on where a page ends.
            has_older = index + 1 < len(runs)
            page.append({**runs[index].base(), 'scope': scope, **points[index], 'delta': _delta(
                runs[index + 1] if has_older else None, points[index + 1] if has_older else None,
                runs[index], points[index])})
        return _document('history', page, self._next(binding, page, ('observed_at', 'run_id'), more))

    def tests(self, project: str, repository: str, branch: str, since: Optional[str] = None,
              until: Optional[str] = None, limit: int = 50, cursor: Optional[str] = None) -> dict:
        """Test record counts over a branch, newest first."""
        binding, runs, more = self._series('tests', project, repository, branch, None, since, until, limit, cursor)
        page = [{**run.base(), 'native': run.evidence['native'],
                 **(run.evidence['tests'] or {'state': 'missing', **{name: None for name in _TESTS}})}
                for run in (runs[:-1] if more else runs)]
        return _document('tests', page, self._next(binding, page, ('observed_at', 'run_id'), more))

    def conflicts(self, project: str, limit: int = 50, cursor: Optional[str] = None,
                  *, repository: Optional[str] = None) -> dict:
        """Rejected evidence, newest first; optional local repository selection."""
        limit, binding = _limit(limit), ['conflicts', _label(project)]
        where, params = ['c.project=?'], [project]
        if repository is not None:
            where.append('c.repository=?')
            params.append(_label(repository))
            binding.append(repository)
        # The original project-only binding is byte-for-byte unchanged.
        after = _decode_cursor(binding, cursor, (_TIME, _LABEL, _LABEL, _DIGEST))
        if after is not None:
            where.append('(c.observed_at,c.run_id,c.repository,c.digest)<(?,?,?,?)')
            params.extend(after)
        with self._snapshot() as db:
            page, more = self._conflicts(db, where, params,
                                         'c.observed_at DESC,c.run_id DESC,c.repository DESC,c.digest DESC', limit)
        following = None
        if more:
            last = page[-1]
            following = _encode_cursor(binding, (last['rejected']['observed_at'], last['run_id'],
                                                 last['repository'], last['rejected']['digest']))
        return _document('conflicts', page, following)

    @staticmethod
    def _conflicts(db: sqlite3.Connection, where: Sequence[str], params: Sequence[object],
                   order: str, limit: int) -> Tuple[List[Item], bool]:
        rows = db.execute(
            'SELECT c.project,c.repository,c.run_id,c.reason,c.branch,c.commit_sha,c.observed_at,c.digest FROM conflicts c'
            f" WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?", (*params, limit + 1 if limit >= 0 else -1))
        names = ('branch', 'commit', 'observed_at', 'digest')
        items: List[Item] = []
        # Validate each distinct retained record, not just its copied identity.
        # Keep only four metadata fields in this cache, not the evidence bytes.
        retained: Dict[Tuple[str, str, str], Tuple[str, str, str, str]] = {}
        size = 0
        for row in rows:
            if limit >= 0 and len(items) == limit:
                return items, True
            try:
                key = (_label(row[0]), _label(row[1]), _label(row[2]))
                branch = _label(row[4])
                sha = _match(_SHA, row[5], '')
                when = _time(row[6])
                digest = _match(_DIGEST, row[7], '')
            except StoreError:
                raise StoreError(_ALTERED) from None
            if key not in retained:
                with _selected_rows(db, f'SELECT {_selected_run_columns()} FROM runs'
                                    ' WHERE project=? AND repository=? AND run_id=?', key) as selected:
                    first = selected.fetchone()
                if first is None or not isinstance(first[-1], str):
                    raise StoreError(_ALTERED)
                # The page may stop early. Never advance the cursor beyond an
                # item that was not returned, and always allow the first item.
                if limit >= 0 and items and size + len(first[-1]) > MAX_PAGE_EVIDENCE_BYTES:
                    return items, True
                _, first_digest = _verified_evidence(first)
                size += len(first[-1])
                retained[key] = (first[3], first[4], first[5], first_digest)
            stored = retained[key]
            rejected = (branch, sha, when, digest)
            if digest == stored[3] or row[3] != _conflict_reason(stored, rejected):
                raise StoreError(_ALTERED)
            items.append({'project': key[0], 'repository': key[1], 'run_id': key[2], 'reason': row[3],
                          'stored': dict(zip(names, stored)), 'rejected': dict(zip(names, rejected))})
        return items, False

    @staticmethod
    def _add_window(where: List[str], params: List[object], since: Optional[str], until: Optional[str]) -> None:
        for clause, value in (('r.observed_at>=?', since), ('r.observed_at<?', until)):
            if value is not None:
                where.append(clause)
                params.append(value)

    @staticmethod
    def _next(binding: Sequence[object], page: List[Item], names: Sequence[str], more: bool) -> Optional[str]:
        return _encode_cursor(binding, [page[-1][name] for name in names]) if more else None


@contextmanager
def open_reader(path: StorePath, *, recover_journal: bool = True) -> Iterator[Reader]:
    """Open an existing current store for reading. Never migrates it.

    Callers requiring strictly no recovery write can set recover_journal=False;
    normal journal recovery must then be performed separately before retrying.
    The existing default behavior is unchanged.
    """
    reader = Reader(path, recover_journal=recover_journal)
    try:
        yield reader
    finally:
        reader._db.close()
