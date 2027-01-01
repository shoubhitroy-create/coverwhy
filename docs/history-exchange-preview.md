# Portable aggregate history exchange (source preview)

This experimental, separate source module helps contributors reconcile selected
**aggregate local history exports** without sharing SQLite databases, raw
coverage files, CI logs, source code, test identities or credentials. It does
not add a hosted service, authentication, live collaboration, remote storage,
coverage OR merging, automatic CI discovery, or any deployment. Keep using
native CI quality gates.

Use from the matching candidate source checkout (not a claim that an existing
published wheel contains this preview):

    python -m coverwhy_history_exchange --project demo --branch main \
      --scope unit-linux contributor-a.json contributor-b.json > exchange.json

Each input is an explicit local JSON file from the existing
[local history command](local-history.md):

- v1 unflagged trend, from coverwhy-history trend;
- v2 named flag trend, with an explicit matching --flag;
- coverwhy-history audit-trend inventory export, including explicitly
  expected runs that were missing or had identity mismatches.

For a named flag, select just that one series:

    python -m coverwhy_history_exchange --project demo --branch main \
      --scope unit-linux --flag integration a-integration.json b-integration.json

The required project/branch/scope labels and optional flag must match every
supplied observation. A trend with no rows cannot independently establish
its series; it adds an explicit limited-export observation, not new runs.
Use consistent opaque, non-identifying labels from the start. Named flags
remain separate. This tool does not silently mix series or infer a project
from a filename, URL, repository or revision. Source paths, input filenames,
raw report data, arbitrary input advisory text and contributor names are not
included in the merged output. Inspect the selected input and output before
sharing: labels, commit hashes, dates and aggregate metrics can still be
sensitive. No data is uploaded. The program reads explicit bounded local files
only and writes deterministic JSON to stdout (redirect to a new file yourself).
Linked or otherwise unsafe local inputs are refused by the existing safe
evidence-file reader.

## Evidence and reconciliation

The module independently validates fixed history schemas, metadata and exact
aggregate count invariants using the existing history observation decoder.
Observed coverage display values must agree with exact counts. It rejects
duplicate JSON keys, malformed/unsupported schemas, inconsistent inventories,
wrong series or flag, invalid identities and conflicting scope. It disregards
input-derived deltas and arbitrary advisory text and computes its own limited
adjacent aggregate deltas; it does not execute input data.

The output schema is coverwhy-history-exchange-v1, with:

- series (project, branch, scope, flag or null);
- distinct_exports count of distinct normalized evidence exports, **not**
  distinct contributors, installations or actual CI runs;
- limited_exports and inventory_truncated_or_inconclusive to disclose
  truncated/empty/discrepant/over-limit inventory sources;
- runs sorted by asserted time then run ID, each with explicit state, reason,
  selected aggregate observation (when safe), evidence_sha256, sorted claims,
  and advisory deltas;
- fixed limitations.

A claim records the supplied metadata kind (observation, missing, mismatch,
or unlisted), commit, timestamp, canonical observation digest when available,
and the number of distinct normalized exports with that same claim. A digest
is an equality token over validated aggregate metadata, not a signature,
attestation, authenticated contributor or proof the original report was
complete. The same normalized file repeated or reordered does not inflate
the timeline or alter its deterministic bytes. Input budgets still count
all supplied files and data before deduplication.

States:

- observed: exactly one compatible, complete attested aggregate observation
  (at least one family observed, no incomplete family). A matching actual
  observation may resolve an explicitly missing or unlisted claim from
  another export; that claim and reason remain visible. A recorded failed
  CI state is still preserved and must not be mistaken for a passing gate.
- missing: an explicitly expected run has no recorded observation, or a run
  was recorded with no reports. This is never zero coverage.
- inconclusive: a run ID has conflicting commit/time metadata, divergent
  aggregate observations, an explicit inventory identity mismatch, incomplete
  or unattested evidence, or only unlisted metadata without metrics. No
  conflicting aggregate is selected, summed, averaged or OR-merged. Digests
  and asserted identities of alternatives remain visible; inspect original
  exports privately for details. Actual incomplete/unattested observations
  are retained as such, not upgraded to a passing gate.

Only adjacent *known* observed rows with uniquely ordered time, same explicit
series, complete attestations and compatible family/format can yield deltas.
Explicit gaps, inconclusive rows, tied timestamps and conflicts suppress
comparisons. If one run has conflicting possible timestamps, all order-based
comparisons in the timeline are withheld. A truncated/incomplete inventory
is disclosed; the tool cannot infer an omitted run unknown to every export.

## Optional independent metric-family exchange (v2)

The default `coverwhy-history-exchange-v1` output intentionally suppresses
both coverage and test deltas when either adjacent row is inconclusive.
This can lose a useful local-trend result when an otherwise uniquely
identified, complete-attested run has a complete JUnit report but incomplete
coverage, or complete coverage but incomplete test evidence.

To retain the independently observed family, use the explicit new option:

    python -m coverwhy_history_exchange --family-deltas --project demo --branch main \
      --scope unit-linux contributor-a.json contributor-b.json > family-exchange.json

This produces `coverwhy-history-exchange-v2` with the same run and claim
shapes. Each selected row still retains its original overall
`observed`, `missing`, or `inconclusive` state. For example, an incomplete
coverage report does not become a clean aggregate merely because its JUnit
test counts are comparable. A delta is evaluated separately for each family
only when both adjacent rows have uniquely selected actual observations,
complete attestations, and unique chronological order. It uses the same
`coverwhy-history trend` count calculation, requires compatible coverage
formats, and preserves explicit missing/incomplete metric evidence.
Unattested runs, missing rows, conflicting identities or observations, and
ambiguous timestamps still block deltas rather than inventing continuity.
Neither output provides authenticated contributor identity, source-level
coverage merging or a CI success verdict.

The new schema is a source-preview CLI result. The default v1 bytes and
existing v1 consumer contract are unchanged; use the default output for
the current team-dashboard preview, which accepts v1 only. Do not submit
the v2 output to a consumer until it explicitly supports that schema.
Input formats remain the same v1/v2 local history trends and audit-trends;
neither exchange output is an appendable input history database.

## Bounded preview

Maximum 16 explicit exports, 8 MiB each, 16 MiB total; dense JSON structure
budget 500,000 comma/object/array markers per export; at most 4,000 parsed
claim occurrences and 1,000 distinct merged run IDs. These are conservative
limits for this preview only, not new limits on the local history database
or existing history commands. If any limit is exceeded the exchange refuses
the result, not silently discards runs or publishes a partial timeline.
Split by time window or flag and retry. Output is bounded by the existing
shared 16 MiB evidence-output boundary.

Exit 0 means a deterministic JSON exchange result, including explicit gaps
or conflicts. Exit 2 means invalid, unsafe, incompatible or over-limit
input, or output failure. No exit code certifies CI success, report
provenance, independent contributors or source-level correctness. This
module never changes the existing history database or existing history
CLI commands; keep raw inputs privately under your own retention policy.
