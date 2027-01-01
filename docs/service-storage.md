# Service storage (experimental)

`coverwhy_service_store.py` keeps aggregate evidence for the local service in one SQLite file. It uses only the Python
standard library. The file is trusted local data: the store detects accidental damage and unsupported files, but it is
not tamper-evident and does not authenticate anything.

## What is stored

| Table | Content |
| --- | --- |
| `runs` | One row per run: the canonical evidence envelope, its SHA-256 digest, and key and filter columns copied from it |
| `conflicts` | Identity, digest and reason for each rejected envelope; the rejected envelope itself is not kept |

The gate is not stored. Six gate facts are copied to columns. Only when filtering for `passed` or `tests_incomplete`,
and only for an otherwise-passing run with supplied JUnit and no failed/error records, the filter also checks the saved
envelope for unresolved test outcomes or an incomplete summary, verifying its digest against the retained digest before
changing gate membership. Other gate filters use the six copied facts alone to
select candidates, since certainty cannot alter those outcomes. Every returned run is still validated as described below;
a filtered query is not a global audit of unrelated records. Both the `gate` filter and the displayed gate use
`gate_from_facts` in the contract module. The `tests_incomplete`
result is derived on query, so older valid envelopes can receive it without a schema rewrite; the gate semantics are unchanged for default v2 and opt-in v3 stores.
Every returned run is parsed again and compared with its digest and columns;
a mismatch fails the query. Conflict detail also revalidates the retained envelope and checks that the rejected digest
and identity support the recorded reason. Since the rejected envelope is not retained, this only detects inconsistent
metadata, not all alteration of a rejected record. A changed filter column on a row that no longer matches a query
cannot be noticed by that query.

Selected envelope reads (including retry verification, conflict detail and the
JUnit-certainty gate filter) check the stored SQL value's TEXT type and exact
byte size before passing it to Python. Invalid or oversized selected rows
fail the existing fixed corruption check; they are never truncated or silently
excluded. SQLite 3.43+ `octet_length` obtains a column byte length without
loading its content, while older SQLite uses the portable byte-length fallback
and a bounded SQL projection. A materialization failure in this selected read
returns the fixed corruption error rather than a Python traceback. This is a
selected-row bound, not a full database scan or a claim that every older SQLite
engine has constant-memory internals. The read bound is the canonical contract
limit, not a write-only growth limit lowered after ingestion.

## Identity

- A run ID is unique within one project and repository. The same evidence again is a `duplicate` and writes nothing.
- Before acknowledging a retry or recording a new conflict, the store checks the retained envelope and its copied
  facts. If the rejected digest has already been recorded, the retry must agree with that recorded identity, time and
  reason. A mismatch stops the ingest with an error, without changing that run.
- Different evidence for that run ID is a `conflict`. The first record stays. The reason is `identity_mismatch` if the
  commit or branch differs, otherwise `content_mismatch`. The same rejected digest is recorded once.
- Which contradictory envelope is "first" does depend on arrival. Without conflicts, arrival order never affects output.
- `shared_sources` compares runs within one project and repository only. Copies between repositories are not marked.

## Files, journal mode and locking

- The file is created with mode 0600 at a path that must not exist. Links, other SQLite files, newer versions and any
  added, removed or changed table, index, view or trigger are refused.
- The journal mode is SQLite's rollback journal (`DELETE`), not WAL. Readers can then use a truly read-only connection,
  there are no `-wal` or `-shm` files to manage, and writes here are small and rare. The cost is that a commit waits
  for running queries, and queries wait for a commit.
- Each write is one `BEGIN IMMEDIATE` transaction with `synchronous=EXTRA`. Each query reads one snapshot and holds its
  lock only while fetching rows. Waiting ends after 15 seconds with a "store is busy" error, which is safe to retry.
- `coverwhy_history.py` uses a lock file. This store does not, because a killed process would leave a stale one behind.
  SQLite's own locks end with the process.
- After a crash, the next open replays the `-journal` file and so removes the unfinished transaction. **Never delete,
  move or copy the store without its `-journal` file.** Replay needs write access to the file and its directory, also
  when the next open is a query.
- If creation is interrupted, an incomplete file can remain. It is refused, not repaired; remove it and run `init` again.
- Python code in the same process must not open the store file itself. On POSIX, closing it drops SQLite's locks.
- Use a local file system. Network file systems often do not implement the required locks.

## Schema versions

`application_id` is `0x43575331` and `user_version` is 2. Version 1 has only `runs`; version 2 adds `conflicts` and the
indexes. Opening a version 1 store fails with a message to run `migrate`. Migration is one transaction: after any
failure the store is still version 1. Other users of the store see "busy" if it takes longer than their timeout.
Version 2 remains the default for `init` and the target of legacy in-place v1 migration.
Opt-in version 3 changes only the schema version and adds the repository-time index; it is
supported by this source checkout's readers, ingestion, backup and restore. Ordinary `migrate`
does not implicitly upgrade v2 or downgrade v3. Older v2-only checkouts refuse v3 stores.

Before choosing a migration or backup, inspect the existing database without changing it:

```sh
python -m coverwhy_service inspect-store --db store.sqlite
```

This reports the exact supported schema version, repository-time index availability,
physical database size, and run/conflict counts from one read-only SQLite snapshot.
The schema choices indicate which operations the schema supports. A v1 conflict
count is null because that table does not exist yet. A v1 store needs explicit
legacy `migrate` first. V2 can use regular backup and restore, or the separate
closed independently pinned copy upgrade described below. V3 already has that index.
The inspection neither migrates nor opens the database read-write to recover a
journal. It is metadata only, **not** a full snapshot integrity check, source
SHA-256 verification or guarantee that an upgrade will fit on disk.

## Limits

The constants are at the top of the module. Each is checked in the write transaction before anything is written.
Reading still works if a limit is later lowered below the present size.

| Constant | Value | When reached |
| --- | --- | --- |
| `MAX_RUNS` | 100,000 | New runs are refused; duplicates are still recognised |
| `MAX_CONFLICTS` | 10,000 | A new conflict fails as an error, because it cannot be recorded |
| `MAX_CONFLICTS_PER_RUN` | 100 | As above |
| `MAX_EVIDENCE_BYTES` | 1 MiB | The envelope is refused |
| `MAX_STORE_BYTES` | 1 GiB | New runs and conflicts are refused |
| `MAX_PAGE_EVIDENCE_BYTES` | 16 MiB | A query page ends early and returns a cursor; conflict pages count each retained envelope once per page |

There is no deletion or retention command. When a store is full, start a new one.

## Queries

- `runs` is ordered by observation time, run ID and repository, newest first by default. `history`, `tests` and
  `conflicts` are always newest first. `projects` has one item per project and repository, in name order.
- A page can hold fewer items than `limit`. Only a null `next_cursor` marks the end.
- A cursor works only with the query and filters that produced it; `limit` may change. It is checked for damage but not
  signed. Runs added between two pages appear only if they sort after the cursor.

### Save complete query pages for local analysis

To save all pages of a query without manually following cursors, use a verified,
closed portable backup and its independently retained SHA-256:

```sh
python -m coverwhy_service export-query history --db saved.sqlite --out history.jsonl \
  --expect-source-sha256 "$INDEPENDENT_BACKUP_SHA256" \
  --project demo --repository org/app --branch main --scope total --limit 50
```

The command verifies and copies the pinned backup into a private temporary file,
then queries only that stable copy. It supports the paginated `projects`, `runs`,
`history`, `tests` and `conflicts` queries, with the same filters and page size as
ordinary queries, starting at the first page (no caller cursor). The local CLI's
`query conflicts` and `export-query conflicts` also accept an optional
`--repository` filter for ordinary repository-specific review. Omitting it
retains the project-wide query and its cursor format. This does not change
loopback HTTP or scoped interfaces. The archive is
JSON Lines: a header records the normalized filters, source store schema and
independently verified source SHA-256; each middle line is the exact ordinary
query JSON document for that page; the final complete footer records page count,
row count and SHA-256 of the concatenated page lines, including newlines.
The CLI receipt includes those counts and the SHA-256 of the entire saved file.
The export does not sum incompatible coverage units or infer new report facts.

All pages must fit within 128 pages, 10,000 returned rows and 16 MiB total JSONL;
narrow the filters if a limit is reached. The complete archive is assembled before
output creation, so a query or limit failure creates no output. The selected
output path must be new; a late write failure may leave an unfinished new file.
Use the complete footer and successful receipt to identify a finished archive.
The temporary copy needs sufficient disk space, and this is local metadata
reproduction, not authentication of report execution or live remote freshness.

### Read a saved query archive offline

The JSONL archive can be used on its own, without the original backup or database:

```sh
python -m coverwhy_service read-query-export --archive history.jsonl
python -m coverwhy_service read-query-export --archive history.jsonl --page 2
python -m coverwhy_service read-query-export --archive history.jsonl --rows
```

The default inspection checks the complete footer, page and row counts, and digest
of the page lines, and reports the query filters, recorded source store schema and
source pin. It computes the archive file's SHA-256 for comparison with the saved
export receipt. It does **not** re-read or reverify that source backup; the pin and
verification flag are recorded export metadata, not new verification. `--page`
prints the exact original, 1-based query page; `--rows` prints one ordinary JSON
document with the original ordered items and inspection metadata, suitable for
offline analysis. Coverage units and counts remain on each item, unchanged; no
summation, merging or new query is performed. The same bounded file and stdout
limits apply.
- `run` returns no items if the run does not exist.

### History

Each item has the scope's `state`, exact counts, `percent` and `carried_from`. `recorded` is false if the run did not
mention the scope at all; it is then shown as `missing` so that the gap stays visible. A misspelled scope name therefore
gives a list of `missing` items, not an empty list.

`delta` compares an item only with the run immediately before it on the same branch and in the requested window. It has
`status` `compared`, or `withheld` with one of these reasons:

| Reason | Meaning |
| --- | --- |
| `current_not_observed` | This item has no current counts |
| `no_previous_run_in_window` | Nothing precedes it in the requested window |
| `timestamp_not_unique` | This run or the previous one shares its time with another run, so the order is not known |
| `previous_not_observed` | The previous run has no counts; older runs are not used instead |
| `unit_changed` | One run counted lines and the other statements |
| `current_has_conflicts` | The current retained observation has a rejected contradictory envelope |
| `previous_has_conflicts` | The immediate predecessor has a rejected contradictory envelope |

A run with rejected conflicts keeps the retained first envelope's raw coverage
counts, digest and saved gate in the history row. Those facts do not resolve
the contradictory evidence: both otherwise-comparable incident deltas are
withheld, with no bridge to an older run. The existing gap, window, tied-time
and unit reasons retain precedence. The check stays within the two chronological
neighbors selected in the same project/repository/branch/window. These are two additional
`withheld.reason` values in the experimental query schema v1, not a schema
migration or a change to the canonical envelope/gate. Clients must accept
unknown withholding reasons rather than assuming a successful comparison.

`percent_points` is truncated toward zero to two places, so a very small change can read `0.00`; `direction` uses the
exact counts. Both are null if either run has a zero denominator. The page size never changes a delta.

## Verified local backup and restore

The source checkout has two explicit offline file commands (no HTTP endpoint):

```sh
python -m coverwhy_service backup --db store.sqlite --out saved.sqlite
python -m coverwhy_service restore --db saved.sqlite --out restored.sqlite
```

Without an independently pinned portable restore (below), both commands copy a consistent, committed SQLite snapshot with SQLite's backup API, rather
than copying a live database file. The input is opened read-only; a concurrently committing writer
can wait while the copy holds a shared lock. The input lock is released before full verification.
A hot rollback journal requiring recovery is refused rather than opened read-write; recover the
original with the normal store workflow before attempting backup. Neither command migrates,
overwrites, deletes, or repairs a source file. Version 2 or opt-in version 3 is required; normal copy commands retain the source schema version.

Before reporting success, both commands check the snapshot's exact schema, SQLite
`integrity_check`, physical page count and logical row limits; every retained envelope is parsed
against the contract (including scopes), its canonical SHA-256 and all copied facts are checked,
and every rejected conflict's metadata, matching retained run, digest inequality and reason are
checked. SQLite 3.43+ checks stored TEXT/BLOB byte lengths from metadata; older SQLite uses
a portable fallback. Resource exhaustion during snapshot copy or verification returns the fixed backup
limit error before publishing a destination. Unlike a filtered query, this scans all retained
records. Rejected envelopes themselves
are not retained, so their digest cannot be independently reconstructed. Coherent tampering is
not authenticated. A JSON receipt contains the store schema version, counts of runs, scopes and
conflicts, database size in bytes, and SHA-256 of the newly exported file. A restored database
has the same query results as its snapshot source, but SQLite's file-level bytes may differ.

### Optional independently pinned portable restore

Retain the original backup receipt's `sha256` in a separately trusted location before transporting
its portable file. If you need to restore **that exact saved file**, use:

```sh
python -m coverwhy_service restore --db saved.sqlite --out restored.sqlite \
  --expect-source-sha256 "$INDEPENDENT_BACKUP_SHA256"
```

The optional flag is accepted by `restore` and is required for the separately opt-in index upgrade (below);
it does not change regular snapshot backup or legacy unpinned restore. It requires a **closed, regular portable backup**, not an active SQLite
store, with no rollback journal/WAL/SHM sidecars. The selected source is read through one checked
file descriptor, bounded by the existing store size/time limits, with identity, mode, link count,
size and timestamps checked before and after copying. Its exact bytes are copied into a new
private stage and hashed against the independently retained pin. The stage is then checked by the
same full SQLite/schema/row/conflict verification as any restore, and the final stage bytes are
hashed again before exclusive publication. Success adds `source_sha256_verified: true` and
`source_sha256` to the existing receipt; destination bytes are exactly the pinned source bytes.
A matching pin for structurally corrupt data still fails verification. Never use this path for a
live store or in a process holding SQLite locks on the selected input. The legacy backup path
remains the supported way to create a consistent snapshot of a live SQLite store.

An unpinned, structurally valid substitute can represent a different aggregate; this opt-in
mode distinguishes exact portable snapshots if the expected hash came from the original trusted
backup receipt. Hashing whatever source a third party supplies and then accepting that new hash
is not independent evidence. Neither mode authenticates report execution, authors, the original
store, remote freshness or an adversarial local filesystem. It does not prove the stored aggregate
matches independently retained raw reports; use those separate evidence checks when required.

### Opt-in repository-time index upgrade (version 3)

A repository-scoped runs query without a branch can otherwise examine unrelated runs
within the same project. Version 3 adds a repository-time index for this ordered
pagination shape. Use a verified, closed **version 2 portable backup** whose original
SHA-256 was retained independently:

```sh
python -m coverwhy_service upgrade-repository-index --db saved-v2.sqlite --out indexed-v3.sqlite \
  --expect-source-sha256 "$INDEPENDENT_BACKUP_SHA256"
```

This is a **new-file-only** operation, never an in-place upgrade or overwrite. It checks
the input byte pin and complete v2 snapshot, adds the index and version marker in one
private-stage transaction, and verifies the complete v3 snapshot before exclusive
publication. Both snapshots' validated logical run-envelope and conflict-metadata
fingerprints and counts must match. The receipt includes the independently verified
`source_sha256`, `source_store_schema_version: 2`, new `store_schema_version: 3`,
new output `sha256` and `logical_sha256`. The new file has different SQLite bytes: retain
its own output hash for later independently pinned restore. The logical fingerprint is
not an authentication of report execution. A v1 store must first undergo the existing
explicit migration to v2; a v3 input does not need an index upgrade and is refused by
this command. V2 remains the default and the original pinned source is unchanged.

The operation refuses stores above the existing 1 GiB/100,000-run/10,000-conflict/100-conflicts-per-run
and per-envelope size limits. A 180-second verification/copy budget is checked at SQLite progress
callbacks and between records; normal SQLite busy waits and filesystem calls are not hard real-time
deadlines. Enough free local disk space to stage a full copy is needed. The output must be in an
existing writable, caller-controlled local directory; final symbolic/hard links, existing names
(including dangling links), and pre-existing SQLite sidecars are refused; parent path aliases are
resolved as with the store. The verified snapshot is staged in a newly owned private sibling
directory and published using an atomic create-if-absent hardlink, requiring a filesystem that
supports it. The staging alias is then removed; file data and on POSIX the output parent directory
are synced. There is no cross-platform power-loss guarantee. No file is reported verified until
publication and cleanup complete.

An error during copy or verification leaves no destination from the command. Interruption may
leave private `.coverwhy-copy-*` staging debris; interruption after publication or a late filesystem
error may leave a fully verified but unacknowledged destination or temporary second hardlink.
Inspect rather than overwrite; use a new output name if uncertain. Never automatically remove
files that might be used by another process. The caller must protect source and output directories
from concurrent path replacement; this is trusted local data, not authenticated, remote, replicated,
or managed-retention storage.
