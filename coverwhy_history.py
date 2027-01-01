"""Local aggregate coverage/test history; no credentials, network or raw reports.

All identity and completeness claims are supplied by the caller, not inferred
from Git or CI. The store is a trusted local file, not an untrusted database
import or a cross-process security boundary.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
from datetime import datetime
from decimal import Decimal, localcontext
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time

import coverwhy
import testhealth

SCHEMA = 'coverwhy-local-history-v1'
APP_ID = 0x43574831  # CWH1
VERSION = 1
FLAG_VERSION = 2
FLAG_SCHEMA = 'coverwhy-local-history-v2'
EVIDENCE_SCHEMA = 'coverwhy-local-flag-evidence-v1'
MAX_FLAGS = 32
MAX_REFERENCE_AGE_SECONDS = 90 * 86400
MAX_REPORT_BYTES = 32 * 1024 * 1024
MAX_COUNT = 10**15
MAX_ROWS = 1000
MAX_REFERENCE_SCAN = 10000
_LOCK_SUFFIX = ".coverwhy-history.lock"
_SIDECAR_SUFFIXES = ("-journal", "-wal", "-shm")
_LOCK_WAIT_SECONDS = 15
_LABEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}\Z', re.ASCII)
_SHA = re.compile(r'(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})\Z', re.ASCII)
_TIME = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z', re.ASCII)
CI_STATES = ('passed', 'failed', 'unknown')
STATES = ('not_collected', 'observed', 'incomplete')
FORMATS = ('go', 'coverage-py', 'lcov', 'cobertura', 'gcov-json', 'jacoco', 'jacoco-grouped')
_GROUPED_SCOPE = re.compile(r'jacoco-grouped:([0-9a-f]{64}):([A-Za-z0-9][A-Za-z0-9_.:/-]{0,47})\Z', re.ASCII)
ADJACENT_LIMIT = 'Only adjacent, uniquely ordered, same-scope, attested observed reports are compared; missing or incomplete evidence is never zero.'
LIMITS = (
    'Project, branch, scope, commit, time, CI state and completeness are caller assertions, not authenticated history.',
    ADJACENT_LIMIT,
    'Coverage uses exact aggregate counts; a change does not establish which files or lines changed. Test record counts do not establish test identity changes.',
    'Reference lookup returns an explicitly marked local observation, not a raw baseline report, Git ancestor, or safety/merge decision.',
    'Keep native CI gates. Store and output contain local labels, commit hashes, timestamps and aggregate metrics; share only when permitted.',
)


class HistoryError(ValueError):
    """Fixed-message errors, never report data."""


def _label(value):
    if not isinstance(value, str) or not _LABEL.fullmatch(value):
        raise HistoryError('invalid opaque project/branch/scope/run label')
    return value


def _sha(value):
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        raise HistoryError('commit must be a full 40/64-digit hexadecimal hash')
    return value.lower()


def _time(value):
    if not isinstance(value, str) or not _TIME.fullmatch(value):
        raise HistoryError('timestamp must be explicit UTC seconds (YYYY-MM-DDTHH:MM:SSZ)')
    try:
        datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ')
    except ValueError:
        raise HistoryError('invalid UTC timestamp') from None
    return value


def _count(value):
    if type(value) is not int or not 0 <= value <= MAX_COUNT:
        raise HistoryError('aggregate count exceeds supported bound')
    return value


def _file(path, maximum=None):
    path = Path(path)
    try:
        info = path.lstat()
    except OSError:
        raise HistoryError('file missing or inaccessible') from None
    if (not stat.S_ISREG(info.st_mode) or
        getattr(info,'st_file_attributes',0) & getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',0)):
        raise HistoryError('use a regular, non-symlink local file')
    if maximum is not None and info.st_size > maximum:
        raise HistoryError('report exceeds local history byte limit')
    return path


def _namespace(path):
    # Resolve parent aliases without ever following a final symlink.
    p = Path(path)
    if not p.name or p.name.lower().endswith((*_SIDECAR_SUFFIXES, _LOCK_SUFFIX)):
        raise HistoryError('database path must not use a reserved sidecar or lock suffix')
    try:
        return p.parent.resolve(strict=True) / p.name
    except (OSError, RuntimeError):
        raise HistoryError('history database parent directory is missing or inaccessible') from None


def _sidecars(path):
    return tuple(path.with_name(path.name+suffix) for suffix in _SIDECAR_SUFFIXES)


def _reject_sidecars(path):
    # Called while holding the cooperating process lease. Never ask SQLite to
    # interpret or remove an unexpected sidecar (including a hot old journal).
    for candidate in _sidecars(path):
        try:
            candidate.lstat()
        except FileNotFoundError:
            continue
        except OSError:
            raise HistoryError('database sidecar namespace cannot be checked') from None
        raise HistoryError('reserved database sidecar already exists; inspect/recover in a trusted directory without automatic deletion')


def _database_file(path):
    path = _file(path)
    if path.lstat().st_nlink != 1:
        raise HistoryError('database must not have hardlink aliases')
    return path


@contextmanager
def _db_lease(raw, initializing=False):
    path = _namespace(raw)
    if not initializing:
        _database_file(path)
    elif os.path.lexists(path):
        raise HistoryError('initialize a new database path in an existing trusted directory')
    lease = path.with_name(path.name+_LOCK_SUFFIX)
    deadline = time.monotonic()+_LOCK_WAIT_SECONDS
    while True:
        try:
            fd = os.open(lease, os.O_CREAT | os.O_EXCL | os.O_WRONLY |
                         getattr(os,'O_NOFOLLOW',0), 0o600)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                raise HistoryError('database lease busy or stale; do not delete it while another process may be using the store') from None
            try:
                waiting = lease.lstat()
            except FileNotFoundError:
                continue
            except OSError:
                raise HistoryError('database lease path is inaccessible') from None
            if not stat.S_ISREG(waiting.st_mode) or waiting.st_nlink != 1:
                raise HistoryError('unsafe database lease path; no file was removed') from None
            time.sleep(0.05)
        except OSError:
            raise HistoryError('cannot acquire database lease in trusted writable directory') from None
    owner = os.fstat(fd)
    token = os.urandom(24).hex().encode('ascii')
    try:
        if os.write(fd, token) != len(token):
            raise HistoryError('could not establish lease ownership')
        _reject_sidecars(path)
        yield path
    finally:
        # Remove only the lease created by this process, never an existing
        # path belonging to another process. A trusted parent is required.
        os.close(fd)
        try:
            current = lease.lstat()
            if not (stat.S_ISREG(current.st_mode) and current.st_nlink == 1 and os.path.samestat(owner,current)):
                raise HistoryError('database lease identity changed; preserved unexpected file')
            flags = os.O_RDONLY | getattr(os,'O_NOFOLLOW',0) | getattr(os,'O_NONBLOCK',0) | getattr(os,'O_BINARY',0)
            with os.fdopen(os.open(lease,flags),'rb') as stream:
                opened = os.fstat(stream.fileno())
                matches = (stat.S_ISREG(opened.st_mode) and opened.st_nlink == 1 and
                           os.path.samestat(owner,opened) and stream.read(len(token)+1) == token)
            # Recheck the pathname after closing the descriptor (Windows requires closure).
            current = lease.lstat()
            if not (matches and stat.S_ISREG(current.st_mode) and current.st_nlink == 1 and os.path.samestat(owner,current)):
                raise HistoryError('database lease ownership changed; preserved unexpected file')
            lease.unlink()
        except FileNotFoundError:
            raise HistoryError('database lease disappeared during operation; inspect the directory') from None
        except OSError:
            raise HistoryError('operation completed or stopped, but its lease could not be released; inspect the directory') from None


def _reserved_report_path(report, db_path):
    candidate = Path(report)
    try:
        lexical = candidate.parent.resolve(strict=False) / candidate.name
        resolved = candidate.resolve(strict=False)
    except (OSError, RuntimeError):
        raise HistoryError('report path cannot be resolved safely') from None
    reserved = (*_sidecars(db_path), db_path.with_name(db_path.name+_LOCK_SUFFIX))
    if lexical in reserved or resolved in reserved:
        raise HistoryError('report path aliases the reserved database namespace')
    return reserved


def _reject_report_alias(report, db_path):
    candidate = Path(report)
    reserved = _reserved_report_path(candidate,db_path)
    actual = _file(candidate, MAX_REPORT_BYTES)
    if os.path.samefile(db_path, actual):
        raise HistoryError('history database cannot also be a report')
    # These should be absent except our own lease; retain the check as a
    # second defensive constraint against a file appearing during intake.
    for name in reserved:
        try:
            if os.path.samefile(name, actual):
                raise HistoryError('report aliases the reserved database namespace')
        except FileNotFoundError:
            continue


def _grouped_history_observation(path, mapping, collection):
    from coverwhy_jacoco_group_aliases import MAX_MAPPING_BYTES, analyze
    from coverwhy_evidence_io import read_selected_bytes

    _label(collection)
    if len(collection) > 48:
        raise HistoryError('grouped JaCoCo history collection label must be at most 48 characters')
    try:
        report = analyze(read_selected_bytes(_file(path, MAX_REPORT_BYTES), MAX_REPORT_BYTES),
                         read_selected_bytes(_file(mapping, MAX_MAPPING_BYTES), MAX_MAPPING_BYTES))
        members = sorted((row['group_alias'], row['source_label']) for row in report['files'])
        identity = {'mapping_sha256': report['mapping_sha256'], 'member_identities': members}
        digest = sha256(json.dumps(identity, sort_keys=True, ensure_ascii=True,
                                  separators=(',', ':')).encode('ascii')).hexdigest()
        scope = 'jacoco-grouped:' + digest + ':' + collection
        totals = report['totals']['lines']
        covered, measured = _count(totals['covered']), _count(totals['measured'])
        return {
            'schema': 'coverwhy-jacoco-history-scope-preview-v1',
            'scope': scope, 'mapping_sha256': report['mapping_sha256'],
            'member_scope_sha256': digest, 'source_identity_verified': False,
            'coverage': {'state': 'observed' if measured else 'incomplete',
                         'format': 'jacoco-grouped', 'covered': covered,
                         'measured': measured, 'files': _count(len(members))},
        }
    except (OSError, ValueError, UnicodeError, OverflowError):
        raise HistoryError('invalid grouped JaCoCo report or explicit display alias mapping') from None


def _coverage(path, fmt, *, mapping=None, scope=None):
    if fmt == 'jacoco-grouped':
        match = _GROUPED_SCOPE.fullmatch(scope or '')
        if path is None or mapping is None or match is None:
            raise HistoryError('grouped JaCoCo requires --jacoco-mapping and the scope from jacoco-scope')
        result = _grouped_history_observation(path, mapping, match.group(2))
        if result['scope'] != scope:
            raise HistoryError('grouped JaCoCo mapping or reported source membership differs; derive a new scope')
        return result['coverage']
    if mapping is not None:
        raise HistoryError('--jacoco-mapping is only for explicit jacoco-grouped history')
    if path is None:
        return {'state': 'not_collected'}
    path = _file(path, MAX_REPORT_BYTES)
    try:
        if fmt == 'gcov-json':
            # Deliberately use unique physical line identities from native v2,
            # not advisory C++ line-instance counts or the older v1 dialect.
            from coverwhy_gcov import JSON_MAX_BYTES, parse_gcov_json_lines
            from coverwhy_evidence_io import read_selected_bytes

            cells = parse_gcov_json_lines(read_selected_bytes(path, JSON_MAX_BYTES))
            profile = coverwhy.Profile(
                {name: (sum(lines.values()), len(lines)) for name, lines in cells.items()},
                'gcov-json', 'reported physical source lines', {})
        elif fmt == 'jacoco':
            from coverwhy_java_line_profiles import parse_java_line_profile
            from coverwhy_evidence_io import read_selected_bytes

            # Native ungrouped package/source identities remain distinct from
            # an explicitly mapped grouped report. Any unresolved group or
            # source evidence is carried by the existing profile's notes.
            profile = parse_java_line_profile(
                read_selected_bytes(path, MAX_REPORT_BYTES), 'jacoco').profile
        else:
            profile = coverwhy.read_profile(path, fmt, check_lcov_source_versions=True)
        covered = _count(sum(c for c, _ in profile.files.values()))
        measured = _count(sum(n for _, n in profile.files.values()))
        files = _count(len(profile.files))
    except (OSError, ValueError, UnicodeError, OverflowError):
        raise HistoryError('invalid or unsupported coverage report; inspect with coverwhy') from None
    if covered > measured or profile.format not in FORMATS:
        raise HistoryError('invalid coverage aggregate')
    # Zero denominator or any source parser integrity issue is not observed zero.
    return {'state': 'incomplete' if profile.incomplete or profile.notes or not measured else 'observed',
            'format': profile.format, 'covered': covered, 'measured': measured, 'files': files}


def _tests(path):
    if path is None:
        return {'state': 'not_collected'}
    path = _file(path, MAX_REPORT_BYTES)
    try:
        report = testhealth.read_report(path, strict_totals=False)
    except (OSError, ValueError, UnicodeError, OverflowError):
        raise HistoryError('invalid or unsupported JUnit report; inspect with coverwhy-tests') from None
    counts = Counter(case.status for case in report.cases)
    records = _count(len(report.cases))
    if set(counts) - set(testhealth.STATUSES):
        raise HistoryError('unknown test outcome')
    duplicate_identities = _count(sum(n > 1 for n in Counter(c.identity for c in report.cases).values()))
    incomplete = (not records or report.summary_mismatches or report.suites_without_tests_count
                  or counts['unknown'] or duplicate_identities
                  or any(not case.identifiable for case in report.cases))
    return {'state': 'incomplete' if incomplete else 'observed', 'records': records,
            **{state: _count(counts[state]) for state in testhealth.STATUSES},
            'duplicate_identities': duplicate_identities,
            'summary_mismatches': _count(report.summary_mismatches),
            'suites_without_tests': _count(report.suites_without_tests_count)}


# Explicit schema with a single immutable record per caller-provided run identity.
# The two metric families are canonical validated JSON, not raw report contents.
CREATE = '''CREATE TABLE runs (
 project TEXT NOT NULL, branch TEXT NOT NULL, scope TEXT NOT NULL,
 run_id TEXT NOT NULL, commit_sha TEXT NOT NULL, observed_at TEXT NOT NULL,
 ci_state TEXT NOT NULL CHECK(ci_state IN ('passed','failed','unknown')),
 complete INTEGER NOT NULL CHECK(complete IN (0,1)),
 reference INTEGER NOT NULL CHECK(reference IN (0,1)),
 coverage TEXT NOT NULL, tests TEXT NOT NULL,
 PRIMARY KEY(project,branch,scope,run_id)
) WITHOUT ROWID'''
COLUMNS = ('project','branch','scope','run_id','commit_sha','observed_at','ci_state','complete','reference','coverage','tests')
INDEX = 'CREATE INDEX timeline ON runs(project,branch,scope,observed_at,run_id)'
# The migration adds a separate namespace, not inferred flags on old runs.
# Existing records and their unique keys remain byte-for-byte unchanged.
CREATE_FLAGS = CREATE.replace('CREATE TABLE runs', 'CREATE TABLE flag_runs').replace(
    ' PRIMARY KEY(project,branch,scope,run_id)',
    ' flag TEXT NOT NULL, omitted INTEGER NOT NULL CHECK(omitted IN (0,1)),\n'
    ' PRIMARY KEY(project,branch,scope,flag,run_id)')
FLAG_INDEX = 'CREATE INDEX flag_timeline ON flag_runs(project,branch,scope,flag,observed_at,run_id)'
FLAG_COLUMNS = (*COLUMNS, 'flag', 'omitted')
FLAG_LIMITS = (*LIMITS,
    'Named flags are caller-assigned, not inferred from legacy scopes, paths, or CI uploads.',
    'An explicitly omitted flag lacks current evidence. Optional historical references are never carried into current counts or gates.',
    'A reference requires the immediately previous unique passed complete marked run, exact format and caller age bound; recorded failed, incomplete or ambiguous newer runs block it.',
    'Same scope is a caller claim, not proof source files, instrumentation or collection stayed identical. No source/ancestry validation or historical line reconstruction.')


def _json(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False, ensure_ascii=True)


def _open(path, readonly=False):
    path = _database_file(path)
    _reject_sidecars(path)
    # The v1 store is a rollback-journal SQLite database. Refuse WAL-mode or
    # malformed headers before SQLite can touch any other namespace files.
    with path.open('rb') as source:
        header = source.read(100)
    if len(header) < 100 or not header.startswith(b'SQLite format 3\x00') or header[18:20] != b'\x01\x01':
        raise HistoryError('history requires a valid rollback-journal SQLite database')
    uri = path.resolve().as_uri() + ('?mode=ro' if readonly else '?mode=rw')
    try:
        db = sqlite3.connect(uri, uri=True, timeout=5, isolation_level=None)
        db.execute('PRAGMA trusted_schema=OFF')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if db.execute('PRAGMA application_id').fetchone()[0] != APP_ID or version not in (VERSION, FLAG_VERSION):
            db.close()
            raise HistoryError('not a supported CoverWhy history database')
        # Only a database initialized with our exact schema is read or mutated.
        # Disallow triggers, views and unexpected table/index objects; never import them.
        expected = [('index','timeline',INDEX), ('table','runs',CREATE)]
        if version == FLAG_VERSION:
            expected.extend([('index','flag_timeline',FLAG_INDEX), ('table','flag_runs',CREATE_FLAGS)])
        expected.sort()
        actual = db.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' ORDER BY type,name").fetchall()
        if actual != expected:
            db.close()
            raise HistoryError('unrecognized history database schema')
        return db
    except sqlite3.Error:
        try:
            db.close()
        except (NameError, sqlite3.Error):
            pass
        raise HistoryError('history database unavailable or invalid') from None


def init(path, named_flags=False):
    with _db_lease(path, initializing=True) as locked:
        return _init_locked(locked, named_flags)


def _init_locked(path, named_flags=False):
    path = Path(path)
    # No overwrite or symlink following. The parent directory must be caller-trusted.
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
    except OSError:
        raise HistoryError('initialize a new database path in an existing trusted directory') from None
    db = None
    try:
        _reject_sidecars(path)
        db = sqlite3.connect(path)
        with db:
            db.execute('PRAGMA trusted_schema=OFF')
            if db.execute('PRAGMA journal_mode=DELETE').fetchone()[0] != 'delete':
                raise HistoryError('could not initialize rollback-journal history store')
            db.execute('BEGIN IMMEDIATE')
            db.execute(CREATE)
            db.execute(INDEX)
            db.execute(f'PRAGMA application_id={APP_ID}')
            if named_flags:
                _add_flag_schema(db)
            else:
                db.execute(f'PRAGMA user_version={VERSION}')
    except sqlite3.Error:
        # Deliberately do not delete a path on failure (might have been replaced).
        raise HistoryError('database initialization failed; use a new path after inspection') from None
    finally:
        if db is not None:
            db.close()
    return {'schema': FLAG_SCHEMA if named_flags else SCHEMA, 'status': 'initialized'}


def _add_flag_schema(db):
    db.execute(CREATE_FLAGS)
    db.execute(FLAG_INDEX)
    db.execute(f'PRAGMA user_version={FLAG_VERSION}')


def migrate(path):
    """Explicit transactional upgrade; retain all pre-existing legacy rows."""
    with _db_lease(path) as locked:
        db = _open(locked)
        try:
            if db.execute('PRAGMA user_version').fetchone()[0] == FLAG_VERSION:
                return {'schema': FLAG_SCHEMA, 'status': 'unchanged'}
            db.execute('BEGIN IMMEDIATE')
            try:
                _add_flag_schema(db)
                db.execute('COMMIT')
            except (sqlite3.Error, HistoryError):
                if db.in_transaction:
                    db.rollback()
                raise HistoryError('named flag migration failed; legacy transaction rolled back') from None
            return {'schema': FLAG_SCHEMA, 'status': 'migrated'}
        finally:
            db.close()


def _require_flags(db):
    if db.execute('PRAGMA user_version').fetchone()[0] != FLAG_VERSION:
        raise HistoryError('named flags require explicit migrate or init --flags')


def _series(args):
    key = _key(args)
    flag = getattr(args, 'flag', None)
    if flag is not None:
        return 'flag_runs', 'project=? AND branch=? AND scope=? AND flag=?', (*key, _label(flag)), FLAG_SCHEMA, FLAG_LIMITS
    return 'runs', 'project=? AND branch=? AND scope=?', key, SCHEMA, LIMITS


def _key(args):
    return tuple(_label(getattr(args, name)) for name in ('project','branch','scope'))


def record(args):
    db_path = _namespace(args.db)
    # Preflight direct aliases before acquiring the lease, particularly when
    # the caller supplied a pre-existing lock pathname as a report.
    for report in (args.coverage,args.tests,getattr(args, "jacoco_mapping", None)):
        if report is not None:
            _reserved_report_path(report,db_path)
    with _db_lease(db_path) as path:
        return _record_locked(args,path)


def _record_locked(args, db_path):
    key = _key(args)
    run = _label(args.run_id)
    commit = _sha(args.commit)
    when = _time(args.observed_at)
    absent = args.coverage is None and args.tests is None
    if absent != args.no_reports or (absent and (args.complete or args.reference)):
        raise HistoryError('provide saved report(s), or --no-reports for an explicit unattested gap')
    table, where, series_key, schema, _ = _series(args)
    if args.omitted and (args.flag is None or not absent or args.ci_state != 'unknown'):
        raise HistoryError('intentional omission requires --flag --no-reports with unknown CI state, not a failed or observed report')
    if args.coverage is None and args.format != 'auto':
        raise HistoryError('coverage format requires a coverage report')
    if args.format == 'jacoco-grouped' and args.flag is not None:
        raise HistoryError('grouped JaCoCo capture currently supports whole-report history only, not named flags')
    db_path = _database_file(db_path)
    # Guard reserved paths and aliases before SQLite can create/recover/delete journals.
    for report in (args.coverage, args.tests):
        if report is not None:
            _reject_report_alias(report,db_path)
    cov, tests = _coverage(args.coverage, args.format, mapping=getattr(args, 'jacoco_mapping', None),
                           scope=args.scope), _tests(args.tests)
    if args.reference and (not args.complete or args.ci_state != 'passed' or
                           any(f['state'] == 'incomplete' for f in (cov, tests))):
        raise HistoryError('reference requires passed native CI and complete attested observed evidence')
    row = (*key, run, commit, when, args.ci_state, int(args.complete), int(args.reference), _json(cov), _json(tests))
    if args.flag is not None:
        row = (*row, _label(args.flag), int(args.omitted))
    db = _open(db_path)
    try:
        if args.flag is not None:
            _require_flags(db)
        db.execute('BEGIN IMMEDIATE')
        old = db.execute('SELECT * FROM '+table+' WHERE '+where+' AND run_id=?', (*series_key,run)).fetchone()
        if old is not None and old != row:
            raise HistoryError('conflicting repeated run identity: use a distinct ID for a separate run')
        if old is None:
            db.execute('INSERT INTO '+table+' VALUES ('+', '.join('?' for _ in row)+')', row)
        db.execute('COMMIT')
    except (sqlite3.Error, HistoryError) as e:
        if db.in_transaction:
            db.rollback()
        if isinstance(e, HistoryError):
            raise
        raise HistoryError('record transaction failed') from None
    finally:
        db.close()
    return {'schema': schema, 'status': 'unchanged' if old is not None else 'recorded',
            'observation': _decode(row)}


def _decode_family(raw, family):
    if not isinstance(raw, str) or len(raw) > 4096:
        raise HistoryError('invalid stored observation size')
    try:
        obj = json.loads(raw, object_pairs_hook=coverwhy._reject_duplicate_json_keys,
                         parse_constant=coverwhy._reject_json_constant)
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise HistoryError('invalid stored observation') from None
    if not isinstance(obj, dict) or obj.get('state') not in STATES:
        raise HistoryError('invalid stored observation')
    if obj['state'] == 'not_collected':
        if set(obj) != {'state'}:
            raise HistoryError('invalid stored gap')
        return obj
    if family == 'coverage':
        if set(obj) != {'state','format','covered','measured','files'} or obj['format'] not in FORMATS:
            raise HistoryError('invalid stored coverage')
        for name in ('covered','measured','files'):
            _count(obj[name])
        if obj['covered'] > obj['measured'] or (obj['state'] == 'observed' and not obj['measured']):
            raise HistoryError('invalid stored coverage counts')
    else:
        metrics = ('records', *testhealth.STATUSES, 'duplicate_identities','summary_mismatches','suites_without_tests')
        if set(obj) != {'state', *metrics}:
            raise HistoryError('invalid stored test counts')
        for name in metrics:
            _count(obj[name])
        if obj['records'] != sum(obj[name] for name in testhealth.STATUSES):
            raise HistoryError('invalid stored test totals')
        if obj['state'] == 'observed' and (not obj['records'] or any(obj[m] for m in ('unknown','duplicate_identities','summary_mismatches','suites_without_tests'))):
            raise HistoryError('invalid stored test completeness')
    return obj


def _decode(row):
    if len(row) not in (len(COLUMNS), len(FLAG_COLUMNS)):
        raise HistoryError('invalid stored observation columns')
    obj = dict(zip(FLAG_COLUMNS if len(row) == len(FLAG_COLUMNS) else COLUMNS,row))
    for name in ('project','branch','scope','run_id'):
        _label(obj[name])
    _sha(obj['commit_sha'])
    _time(obj['observed_at'])
    if obj['ci_state'] not in CI_STATES or obj['complete'] not in (0,1) or obj['reference'] not in (0,1):
        raise HistoryError('invalid stored metadata')
    obj['complete'],obj['reference'] = bool(obj['complete']),bool(obj['reference'])
    for family in ('coverage','tests'):
        obj[family] = _decode_family(obj[family], family)
    if 'flag' in obj:
        _label(obj['flag'])
        if type(obj['omitted']) is not int or obj['omitted'] not in (0,1):
            raise HistoryError('invalid stored omission metadata')
        obj['omitted'] = bool(obj['omitted'])
        if obj['omitted'] and (obj['ci_state'] != 'unknown' or obj['complete'] or obj['reference']
                               or any(obj[f]['state'] != 'not_collected' for f in ('coverage','tests'))):
            raise HistoryError('invalid stored intentional omission')
    cov = obj['coverage']
    if cov.get('format') == 'jacoco-grouped' and not _GROUPED_SCOPE.fullmatch(obj['scope']):
        raise HistoryError('grouped JaCoCo observation lacks its declared mapping/member scope')
    if cov['state'] == 'observed':
        cov['percentage_display'] = _percentage(cov['covered'], cov['measured'])
    if obj['reference'] and (not obj['complete'] or obj['ci_state'] != 'passed' or not any(obj[f]['state']=='observed' for f in ('coverage','tests')) or any(obj[f]['state']=='incomplete' for f in ('coverage','tests'))):
        raise HistoryError('invalid stored reference')
    return obj


def _percentage(covered, measured):
    with localcontext() as ctx:
        ctx.prec = 50
        return format((Decimal(covered)*100/measured).quantize(Decimal('0.000001')), 'f')


def _delta(old, new, family):
    a,b = old[family],new[family]
    if a['state'] != 'observed' or b['state'] != 'observed':
        return {'status': 'no_comparable_observation'}
    if not old['complete'] or not new['complete']:
        return {'status': 'completeness_not_attested'}
    if family == 'coverage':
        if a['format'] != b['format']:
            return {'status': 'incompatible_coverage_format'}
        # Subtract the exact rational fractions first, then round *once* to
        # six decimal percentage points, ties to even. Subtracting two
        # rounded Decimal ratios can put an exact half tie on the wrong side
        # of the display boundary (and disagree with the offline browser).
        numerator = b['covered']*a['measured'] - a['covered']*b['measured']
        denominator = b['measured']*a['measured']
        quotient, remainder = divmod(abs(numerator)*100_000_000, denominator)
        if 2*remainder > denominator or (2*remainder == denominator and quotient % 2):
            quotient += 1
        sign = '-' if numerator < 0 and quotient else ''
        pp_string = f'{sign}{quotient//1_000_000}.{quotient%1_000_000:06d}'
        return {'status':'observed_delta','covered':b['covered']-a['covered'],
                'measured':b['measured']-a['measured'],'files':b['files']-a['files'],
                'percentage_points_display':pp_string,
                'denominator_shrank': b['measured'] < a['measured'],
                'file_count_changed': b['files'] != a['files'],
                'coverage_fraction_direction': 'up' if numerator > 0 else 'down' if numerator < 0 else 'unchanged'}
    return {'status':'observed_delta', **{name:b[name]-a[name] for name in ('records',*testhealth.STATUSES)}}


def trend(args):
    with _db_lease(args.db) as path:
        return _trend_locked(args,path)


def _trend_locked(args, db_path):
    table, where, key, schema, limits = _series(args)
    if not 1 <= args.limit <= MAX_ROWS:
        raise HistoryError('trend row limit must be 1–1000')
    since, until = (_time(args.since) if args.since else None), (_time(args.until) if args.until else None)
    if since and until and since >= until:
        raise HistoryError('time window must start before its end')
    params = list(key)
    if since:
        where += ' AND observed_at>=?'; params.append(since)
    if until:
        where += ' AND observed_at<?'; params.append(until)
    db = _open(db_path, readonly=True)
    try:
        if args.flag is not None:
            _require_flags(db)
        raw = db.execute('SELECT * FROM '+table+' WHERE '+where+' ORDER BY observed_at DESC,run_id DESC LIMIT ?', (*params,args.limit+1)).fetchall()
        # If the row limit cuts a timestamp group, never compare that partial group.
        truncated = len(raw) > args.limit
        boundary = raw[args.limit][5] if truncated else None
        rows = [_decode(r) for r in reversed(raw[:args.limit])]
    except sqlite3.Error:
        raise HistoryError('history query failed') from None
    finally:
        db.close()
    times = Counter(row['observed_at'] for row in rows)
    for i,row in enumerate(rows):
        prev = rows[i-1] if i else None
        if (times[row['observed_at']] > 1 or row['observed_at'] == boundary or
            prev is not None and (times[prev['observed_at']]>1 or prev['observed_at']==boundary)):
            row['deltas'] = {f:{'status':'ambiguous_time'} for f in ('coverage','tests')}
        elif prev is None:
            row['deltas'] = {f:{'status':'no_prior_in_window'} for f in ('coverage','tests')}
        else:
            row['deltas'] = {f:_delta(prev,row,f) for f in ('coverage','tests')}
    return {'schema':schema,'status':'observations','rows':rows,'truncated':truncated,'limits':limits}


def compare_endpoints(args):
    """Compare two explicitly selected observations, not an inferred trend."""
    table, where, key, _, limits = _series(args)
    base_id, head_id = _label(args.base_run_id), _label(args.head_run_id)
    if base_id == head_id:
        raise HistoryError('endpoint comparison requires two distinct run IDs')
    # Unlike the adjacent-run trend, this compares selected endpoints even
    # when intermediate records exist or the timeline is incomplete.
    endpoint_limit = ('Explicit endpoints must be in the same selected series, strictly time-ordered '
                      'and attested complete with observed compatible reports; '
                      'missing or incomplete evidence is never zero.')
    comparison_limits = (*(
        endpoint_limit if limit == ADJACENT_LIMIT else limit for limit in limits),
        'Endpoint differences do not represent a continuous or complete timeline. '
        'Intermediate changes and unrecorded runs may exist; no ancestry or causal inference.')
    result = {'schema': 'coverwhy-history-endpoint-comparison-v1',
              'project': key[0], 'branch': key[1], 'scope': key[2], 'flag': args.flag,
              'base_run_id': base_id, 'head_run_id': head_id,
              'base_observation': None, 'head_observation': None,
              'intervening_record_count': None, 'limits': comparison_limits}
    with _db_lease(args.db) as path:
        db = _open(path, readonly=True)
        try:
            if args.flag is not None:
                _require_flags(db)
            for name, run in (('base_observation', base_id), ('head_observation', head_id)):
                raw = db.execute('SELECT * FROM '+table+' WHERE '+where+' AND run_id=?',
                                 (*key,run)).fetchone()
                result[name] = None if raw is None else _decode(raw)
            base, head = result['base_observation'], result['head_observation']
            if base is None or head is None:
                reason = 'missing_endpoint'
            elif base['observed_at'] == head['observed_at']:
                reason = 'ambiguous_time'
            elif base['observed_at'] > head['observed_at']:
                reason = 'reverse_time_order'
            else:
                reason = None
                result['intervening_record_count'] = db.execute(
                    'SELECT COUNT(*) FROM '+table+' WHERE '+where+' AND observed_at>? AND observed_at<?',
                    (*key,base['observed_at'],head['observed_at'])).fetchone()[0]
            result['status'] = reason or 'selected_endpoints'
            result['deltas'] = {family: ({'status':reason} if reason else _delta(base,head,family))
                                for family in ('coverage','tests')}
        finally:
            db.close()
    return result


def audit_trend(args):
    """Reconcile an explicitly supplied run inventory before comparing adjacent runs."""
    table, where, key, _, limits = _series(args)
    if not 1 <= len(args.expect) <= MAX_ROWS:
        raise HistoryError('expected inventory must contain 1–1000 distinct run IDs')
    expected = {}
    for run, commit, when in args.expect:
        run = _label(run)
        if run in expected:
            raise HistoryError('expected inventory must contain distinct run IDs')
        expected[run] = (_sha(commit), _time(when))
    order = sorted(expected, key=lambda r:(expected[r][1],r))
    start, end = expected[order[0]][1], expected[order[-1]][1]
    report = {'schema':'coverwhy-history-inventory-trend-v1', 'project':key[0], 'branch':key[1],
              'scope':key[2], 'flag':args.flag, 'since_inclusive':start, 'through_inclusive':end,
              'inventory_status':'window_over_limit', 'rows':[], 'unmatched_in_window':[],
              'limits':(*limits, 'Inventory is caller supplied, not a CI discovery or integrity check. '
                       'A matched inventory concerns record identity, not report availability, passage or completeness.')}
    expected_times = Counter(when for _,when in expected.values())
    with _db_lease(args.db) as path:
        db = _open(path, readonly=True)
        try:
            if args.flag is not None:
                _require_flags(db)
            # Check the *whole* closed interval, not just IDs in the manifest:
            # an extra run between expected endpoints breaks their adjacency.
            headers = db.execute('SELECT run_id, commit_sha, observed_at FROM '+table+' WHERE '+where+
                                 ' AND observed_at BETWEEN ? AND ? ORDER BY observed_at,run_id LIMIT ?',
                                 (*key,start,end,MAX_ROWS+1)).fetchall()
            if len(headers) > MAX_ROWS:
                return report  # partial windows must not produce comparisons
            actual_times = Counter()
            unmatched_times = []
            for run,commit,when in headers:
                run,commit,when = _label(run),_sha(commit),_time(when)
                actual_times[when] += 1
                if expected.get(run) != (commit,when):
                    report['unmatched_in_window'].append({'run_id':run,'commit_sha':commit,'observed_at':when})
                    unmatched_times.append(when)
            previous = None
            for run in order:
                commit, when = expected[run]
                # Also detect reused identities from outside the requested window.
                raw = db.execute('SELECT * FROM '+table+' WHERE '+where+' AND run_id=?', (*key,run)).fetchone()
                observation = None if raw is None else _decode(raw)
                state = ('missing' if observation is None else 'matched' if
                         (observation['commit_sha'],observation['observed_at']) == (commit,when) else 'mismatch')
                row = {'run_id':run,'commit_sha':commit,'observed_at':when, 'identity_status':state,
                       'observation':observation if state == 'matched' else None,
                       'prior_expected_run_id':previous['run_id'] if previous else None}
                prior_time = previous['observed_at'] if previous else when
                if any(expected_times[t] > 1 or actual_times[t] > 1 for t in (prior_time,when)):
                    reason = 'ambiguous_time'
                elif previous is None:
                    reason = 'no_prior_in_window'
                elif 'mismatch' in (state,previous['identity_status']):
                    reason = 'run_identity_mismatch'
                elif 'missing' in (state,previous['identity_status']):
                    reason = 'missing_expected_run'
                elif bisect_left(unmatched_times,prior_time) < bisect_right(unmatched_times,when):
                    reason = 'unlisted_or_mismatched_observation'
                else:
                    reason = None
                row['deltas'] = {f:({'status':reason} if reason else
                                    _delta(previous['observation'],row['observation'],f))
                                 for f in ('coverage','tests')}
                report['rows'].append(row)
                previous = row
        finally:
            db.close()
    matched = not report['unmatched_in_window'] and all(row['identity_status']=='matched' for row in report['rows'])
    report['inventory_status'] = 'matched' if matched else 'discrepancies'
    return report


def baseline(args):
    with _db_lease(args.db) as path:
        return _baseline_locked(args,path)


def _baseline_locked(args, db_path):
    table, where, key, schema, limits = _series(args)
    before = _time(args.before)
    if args.family == 'coverage' and args.format is None:
        raise HistoryError('coverage reference lookup requires exact report format')
    if args.family == 'tests' and args.format is not None:
        raise HistoryError('coverage format is not applicable to a test reference')
    params = [*key,before]
    where += " AND observed_at<? AND reference=1 AND complete=1 AND ci_state='passed'"
    if args.commit:
        where += ' AND commit_sha=?'; params.append(_sha(args.commit))
    db = _open(db_path, readonly=True)
    chosen = None
    try:
        if args.flag is not None:
            _require_flags(db)
        # Stream only caller-marked local references; no inferred ancestry or substitution.
        for index, raw in enumerate(db.execute('SELECT * FROM '+table+' WHERE '+where+' ORDER BY observed_at DESC,run_id DESC LIMIT ?', (*params,MAX_REFERENCE_SCAN+1))):
            if index >= MAX_REFERENCE_SCAN:
                return {'schema':schema,'status':'reference_scan_limit','limits':limits}
            row = _decode(raw)
            if chosen and row['observed_at'] < chosen['observed_at']:
                break
            evidence = row[args.family]
            if evidence['state'] != 'observed' or (args.family=='coverage' and evidence['format']!=args.format):
                continue
            if chosen is not None:
                return {'schema':schema,'status':'ambiguous_reference','limits':limits}
            chosen = row
    except sqlite3.Error:
        raise HistoryError('history query failed') from None
    finally:
        db.close()
    return {'schema':schema,'status':'reference_observation' if chosen else 'no_reference',
            'observation':chosen,'limits':limits}


def flag_evidence(args):
    """Bounded read-only expected-flag evidence; never reconstruct coverage."""
    key = _key(args)
    run, commit, when = _label(args.run_id), _sha(args.commit), _time(args.observed_at)
    flags = [_label(flag) for flag in args.expected_flag]
    if not 1 <= len(flags) <= MAX_FLAGS or len(flags) != len(set(flags)):
        raise HistoryError('expected flag inventory must contain 1–32 distinct labels')
    maximum_age = args.reference_max_age_seconds
    if maximum_age is not None and not 1 <= maximum_age <= MAX_REFERENCE_AGE_SECONDS:
        raise HistoryError('reference age bound must be 1–7776000 seconds')
    with _db_lease(args.db) as path:
        db = _open(path, readonly=True)
        try:
            _require_flags(db)
            results = [_flag_evidence(db, key, flag, run, commit, when, args.format, maximum_age) for flag in flags]
        finally:
            db.close()
    return {'schema': EVIDENCE_SCHEMA, 'status': 'flag_evidence', 'project':key[0], 'branch':key[1],
            'scope':key[2], 'run_id':run, 'commit_sha':commit, 'observed_at':when, 'format':args.format,
            'reference_max_age_seconds':maximum_age, 'flags':results, 'aggregate_current_coverage':None,
            'limits':FLAG_LIMITS}


def _provenance(row):
    return {'run_id':row['run_id'], 'commit_sha':row['commit_sha'], 'observed_at':row['observed_at'],
            'coverage':row['coverage']}


def _flag_evidence(db, key, flag, run, commit, when, fmt, maximum_age):
    series = (*key,flag)
    where = 'project=? AND branch=? AND scope=? AND flag=?'
    result = {'flag':flag, 'status':'unknown', 'reason':'current_flag_missing',
              'current':None, 'historical_reference':None}
    raw = db.execute('SELECT * FROM flag_runs WHERE '+where+' AND run_id=?', (*series,run)).fetchone()
    if raw is None:
        return result
    current = _decode(raw)
    if current['commit_sha'] != commit or current['observed_at'] != when:
        return dict(result, reason='current_run_identity_mismatch')
    if not current['omitted']:
        if (current['ci_state'] != 'passed' or not current['complete']
                or any(current[f]['state'] == 'incomplete' for f in ('coverage','tests'))):
            return dict(result, reason='current_run_not_passed_and_complete')
        if current['coverage']['state'] != 'observed' or current['coverage']['format'] != fmt:
            return dict(result, reason='current_coverage_not_observed_in_requested_format')
        return dict(result, status='actual', reason='passed_complete_current_observation', current=_provenance(current))
    result.update(status='omitted', reason='intentionally_omitted_no_current_evidence')
    if maximum_age is None:
        return result
    # Inspect the immediately prior recorded observation, NOT the latest
    # passing reference filtered across failed/incomplete/skipped runs. A
    # different record at the same UTC second is ambiguous, not prior.
    rows = db.execute('SELECT * FROM flag_runs WHERE '+where+' AND observed_at<=? AND run_id<>? '
                      'ORDER BY observed_at DESC,run_id DESC LIMIT 2', (*series,when,run)).fetchall()
    if not rows:
        return dict(result, reason='no_prior_flag_observation')
    older = _decode(rows[0])
    if older['observed_at'] == when or (len(rows)>1 and rows[1][5] == older['observed_at']):
        return dict(result, reason='ambiguous_prior_flag_observation')
    if (not older['reference'] or not older['complete'] or older['ci_state'] != 'passed' or older['omitted']
            or older['coverage']['state'] != 'observed' or older['coverage']['format'] != fmt):
        return dict(result, reason='immediately_prior_flag_not_eligible')
    seconds = int((datetime.strptime(when,'%Y-%m-%dT%H:%M:%SZ') -
                   datetime.strptime(older['observed_at'],'%Y-%m-%dT%H:%M:%SZ')).total_seconds())
    if not 0 < seconds <= maximum_age:
        return dict(result, reason='prior_reference_outside_age_bound')
    return dict(result, status='historical_reference_only', reason='prior_marked_reference_not_current',
                historical_reference=dict(_provenance(older), age_seconds=seconds))


def _context(parser):
    parser.add_argument('--db',required=True)
    parser.add_argument('--project',required=True,help='opaque caller-defined repository identity')
    parser.add_argument('--branch',required=True,help='caller-defined branch identity')
    parser.add_argument('--scope',required=True,help='stable collection/settings/flags/workload identity')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('init',help='create a new private local database'); p.add_argument('--db',required=True)
    p.add_argument('--flags',action='store_true',help='opt in to named flag schema')
    p = sub.add_parser('migrate',help='explicitly migrate legacy database to named flag schema'); p.add_argument('--db',required=True)
    p = sub.add_parser('record',help='record aggregate observations; no report storage'); _context(p)
    p.add_argument('--run-id',required=True); p.add_argument('--commit',required=True)
    p.add_argument('--observed-at',required=True); p.add_argument('--ci-state',choices=CI_STATES,default='unknown')
    p.add_argument('--complete',action='store_true',help='caller attests complete comparable intended collection scope')
    p.add_argument('--reference',action='store_true',help='caller marks this passed, complete run as a reference')
    p.add_argument('--no-reports',action='store_true',help='record explicit gap when neither report exists')
    p.add_argument('--flag',help='explicit named suite, separate from legacy scope')
    p.add_argument('--omitted',action='store_true',help='attest intentional named flag omission only; no coverage and no CI success implied')
    p.add_argument('--coverage'); p.add_argument('--tests'); p.add_argument('--format',choices=('auto',*FORMATS),default='auto')
    p.add_argument('--jacoco-mapping', help='explicit native grouped JaCoCo display alias map (jacoco-grouped only)')
    p = sub.add_parser('jacoco-scope', help='derive declared mapping/member scope from saved grouped JaCoCo XML')
    p.add_argument('--coverage', required=True); p.add_argument('--jacoco-mapping', required=True)
    p.add_argument('--collection', required=True, help='stable caller collection label (max 48 characters)')
    p = sub.add_parser('trend',help='read chronological aggregate observations and eligible adjacent deltas'); _context(p)
    p.add_argument('--since'); p.add_argument('--until'); p.add_argument('--limit',type=int,default=MAX_ROWS); p.add_argument('--flag')
    p = sub.add_parser('compare',help='compare two explicitly selected history endpoints (not a continuous trend)'); _context(p)
    p.add_argument('--base-run-id',required=True); p.add_argument('--head-run-id',required=True); p.add_argument('--flag')
    p.add_argument('--require-comparable', nargs='?', const='any',
                   choices=('any', 'coverage', 'tests', 'both'),
                   help='return 2 unless the requested metric family has an observed endpoint delta; '
                        'default when flag has no value: any; still emit the same JSON')
    p = sub.add_parser('audit-trend',help='compare adjacent CI runs only after reconciling an explicit run inventory'); _context(p)
    p.add_argument('--expect',action='append',nargs=3,required=True,metavar=('RUN_ID','FULL_COMMIT','UTC_TIME'),
                   help='repeat for each expected CI run in this project/branch/scope (and optional flag)')
    p.add_argument('--flag')
    p = sub.add_parser('baseline',help='locate an earlier explicit reference observation'); _context(p)
    p.add_argument('--before',required=True); p.add_argument('--family',choices=('coverage','tests'),required=True)
    p.add_argument('--format',choices=FORMATS); p.add_argument('--commit'); p.add_argument('--flag')
    p = sub.add_parser('flag-evidence',help='show selected actual observations and optionally separate historical references'); _context(p)
    p.add_argument('--run-id',required=True); p.add_argument('--commit',required=True); p.add_argument('--observed-at',required=True)
    p.add_argument('--format',choices=tuple(f for f in FORMATS if f != 'jacoco-grouped'),required=True); p.add_argument('--expected-flag',action='append',required=True)
    p.add_argument('--reference-max-age-seconds',type=int,help='opt in to only the immediately prior eligible reference of omitted flags')
    args = parser.parse_args(argv)
    try:
        if args.command == 'init':
            result = init(args.db,args.flags)
        elif args.command == 'migrate':
            result = migrate(args.db)
        elif args.command == 'jacoco-scope':
            result = _grouped_history_observation(args.coverage, args.jacoco_mapping, args.collection)
        else:
            result = {'record':record,'trend':trend,'compare':compare_endpoints,'audit-trend':audit_trend,'baseline':baseline,'flag-evidence':flag_evidence}[args.command](args)
        print(json.dumps(result,sort_keys=True,indent=2,allow_nan=False,ensure_ascii=True))
        if args.command == 'compare' and args.require_comparable is not None:
            observed = {family for family in ('coverage', 'tests')
                        if result['deltas'][family]['status'] == 'observed_delta'}
            required = args.require_comparable
            satisfied = (bool(observed) if required == 'any' else
                         len(observed) == 2 if required == 'both' else required in observed)
            if not satisfied:
                return 2
        return 0
    except (HistoryError, OSError, sqlite3.Error, OverflowError):
        # Do not disclose raw report paths or data through parser/OS error details.
        error = sys.exc_info()[1]
        print('coverwhy-history: '+(str(error) if isinstance(error,HistoryError) else 'local history operation failed'), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
