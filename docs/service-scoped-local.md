# Exact-repository local query facade (experimental)

This is a source-only, operator-configured read interface, **not authentication
or a deployed multi-tenant service**. It has no server, credentials, capability
tokens, network endpoints, account registry, or access grants. The operator
must explicitly select one existing trusted local SQLite store and one exact
project/repository pair. Only the query name and filters should come from a
less-trusted caller. Do not give that caller access to arbitrary Python
execution, a shell, the database path, configuration, or the unrestricted local
service. Anyone who controls those can bypass this convenience boundary.

```sh
python -m coverwhy_service_scoped --db store.sqlite --allow-project demo --allow-repository org/app runs
python -m coverwhy_service_scoped --db store.sqlite --allow-project demo --allow-repository org/app run --run-id r1
python -m coverwhy_service_scoped --db store.sqlite --allow-project demo --allow-repository org/app history --branch main --scope total
python -m coverwhy_service_scoped --db store.sqlite --allow-project demo --allow-repository org/app tests --branch main
python -m coverwhy_service_scoped --db store.sqlite --allow-project demo --allow-repository org/app conflicts
```

For an operator-owned Python application:

```python
from coverwhy_service_scoped import LocalScope, ScopedLocalQueries

# Trusted configuration; never construct it from request inputs.
queries = ScopedLocalQueries("store.sqlite", LocalScope("demo", "org/app"))
document = queries.query("runs", {"limit": "20", "gate": "passed"})
```

The two labels follow the existing case-sensitive service identity syntax.
No scope is granted by default. Configuration is frozen for the constructed
facade, and passing a project or repository filter is allowed only if it is
exactly equal to the configured identity. An operator-configured but absent
repository has empty query results; the facade does not check whether the
operator is entitled to any configured label. There is no token to forge or
expire, no discovery or wildcard scope, and no global `projects` query.
Only the five named read operations are exposed. The CLI rejects repeated or
unknown arguments. Cross-scope requests, malformed filters and inappropriate
cursors fail with fixed non-echo errors (exit 2).

Runs, run detail, history and tests reuse the normal service reader's bound
project **and** repository predicates, so filtering, look-ahead, ordering and
related rows remain repository-local. Conflict rows are selected with both
predicates before pagination and retain the existing retained-evidence and
rejection-metadata verifier, including its page size and evidence byte budgets.
The scoped conflict cursor includes the exact permitted repository and differs
from the project-wide cursor. Other cursors retain the ordinary service's
binding to the exact query including repository. All cursor hashes are
position checks, not signatures: a recomputed position tag cannot authorize
other rows. No global data is fetched and then filtered as a policy mechanism.

The facade opens only a read-only SQLite connection. Unlike ordinary store
queries, it refuses to recover a hot rollback journal; the trusted operator
can recover the store explicitly using the normal documented workflow and
retry. It does not migrate, ingest, delete, export, or write any evidence.
Output uses the ordinary service JSON renderer and result shape; no custom
coverage or test decision is made. An absent run is returned in the ordinary
empty form. Global integrity verification is not performed: a damaged row
outside the selected scope is not audited by this query, and selected malformed
evidence fails closed.

This is a bounded local adapter for future UI experiments. It does not protect
against a malicious database owner, coherent tampering, secrets deliberately
included in allowed report labels, all possible timing/existence side channels,
file-system attacks, arbitrary caller code, or unauthorized access to the
normal service or database. Do not deploy it as an authentication or tenant
security boundary. Real shared deployment would need independently reviewed
authentication, authorization and grant lifecycle, network transport security,
per-request identity enforcement, isolation of storage and execution,
resource/rate limits and audit/operational controls.
