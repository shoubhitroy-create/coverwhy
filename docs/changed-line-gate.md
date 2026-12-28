# Gate changed-line coverage explicitly

CoverWhy already explains total line coverage and unchanged-code regressions using a pair of saved
coverage.py JSON reports and an explicit Git patch. The existing `--min-coverage` threshold measures
**all measured lines in the candidate report**, not the lines changed by the patch.

The separate, opt-in changed-line gate is useful when you want to require test coverage on your changes
even if your overall percentage remains high.

```sh
git diff --no-renames BASE_COMMIT HEAD_COMMIT > change.diff
coverwhy base.json head.json --diff change.diff --min-changed-coverage 80
```

Generate the two reports from the actual base and candidate revisions with the same source root and
measurement configuration. If paths differ, regenerate consistent reports and the patch; do not assume
two similarly named files are identical.

- `--min-changed-coverage` compares exact covered / (covered + missed) counts for changed measured
  executable lines against the required percentage (0–100). Excluded lines and source-verified
  non-code continuations are not part of the denominator.
- Exit **0** means the explicitly requested gate(s) passed or an explicitly allowed, proved not-applicable outcome was recorded. Exit **1** means a threshold was missed or
  cannot be verified. Exit **2** denotes invalid input, options, or incompatible reports.
- Unmapped changed lines, unavailable or ambiguous line identities, binary candidate patch entries,
  copy entries that omit the destination's contents, and no measured changed executable lines do not
  pass even a zero threshold. A zero denominator is not 100% coverage.
  An explicitly supplied `--source-root` must also contain readable changed source; otherwise the gate fails.
- Use `git diff --text` for text code reported as binary, and `git diff --no-renames` rather than
  copy-detection output when the whole introduced file must be considered. Deliberately irrelevant
  files can be excluded with the existing `--exclude` glob option; that narrows the claimed scope.
- With `--json`, the optional `changed_line_gate` object contains `status`, `complete` (whether the evidence is sufficient), exact `covered` and
  `measured` counts, the requested `threshold` string and `failures`. It is separate from the
  overall coverage and scope gates.
- The Python command above uses coverage.py JSON. Explicit LCOV and Cobertura line evidence is
  also supported as described below. Go statement coverprofiles and function coverage are not supported by this changed-line gate. Explicit branch-outcome and branch-complete line metrics have their own evidence policies; see [fully covered changed lines](fully-covered-changed-lines.md).
  A separate report timestamp,
  CI provenance, or stale-source verification is still required; a saved patch and report alone
  cannot identify arbitrary mismatched revisions.
- Existing `--min-coverage` and `--max-drop-pp` semantics are unchanged. You may use both overall
  and changed-line gates together; one succeeding does not waive the other.

For users moving from diff-cover: its `--fail-under` option is already a changed-line gate across
multiple coverage formats. CoverWhy's value here is combining a stricter changed-line gate with
base/head diagnostic evidence. It does not claim to replace diff-cover's entire coverage or quality
workflow.

## Explicit LCOV and Cobertura candidate-line evidence

Use the same saved-report pair and patch approach, but select the format explicitly:

```sh
coverwhy base.info head.info --format lcov --diff change.diff --source-root checkout \
  --head-report-root /ci/build/project --min-changed-coverage 80
coverwhy base.xml head.xml --format cobertura --diff change.diff --source-root checkout \
  --min-changed-coverage 80
```

Both reports contribute to existing overall totals. The changed-line evidence is **candidate only**;
unlike Python's source-aware before/after identity mapper, it does not classify existing-line changes
or infer executable scope from source. It explicitly compares candidate reported line hits with the
added/modified line numbers in the patch. A strict gate requires all changed lines to have explicit
measurements and supplied candidate source to verify their text/coordinates. Unmeasured comments or
blank lines are not inferred to be non-executable in these formats. Without source proof, advisory
evidence can be viewed but the threshold cannot pass.

`--head-report-root` is optional, removes that exact lexical prefix from candidate report paths
for changed-line matching only, and never guesses based on basename or suffix. Use
`--normalize-separators` where appropriate. Overall report pair scopes retain their existing semantics.
The initial explicit adapter rejects `--exclude` rather than silently ignoring it; provide a patch and
reports restricted to the intended scope. Source symlinks and stale source are not accepted.

JSON adds `changed_line_evidence` containing exact counts of covered, uncovered, unmeasured, unknown
and opaque files plus per-file evidence. For incomplete evidence, `coverage_percent` is null;
an explicitly labelled `observed_subset_coverage_percent` is not a gate score.
The `changed_line_gate` object has the same pass/fail and exact-count contract as Python mode.
Zero measurable changed lines, copy/binary patch evidence, missing source or ambiguous reports never
implicitly pass. The explicit `--allow-no-applicable` policy is limited to the conditions in [diff scope selection](diff-scope-selection.md); it is not a blanket skip. For candidate-only coverage.py JSON with source-proved plain non-code, see [candidate-only review](candidate-only-diff.md).
