# Local line-only aggregation and reported-outcome classification (preview)

This separate experimental source module reads explicitly declared, saved
current native reports. It exposes a reusable aggregation primitive for a future
validated ingestion layer. It is **not** a policy gate, hosted service, upload,
PR status integration, source-provenance check, or Codecov runtime comparison.
Existing commands and their coverage units, thresholds, status semantics and
snapshot schemas are unchanged. The currently published package does not contain
this source preview.

Use a dedicated local measurement-only policy configuration:

```json
{
  "schema_version": 1,
  "flags": {
    "python": {"format": "coverage-py", "reports": ["coverage.json"]},
    "web": {"format": "lcov", "reports": ["web.info"]},
    "java": {"format": "jacoco", "reports": ["jacoco.xml"]},
    "go": {"format": "go", "reports": ["go.out"]}
  }
}
```

Run from the matching source checkout:

    python -m coverwhy_line_aggregate --config measurements.json

The existing strict policy normalization and report parsers validate report
inventory, source-root and path mapping, measured coordinates, contradictory
records and compatible same-format identities. Report paths must be explicit
(no glob discovery), current and local; use existing `source_root`, `path_fixes`,
`ignore`, `normalize_separators` options when appropriate. Gates, components and
carryforward cannot be silently ignored in a measurement-only config: rejected.

## Two different metrics

1. **Native line subset.** Count one line per normalized file/positive measured
   line identity, using the native executed-line flag. Union complementary hits
   from compatible same-format reports on that same source path once; never
   sum duplicate denominators. Distinct normalized file paths from supported
   line formats (coverage.py JSON, LCOV, Cobertura and JaCoCo) can be summed as
   line units. Different line formats on the same path are kept separate:
   identical-looking line positions alone do not establish cross-producer
   instrumentation equivalence. Withhold a combined ratio if included line
   report inventory or source identity evidence is incomplete/conflicting.
   `by_format` shows native per-format partitions that may overlap and must
   not themselves be blindly summed. Go `go test -coverprofile` **statements**
   are separate; no conversion from statement weights to a line denominator.
   If mixed, `all_selected_flags_are_line_formats:false`, with `excluded_statement_flags`.
   The line-native aggregate is a **subset of explicitly declared measured files**,
   not a claim about every source file or unmeasured language.
2. **Reported-outcome experimental score.** Exact validated LCOV BRDA or
   coverage.py branch arcs provide a reported outcome identity on a measured
   line. Native missed line = miss; native executed line with at least one
   exact recorded missed outcome anchored to that same line = partial; native
   executed line with no reported missed outcome in the validated exact census
   = hit *within the emitted report universe*. A hit is not an AST proof of
   full semantic coverage. If a precise census is unavailable/incompatible or
   contradicts native line evidence, executed lines are unknown, and no
   experimental score is emitted for that incomplete file/subset. JaCoCo and
   Cobertura expose aggregate branch counts, not exact outcome identities; the
   preview deliberately refuses to infer partials or fully hit branch lines
   from those counts, even if the native line coverage itself is valid.
   Exact score = `hit / (hit + partial + miss)` only when no unknown or
   incomplete line/branch evidence remains; percentage display floors to two
   decimals. Per-file `partial_lines` refers to the actual measured source-line
   numbers with recorded missed outcomes. Unknown is never zero or full hit.
   Producer outcome definitions (Python source arcs vs Node V8 coverage ranges,
   for instance) differ: this is a declared local classification, not proof of
   equivalence to how Codecov parses or classifies the same reports.

Result JSON `coverwhy-line-aggregate-preview-v1` contains `inventory_status`
(completeness of declared native flag inputs, **not** a gate), `by_format`,
`line_subset` with `native`, `experimental`, included flags, excluded native
statement flags and per-file observations. Experimental ratios and line-native
ratios have independent status. A cross-format overlap can leave validated
input inventory complete while the combined line score is inconclusive. Partial
scope counts may be displayed, but no combined percentage is returned on
incomplete line evidence. Diagnostics use fixed issue categories and counts;
normalized source-relative path labels may still be sensitive. No raw report or
source contents, collection timestamps, tokens or file system credentials in
output. Exit 0 means the local JSON observation was produced, even when
inconclusive; 2 invalid, inaccessible or over-limit input/output. No exit code
certifies CI or merge safety.

## Ingestion boundary (source interface)

`aggregate_verified_reports(reports_by_flag, formats, source_root,
expected_counts=..., inventory_complete=True, ...)` consumes immutable verified
report bytes grouped by exact flag/logical report ID, after a separate ingress
validator has checked the explicit identity, manifest inventory, sizes and SHA
commitments. It refuses incomplete inventory or inconsistent declared counts;
it does not authenticate identity or verify repository ownership, source revision,
producer provenance or caller-supplied evidence. The ingress receipt and its
exact identity/digest stay with the caller. The caller must select/authorize
and bind the actual checked-out `source_root` and path normalization configuration
to the manifest's project/repository/branch/commit/run/scope; a source tree's
presence alone is not a cryptographic attestation.

For the separate source-only `coverwhy_ingest` adapter, pass only a complete
`IngestResult`:

```python
result = validate_manifest(manifest_bytes, selected_report_root)
if not result.complete:
    raise ValueError("incomplete declared report inventory")
expected = {name: group["expected_reports"]
            for name, group in result.receipt["manifest"]["flags"].items()}
aggregate = aggregate_verified_reports(
    result.reports_by_flag, result.formats, trusted_source_root,
    expected_counts=expected, inventory_complete=result.complete,
)
```

Retain the validator's `inventory_sha256` and explicit run identity outside the
aggregate as the caller's matching receipt; they are not inferred from report
content. The preview has narrower resource limits than the ingress validator;
a complete receipt can still be refused by this aggregate parser, for example
when its report inventory exceeds the preview bounds or contains invalid native
report geometry. Treat receipt completeness and aggregate completeness as
independent requirements. Do not silently truncate or reinterpret a refusal.

The adapter does not reopen manifest-supplied paths. A short-lived private temp
directory with generated names adapts those exact immutable bytes to the
existing strict collector, checks the collector's accepted size/digest against
those bytes, then deletes the temporary materialization. No durable spool,
service, authentication protocol, external uploads, persistent raw report files
or database; no duplicate receipt validation. Invalid or incomplete ingress
must stay incomplete and not be passed through as a successful aggregate.

Preview-only resource boundaries: max 16 flags, 64 explicit reports, 128 KiB
config, 32 MiB total reported bytes, 4,096 source lookups and 64 MiB cumulative
source bytes, 500,000 collected line/statement and branch identity records,
shared bounded 16 MiB output. These limits are checked before/while collecting
where applicable and on the collected records; they are not a memory sandbox
or protection against a process controlling local input while it is read. No
new limits on existing CoverWhy commands.

### Selected job inventory (Python API, experimental)

Use `aggregate_jobs(reports, manifest, source_root)` for a local selection
of one native report per job. This is separate from the already-validated
receipt adapter above. Both arguments are mappings keyed by the same distinct
explicit job names:

```python
from coverwhy_line_aggregate import aggregate_jobs

# report_bytes and independently recorded configuration/source digests are
# supplied by the caller for these selected jobs.
result = aggregate_jobs(
    {"linux-unit": report_bytes},
    {"linux-unit": {
        "format": "coverage-py",
        "sha256": expected_report_sha256,
        "configuration": expected_configuration_sha256,
        "sources": {"src/math.py": expected_raw_source_sha256},
    }},
    source_root,
)
```

The configuration digest identifies the chosen producer and measurement
settings. It is an opaque caller assertion; the preview does not reconstruct
or attest them. Source digests are over exact raw bytes, unlike the policy's
newline-normalized snapshot hashes. The observed normalized path inventory must
match the selected job manifest. Mismatched job names, missing jobs, reused byte-identical
reports (including legitimately identical exports), report identities, or
overlap with differing format/configuration require correction or review
before this API returns an aggregation. No source provenance or run
completeness is inferred. Matching caller-supplied references do not prove
that no other job should have run.

The returned `coverage` retains existing native line and Go statement
partitions; `metrics` is a map by native report format with distinct branches
and function-entry ratios, or null if unsupported, absent or inconclusive;
`overlap` lists normalized source paths in multiple compatible jobs.
The preview has no quality gate or hosted status. Any ordinary missing or
mismatching inventory input raises a preview or parser error rather than a
partial job aggregation. The existing function identity budget is included in
the same collected-cell limit.

For a direct source-checkout command that reads an explicit JSON job inventory
and displays native units, metric observations and missing-job errors, see
[the selected-job review example](../examples/selected-job-aggregate/README.md).
