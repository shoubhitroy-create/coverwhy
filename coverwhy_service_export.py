"""Source-only bounded JSONL query-page archive from a pinned portable snapshot."""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
from pathlib import Path
from typing import Any, Optional, Union

import coverwhy_service_backup as backup
import coverwhy_service_http as service
from coverwhy_evidence_io import MAX_OUTPUT_BYTES, read_selected_bytes
from coverwhy_workspace import safeio


PAGINATED_QUERIES = ('projects', 'runs', 'history', 'tests', 'conflicts')
MAX_PAGES = 128
MAX_ROWS = 10_000
MAX_BYTES = MAX_OUTPUT_BYTES
_LIMIT = 'Query export exceeds its page, row or byte limit; narrow the filters.'


class ExportError(ValueError):
    """Fixed public message without local file names or filters."""


def _line(document: dict) -> bytes:
    return (service.render(document) + '\n').encode('ascii')


def export_query(source: str, destination: str, expected: str, name: str,
                 filters: dict[str, Any]) -> dict:
    """Write one complete, bounded archive; all pages use one verified private copy."""
    if name not in PAGINATED_QUERIES or filters.get('cursor') is not None:
        raise ExportError('Query export starts at the first page of a paginated query.')
    try:
        target = safeio.validate_root(destination)
    except (OSError, ValueError):
        raise ExportError('Unable to create the query export; existing files are never overwritten.') from None
    archive = bytearray()

    def append(line: bytes) -> None:
        if len(archive) + len(line) > MAX_BYTES:
            raise ExportError(_LIMIT)
        archive.extend(line)

    # The existing portable restore boundary verifies the independently pinned
    # bytes and all retained store facts. Query only this new private file;
    # there is no dependency on a live store changing between cursor pages.
    with tempfile.TemporaryDirectory(prefix='coverwhy-query-export-') as temporary:
        snapshot = Path(temporary) / 'snapshot.sqlite'
        verified = backup.copy_verified(source, snapshot, expected_source_sha256=expected)
        append(_line({'kind': 'coverwhy-service-query-export-header', 'schema_version': 1,
                      'query': name, 'filters': filters, 'source_sha256': verified['sha256'],
                      'source_store_schema_version': verified['store_schema_version'],
                      'source_sha256_verified': True}))
        page_count, row_count = 0, 0
        pages_digest = hashlib.sha256()
        cursor = None
        seen = set()
        while True:
            if page_count >= MAX_PAGES:
                raise ExportError(_LIMIT)
            page = service.run_query(snapshot, name, {**filters, 'cursor': cursor})
            row_count += len(page['items'])
            if row_count > MAX_ROWS:
                raise ExportError(_LIMIT)
            line = _line(page)
            append(line)
            pages_digest.update(line)
            page_count += 1
            next_cursor = page['next_cursor']
            if next_cursor is None:
                break
            if not page['items'] or next_cursor in seen:
                raise ExportError('Query export did not advance to a complete final page.')
            seen.add(next_cursor)
            cursor = next_cursor
        footer = {'kind': 'coverwhy-service-query-export-complete', 'schema_version': 1,
                  'complete': True, 'page_count': page_count, 'row_count': row_count,
                  'pages_sha256': pages_digest.hexdigest()}
        append(_line(footer))

    # Materialize the full bounded archive before creating any output. As with
    # other selected-file commands, a late filesystem write error can leave an
    # unfinished new file. The complete footer and returned digest matter.
    try:
        with safeio.directory(target.parent) as parent:
            parent.create(target.name, bytes(archive))
    except (OSError, ValueError):
        raise ExportError('Unable to create the query export; existing files are never overwritten.') from None
    return {'query': name, 'source_sha256': verified['sha256'],
            'source_store_schema_version': verified['store_schema_version'],
            'source_sha256_verified': True, 'complete': True,
            'page_count': page_count, 'row_count': row_count,
            'pages_sha256': pages_digest.hexdigest(), 'sha256': hashlib.sha256(archive).hexdigest(),
            'output_bytes': len(archive)}


def read_query_export(path: str, *, page: Optional[int] = None,
                      rows: bool = False) -> Union[str, dict]:
    """Inspect or extract a complete saved local archive, without accessing its database."""
    data = read_selected_bytes(path, MAX_BYTES)
    error = 'Unable to read a complete query export with matching page counts and digest.'
    try:
        lines = data.splitlines(keepends=True)
        if not 3 <= len(lines) <= MAX_PAGES + 2 or any(not line.endswith(b'\n') for line in lines):
            raise ExportError(error)
        records = [json.loads(line.decode('ascii')) for line in lines]
        if any(not isinstance(record, dict) for record in records):
            raise ExportError(error)
        header, footer = records[0], records[-1]
        name = header.get('query')
        source = header.get('source_sha256')
        if (header.get('kind') != 'coverwhy-service-query-export-header'
                or header.get('schema_version') != 1 or name not in PAGINATED_QUERIES
                or not isinstance(header.get('filters'), dict)
                or not isinstance(source, str) or re.fullmatch(r'[0-9a-f]{64}', source) is None
                or header.get('source_sha256_verified') is not True
                or header.get('source_store_schema_version') not in (2, 3)):
            raise ExportError(error)
        pages = records[1:-1]
        total = 0
        digest = hashlib.sha256()
        for index, data_page in enumerate(pages):
            items = data_page.get('items')
            cursor = data_page.get('next_cursor')
            last = index == len(pages) - 1
            if (data_page.get('kind') != 'coverwhy-service-' + name
                    or data_page.get('schema_version') != 1 or not isinstance(items, list)
                    or any(not isinstance(item, dict) for item in items)
                    or (last and cursor is not None)
                    or (not last and (not items or not isinstance(cursor, str) or not cursor))):
                raise ExportError(error)
            total += len(items)
            digest.update(lines[index + 1])
        page_digest = digest.hexdigest()
        if (total > MAX_ROWS or footer.get('kind') != 'coverwhy-service-query-export-complete'
                or footer.get('schema_version') != 1 or footer.get('complete') is not True
                or type(footer.get('page_count')) is not int or footer['page_count'] != len(pages)
                or type(footer.get('row_count')) is not int or footer['row_count'] != total
                or footer.get('pages_sha256') != page_digest):
            raise ExportError(error)
    except (UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, ExportError):
            raise
        raise ExportError(error) from None

    if page is not None:
        if rows or type(page) is not int or not 1 <= page <= len(pages):
            raise ExportError('Requested page is outside the saved query export.')
        return lines[page].decode('ascii')
    metadata = {'kind': 'coverwhy-service-query-export-inspection', 'schema_version': 1,
                'query': name, 'filters': header['filters'], 'complete': True,
                'page_count': len(pages), 'row_count': total, 'pages_sha256': page_digest,
                'archive_sha256': hashlib.sha256(data).hexdigest(), 'archive_bytes': len(data),
                'source_store_schema_version': header['source_store_schema_version'],
                'recorded_source_sha256': source,
                'recorded_source_sha256_verified': header['source_sha256_verified'],
                'source_snapshot_reverified': False}
    if rows:
        # Preserve items exactly, in their saved query order; no arithmetic,
        # record merging, inferred units, or query execution is performed.
        return {'kind': 'coverwhy-service-query-export-rows', 'schema_version': 1,
                'metadata': metadata, 'items': [item for data_page in pages for item in data_page['items']]}
    return metadata
