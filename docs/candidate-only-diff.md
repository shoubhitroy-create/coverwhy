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
line identities, not the paired Python diff's multiline mapping. A single
Python report can identify plain comment/blank additions outside logical
statements if the supplied whole-file source parses, compiles without being
executed, and has matching Git hunk coordinates. They appear separately as
`non_code`, never in the coverage denominator. Strings, continuations,
encoding cookies, excluded lines and other unmeasured text remain unresolved.
A measured line contradicting this source proof is rejected. No source proof
is claimed for a shard union; parsing is conservatively bounded.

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
narrow immutable Git zero-addition policy, not a passing percentage. In the
single-report Python candidate workflow, source-proved plain non-code additions
also qualify **only** when the exact protected source bytes match a regular
blob in the acquired immutable Git head, every selected addition is proved
non-code, and no unresolved or opaque evidence remains. Without explicit
opt-in, a comment-only patch still cannot satisfy a numeric gate.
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

## Future-only preview: multiple report files from one analysis

The candidate command can write several explicitly selected new local files
from the same checked evidence and original analyzer exit status:

```sh
coverwhy-diff head.info --format lcov --diff change.patch --source-root ./project \
  --min-changed-coverage 90 \
  --json-file review.json --markdown-file review.md \
  --html-file review.html --annotations-file warnings.txt
```

Existing files, symlink aliases, unsafe or unavailable parents and
inappropriate filename extensions are not overwritten. Annotation output
requires explicit candidate source and verified patch line identities; the
local text file contains fixed workflow-command messages, not raw source,
checker messages or secrets. Nothing is automatically posted or uploaded.
HTML is an inert, escaped, CSP-locked view. Invalid destinations or evidence
are preflighted before publishing any report. Publication is atomic and
exclusive **per file**, not a group transaction; a late concurrent collision
may leave earlier complete new outputs, and is reported as exit 2 without
deleting existing files to simulate rollback. The analyzer's gate result
remains 0/1 when all requested outputs succeed. Explicit `--json` and
`--quiet` select stdout behavior independently. Native Git outputs must
be outside the selected Git worktree.

An optional explicit local JSON policy file may contain only schema version
1 and these exact threshold/filter values:

```json
{
  "schema": 1,
  "min_changed_coverage": "90",
  "min_changed_branch_coverage": "80",
  "diff_include": ["src/*"],
  "diff_exclude": ["src/generated/*"]
}
```

Pass `--config-file policy.json`. Thresholds are exact decimal strings,
not binary floating point, and filters are bounded canonical glob arrays.
All keys and types are validated even if overridden. A CLI threshold or
filter option overrides its corresponding policy value; any CLI occurrence
of an include/exclude option replaces that complete list. Omit unwanted
policy values; input reports, source paths, Git refs, output locations,
revision/producer attestations, no-applicable waivers and executable options
cannot be set by this file. There is no implicit policy discovery. JSON
result carries the policy SHA-256, effective options and overridden keys.
A config does not prove report provenance or permit unverified metrics.
The established paired command can also use `--quiet` / `-q`; requested
HTML and all threshold exits/diagnostics still apply.

## Fully covered changed-line gate in the same command (preview)

For one native coverage report, use a separate metric requiring each measured
changed line to be hit and every recorded branch outcome on branchful lines
to be covered:

```sh
coverwhy-diff head.xml --format cobertura --diff change.patch \
  --source-root ./project --min-fully-covered-changed-lines 80 \
  --json-file review.json --markdown-file review.md --html-file review.html
```

Use `--fully-covered-changed-lines` for an advisory result, or specify the
exact decimal minimum directly (which implies review). The existing
`--min-changed-coverage` and `--min-changed-branch-coverage` select **different**
metrics; any requested failing threshold returns exit 1. For example, two
hit lines where one has partially covered recorded branches may have 100%
ordinary changed-line coverage but only 50% fully covered changed lines.
Incomplete or missing branch evidence is never treated as branchless.
The new gate does not permit a no-applicable waiver or any multi-report
union. It supports the existing saved/native Git and explicit path-filter
selection, subject to the same incomplete-scope checks. Native JaCoCo
still requires its explicit project prefix. Source proof is required for
a passing gate.

The JSON keeps `fully_covered_line_evidence` and
`fully_covered_line_gate` separately from the existing ordinary line and
branch-outcome evidence. Markdown and HTML show this metric and its gate,
and all requested output files preserve the original analyzer exit status.
Fully covered-line annotations and ordinary-line local source highlighting
are not supported by this route: they would otherwise conflate separate
metrics. Existing output file preflight/no-overwrite rules remain in effect. The optional
explicit JSON policy accepts `"min_fully_covered_changed_lines": "80"`
under schema 1; explicit CLI overrides this threshold. The existing
standalone `python -m coverwhy_full_branch_lines` remains available with
its original arguments and result shape.

## Optional offline source highlighting

Use the opt-in source inspector only for a local immutable Git review:

    coverwhy-diff head.info --format lcov --git-root ./project --git-mode committed \
      --git-base BASE --git-head HEAD --source-root ./project \
      --min-changed-coverage 90 --html-file ./review.html --html-source-highlighting

Choose an output path outside the selected Git worktree. A new output is
never overwritten. This option is deliberately unavailable for saved
patches, mutable Git scopes, configuration policies and the standalone
saved-report writer. Without the flag, the existing static no-script HTML
is unchanged.

The generated HTML contains the selected changed-line locations and
classification, unchanged hunk-context coordinates, file paths and
full-file SHA-256 values, **not source code**. The explicit source root is
read using the protected local reader and each selected text file must
match its literal patch coordinates and exact regular blob at the
immutable Git head. Missing, linked, private, stale, unsafe or oversized
source refuses the optional output. Opaque changes are identified as
omitted. A maximum of 32 files, 1,000 displayed rows, 512 KiB per file and
4 MiB of selected source applies; the option does not expand the coverage
scope, change the threshold decision or claim report provenance.

Open the HTML locally. For each file you wish to inspect, choose its exact
local source with the browser's file picker; no automatic source reads
occur. The bundled, CSP-hash-restricted script accepts only bounded strict
UTF-8 bytes with the matching SHA-256, renders them as text (not markup),
and refuses a mismatched file or an unavailable verification facility.
The colors have accompanying text labels; unchanged context is not claimed
covered. The report never writes selected source back or sends network
requests. Clear the display when finished.

Source can contain secrets, even if Git tracks it. The viewer deliberately
shows code you personally choose and that matches the previously verified
whole file; do not save, copy or share the populated page or its screenshot.
The generated HTML still contains file fingerprints and project metadata,
so treat that artifact as potentially sensitive. The browser must support
WebCrypto in its local-file context; unsupported browsers fail closed.

## Optional interactive terminal source context (preview)

For a local ordinary changed-line review, `--show-uncovered-source` displays
verified uncovered lines and nearby (up to two lines away) literal hunk
context. Use an interactive terminal:

    coverwhy-diff head.info --format lcov --git-root ./project --git-mode committed \
      --git-base BASE --git-head HEAD --source-root ./project \
      --min-changed-coverage 90 --show-uncovered-source

This is a deliberate source disclosure to your own terminal. Source may
contain secrets; do not share or record the displayed output. The option
requires an interactive terminal, verified immutable Git scope and the
explicit protected candidate source root. Redirected stdout, saved patches,
mutable scopes, JSON/quiet stdout and separate fully covered-line or Java
module metric routes are rejected. Source text is never included in saved
JSON, Markdown, HTML, annotations or other report outputs. The terminal
display is capped at 120 rows and 240 printable characters per row, with
omission and truncation indicators; no control characters or code are
executed. It does not change evidence scope, coverage or gate decisions.

## Explicit JaCoCo multi-module line union (preview)

For multiple JaCoCo XML files from explicitly mapped modules or compatible
same-module shards, use the same candidate command:

```sh
coverwhy-diff core-unit.xml core-integration.xml plugin-unit.xml --format jacoco \
  --jacoco-module-receipts receipts.json --attest-module-receipts \
  --diff change.patch --source-root ./project --min-changed-coverage 75 \
  --json-file review.json --markdown-file review.md --html-file review.html
```

Each ordered receipt must have exactly the original five fields
`report_sha256`, `project_prefix`, `source_revision`,
`configuration_sha256`, `producer`. Use exact file-byte SHA-256 values,
canonical repository-relative prefixes (empty for Git-relative paths), a
common full source revision and producer identity, and compatible
configuration/scope for shards of the same module. Explicit attestation
does not authenticate the producer, actual revision or configuration.
A saved patch is not revision provenance. With native Git use
`--git-root DIR --git-mode committed --git-base REF --git-head REF` or
`--git-mode merge-base` instead of `--diff`; both refs are mandatory and
receipts must match the resolved immutable candidate commit.

Only 2–16 saved native JaCoCo reports are accepted. Same-module hits are
ORed only over identical measured line and instruction-total identities
with matching receipts. Different prefixes remain separate source
identities even with identical class names; overlapping mapped paths
are rejected. Aggregate branch/instruction identity OR, mutable native
scope, global report-root/project-prefix overrides, separator normalization,
generic shard attestation and no-applicable/branch/fully-covered metric
waivers are not supported by this route. Missing module evidence cannot
pass a changed-line threshold at zero. Explicit path selection, quiet,
typed threshold/filter config, safe JSON/Markdown/HTML and verified ordinary
line annotations remain available under existing restrictions. Interactive
local source highlighting is not supported for this multi-module route.

The JSON records exact module receipt digests, prefixes, configuration,
source revision and producer, no independently verified provenance and
`branch_counts: null` inside the changed-line evidence. Markdown/HTML
explicitly label the separate module union and its recorded gate.
The original standalone `python -m coverwhy_java_module_lines` route
retains its original arguments and result shape.

## Separate LCOV or Cobertura modules in a monorepo

A module's measurement universe may legitimately differ from its neighbors.
Do not bypass the same-scope shard OR guard. Instead provide 2–16 reports
of the same explicit format, one report per non-overlapping repository
module prefix, each with an ordered receipt:

```json
[
  {
    "report_sha256": "<actual report SHA-256>",
    "module_prefix": "frontend",
    "report_root": "frontend",
    "source_revision": "<common full Git commit SHA>",
    "configuration_sha256": "<actual module coverage configuration SHA-256>",
    "producer": "c8 10.1.3"
  },
  {
    "report_sha256": "<actual report SHA-256>",
    "module_prefix": "backend",
    "report_root": "backend",
    "source_revision": "<same full Git commit SHA>",
    "configuration_sha256": "<actual module coverage configuration SHA-256>",
    "producer": "coverage.py 7.18.1"
  }
]
```

```sh
coverwhy-diff frontend.info backend.info --format lcov \
  --line-module-receipts receipts.json --attest-module-receipts \
  --diff change.patch --source-root . --min-changed-coverage 90
```

The exact report root is stripped, then the declared repository module prefix
is prepended. Use an empty root if the original report paths are already
module-relative. No basename guesses or path suffix matching. The same
revision is required for all modules; producer and configuration may differ
across modules. Native immutable Git scope binds the claimed revision to the
selected commit. Saved patches do not authenticate provenance. Configuration
and module ownership remain caller attestations, not independent evidence.

Each physical changed measured source line is counted once. Nested, repeated,
case-insensitive or Unicode-normalization aliases of module prefixes and
colliding normalized file identities are rejected. Incomplete reports or a
changed path not represented by any supplied module fail closed, even at a zero
threshold. Source must match literal Git hunks. No partial branch or instruction
OR or cross-producer coverage equivalence is inferred; this route is line-only
and cannot combine same-module shards. Ordinary same-scope shard OR is unchanged.

## Explicit measured-subset threshold (optional)

For teams migrating an existing measured-line-only patch floor, a **separate**
single-report gate can compare only the executable changed lines actually recorded
in a valid candidate report:

```sh
coverwhy-diff head.json --format coverage-py --git-root . --git-mode committed \
  --git-base main --git-head HEAD --source-root . \
  --diff-include 'src/**/*.py' --min-observed-changed-coverage 90
```

The terminal, saved JSON, Markdown and HTML record the observed floor as a
distinct verdict with exact covered/measured counts, a count of unmeasured
changes, and whether full changed-line evidence was complete. A partial
measurement can pass this explicit observed-only floor; it **does not** pass
the ordinary strict gate or establish all changed code is covered. Unmeasured
lines are not inferred to be non-executable. Matching source text does not prove
report provenance. Keep the default `--min-changed-coverage` for complete-evidence
CI; supplying both thresholds requires both to pass.

Missing exact report paths, ambiguous or incomplete producer evidence, opaque
patches, non-verified candidate source, omitted untracked paths, zero measured
denominators, and any file with unmeasured changes and no measured changed line
fail even at a zero observed floor. The opt-in is limited to one report (no
shard/module receipt merge) and is not available from the typed policy file.
A warning remains visible on stderr when full changed evidence is incomplete,
including in quiet mode.
