# Explicit changed-path selection (standalone integration capability)

This module does not add an installed CLI flag yet. It is a reusable change-scope selector
for Python, LCOV, Cobertura and other adapters that consume validated Git patch entries.

`select_patch(patch_text, include=(...), exclude=(...), normalize_separators=False)`
parses and validates the **entire patch**, then applies the requested filters. Even excluded
paths must be canonical repository-relative paths; path normalization collisions and
malformed patches are rejected rather than hidden by a filter.

- Include patterns select the initial candidate set. Exclude patterns then remove matches.
- The comparison path is the candidate destination for additions, modifications, renames
  and copies, and the old path for deletions.
- Both pattern lists use case-sensitive whole-path `fnmatch` matching, as in CoverWhy's
  existing in-memory exclusion behavior. `*` also matches directory separators;
  `*.py` matches nested and root Python filenames, whereas `a.py` matches only that exact
  repository-relative path. There is no implicit basename or absolute path fallback.
- Paths are canonical POSIX relative paths. Explicit separator normalization accepts
  backslashes only if it introduces no ambiguous aliases. Pattern paths are always POSIX.
  Patterns cannot be empty, absolute, traversal paths or bare strings standing in for lists.
- No filesystem globbing or expansion, directory reads, source reads, shell execution,
  implicit case folding, or guessing based on suffixes.
- Selection bounds: 32 MiB patch, 20,000 entries, 4,096 UTF-8 bytes per path,
  64 patterns per list and 256 UTF-8 bytes per pattern. Beyond a bound, fail closed.

`selection.as_dict()` publishes separate counts for unfiltered, selected, excluded-by-include
and excluded-by-exclude scope. Each includes entry count, candidate added lines, opaque
candidate entries (binary or copy), deleted entries, and non-opaque candidate entries without
additions. The four buckets explain how the gate's scope narrowed. A local paths list is optional.
Selected entries retain their patch hunk information and order.

Adapters need to consume `selection.entries` before computing per-file measurements or verifying
source. `attach_scope_evidence(selection, report)` only checks that the resulting file evidence
matches the selected paths and adds scope metadata; it does **not** erase missing/uncertain
results, infer coverage for excluded lines or promote a previously inconclusive report.
A filtered gate assesses only the explicitly chosen scope, not the original patch or whole project.

## Optional no-applicable policy

Default behavior remains fail closed: no measured changed lines is not a coverage score or a pass.
This helper supports a much narrower explicitly requested `not_applicable` outcome via
`verified_no_applicable`. It requires both:

1. An actual immutable committed/merge-base `GitPatch` returned directly by local
   `acquire_git_diff`, with exact full commit endpoints, matching SHA-256 and a reconstructed
   matching selection; no omitted mutable worktree state or opaque candidate entries.
   An actual empty immutable patch or selected deletion-only scope can qualify.
   The single-report Python candidate adapter can also qualify plain non-code
   additions backed by protected source reads and exact regular head Git blobs.
   A patch whose entries were all removed by filters cannot.
2. A validated live **candidate line adapter** result for that exact selected patch,
   with status `no_measured_changed_lines`, zero covered/uncovered/unmeasured/unknown/opaque
   counts, zero report notes and incomplete records, null percentage, and exact selected
   per-file zero-line observations. For Python non-code additions, the exact
   selected line coordinates must all be independently classified as plain
   comment/blank text by whole-file syntax and tokenizer evidence, not merely
   absent from a report. Missing or inconsistent report evidence cannot waive a gate.

The helper deliberately refuses arbitrary saved patch artifacts, mutable modes, caller-provided
serialized receipts, comments or other added text whose executable status is not authoritatively
known, absent/unmeasured/opaque evidence, and branch-specific evidence not using this line-adapter
contract. Inputs are internal objects produced directly by the acquisition and adapter, not
cryptographic third-party attestations. Callers must not deserialize a claim into a trusted
object or let the waiver skip unrelated overall coverage or report-integrity gates.
A `not_applicable` decision is an explicit no-score outcome in the chosen scope, never 100%,
never a claim of report-to-Git revision provenance. The single-report candidate-only Python
non-code policy does not extend to paired Python diffs, merged shards or branch gates.

## CLI

```sh
coverwhy base.info head.info --format lcov --diff change.patch \
  --source-root ./project --diff-include 'src/*' \
  --diff-exclude 'src/generated/*' --min-changed-coverage 90
```

The repeatable `--diff-include` and `--diff-exclude` flags select only the
changed-line / changed-branch patch scope. Whole-report percentage and
coverage-drop gates still use the original whole-report evidence. The new
flags cannot be combined with the legacy Python `--exclude` option. No
filter implies all patch entries. The JSON `diff_scope` receipt records
selected, excluded and full patch counts. Selection applies consistently to
Python changed lines, LCOV and Cobertura line/branch outcomes, and
JaCoCo/OpenClover line/branch outcomes.

An explicit `--allow-no-applicable` flag permits a zero-score N/A outcome
only with a native immutable Git patch (`committed` or `merge-base`), an
explicit LCOV/Cobertura/JaCoCo/OpenClover line format and
`--min-changed-coverage`. Only selected scopes with no candidate additions
or opaque entries, valid complete zero-line inventory, and no report
warnings are eligible for those generic line formats. A nonempty patch
filtered entirely away is ineligible. Missing evidence, binary candidate
changes, mutable scopes and manually saved patches do not qualify. Only
single-report candidate `coverwhy-diff --format coverage-py`
additionally permits plain Python comment/blank additions, provided each
matches a protected, whole-file syntax-validated source read and the exact
regular Git head blob. Arbitrary unmeasured text, encoding cookies, literal
contents, continuation context, explicit report exclusions and path aliases
are not waived. Paired Python and branch gates retain their existing
behavior. Other gates still run. N/A remains `not_applicable`, not pass
or a percentage.
