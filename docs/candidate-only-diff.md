# Candidate-only changed coverage review

When a pull request needs review but no baseline coverage artifact exists, use
the explicit candidate-only command. It does not synthesize a baseline or
claim an overall coverage change.

```sh
coverwhy-diff head.info --format lcov --diff change.patch --source-root ./project --min-changed-coverage 90
```

Or capture a local Git patch explicitly:

```sh
coverwhy-diff head.info --format lcov --git-root ./project --git-mode merge-base --git-base main --git-head HEAD --source-root ./project --min-changed-coverage 90
```

Use coverage.py JSON (`coverage-py`), LCOV, Cobertura, JaCoCo or OpenClover
with the explicit `--format` selector. Use `--project-prefix` (including
empty) for JaCoCo and optional `--report-root` for exact lexical prefix
mapping. Python candidate-only review observes literal reported executable
line identities, not the paired Python diff's multiline mapping. Missing
or excluded changed text is not silently waived.

For complementary saved report shards:

```sh
coverwhy-diff unit.info integration.info --format lcov --diff change.patch --source-root ./project --same-revision-and-config --min-changed-coverage 90
```

Line OR supports 2–32 same-format coverage.py, LCOV or Cobertura shards
with the same measured/excluded/file identity universe. Explicit compatible
revision/configuration attestation is a caller assertion, not independent
proof of provenance. Optional `--report-root` is provided once per shard,
using the empty string for no prefix mapping. Where measured identities
disagree, a coverage score is not established and strict changed-line
gates fail even at zero. A missing record does not become a hit.
No aggregate branch or method totals are OR-merged. Exact native branch
identity OR requires the separate receipt described below.

For a single coverage.py JSON, LCOV, Cobertura, JaCoCo or Clover report, explicit
`--min-changed-branch-coverage` evaluates separate recorded branch outcomes.
It does not change the changed-line metric. Multi-shard branch gates are
available only with the exact identity receipt workflow below.
Use `--diff-include` / `--diff-exclude` for explicit changed-path selection.
Use `--json` for bounded machine-readable evidence or `--quiet` for
threshold failures/errors only. Default text gives affected line numbers.
Exit 1 indicates an explicitly requested threshold failed or lacked complete
evidence; exit 2 means the requested comparison could not be performed.
No threshold means advisory only. Optional `--allow-no-applicable` is the
same narrow immutable Git zero-addition policy, not a passing percentage.
The two-report `coverwhy` workflow is unchanged and remains the way to
explain why full coverage moved or existing mapped lines lost coverage.

## Branch identity OR with explicit SHA-bound receipts

Two to sixteen distinct native LCOV BRDA or coverage.py JSON arc reports
can combine only when their full file, line, branch identity universe and
producer metadata agree. Cobertura/JaCoCo/OpenClover aggregate branch
counts cannot be OR-merged. Supply one JSON receipt record per input in
input order, with exactly these fields:

```json
[
  {
    "report_sha256": "<actual SHA-256 of first report>",
    "source_revision": "<full 40- or 64-digit source commit hash>",
    "configuration_sha256": "<actual SHA-256 of common coverage configuration>",
    "producer": "coverage.py 7.18.1"
  },
  {
    "report_sha256": "<actual SHA-256 of second report>",
    "source_revision": "<same full source commit hash>",
    "configuration_sha256": "<same configuration SHA-256>",
    "producer": "coverage.py 7.18.1"
  }
]
```

Replace placeholders with actual lowercase hexadecimal hashes and producer
version. The command verifies each report's bytes, matching receipt fields,
distinct reports and complete identity compatibility; it cannot establish
that the asserted configuration and source were actually used by the
producer. Native Git mode also binds the asserted source revision to its
acquired immutable head. Saved patches do not verify revision provenance.
Mutable Git scopes are not allowed for branch OR. All report-root mappings
must be identical; separator normalization is not supported for branch OR.

```sh
coverwhy-diff unit.info integration.info --format lcov \
  --diff change.patch --source-root ./project --same-revision-and-config \
  --branch-shard-attestations attestations.json --min-changed-branch-coverage 90
```

Changed-path filters still apply before evaluation. Branch threshold and
line threshold remain separate. Missing candidate source, missing or
different report records, mismatched hash/revision/configuration/producer
or a different measured identity universe cannot produce a passing branch
gate. The branch receipt remains explicitly caller-attested, not
independently verified.
