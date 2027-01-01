# Experimental native raw coverage facts (source-only)
`python -m coverwhy_raw_facts --report native.out --request trusted-request.json`
validates one pinned raw Go coverprofile or coverage.py JSON report, without
loading or interpreting any policy, Git baseline, diff, CI status, source code,
or producer metadata. It does not install a console script. Exit 0 returns
verified **reported facts**, exit 2 prints a bounded error and no verdict.
It is not an overall pass/fail gate and must not be represented as such.

A request is independently provided by the trusted caller (not constructed
from the untrusted result under review). It has exactly these fields:

```json
{
  "schema_version": 1,
  "format": "go",
  "sha256": "<exact lowercase SHA-256 of independently pinned native report>",
  "unit": "statements",
  "paths": {"example.invalid/replay/a.go": "go/a.go"},
  "files": {"go/a.go": {"covered": 2, "measured": 3}},
  "covered": 2,
  "measured": 3
}
```

For coverage.py JSON use format `coverage-py` and unit `lines` (executable
lines only). Counts are exact integers, never derived from rounded percentages.
Explicitly include zero-measured files if present, but the whole report must
contain positive measured evidence. Every raw reported file must have an
explicit one-to-one mapping and every mapped file a count pair. A complete
inventory means the inventory listed by the trusted caller, not the entire
source tree or all instrumentable code. The verifier rejects ambiguous case
aliases, traversal, absolute paths, reserved names, path prefixes colliding
as files and directories, and unrecognized format/unit. Portable ASCII path
syntax is intentionally narrow: non-ASCII, backslash and absolute aliases
require a later reviewed expansion. There is no path discovery or source
read/write. Pinned report bytes limited to 32 MiB, request file to 1 MiB,
inventory 10,000 files, total counts to signed 64-bit.

Implementation uses the existing policy cell parser and validates agreement
with the existing aggregate parser. This is a cross-check of representations
within CoverWhy, **not** an independently authored coverage parser. Native Go
counts are statement-weighted, duplicate same-block hits follow existing OR
semantics (contradictory weights fail). Python lines use existing coverage.py
summary and executable/missing/excluded semantics; uncertain summary-only
identities fail. Multiple reports, source coordinate validation, source
mapping by config, merge semantics, threshold replay, branch/function gates,
remote attestation and producer provenance are unsupported.

A cryptographic byte hash alone cannot establish freshness: the fixture Go
base and regenerated head-pass profiles are byte-identical despite a head
source edit. Both correctly yield the same reported facts. Return object
explicitly marks source_authenticated, producer_authenticated,
freshness_verified and policy_replayed false. A compromised producer or
independently expected scope can make false evidence; caller must obtain
provenance separately. Not a Codecov parity or public release claim.
