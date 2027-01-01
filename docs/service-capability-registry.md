# Operator-only local capability rotation and revocation (experimental)

This **opt-in synthetic loopback prototype** extends the existing local
capability HTTP reader. Static `--config` mode is unchanged, including its
restart requirement. Dynamic `--registry` mode permits the trusted local
operator to rotate or revoke synthetic capabilities without restarting the
listener. No real credentials, public bind, remote registry write endpoint,
production authentication, multi-tenant authorization or dashboard automation
is provided. Keep the unrestricted normal HTTP service off the same store.

## Operator workflow

Use an existing operator-owned hashed v1 grants config (see
[service-scoped-http.md](service-scoped-http.md)), never a plaintext token.
Each active grant still has a SHA-256 digest, one exact project/repository
and an optional expiration. The following are source-only local commands:

```sh
python -m coverwhy_service_registry init --registry registry.json --config initial-hashed-grants.json
python -m coverwhy_service_registry status --registry registry.json
python -m coverwhy_service_scoped_http --db store.sqlite --registry registry.json
```

Use `status` or the last successful update receipt to obtain the exact
generation and raw registry file SHA-256 (the digest of the registry file,
not an individual capability digest). Prepare a **new hashed v1 config**
containing the desired active grants. To revoke an active capability remove
its digest from the candidate; to rotate replace the old digest with a new
independently random capability digest and the intended exact scope.
An empty candidate grants nobody. Submit the candidate with the previous
receipt pins (placeholders below):

```sh
python -m coverwhy_service_registry update --registry registry.json --config next-hashed-grants.json --expect-generation N --expect-sha256 REGISTRY_FILE_SHA256
```

The operator command returns generation, raw registry SHA-256, active and
revoked counts only, never capability bytes. The registry v2 file contains
bounded hashed active grants, generation and sorted revoked digest tombstones.
It is not a token storage or discovery API. `init` creates a new file and
refuses overwrite. `update` requires the correct prior generation and raw SHA,
increments generation once, refuses a previously revoked digest, persists
all removed digest tombstones and refuses retained digest scope changes or
expiry extensions. Shortening an expiry is permitted. To extend authorization
or move a repository, revoke the old capability and issue a fresh random one.
The operator explicitly controls the new scope for each new digest.

The v2 registry is bounded to 64 KiB, 32 active grants, 512 tombstones and a
finite generation counter. Updates beyond a cap fail without publication.
**A failed or interrupted update is not a successful revocation.** If an
urgent revocation cannot complete, stop the listener; inspect `status` before
retrying. When the bounded registry is exhausted, use a new registry with
entirely fresh synthetic capabilities and stop the old listener first. Do not
discard old tombstones or reuse previous digests.

## Local publication and authorization semantics

Cooperating updater processes use an exclusive sibling writer-lock file.
The current registry is checked against both expected pins, new registry
contents and transition are validated, owned sibling stage file is synced,
the exact prior file is rechecked, and a same-directory atomic replacement
publishes the complete new registry. On POSIX the directory is synced.
A failure before replacement leaves the old registry unchanged; readers
either see a complete snapshot or deny. A late filesystem error after
replacement can leave a complete new registry but an unsuccessful receipt:
inspect status rather than guessing. Init publishes a new path with an
exclusive hardlink before removing its own staging alias; filesystems must
support the operations. Cooperative lock/staging cleanup is restricted
to files created by the current updater. After a killed updater, stale lock/
stage files may remain; do not automatically delete them or proceed around
a lock. Inspect and ensure no updater is active before cleaning them.
This is a trusted local, caller-controlled directory; protection against
noncooperating writers, adversarial path replacement or all power-loss cases
is not claimed. Native Windows/macOS filesystem semantics are unverified.

Dynamic HTTP mode reads the bounded, stable unlinked local registry on
**each request before authorization**, under a process-local lock. No cached
grant list is permitted as fallback when registry read/validation fails.
Invalid, missing, changing, linked, stale-generation or widened registries
deny with the fixed unauthorized response before database access. The
in-memory high-water snapshot refuses older generations, same-generation
different bytes, removal of previously recorded tombstones, removed active
digests without tombstones, and retained scope or expiry widening. A
successful normal update preserves tombstones across restart. **The
high-water mark itself is in memory only.** If someone bypasses the operator
and replaces the registry with an older valid file while the server is down,
an unpinned restarted server cannot independently prove rollback. The operator
can require the exact last trusted update receipt generation and raw SHA-256
on startup (both options together, registry mode only):

```sh
python -m coverwhy_service_scoped_http --db store.sqlite --registry registry.json --expect-generation N --expect-sha256 REGISTRY_FILE_SHA256
```

The listener compares the first validated registry snapshot with both pins
before binding; a mismatch, missing file or incomplete pair refuses startup.
This binds the operator's trusted pin to the actual initial registry read,
rather than relying on a separate status check. The pin is for startup only;
valid subsequent rotation/revocation transitions remain live. Retain the latest
trusted successful receipt independently of the registry file and use it on
every restart; a pin obtained from the already-rolled-back file cannot prove
freshness. Unpinned legacy mode remains available, and static config does not
accept these options. This is not tamper-proof durable monotonic state.

An authorized request captures the current registry generation and SHA.
Immediately before success response it rereads the registry and refuses if
its generation/bytes changed, disappeared or became invalid; expiry and
capability are rechecked also. This includes a change during database query
or response construction even if the particular grant survived. Retry using
the current valid capability. New requests after a successful atomic update
cannot use the preceding generation. There is an unavoidable short interval
between final recheck and sending the response; a previously authorized
request already past that check may finish. Delivered data cannot be
retroactively revoked. No claim of instant cancellation of in-flight network
writes or distributed revocation.

Configured active and retired synthetic capability bytes are refused if
embedded in query fields or returned report labels. The registry stores only
hashes; no bearer in CLI args, output, logs or receipts. This is not general
secret-redaction or a security boundary for arbitrary local code. Existing
loopback Host/Origin, request/response limits, read-only repository scope,
cursor binding and no-CORS protections remain unchanged. Static `--config`
continues to be loaded once and **does not** gain live rotation guarantees.
No production or remote use is approved by this prototype.
