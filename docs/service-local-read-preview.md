# Strictly read-only local service queries (source-only preview)

The existing local CoverWhy service can build evidence, ingest it, query it or
start a loopback HTTP view. For inspecting an already existing, user-selected
local evidence database without exposing any of those other operations, the
following source-only entry point provides strictly read-only queries:

```sh
python -m coverwhy_service_read run --db evidence.sqlite \
  --project calc --repository example/calc --run-id run-1
python -m coverwhy_service_read history --db evidence.sqlite \
  --project calc --repository example/calc --branch main --scope flag:integration
python -m coverwhy_service_read tests --db evidence.sqlite \
  --project calc --repository example/calc --branch main
```

The caller selects an existing current-format store, project and repository.
Run selection also requires the exact run ID. Series require the branch; history
additionally requires an explicit total, flag or component scope. The reader
does not choose a default project, discover databases, or infer ownership.

Each command returns the same existing service JSON query document, with its
original evidence states and limits. Series accept optional `--since` and
`--until` UTC time bounds, `--limit` (1–200; default 50) and the exact
`--cursor` returned by a previous matching page. No missing or carried
coverage is treated as zero; the original history delta withholding rules
remain unchanged. An absent run yields an empty items list, not a passing
run or a zero-coverage run. Exit 0 means the query completed, including
skipped/failed/incomplete stored evidence, **not** that a quality gate passed.
The returned gate remains the store's original advisory evidence result.
Exit 2 means the query/store could not be read.

This command does not import or start the HTTP service, modify data, migrate
schemas, create exports, or perform any external communication. It uses the
existing store Reader with `recover_journal=False`; its normal read-only
SQLite connection and query semantics are unchanged, but it never takes the
ordinary fallback recovery-write path. If the store needs standard recovery
after an interrupted writer, perform that established store maintenance
separately before retrying. Normal service users retain their existing
automatic recovery behavior.

This is not an authentication or access-control boundary. Use only your
authorized trusted local evidence database. Stored identities, test
execution and provenance are still caller assertions and query output may
contain private repository/run labels and digests. Inspect it locally.

The command is intentionally source-only: its current dependency closure
includes the source-only `coverwhy_service_store` and
`coverwhy_service_contract` modules (including existing writer/build APIs).
Promoting those into the reviewed package requires a separate deliberate
review. This preview adds no package dependencies, installs no executable
server, and makes no hosted service or production parity claim.
