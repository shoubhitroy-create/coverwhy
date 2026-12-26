# Review migration history and saved lint findings (experimental)

A green test suite does not necessarily reveal that a historical migration
was edited or that a destructive database change was newly proposed. This
command is an offline advisory tool combining **explicit migration inventory
snapshots** and optional saved Squawk JSON lint findings. It neither scans your
repository nor runs SQL or connects to a database.

```console
python -m coverwhy_migrations base.json candidate.json
python -m coverwhy_migrations base.json candidate.json --squawk-json lint.json --json
python -m coverwhy_migrations base.json candidate.json --show-identifiers
```

Try the checked-in [synthetic inventory pair](../examples/migrations/README.md)
before preparing your own snapshots.

## Prepare the inventory

Save one UTF-8 JSON document per revision. This is CoverWhy's versioned input
format, not the native history format of PostgreSQL, Flyway, Liquibase, Django
or any other migration system. Export or construct it from your own explicit,
reviewed list of entries. Compute SHA-256 over the exact migration bytes in that
revision, without executing the migration. For example, Python's
`hashlib.sha256(selected_bytes).hexdigest()` computes the digest; do not hash
rendered or reformatted text if exact byte immutability is what you want to check.

Each document contains:

- `schema_version`: integer `1`.
- `complete`: boolean. Declare `true` only when this inventory includes all
  migrations in the intended comparison scope. Completeness is caller-reported,
  not verified. An incomplete snapshot cannot establish missing IDs.
- `order`: `{"kind":"none"}` unless the migration system explicitly uses numeric
  order. Alternatively, `{"kind":"integer","contiguous":true,"first":1,"append_only":true}`
  declares optional contiguous integer ranks starting at 1 and an append-only
  policy. Use `contiguous:false` for timestamp or other sparse ranks, omit
  `first` unless a starting rank really is mandated, and set `append_only:false`
  if intentional insertion is allowed. Array ordering and names never imply
  application order.
- `migrations`: array with `id` (stable migration identity), `path` (canonical
  forward-slash repository-relative path), and `sha256` (exact 64-hex-character
  digest) per migration. With integer ordering, every entry must also have a
  unique nonnegative integer `sequence` at most 9,007,199,254,740,991
  (the exact-safe integer limit for common JSON consumers). Use unordered mode
  for identities outside that rank range. Without ordering, omit sequence.
- Optional `applied` boolean records the inventory author's assertion for this
  snapshot. If an applied checksum is truly known, supply
  `applied:true` and `applied_sha256` with the exact reported SHA-256 digest.
  Otherwise leave them out. Do not claim a hash was applied merely because
  its file appears in a repository.

Duplicate IDs, paths, content digests or declared ranks are rejected instead
of inventing a correspondence. IDs and paths cannot differ only by case within
one snapshot. Identical migration bytes under distinct IDs in one inventory
therefore require a different specialized workflow. The tool never opens the
migration paths or recomputes the supplied hashes.

## Interpret the results

- Same ID, changed checksum or path: a previously documented migration
  changed; investigate. A caller-reported applied migration is elevated to a
  risk. Reported applied hashes can expose an additional mismatch even when
  the two inventory digests agree.
- Same exact SHA-256 under a previously removed ID and a candidate-only ID:
  a **possible** identity rename, not an asserted rename. Exact shared IDs
  take priority over digest similarity.
- Missing/added IDs: absence is only claimed relative to a declared complete
  inventory. Empty or partial scope does not mean migrations vanished from the
  database. Numeric gaps and earlier insertion are only compared against
  expressly declared ordering rules. Sparse/branching/dependency graphs are
  not inferred and actual application order is never proven.

## Include saved Squawk JSON

If you already run [Squawk](https://squawkhq.com/docs/cli/) separately, provide
pure saved JSON from its JSON reporter. The accepted array of diagnostic
records is verified against the
[v2.77.0 reporter implementation and test snapshot](https://github.com/sbdchd/squawk/blob/v2.77.0/crates/squawk/src/reporter.rs).
The supported records contain file, line, column, line_end, column_end, level,
message, note, help and rule_name fields. Mixed annotation text, truncated
JSON and incompatible record shapes are rejected. Other tool formats are not
silently interpreted. No linter is installed or invoked by CoverWhy.

Run the linter from the same scope and use repository-relative paths for closer
association. Ordinary backslash separators and a leading dot-slash on a report
path are normalized as labels; no path is opened. Absolute or unmatched report
paths stay explicitly unbound. Association by path is **not** proof the linter
checked the supplied checksum, every migration, or the same configuration.

Selected documented [Squawk rules](https://squawkhq.com/docs/rules) are grouped
into possible destructive changes, locking/rewrites, client contract concerns,
transaction/timeout issues, and analysis errors. Other rule names are retained
as unclassified diagnostic occurrences. Errors and unmatched paths mark the
report partial. Raw SQL, messages, notes and help text are never included.
Line indices are retained as reported in JSON (line0 is zero-based; column is
producer-supplied); text displays one-based line references. Counts are reported
diagnostic occurrences, not distinct hazards. An empty report cannot certify
lint coverage or safety. Squawk still needs a separately reviewed rollout;
CoverWhy does not infer whether any SQL would succeed or be destructive.

## Privacy, scope and resource limits

Default output uses report-local anonymous migration slots. Only
`--show-identifiers` includes explicit IDs, paths and rank boundaries. Digests,
raw SQL, lint messages and source file paths of the JSON inputs are never
printed. Review before sharing even anonymous reports. No file writes,
network access, database access, SQL execution, directory discovery, archive
extraction or automatic follow-up queries occur.

Inputs must be explicit local regular files (no final-component symlink),
at most 4 MiB each and 15,000 migration entries per inventory; optional lint
has a 20,000-record cap. IDs are bounded ASCII identifiers; paths are bounded
NFC-normalized, printable, relative paths with no traversal segments. JSON
duplicate keys, nonfinite/decimal numeric fields, malformed and inconsistent
declarations are rejected. Reports retain at most 2,000 findings, prioritizing
risks; counts include omitted findings and indicate partial output.

Exit status 0 means an analysis completed, even when it found risks. Invalid
input returns 2. **This is not a database-safety, deployment or merge gate.**
