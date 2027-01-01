# Coverage policy: `coverwhy-check`

One offline command that checks whether saved coverage evidence satisfies an
explicit local coverage policy. It is not an overall merge-safety decision.
It runs no tests, needs no account and sends nothing anywhere.
Unreleased candidate-source functionality; none of the policy, branch/function gates, trust options or migration commands described here is part of the published v0.8.0 package. These local tools do not implement a hosted service or claim Codecov parity.

## Start

`coverwhy.json` at the repository root:

```json
{
  "schema_version": 1,
  "flags": {
    "unit": {"format": "go", "reports": ["unit.out"]},
    "integration": {"format": "go", "reports": ["it-*.out"], "expected_reports": 3,
                    "carryforward": true}
  },
  "components": {
    "api": {"paths": ["api/**"], "project": {"min": "80"}}
  },
  "ignore": ["**/*.pb.go"],
  "project": {"max_drop_pp": "0.5"},
  "patch": {"min": "90"},
  "indirect": {"max_lost_lines": 0}
}
```

At the baseline commit, collect all configured reports, save a snapshot and
keep it (a private CI artifact or cache). The example policy has gates that
need a diff and/or an earlier snapshot, so an initial capture can be
`inconclusive` even when its saved evidence is complete. Use advisory capture
and verify the snapshot's completeness separately before keeping it:

```bash
coverwhy-check --advisory --commit "$(git rev-parse HEAD)" --save-snapshot coverwhy-base.json
python -c 'import json,sys; sys.exit(0 if json.load(open("coverwhy-base.json", encoding="utf-8")).get("complete") is True else 1)'
```

This is a baseline capture, not a passing coverage gate. Use a new snapshot
filename per capture; existing files are not overwritten.

On the change:

```bash
coverwhy-check --baseline coverwhy-base.json \
  --expect-baseline-commit "$(git merge-base HEAD origin/main)" --git-base origin/main
```

`--git-base` diffs `HEAD` against its merge base with that local ref, so take the
snapshot at that commit. It needs `source_root` to be the Git root, and compares
committed code only: run it on a clean checkout. `--diff change.patch` accepts a saved Git diff instead.

The snapshot declares its source commit. With `--git-base`, an attached snapshot
must name the **actual resolved merge base**, and a supplied `--commit` must
match actual HEAD; a different or missing snapshot commit is rejected. When
using saved `--diff`, pass `--expect-baseline-commit` to bind the declared
baseline identity explicitly. A full 40/64-digit Git hash is required for these
commit declarations. For exact reuse of a previously saved snapshot, optionally
pass `--expect-baseline-sha256 HEX` with `--baseline`, using its lowercase
64-digit SHA-256 recorded independently at capture. A different byte encoding
or formatting produces a different digest even if the decoded counts agree.
A completed pinned check includes the matched digest as
`baseline_snapshot_sha256` in the ordinary JSON result (and an explicit
byte-identity message in text). This receipt can accompany an inconclusive or
failing policy check; the digest match alone does not establish valid or complete
coverage. Without this option, the field is absent and existing snapshot and
declared commit checks are unchanged.
The CLI does not authenticate the origin of reports.

The unpublished policy snapshot format is now **schema v2** (the configuration
and ordinary result JSON remain schema v1). Regenerate old preview v1 policy
snapshots with this candidate; do not relabel their version number. A snapshot
contains bounded, validated report/cell/flag evidence and a canonical digest of
measurement configuration: exact named flag format, report patterns and expected
inventory, declared and effective source root, ignores, path mapping and
separator mode. The effective root is config-relative when possible; an explicitly
selected cross-volume root uses a non-relocatable hashed absolute identity.
Path/pattern declarations are represented by hashes
rather than repeating raw host paths in the identity. Changing thresholds,
component selectors or future carry limits alone does not invalidate an earlier
measurement; changing the report inventory or root does. Reject contradictory
identities, malformed digests, duplicate cells and impossible carried metadata.
This schema is distinct from `coverwhy-history`'s independent SQLite and v1
trend export format; it does not migrate or replace those stores.

In normal gate mode, exit 0 means no configured gate failed or remained
unproven, and no evidence problem was found. Exit 1 means a gate failed or
could not be proven (or the evidence is incomplete). Exit 2 means the
configuration, input or output is unusable. A configuration with no
thresholds only checks the evidence. `--advisory` exits 0 for a completed
evaluation, including a failed/inconclusive verdict; unusable input or output
still exits 2. The JSON `verdict` and `exit_code` describe the non-advisory
policy decision even when the process is advisory.

### CI output

Run `coverwhy-check` as a standalone command in a local CI job. Omit
`--advisory` on the actual gate. Use `--json` for the versioned machine-readable
result (for example redirect it to a private artifact file). Plain text and
JSON neutralize CI runner command tokens; decoded JSON retains the original
values. The text is not a Markdown renderer: do not paste untrusted report
paths or raw JSON into a Markdown job summary without escaping. There is no
policy-specific `--markdown` option or composite Action integration here; the
existing CoverWhy coverage/JUnit Action and its job-summary outputs remain
separate.

## What is measured

| | Metric |
|---|---|
| Project, Go | statements, as `go tool cover` counts them |
| Project, coverage.py / LCOV / Cobertura / JaCoCo (including mapped groups) / gcov JSON v2 | lines |
| Patch, all formats | added lines that the report measures |
| Branches, functions | separate opt-in branch-outcome and function-entry gates, below |

Statements and lines are never added together. A total or component that mixes
Go with a line format has no aggregate numeric project counts or score; put
the thresholds on compatible flags. Incomplete or ambiguous evidence may
show available observed counts, but not a current percentage or proven gate.

A changed Go line is **partial** when some blocks on it ran and others did not,
and partial is not counted as covered. Added lines that a report does not
measure are listed as `unmeasured` and are not part of the percentage. An
unmeasured Go addition that cannot be conservatively identified as
declaration/comment/structural-only makes the patch gate inconclusive, not
passing; ambiguous declarations and continuations are not a complete Go AST
proof. For coverage.py JSON, the checker additionally withholds a patch
decision when a changed single-line simple Python statement has a local
compiler line start but occurs in neither the measured nor the explicitly
excluded lines of the current report. This is a conservative positive check
of selected statement forms, including annotated assignments with a value
(not annotation-only statements) and the physically separate sole `pass` body of a synchronous or async
function (not inline pass on a multiline signature), not a full Python
instrumentation oracle: it
does not infer coverage for multiline syntax, decorators or docstrings, and
does not prove report freshness or catch every missing statement. Explicit
native exclusions are retained for this current check and must agree across
coverage.py shards; comments in source alone do not establish a report
exclusion. Snapshot and report schemas are unchanged. Display percentages
are rounded down; gate thresholds use exact counts.

## When the answer is `inconclusive`

- a listed report or any configured glob match is missing, or the full report
  inventory does not match `expected_reports`
- a required shard contains no measured eligible source units after mapping
  and ignores, even when a sibling shard contributes full coverage; zero hits
  over measured lines or statements are valid measurements. The diagnostic
  distinguishes a wholly ignored shard from one with no measured exporter
  units, so check shard selection/ignore configuration or exporter scope
  respectively rather than changing coverage thresholds
- a report is empty, malformed, truncated, internally inconsistent, or the
  same physical report is reused (including across flags); identical duplicate
  shard content is suspect
- a report path cannot be mapped to a file in the source tree, or line/Go
  block byte coordinates exceed that source
- saved diff added or context lines (including deletion-only contexts) do not
  match the candidate source
- shards disagree about which lines or statement blocks exist or supply conflicting
  non-empty LCOV checksums or explicitly declared source versions (`VER`)
  for the same reported file, within one report, across shards or across flags.
  These opaque declarations are not checked against source bytes or Git; equal
  or missing version values do not authenticate coverage.
- a changed source file is in no report
- a file left an individual expected flag although it still exists, or its
  unchanged source now measures different lines; another flag's report does
  not prove that the missing flag was collected
- the diff and the baseline disagree, or the baseline is incomplete or was made
  with different report inventory, flags, source root, `ignore` or `path_fixes`

Report files must sit inside the config directory or the source root. A diff that
marks a measured source as deleted while it still exists is inconsistent.

A verdict of `fail` wins over `inconclusive`; the problems are still listed.

## Paths

Paths are matched relative to `source_root` (default: the config's directory).
A root selected by the config must resolve within the config directory (including
that directory itself); a config-controlled relative, absolute or symlink path
cannot authorize reading a sibling or external directory. If the caller really
needs a trusted separate checkout, select it explicitly with `--root DIR`.
The selected config must be a regular non-symlink file. Source reads, including
Go module metadata, stay within the selected source root and are size-bounded.
These checks do not isolate a malicious process controlling the runner or the
caller's explicitly selected directory.
Absolute paths below it are shortened, and Go import paths lose the module name
from the root `go.mod`. Anything else needs an explicit rule, first match wins:

```json
"path_fixes": [{"from": "/home/runner/work/app/app/", "to": ""}]
```

On Windows `\` always means `/` and the prefix comparison ignores case. Elsewhere,
such as checking Windows-made reports on Linux, set `normalize_separators: true`. In `ignore` and `paths`, `*`
and `?` stay within one directory and `**` crosses directories.

## Components with explicit flags and paths

Components use the combined evidence from every configured flag by default.
To restrict a component to both an exact set of named flags and matching source
paths, add an optional `flags` list. For example, inside `components`:

```json
"backend-unit": {
  "paths": ["api/**", "shared/backend/**"],
  "flags": ["unit", "integration"],
  "project": {"min": "80", "max_drop_pp": "0.5"},
  "patch": {"min": "90"}
}
```

The `flags` list must be nonempty, contain only distinct, already configured
flag names, and use exact names (no regex/glob matching of flag names). Path
patterns keep the existing glob semantics. The component includes matching
paths from the union of its selected flags' compatible current evidence. It
uses the same selected subset for snapshots/relative project comparison,
changed-line coverage and opt-in branch/function evidence. Excluded flags never
supply hits or denominators for this component. The component result JSON then
includes a sorted `selected_flags` list; the top-level `patch_files` still
describes total coverage, not the component-specific patch counts.

Go statement counts and source line counts are different units. A total or
component that combines them has no single project score, including no baseline
percentage for a relative project gate. Keep one `max_drop_pp` or `min` gate
per compatible flag or component instead; the mixed total remains unscored.

The selected reports still need valid current evidence. Missing/partial
selected report inventory, incompatible measured identities and historical
carryforward cannot be rescued by excluded reports. A changed executable source
path that matches the component is not treated as fully covered simply because
an unselected flag reports it. Other report paths or formats can identify source
languages, including an explicitly known extensionless source, without supplying
any selected coverage. If such a changed source path has no current selected
report, the component's patch gate remains inconclusive. Unmeasured lines retain
the existing per-format policy rules; a path pattern alone cannot establish
which files a test suite should measure. Use a complete baseline and configured
report inventory to detect dropped paths/sources. Missing or inconsistent
selected evidence within the component blocks its gates; unrelated problems
outside a component can still block the overall verdict. An excluded flag's
problem is not automatically a problem in the explicitly selected component,
but the total policy evaluation remains fail-closed. No automatic report
assignment, upload, additional numeric metric unit or hosted-status behavior
is introduced.

Changing component selectors does not change the snapshot's measurement
identity because the original flag inventories remain intact. Earlier complete
compatible snapshots may be reselected using the new component filters. The
existing limitations on baseline trust, scope evidence and unsupported metrics
still apply.

## Carryforward

A flag with `carryforward: true` and **no** report in this run may display
historical reference evidence from an eligible baseline. A partly uploaded
flag is not carried. Historical evidence is not current coverage:

- The output says `STALE`, with the prior source commit, recorded carry steps
  and changed-file count. JSON separates `historical_reference_only` from the
  current reports and scopes.
- Carried hits and counts do not contribute to current project or changed-line
  scores or gate passes. An absent flag remains incomplete; an incomplete
  snapshot is never eligible as a new complete baseline.
- `max_carried_runs` (default 5) bounds recorded carry history, not elapsed
  real-world time or independently verified CI executions.

A matching normalized source digest does not prove identical behavior:
a change elsewhere can move coverage in an untouched file, and historical
evidence cannot show it. Rerun the flag to establish current evidence.

## Unchanged lines

With `--baseline`, lines that did not change but lost or gained coverage are
listed. For changed files a diff is needed to follow lines that moved, and Go
lines of such files are compared without the comment and brace filtering.
`indirect.max_lost_lines` gates the losses. When that gate is configured,
a changed baseline source file requires a matching diff, and a missing
baseline source requires a corresponding deletion in the diff. Otherwise the
loss total is unavailable and the gate is inconclusive, even if no loss was
found in other, comparable files. A missing diff does not prevent comparing an
entirely unchanged set of files or running an aggregate-only project gate.

## Limits

- Snapshots and reports are trusted as saved. Their hashes and declared identity
  are checked for structural consistency, not signed or authenticated. A Git
  comparison binds the supplied commit label to the actual local merge base/HEAD,
  not a proof that the report was generated there. A caller-selected predecessor
  and run-count limit cannot establish chronological age or prevent deliberately
  replaying or rewriting a trusted snapshot. Keep CI's own artifact and freshness
  controls; this offline command has no trusted clock/remote state or producer attestation.
- Without `--diff` or `--git-base`, a new file that no report mentions goes unnoticed.
- Renames are followed only when the diff records them.
- By default, `coverwhy.json` comes from the change under review. Opt in to
  [policy trust](policy-trust.md): use `--policy-commit SHA` to read a reviewed
  committed policy, or `--expect-policy-sha256 HEX` to verify an expected
  digest; use `--expect-tested-commit SHA` to bind the clean tracked checkout.
  Supply these expectations from trusted CI metadata, not candidate-controlled
  files. In Git-bound trust mode, committed report, snapshot and diff inputs,
  including linked inputs that alias tracked files, are not accepted as fresh
  run evidence. These controls do not attest that a test actually ran or protect
  against a compromised runner or CI configuration. Binding failure is exit 2.
- Clover, OpenCover, Coverlet JSON and LLVM JSON are not inputs to
  `coverwhy-check`. Coverlet and LLVM can export Cobertura or LCOV.
- `jacoco-grouped` is a separate opt-in line, branch and method-entry flag format for native
  JaCoCo aggregate XML. Each sourcefile must have an explicit group hierarchy;
  group names are portable display labels, not paths. Map each full leaf
  group prefix to a disjoint repository-relative source directory ending in
  `/`, e.g. `{"from":"@group/one/one/@source/","to":"one/src/"}`.
  Group hierarchies keep equal package/file identities from separate modules
  distinct; no source root is inferred. Group, source and report counters
  must reconcile. Missing, partial or overlapping mappings cannot pass a
  gate. Optionally declare the exact current measured group inventory per
  grouped flag, e.g. `"expected_groups":["@group/one/one/@source/","@group/two/two/@source/"]`.
  Every declared group requires its explicit mapping and at least one
  retained, measured source file. Missing or unexpected measured groups
  make the flag inconclusive, even without a baseline. The declaration
  is bound to snapshot report identity. With no declaration, path fixes
  alone do not assert an expected report inventory. Ordinary `jacoco` still treats unresolved group identity as
  ambiguous. Optional branch and method-entry gates retain full group-qualified
  identities: nonzero group/report counters must reconcile with file/line or
  class/method records. Same-source partial branch aggregates remain unknown
  across reports; merge native JaCoCo execution data first to obtain a
  determinate union. No freshness claim follows from saved reports.
- `gcov-json` is an explicit opt-in line and function-entry flag format for GNU gcov
  intermediate JSON v2 (`gcov -j -t` or the single-member compressed report
  from `gcov -j`). It accepts only unique physical line identities; repeated
  physical lines from C++ instantiations are inconclusive, not collapsed.
  Count > 0 means an executed reported line even if native
  `unexecuted_block` is true. The opt-in function-entry metric counts
  positive native execution counts over an explicit function inventory;
  usable records require unique names, native line/column ranges, block
  counts, producer-version identity and measured line/function association.
  Use separate compatible GCC-version function scopes, not mixed
  native gcov and other producer function gates. C/C++ patch gates examine
  ordinary multiline declaration headers from native reported function starts;
  unsupported or ambiguous header attribution does not become a pass. This does not establish
  block coverage or completeness. Branch metrics
  remain unsupported: native v2 JSON with no `-b` can contain empty branch
  arrays even when the program has branches.
  Paths are resolved by the same explicit policy mapping as other line
  formats; producer working-directory metadata is not trusted as a path root.
  Like other saved reports, this does not prove freshness or completeness,
  or match native summaries that count multiple line instances.
  The separate `coverwhy-gcov` text and JSON v2 command remains advisory.
  Native test failures, cancellation and missing artifacts must still fail CI;
  local policy success is not overall merge safety.

## Branch and function gates

Opt in at the top level, on flags or on components. For example, the following
JSON object shows two optional metric keys (add the keys to a complete policy):

```json
{
  "branches": {"project": {"min": "80"}, "patch": {"min": "90"}},
  "functions": {"project": {"min": "85"}}
}
```

| Metric | Means | Read from |
|---|---|---|
| `branches` | Branch outcomes reported as taken / reported | LCOV, coverage.py JSON, Cobertura, JaCoCo (including explicitly mapped grouped reports) |
| `functions` | Functions reported as entered / reported (methods for JaCoCo) | LCOV, JaCoCo (including explicitly mapped grouped reports), gcov JSON v2 |

These are independent metrics, not counts of fully covered lines. Each producer
defines its own outcomes: GCC counts its emitted jumps, coverage.py counts
line-to-line arcs, JaCoCo counts bytecode targets. Do not compare or combine
different producers' branch outcomes or function identities. Gates that
select nonzero evidence from different known report-format families are
inconclusive (fully qualified grouped JaCoCo and flat JaCoCo share native
metric semantics). LCOV does not reveal its native producer; choose consistent
producer settings within each LCOV flag. Use separate compatible flag or
component metric gates rather than blending unlike native counts.

- A file without usable evidence makes any relevant metric gate inconclusive.
  Go profiles identify neither metric. Do not configure a metric directly on
  a flag whose report format cannot identify it. Proven zero applicable outcomes
  or functions yield `not_applicable`, not 0% or 100%.
- Branch and function gates use exact minimum thresholds; there is no
  `max_drop_pp` for them. Carried evidence supplies no current metrics.
- Patch gates require a diff and count outcomes whose conditions or declarations
  intersect added lines, not every outcome or function in a changed body.
  Python branch mapping expands supported condition headers (including multiline
  conditions); other languages use reported branch lines. Function header
  attribution may use a bounded source heuristic rather than a full language
  compiler/AST proof. A function without a usable declaration coordinate cannot
  satisfy a changed-function gate.
- LCOV/coverage.py branch identities and LCOV/JaCoCo/native gcov function identities can
  combine only for compatible reported universes. Cobertura and JaCoCo branch
  counts have per-line aggregates, not stable per-outcome identities. With two
  partial counts the union is unknown; a zero or full count on one side permits
  the union only when the relevant line universes and totals agree.
  A changed file with no usable report remains inconclusive. Do not hide
  meaningful uncovered source by changing `ignore` rules.
- A coverage.py report without branch collection or containing contradictory
  branch summaries (some `# pragma: no branch` exports), incomplete LCOV records,
  ambiguous function names, or missing source coordinates can withhold a gate.
  For LCOV, a source's zero-only branch section provides unavailable branch
  evidence even when another source in the same report contains branch records.
  Zero-only totals alone do not establish that instrumentation was enabled.
  An explicit, validated zero for native coverage.py JSON or JaCoCo can still
  produce `not_applicable` when the selected scope has no branch outcomes.
  Contradictory explicit LCOV source versions (`VER`) for the same source
  invalidate its evidence; different source files may have different versions.
  Equal or absent versions still do not authenticate test execution.

**Separate fully-covered changed-line preview:** The [full-line metric](fully-covered-changed-lines.md)
requires both ordinary line-hit and applicable branch evidence. An LCOV source
section with no branch records is unresolved for this metric even if it reports
`BRF:0` and `BRH:0`, including genuine branchless files. A selected affected
section withholds the full headline score and fails the explicit gate even at
a zero minimum; other branchful files do not prove its branchlessness. Its
ordinary line hits and misses remain available. A zero-only file outside the
selected patch scope does not poison eligible files. This is separate from
the `branches` and `functions` gates above; do not treat either as the
full-line metric.

## JaCoCo input

`"format": "jacoco"` reads measured lines and, when separately requested,
branch outcomes and methods. JaCoCo identifies files by package; map them to
the source tree with `path_fixes`, for example:

```json
{"path_fixes": [{"from": "com/", "to": "src/main/java/com/"}]}
```

Use one report per module with explicit source mappings. Grouped module reports
and classes without the debug/source evidence needed for a gate are refused or
inconclusive rather than silently treated as complete.

## Related

- [Protecting the policy from the change under review](policy-trust.md)
- [Dry-run configuration translation with `coverwhy-migrate`](codecov-migration.md): it
  reads only local configuration, preserves supported mappings, names
  unsupported/approximate settings and never asserts Codecov parity. Review
  every diagnostic before using the suggested configuration; it does not
  translate to branch/function gates. Use `--assert-no-partials` only if you
  independently establish the absence of branch data, not to force a passing
  migration (the translator does not verify that claim).
- [Local aggregate history](local-history.md), [local CI workflows](../examples/workflows/README.md)
  and [GNU gcov comparison](gcov-text-preview.md) are separate candidate-source tools.
