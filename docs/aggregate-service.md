# Local aggregate evidence service (experimental)

`python -m coverwhy_service` keeps coverage, policy and test counts from many CI runs in one local file. You can query
them from the command line or over HTTP on your own machine. It runs from a source checkout only: it is not in the
published package and its formats can still change.

It uploads nothing, runs no tests and has no accounts. It stores no source, paths, test names or report text.

> **There is no authentication.** While `serve` runs, every local user and every process on the machine can read
> everything in the store. Use from other machines or by several users is not supported. See
> [Security boundary](#security-boundary).

Related documents: [evidence format and gate rules](service-evidence-contract.md),
[storage, limits and recovery](service-storage.md), [`coverwhy-check`](coverage-policy.md).

## Quick start

Run these from the source checkout, or set `PYTHONPATH` to it. They use the example files in
[examples/aggregate-service](../examples/aggregate-service/README.md).

```bash
python -m coverwhy_service init --db evidence.db
python -m coverwhy_service ingest --db evidence.db examples/aggregate-service/passed.json
python -m coverwhy_service query projects --db evidence.db
python -m coverwhy_service serve --db evidence.db
```

`serve` prints one line with the port it chose, then waits. Stop it with Ctrl+C.

```json
{"host":"127.0.0.1","kind":"coverwhy-service-listening","port":43127,"schema_version":1,"url":"http://127.0.0.1:43127/"}
```

## Record a CI run

First run your tests and `coverwhy-check`, and keep both exit codes. This step must also run when the tests failed.

```bash
coverwhy-check --json --commit "$COMMIT" > policy.json; policy_exit=$?

python -m coverwhy_service build \
  --policy-report policy.json --policy-exit "$policy_exit" --policy-mode strict \
  --junit junit.xml \
  --project shop --repository org/web --branch main --commit "$COMMIT" --run-id "$RUN_ID" \
  --observed-at 2026-01-01T10:00:00Z \
  --native-status passed --native-exit 0 \
  --shards-expected 2 --shards-received 2 \
  --out evidence.json
python -m coverwhy_service ingest --db evidence.db evidence.json
```

| `build` option | Meaning |
|---|---|
| `--project --repository --branch --commit --run-id --observed-at` | Required. You declare these; they are not checked against Git or CI. |
| `--native-status` | Required: `passed`, `failed`, `skipped` or `unknown`. The result of the job's own tests. |
| `--native-exit` | Must be 0 for `passed`. For `failed`, nonzero or omitted. Omit it for `skipped` and `unknown`. |
| `--policy-report` | Saved `coverwhy-check --json` output. Also needs `--policy-exit` and `--policy-mode`. |
| `--policy-exit` | The actual exit code. If `coverwhy-check` crashed, give its code (2 or higher) without a report. |
| `--policy-mode` | `strict`, or `advisory` if you used `--advisory`. |
| `--junit` | JUnit XML file. Repeat it for up to 64 files, 64 MiB together. |
| `--shards-expected --shards-received` | Give both or neither. Without them, the shard state is `unknown`. |
| `--out` | A new file; an existing one is never overwritten. Without it, the evidence goes to stdout. |

For a skipped job, give `--native-status skipped` and no reports. Its coverage is then `missing`, never zero.

Input files must be ordinary local files. Links, `..` in a path, and names that look private (such as `.env` or
`secret`) are refused. Standard input is not read.

## Exit codes and the gate

| Exit code | Meaning |
|---|---|
| 0 | Success. This includes a duplicate, and a **failed CI run that was stored successfully**. |
| 1 | Only from `query run --require-gate`: the run's gate is not `passed`, or the run does not exist. |
| 2 | Unusable arguments, input, store or port. |
| 3 | At least one file conflicts with evidence already stored for that run. |

`ingest` records results; it does not judge them. To make a CI step fail, ask for the gate explicitly:

```bash
python -m coverwhy_service query run --db evidence.db \
  --project shop --repository org/web --run-id "$RUN_ID" --require-gate
```

The JSON output stays the same. If the gate is not `passed`, stderr gives the reason and the exit code is 1:

```text
Required gate is not passed: native_failed
```

- A native failure is always the reported reason, even if the policy failed too.
- A strict pass with `partial` shards is `policy_inconclusive`, so it exits 1. `unknown` shards do not change the gate.
- Failed or error records in the JUnit report beside `--native-status passed` give `tests_contradict_native`, never
  `passed`. Pass the real exit code of your tests.
- An otherwise passing strict gate with supplied incomplete JUnit or unresolved outcome records gives
  `tests_incomplete`, not a pass. The existing no-JUnit and unknown-shard behavior is unchanged; explicit zero
  declared records do not prove tests ran. Requiring a JUnit report or minimum executed records would be
  a separate opt-in policy. This private preview adds a gate reason, so older saved evidence may report a
  different gate when queried; evidence schema v1 is unchanged.
- A run whose other evidence was rejected as a conflict keeps its gate, but `--require-gate` exits 1 with
  `run_has_conflicts`. Its `conflicts` count is always shown.

Keep your normal CI gates. This one is only as true as the values given to `build`.

### Several files in one `ingest`

All files (up to 200) are read and checked first. If one is invalid, nothing is stored. After that, each file is its own
transaction, in the order given. A conflict does not undo or stop the other files, because one bad rerun should not hide
the evidence of unrelated runs.

If the store itself fails part way, ingestion stops with exit code 2. The JSON shows which files were stored, which one
failed, and how many were not attempted. Running the same command again is safe: stored files become `duplicate`.

```json
{"counts":{"conflict":0,"duplicate":0,"error":0,"not_attempted":0,"stored":1},"items":[{"digest":"…","gate":"passed","index":0,"result":"stored"}],"kind":"coverwhy-service-ingest","schema_version":1}
```

`index` is the position on the command line. Paths are never printed.

## Queries

The command line and HTTP accept the same filters. On the command line, write `run_id` as `--run-id` and add
`--db FILE`.

| Query | HTTP path | Required | Optional |
|---|---|---|---|
| `projects` | `/v1/projects` | | `limit`, `cursor` |
| `runs` | `/v1/runs` | `project` | `repository`, `branch`, `commit`, `run_id`, `gate`, `since`, `until`, `order`, `limit`, `cursor` |
| `run` | `/v1/run` | `project`, `repository`, `run_id` | |
| `history` | `/v1/history` | `project`, `repository`, `branch`, `scope` | `since`, `until`, `limit`, `cursor` |
| `conflicts` | `/v1/conflicts` | `project` | `limit`, `cursor` |
| `tests` | `/v1/tests` | `project`, `repository`, `branch` | `since`, `until`, `limit`, `cursor` |

- `since` is inclusive and `until` is exclusive. Both use `YYYY-MM-DDTHH:MM:SSZ`.
- `scope` is `total`, `flag:NAME` or `component:NAME`.
- `gate` is one of the [gate values](service-evidence-contract.md#gate).
- `order` is `desc` (default) or `asc`.
- `limit` is 1 to 200, default 50. To get the next page, repeat the query with `cursor` set to `next_cursor`. Only a
  null `next_cursor` marks the end.
- A run or project that does not exist gives an empty `items` list, not an error.

Every answer is one line of JSON with sorted keys:

```json
{"items":[],"kind":"coverwhy-service-runs","limits":["…"],"next_cursor":null,"schema_version":1}
```

`limits` states what the data does not prove. Item fields are described in [service storage](service-storage.md#queries).

## HTTP interface

```bash
curl "http://127.0.0.1:43127/v1/runs?project=shop&gate=native_failed&limit=20"
```

A 200 body has exactly the bytes that the same `query` command prints, including the final newline. You can ingest from
another process while the server runs; each request sees the current data.

`--port` defaults to 0, which selects an unused port. There is no option for the address. Ctrl+C or SIGTERM stops the
server, which first waits up to 5 seconds for running requests.

Only GET and HEAD are accepted, one request per connection. Errors have a fixed form:

```json
{"error":"unknown_parameter","kind":"coverwhy-service-error","schema_version":1}
```

| Status | `error` |
|---|---|
| 400 | `bad_request`, `unknown_parameter`, `repeated_parameter`, `missing_parameter`, `invalid_parameter`, `invalid_cursor` |
| 403 | `host_not_allowed`, `origin_not_allowed` |
| 404 | `not_found` |
| 405 | `method_not_allowed`, with an `Allow` header |
| 408 | `request_timeout`: the request took more than 5 seconds to arrive |
| 414, 431 | `request_line_too_long` (4 KiB), `headers_too_large` (16 KiB or 64 headers) |
| 500 | `internal_error`, `result_too_large` (16 MiB) |
| 503 | `store_unavailable`, `busy` (16 connections are already open) |

## Security boundary

What the server does:

- It listens on `127.0.0.1` only.
- It accepts only `127.0.0.1:PORT` and `localhost:PORT` as `Host`. This stops DNS rebinding, where a website points its
  own name at your machine.
- It refuses requests that a browser marks as coming from another origin, and it sends no CORS headers. A web page
  cannot read the data. This also blocks opening the URL from a link on another site.
- It has no operation that adds or changes evidence, and it opens the store read-only. One exception: if an earlier
  writer crashed, the first query lets SQLite undo the unfinished write.
- It writes no access log, because request addresses contain project and branch names.

What it does not do:

- **It does not identify callers.** The `Host` and `Origin` checks are for browsers. Any local program can send the
  headers it likes.
- It does not separate projects by permission. Anyone who can reach the port can read all of them.
- It does not encrypt traffic or the store file.
- It does not prove that evidence is genuine. See [who says what](service-evidence-contract.md#who-says-what).
- It does not stop a local program from occupying all 16 connections.

On a shared machine or a shared CI runner, do not use `serve`. Use `query`, which is protected by the store file's
permissions; `init` creates the file so that only its owner can read it (on POSIX systems).

Do not publish the port with a reverse proxy, SSH or container port forwarding, or a tunnel. A tunnel also removes the
protection of the loopback address, and the server cannot detect it.

### What a real deployment would need

None of this exists here. A service for other machines or several users would need at least:

- authentication of people and of CI jobs, with separate credentials for reading and for ingestion, expiry and revocation;
- authorization per project and repository, checked on every query, including `projects`, counts and cursors;
- proof of origin for evidence, for example a CI identity token that binds repository, commit and run ID;
- TLS, and a production HTTP server instead of Python's `http.server`;
- rate limits and quotas per client;
- an audit log that keeps private names out of ordinary logs;
- retention, deletion, backup and restore, and encryption at rest where required;
- a database and migration process for several server instances;
- monitoring, security updates, and an independent security review.

Adding a password to this server would cover only the first point, so it is deliberately not offered as an option.
