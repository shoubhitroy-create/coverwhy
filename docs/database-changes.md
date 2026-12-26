# Review saved query-plan and database schema changes (experimental)

A slow database query or schema change can survive ordinary application tests.
This source-only tool lets you compare evidence you already have. It does
**not** connect to a database, run queries, parse SQL, change schemas, suggest
guaranteed index fixes, or enforce a deployment gate. Use the
[example saved reports](../examples/database-changes/README.md) to try it with
no database or PostgreSQL installation.

## Saved PostgreSQL query plans

```console
python -m coverwhy_database_changes plan old.json new.json --same-scope
python -m coverwhy_database_changes plan old.json new.json --same-scope --json
```

Save a JSON wrapper around each already-captured PostgreSQL EXPLAIN
(FORMAT JSON) array. The wrapper is CoverWhy's explicit evidence contract,
not the native PostgreSQL output. Use your own opaque stable query label and
scope label (not the SQL or its parameters):

```json
{
  "schema_version": 1,
  "producer": "postgresql",
  "query_id": "query-1",
  "scope_id": "same-test-scope",
  "capture": "estimate",
  "complete": true,
  "explain": [{
    "Plan": {
      "Node Type": "Seq Scan",
      "Startup Cost": 0,
      "Total Cost": 10,
      "Plan Rows": 5,
      "Plan Width": 8
    }
  }]
}
```

For a saved EXPLAIN ANALYZE output, explicitly declare capture `analyze`
and include the recorded actual root rows and loops. **EXPLAIN ANALYZE really
executes the statement**; do not run it on an unknown, destructive,
production or sensitive query simply to obtain a demo. Use existing captures
or separately reviewed, safe synthetic environments. The analyzer never
performs that execution. See PostgreSQL's official
[EXPLAIN format and metrics](https://www.postgresql.org/docs/19/sql-explain.html)
and [per-loop interpretation](https://www.postgresql.org/docs/current/using-explain.htm).

The report compares phases and the recorded tree:

- Planning and execution time are separate milliseconds; planner cost is an
  estimate in planner units, not time. Missing metrics remain unavailable.
- Estimated rows are per invocation; recorded actual rows/time are per-loop
  averages. Approximate reported work multiplies rows by loops, and the
  actual/estimate ratio is only given for positive estimates and executed
  nodes. Rounded producer averages cannot recover exact total rows. Zero loops
  report not-executed rather than dividing by zero.
- Shared/local/temp hit/read/write counters are recorded block counts, not
  bytes or latency. Planning buffers are separate. Parent-node time and
  buffers can include descendants, so do **not** sum node values to assert
  query cost, unique I/O, or exclusive time.
- The root statement metrics are compared as supplied even if the plan
  structure changes. Non-root metrics are paired only for the same positional
  path with exact selected recorded identifiers, unique node identity and
  matching ancestor identities. Reordered/inserted nodes and repeated
  identities are unpaired or ambiguous. Structural-field changes include
  recorded scan, index, join and parallel declarations, not proof that the
  same logical node was executed. Separate top lists of matched-node metric
  increases never add unlike units.
- Mixed estimate/ANALYZE captures do not compare actual time or actual
  execution counters across modes. Missing per-node timing (e.g. TIMING OFF),
  unavailable buffers, worker details, unmodeled phases and incomplete
  captures are explicitly flagged. Other properties such as conditions,
  predicates, JIT, trigger, serialization and detailed worker/I/O behavior
  are outside the comparison.

Only pass `--same-scope` for comparable captures of the same query, parameter
values, data, planner/settings, instrumentation, and intended environment.
The wrapper labels must agree as well. These facts are not independently
verified; differing or declared-incomplete scope yields summaries only.
Do not mistake a single measured run or cache difference for a repeatable
performance regression.

## Saved schema inventories

```console
python -m coverwhy_database_changes schema old-schema.json new-schema.json --same-scope
```

The explicit schema inventory form is:

```json
{
  "schema_version": 1,
  "producer": "explicit-v1",
  "scope_id": "example-db",
  "complete": true,
  "tables": [{
    "schema": "main",
    "name": "items",
    "columns": [{
      "name": "id",
      "type": "INTEGER",
      "not_null": true,
      "default_present": false,
      "pk_position": 1
    }],
    "indexes": [{
      "name": "items_idx",
      "columns": ["id"],
      "unique": true,
      "partial": false
    }],
    "constraints": [{
      "kind": "primary_key",
      "columns": ["id"]
    }]
  }]
}
```

The producer-specific **SQLite PRAGMA adapter** expects the same wrapper keys
with producer `sqlite-pragma-v1`, and each table object holds schema/name
plus actual saved `table_xinfo`, `index_list`, `foreign_key_list` arrays
of named rows, and `index_xinfo` a map from explicit index name to that
index's named rows. See the [native generated examples](../examples/database-changes/README.md)
for complete shapes and [SQLite's official PRAGMA reference](https://sqlite.org/pragma.html).
There is no runtime PRAGMA command, file discovery, or database connection.

The explicit format allows nullable metadata values (JSON null when the
type/not-null/default-presence/index declaration is unknown), optional
`kind` on a column (regular, hidden, generated, generated_virtual,
generated_stored, unknown), optional primary-key position, and explicit
constraint shapes. Constraints support primary_key, unique, foreign_key,
check and unknown with column names and optional name; a foreign key must
include target_table and target_columns in order. Optional on_delete and
on_update are recorded declarations, not evaluated behavior. CHECK expressions
are unsupported and remain inconclusive. A null index column marks an
unavailable expression key. Partial-index predicates, defaults, generated
expressions, views, triggers, collations outside recorded SQLite index keys,
effective nullability, type affinity and actual constraint enforcement
cannot be certified by this inventory.

Compare exact supplied table/column/index identities and constraint shapes;
duplicates and inconsistent positions/references are rejected. Possible
case-related identity spellings are inconclusive rather than asserted renames.
A removed table or column from a caller-declared complete inventory and a
new required input field without a recorded default warrant review. Changed
type, primary-key metadata, not-null, indexes and constraints are observed
review candidates, not assertions about migration order, actual deployed
structures, performance or successful queries. Missing records in a declared
incomplete snapshot are uncertain. Scope mismatch, a different producer
adapter or absent scope attestation yields summaries only.

## Safety and privacy

Inputs are bounded UTF-8 JSON regular files, not database files. Up to 8 MiB
per capture, depth 48, 180,000 JSON values/structural cap, 2,000 plan nodes,
2,000 tables, 30,000 schema records. Plan metrics retain exact decimal strings
with explicit units and supported bounded numeric ranges. At most 1,500
retained changed rows/findings plus bounded per-metric highlights; omitted
counts and partial status remain visible. Duplicate JSON keys, invalid numbers,
malformed or inconsistent records and final-component symlinks are rejected.

Default text and JSON use anonymous report-local slots and fixed categories.
`--show-identifiers` opts in to selected table/column/index and opaque query
labels or plan structural identities. Raw SQL, filters, predicates, parameter
values, default expressions and JSON input paths are never displayed. Even
counts and measurements may be private; review before sharing.

Exit 0 means an advisory analysis completed even if a potential regression
was observed. Invalid input exits 2. **Not a safety, query, or schema
compatibility gate.** PostgreSQL native server interoperability was not tested
here; the parser is checked against official documented JSON and synthetic
capture cases. SQLite PRAGMA interoperability was tested with real local
synthetic in-memory database exports.
