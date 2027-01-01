# A local sharded CI workflow (source-only preview)

One CI run can contain several jobs. Keep the expected job list independent
of the files that arrived. For a two-job Python example, let `alpha` and
`beta` each emit one coverage.py JSON report and one JUnit XML report.
Keep the native test exits separately: a coverage observation cannot turn
a failed test into a pass.

This guide uses **unreleased source previews** from the matching checkout.
No CI account, upload, hosted service, automatic discovery or verified
execution provenance is involved. The individual report contents and source
paths must be suitable for local review.

## 1. Gate the expected coverage shards

In the selected project root, place the two current native coverage
reports at `alpha.json` and `beta.json`, beside this explicit policy
(`coverwhy.json`):

```json
{
  "schema_version": 1,
  "flags": {
    "shards": {
      "format": "coverage-py",
      "reports": ["alpha.json", "beta.json"],
      "expected_reports": 2
    }
  },
  "ignore": ["ignored.py"],
  "project": {"min": "70"}
}
```

Run `python -m coverwhy_policy --config coverwhy.json --json` with the
reviewed source checkout importable. The policy is a coverage-only gate:
exit 1 for missing required evidence or a failed policy; exit 2 for
unusable input. Every selected report in this declared inventory must
contribute measured units after the configured path and ignore selection;
zero covered units can still be valid measurement. Retain the actual
report list and observed counts. Do not narrow the list or discard
zero-hit reports solely to obtain a favorable result.

An earlier complete capture can be saved with `--commit FULL_GIT_SHA
--save-snapshot base.json`. Retain the exact snapshot and its separately
recorded SHA-256 in the caller's own records. On the later run, select it
with `--baseline base.json --expect-baseline-commit FULL_GIT_SHA
--expect-baseline-sha256 SNAPSHOT_SHA256`. A digest and commit selected
by the caller identify retained evidence, not its producer. See
[coverage policy](coverage-policy.md) for complete snapshot and gate
semantics.

## 2. Inspect native per-job coverage observations

Independently retain each job's exact report SHA-256, selected normalized
source-path-to-byte-SHA-256 mapping and measurement-configuration digest
with the collection receipt. For the controlled example both jobs measure
the same `app.py` with the same measurement configuration. These inputs
are caller-supplied commitments; deriving them after an unknown report
arrives does not establish facts about its original execution.

The Python source interface (not a new CLI command) reads immutable report
bytes with those expected commitments. First confirm the caller's
expected inventory matches both mappings. For example:

```python
from pathlib import Path
from coverwhy_line_aggregate import aggregate_jobs

root = Path("selected-project").resolve()
expected_jobs = {"alpha", "beta"}
reports = {job: (root / (job + ".json")).read_bytes()
           for job in sorted(expected_jobs)}
# The caller loads previously retained required entries:
# manifest[job] = {
#     "format": "coverage-py",
#     "sha256": retained_report_digest,
#     "configuration": retained_configuration_digest,
#     "sources": {"app.py": retained_source_digest},
# }
if set(reports) != expected_jobs or set(manifest) != expected_jobs:
    raise ValueError("incomplete expected job inventory")
observation = aggregate_jobs(reports, manifest, root)
```

Here `manifest` is the retained caller-supplied mapping, not a built-in
manifest file format. If you prefer a source-checkout command and an explicit
JSON manifest file, use the [selected-job review example](../examples/selected-job-aggregate/README.md). Handle missing files or declined aggregation as
unavailable evidence. Do not reuse a prior shard or derive the
expected inventory from whatever files exist.

For same-format compatible shared source coordinates, two jobs each
covering 3 of 4 measured lines on `app.py` can form a 4/4 union,
not 6/8. Two complementary 1/2 branch reports can form 2/2 branches.
The native line, branch and function observations remain separate
metrics; unavailable metrics are not zeros. See
[line aggregate preview](line-aggregate-preview.md).

## 3. Review grouped JUnit observations over time

For ordered runs `01`, `02`, `03`, `04`, keep each expected shard's
JUnit report in its run directory. The fourth run below is missing beta.
Select every known report explicitly, including the incomplete run; do
not silently discard the gap.

```python
from pathlib import Path
from coverwhy_test_analytics import analyze_shards

root = Path("selected-project")
groups = [
    {"alpha": root / "01/alpha.xml", "beta": root / "01/beta.xml"},
    {"alpha": root / "02/alpha.xml", "beta": root / "02/beta.xml"},
    {"alpha": root / "03/alpha.xml", "beta": root / "03/beta.xml"},
    {"alpha": root / "04/alpha.xml"},
]
review = analyze_shards(groups, expected_shards=["alpha", "beta"],
                        same_scope=True)
```

Only assert the same scope if the intended project, runner, configuration
and disjoint test partitions are comparable. The grouped source
interface retains raw per-shard facts, orders caller-selected runs,
withholds longitudinal observations from incomplete groups and
reports missing partitions. Two tests with distinct exact identities
observed in the first three groups contribute three known samples each,
not four. A pass/failure/pass sequence is an alternation *candidate*;
it is not proof of test flakiness or an independent execution. The
ordinary single-report CLI and existing window comparison expect their
original schemas; do not assume they accept this grouped export.
See [local test analytics preview](local-test-analytics-preview.md).

## 4. Keep the decisions separate

A native coverage union and successful coverage gate can coincide with a
failed native test. Keep the native test exit, policy verdict, coverage
observation and JUnit advisory as distinct facts. A missing or ignored-only
required coverage report can make the policy inconclusive even when the
remaining percentage is high. A missing JUnit shard makes the run's
longitudinal evidence partial. Neither local adapter verifies actual
whole-project test completeness, remote job identity or an overall
merge decision.
