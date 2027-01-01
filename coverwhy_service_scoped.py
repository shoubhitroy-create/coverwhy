"""Experimental source-only read facade for ONE trusted local repository scope.

This is not authentication. The operator supplies the file and exact identity;
the query caller supplies only validated filters. No remote route is provided.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import io
import math
import sqlite3
import sys
import time
from typing import Any, Iterator, Optional

from coverwhy_evidence_io import EvidenceArgumentParser, emit_stdout
import coverwhy_service_http as service
import coverwhy_service_store as store


_QUERIES = ('runs', 'run', 'history', 'tests', 'conflicts')
_SQL_PROGRESS_STEPS = 1000
_TIMEOUT_MESSAGE = 'Local scoped query exceeded its work budget.'


class ScopedQueryError(ValueError):
    """Fixed public message without the requested or configured identities."""


def _check_deadline(deadline: Optional[float]) -> None:
    if deadline is not None and time.monotonic() >= deadline:
        raise ScopedQueryError(_TIMEOUT_MESSAGE)


@dataclass(frozen=True)
class LocalScope:
    """Trusted operator configuration, never inferred from query filters."""
    project: str
    repository: str

    def __post_init__(self) -> None:
        if type(self.project) is not str or type(self.repository) is not str:
            raise ScopedQueryError('Invalid local repository scope.')
        try:
            store._label(self.project)
            store._label(self.repository)
        except store.StoreError:
            raise ScopedQueryError('Invalid local repository scope.') from None


class _ReadOnlyReader(store.Reader):
    """Use normal SQLite reader semantics, but do not recover a hot journal."""

    def __init__(self, path: store.StorePath, *, deadline: Optional[float] = None) -> None:
        self._deadline = deadline
        _check_deadline(deadline)
        super().__init__(path)

    @contextmanager
    def _snapshot(self) -> Iterator[sqlite3.Connection]:
        # The ordinary reader can open a write connection to recover after a
        # killed writer. This read-only facade must refuse that case instead.
        try:
            _check_deadline(self._deadline)
            if self._deadline is not None:
                # Bound normal lock contention and cooperatively interrupt
                # SQLite VM work. This cannot preempt an individual blocking
                # OS operation or a Python callback already executing.
                milliseconds = math.ceil(1000 * min(store.BUSY_TIMEOUT_SECONDS,
                                               max(0.0, self._deadline - time.monotonic())))
                self._db.execute(f'PRAGMA busy_timeout={milliseconds}')
                self._db.set_progress_handler(self._expired, _SQL_PROGRESS_STEPS)
            self._begin()
            yield self._db
        except sqlite3.Error as error:
            raise store._public(error) from None
        finally:
            try:
                if self._deadline is not None:
                    self._db.set_progress_handler(None, 0)
                if self._db.in_transaction:
                    self._db.execute('ROLLBACK')
            except sqlite3.Error:
                pass

    def _expired(self) -> int:
        return int(self._deadline is not None and time.monotonic() >= self._deadline)

    def scoped_conflicts(self, authorized: LocalScope, limit: int,
                         cursor: Optional[str]) -> dict:
        # Scope before selection, ordering, validation or pagination. Never
        # call the project's unscoped conflict query and filter afterwards.
        binding = ['scoped-conflicts', authorized.project, authorized.repository]
        after = store._decode_cursor(binding, cursor, (store._TIME, store._LABEL, store._LABEL, store._DIGEST))
        if after is not None and after[2] != authorized.repository:
            raise store.StoreError('cursor is invalid or belongs to a different query')
        where = ['c.project=?', 'c.repository=?']
        params: list[object] = [authorized.project, authorized.repository]
        if after is not None:
            where.append('(c.observed_at,c.run_id,c.repository,c.digest)<(?,?,?,?)')
            params.extend(after)
        with self._snapshot() as db:
            page, more = self._conflicts(db, where, params,
                                         'c.observed_at DESC,c.run_id DESC,c.repository DESC,c.digest DESC',
                                         store._limit(limit))
        following = None
        if more:
            last = page[-1]
            following = store._encode_cursor(binding, (last['rejected']['observed_at'], last['run_id'],
                                                       last['repository'], last['rejected']['digest']))
        return store._document('conflicts', page, following)


@dataclass(frozen=True)
class ScopedLocalQueries:
    """One immutable operator-selected path and exact scope.

    This Python facade is not a sandbox for untrusted Python code. Only pass
    query names and text filters from an untrusted caller, never construction
    arguments or access to the underlying Python object.
    """

    path: store.StorePath
    authorized: Optional[LocalScope] = None
    # Optional trusted caller's monotonic work deadline, not a query filter.
    deadline: Optional[float] = None

    def query(self, name: str, raw: dict[str, str]) -> dict:
        authorized = self.authorized
        if type(authorized) is not LocalScope:
            raise ScopedQueryError('No local repository scope configured.')
        if type(name) is not str or name not in _QUERIES:
            raise ScopedQueryError('Local query is not permitted.')
        if (type(raw) is not dict or len(raw) > 16
                or not all(type(k) is str and len(k) <= 32 and type(v) is str and len(v) <= 2048
                           for k, v in raw.items())):
            raise ScopedQueryError('Invalid local query filters.')
        selected = dict(raw)
        for key, value in (('project', authorized.project), ('repository', authorized.repository)):
            if key in selected and selected[key] != value:
                raise ScopedQueryError('Requested repository is outside the configured scope.')
            selected[key] = value
        if name == 'conflicts':
            selected.pop('repository')  # ordinary parser has project-only conflict filters
        try:
            filters = service.parse_filters(name, selected)
            _check_deadline(self.deadline)
            reader = _ReadOnlyReader(self.path, deadline=self.deadline)
            try:
                # Explicit dispatch, not arbitrary attribute lookup.
                if name == 'runs':
                    result = reader.runs(**filters)
                elif name == 'run':
                    result = reader.run(**filters)
                elif name == 'history':
                    result = reader.history(**filters)
                elif name == 'tests':
                    result = reader.tests(**filters)
                else:
                    result = reader.scoped_conflicts(authorized, filters['limit'], filters['cursor'])
            finally:
                reader._db.close()
        except service.QueryError:
            raise ScopedQueryError('Invalid local query filters.') from None
        except store.StoreError as error:
            _check_deadline(self.deadline)
            if str(error).startswith('cursor '):
                raise ScopedQueryError('Invalid local query cursor.') from None
            raise ScopedQueryError('Unable to read scoped local evidence.') from None
        except (OSError, sqlite3.Error):
            _check_deadline(self.deadline)
            raise ScopedQueryError('Unable to read scoped local evidence.') from None
        _check_deadline(self.deadline)
        # Defence in depth; primary enforcement above is in bound SQL filters.
        if any(item.get('project') != authorized.project or item.get('repository') != authorized.repository
               for item in result['items']):
            raise ScopedQueryError('Unable to read scoped local evidence.')
        return result


class _Once(argparse.Action):
    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace,
                 values: Any, option_string: Optional[str] = None) -> None:
        if getattr(namespace, self.dest) is not None:
            parser.error('repeated option')
        setattr(namespace, self.dest, values)


def _parser() -> EvidenceArgumentParser:
    parser = EvidenceArgumentParser(prog='python -m coverwhy_service_scoped', description=__doc__)
    parser.add_argument('--db', required=True, metavar='FILE', action=_Once,
                        help='operator-selected local SQLite store')
    for key in ('project', 'repository'):
        parser.add_argument('--allow-' + key, required=True, action=_Once,
                            metavar='LABEL', help='trusted operator configuration, not authentication')
    commands = parser.add_subparsers(dest='query', required=True)
    for name in _QUERIES:
        command = commands.add_parser(name)
        required, optional = service.QUERIES[name]
        for key in dict.fromkeys(('project', 'repository', *required, *optional)):
            command.add_argument('--' + key.replace('_', '-'), action=_Once,
                                 required=key in required and key not in ('project', 'repository'))
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(newline='\n')
    args = _parser().parse_args(argv)
    try:
        facade = ScopedLocalQueries(args.db, LocalScope(args.allow_project, args.allow_repository))
        required, optional = service.QUERIES[args.query]
        raw = {key: getattr(args, key) for key in dict.fromkeys(('project', 'repository', *required, *optional))
               if getattr(args, key) is not None}
        return emit_stdout(service.render(facade.query(args.query, raw)))
    except ScopedQueryError as error:
        try:
            print(str(error), file=sys.stderr)
        except (OSError, ValueError):
            pass
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
