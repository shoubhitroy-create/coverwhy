# Synthetic capability-scoped loopback HTTP (experimental)

**Isolated local prototype only.** This source-only command binds IPv4
`127.0.0.1` and has no public-bind option, TLS, login, SSO, remote endpoints,
production authentication, tenant authorization service, or credentials
integration. Never expose or proxy it to another machine, and never configure
a real credential or use a real user's sensitive data for these experiments.
The ordinary unscoped loopback service remains unchanged and must NOT run
alongside this prototype against a store that needs scope isolation.

An operator with control of the local file and store creates opaque,
synthetic random capabilities using a cryptographically secure generator
(e.g. Python's `secrets.token_urlsafe(32)`). A capability is the canonical
unpadded base64url representation of exactly 32 random bytes. The operator
computes its SHA-256 digest over the exact ASCII token bytes in a trusted,
private local process. Keep tokens in that process/client's memory only for
the isolated trial; never put them in URLs, command arguments, logs, report
data, client persistent storage, the config or receipts. There is no token
generation/reveal HTTP endpoint.

The operator-selected local config contains **digests only** and exact
case-sensitive repository identities:

```json
{
  "schema_version": 1,
  "grants": [
    {
      "sha256": "<64 lowercase hexadecimal digest characters>",
      "project": "demo",
      "repository": "org/app",
      "expires_at": null
    }
  ]
}
```

The placeholder above is intentionally not a valid digest. Each grant has
one exact project/repository pair; expiry is either null or a strict
`YYYY-MM-DDTHH:MM:SSZ` UTC timestamp. The config is loaded once before
listening, at most 16 KiB and 32 grants, with duplicate grant digests, duplicate
JSON keys, unknown fields, invalid labels and digest formats rejected.
An empty grants array grants nobody anything. The operator must restart
to change or revoke grants. Expiry is checked at request authorization
against the system UTC clock, not continuously while a response streams.
The prototype relies on the operator choosing high-entropy unique random
capabilities and protecting the local config and client process.

```sh
python -m coverwhy_service_scoped_http --db store.sqlite --config hashed-grants.json
```

Only an announcement with the loopback address and port is printed. No DB
is opened at startup or on unauthorized requests. For a synthetically
configured capability, a controlled local test client sends one header
`Authorization: Bearer <opaque-capability>` to the exact literal host
`127.0.0.1:<announced-port>`. The token is not a query parameter and
server handling never logs request fields. The prototype compares the
SHA-256 digest with **every** configured digest using `hmac.compare_digest`
before deciding whether a grant matches. Missing, duplicate, malformed,
unknown or expired credentials get the same 401 error body and generic
Bearer challenge; this is not a claim about constant execution time for
the entire HTTP server. No token is echoed.

Only GET/HEAD on five exact paths are accepted:

- `/v1/runs`
- `/v1/run?run_id=r1`
- `/v1/history?branch=main&scope=total`
- `/v1/tests?branch=main`
- `/v1/conflicts`

Queries use the existing scoped local adapter and ordinary result renderer.
Project/repository are fixed by the matching grant; explicit differing filters
are refused before any DB read. Global projects/discovery, writes, static
dashboard or browser routes, alternate database inputs, arbitrary SQL,
and cross-scope cursor use are not exposed. The same scoped CLI query has the
same JSON body bytes (HEAD has the corresponding length but no body).
The existing scoped adapter's refusal to replay a hot journal and its
verification/error behavior remain.

The server requires one literal IPv4 loopback Host with correct port,
rejects mismatched/duplicate Origin (including null), and rejects cross-origin
fetch-site values. It sends no CORS permission and refuses OPTIONS or other
mutation methods. Authorized URL parameters are bounded by the existing
request-line/head/header/field limits; duplicate decoded parameters, request
body or transfer encoding are refused. Known configured capabilities
embedded in decoded query fields or returned report labels cause refusal,
including an accidental token belonging to a different grant; this extra
check is bounded by the configured grant count and existing result limits.
It is not general secret detection and does not replace keeping secrets out
of evidence. The existing loopback server's 16 worker slots, 4096-byte request
line, 16 KiB head, 64 headers, read/write deadlines, result byte caps, store
pagination limits and no-access-log behavior are reused. No-store/security
headers are emitted; no bearer is printed in errors or announcements.

Validated authorized scoped HTTP queries also have a 15-second cooperative
monotonic work budget, separate from the socket head/read/write deadlines.
The read adapter reduces normal SQLite lock waiting to the remaining budget
and uses a VM progress callback to interrupt SQLite work at the deadline.
The handler refuses late successful reads or rendering with the fixed HTTP
503 `query_timeout` response, never a partial result. Unauthenticated and
out-of-scope requests still follow existing rejection semantics. This is not
hard process preemption: a filesystem open, a single SQLite operation or
Python callback may finish late before the budget is observed; shutdown,
worker and byte limits remain separate controls. The ordinary scoped CLI,
trusted direct API without a caller deadline and unscoped service retain
existing behavior. The budget is not production availability or auth.

Tests use only freshly generated synthetic tokens held in memory and generated
local SQLite fixtures. No external requests, real account credentials, browser
storage, automatic dashboard integration, or network deployment are part of
this prototype. Local plaintext transport, same-machine processes and proxies
can expose a bearer, and a local machine owner can read or modify the store,
config or code. This does not protect against arbitrary local code, malicious
database/config owners, coherent tampering, all timing/traffic side channels,
or abusive local resource exhaustion. For any actual shared service, use a
reviewed authentication/authorization design, protected credentials and
transport, identity/grant lifecycle, storage/process isolation, rate and
resource limits, and deployment/security review. Do not treat this preview
as an approved production or multi-tenant boundary.

An opt-in [local registry rotation/revocation prototype](service-capability-registry.md)
is available separately with `--registry`; the static `--config` workflow above
still loads once and requires restart for changes.
