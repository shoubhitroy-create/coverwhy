# Explicit JaCoCo module line union (preview)

Use separate module reports when two Java modules share a package or source
basename. Native JaCoCo XML names a package and sourcefile, not the repository
source root. This command requires an explicit canonical repository-relative
`project_prefix` per report, including an empty string if the package path is
already relative to the repository root. Grouped or unresolved module
identities remain unsupported rather than guessed.

From the source checkout or using an installed preview:

```bash
python -m coverwhy_java_module_lines \
  examples/jacoco-module-lines/one/true.xml \
  examples/jacoco-module-lines/one/false.xml \
  examples/jacoco-module-lines/two/true.xml \
  --receipts examples/jacoco-module-lines/receipts.json --attest-receipts \
  --diff examples/jacoco-module-lines/patch.diff \
  --source-root examples/jacoco-module-lines --min-changed-coverage 75
```

The example uses genuine native JaCoCo reports and produces three covered
changed lines out of four, exactly matching native JaCoCo execution-data
combination for the first module. Distinct mapped roots preserve both
`shared/A.java` identities. The explicit receipt array contains exactly
one record per input report, in input order: `report_sha256`,
`project_prefix`, `source_revision` (full 40/64-hex commit ID),
`configuration_sha256`, and `producer`. The configuration digest must
represent the same compiler, instrumentation and test coverage configuration
for all shards of the same module. The caller attests these values;
CoverWhy verifies report byte digests, not the truth of those assertions.

Disjoint explicit module file identities can be combined. Repeated reports
for one exact prefix must agree on producer, source revision, configuration,
full measured source-file and line identity universe, and per-line recorded
instruction totals. File and report line/instruction summaries must be
present and reconcile. Overlapping canonical module identities, duplicate
report bytes, incomplete summaries, changed scope, grouped modules and
ambiguous mappings are rejected. Missing candidate source or uncovered
scope cannot pass even a threshold of zero.

Optional immutable local Git acquisition uses
`--git-root DIR --git-mode committed --git-base REF --git-head REF` or
`merge-base` instead of `--diff`; the resolved candidate commit must
match every receipt's source revision. Use a real candidate source root and
optional `--diff-include`/`--diff-exclude` patterns. Candidate hunk matching
does not independently establish coverage report provenance.

This is a JaCoCo **line** projection: a physical line is covered if any
instruction on that line was covered in a compatible shard. No instruction
identity OR, native instruction percentage, branch outcome OR, or Clover
all-statements-per-line OR is inferred. Branch results are null even when
the native reports contain branch counts. Use the separate single-report
branch evidence route for branch thresholds. This command does not execute
tests or alter repository state.
