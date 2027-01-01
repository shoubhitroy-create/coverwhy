# Read a local PR's strict result and saved observations together

`python -m coverwhy_pr_local_summary` is a local developer review.
The private package candidate also exposes this offline preview as
`coverwhy-pr-local-summary`; it is not part of the published v0.8.0 wheel. Existing [`pr-check-preview`](pr-check-preview.md) deliberately
reports a short minimized strict check decision and aggregate gate counts;
[`pr-health`](pr-health.md) separately organizes advisory saved evidence. This
preview places the two kinds of information in one readable local Markdown
summary without promoting advisory observations into a required check.
Neither existing output, CI wrapper nor publisher is changed.

Start from **one completed strict** `coverwhy_policy` comparison with an
explicit selected tested head and baseline snapshot commit. Retain the actual
native test process exit and strict policy process exit (0 or 1), the original
policy JSON and its independently selected SHA-256. Optional saved
`coverwhy BASE HEAD --json` coverage comparison and
`python -m testhealth BASE HEAD --json` JUnit comparison may be selected
separately with their own SHA pins. For JUnit caller labels, use
`--base-revision` and `--head-revision` on the producer comparison. The
ordinary coverage comparison does not independently attest revisions.

```sh
python -m coverwhy_pr_local_summary \
  --base "$BASE_SHA" --head "$HEAD_SHA" \
  --native-exit "$ACTUAL_NATIVE_EXIT" --policy-exit "$STRICT_POLICY_EXIT" \
  --policy-report local-policy.json --policy-sha256 "$POLICY_PIN" \
  --coverage coverage-comparison.json --coverage-sha256 "$COVERAGE_PIN" \
  --tests test-comparison.json --tests-sha256 "$TESTS_PIN" \
  > local-review.md
```

For redirected Markdown, configure Python stdout as UTF-8. On PowerShell
set `$env:PYTHONIOENCODING = "utf-8"` before invoking the command; on
POSIX prefix it with `PYTHONIOENCODING=utf-8`. A legacy output code
page may not encode the Markdown arrows; an output error is not a
successful export.

The selected base/head must be full exact Git object labels and must match
the completed strict policy report's selected baseline commit and tested
head. This local formatter validates the same policy receipt/counts as the
existing preview; it is not a new policy evaluator or raw source/test
replay. It preserves the existing native-failure precedence, policy
failure/inconclusive outcome, no-applicable-gate failure and authoritative
strict exit status. A valid failed outcome still emits the Markdown and
returns failure; do not interpret a nonzero native exit as an empty summary.
A strict process execution error outside 0/1, single-report policy or
unusable policy receipt is outside this preview; use the underlying check
preview for its existing execution-error workflow.

## What the local view adds

- Strict check outcome with existing gate counts and native/policy exit codes.
- Up to 20 individual gate rows, prioritizing failed/inconclusive checks
  when the list is longer, retaining the exact original 1-based index,
  scope category/anonymized scope number, fixed gate/rule, numeric threshold,
  actual and status. Unsupported numeric representations remain in the
  original JSON; inconclusive or not-applicable actuals are not zero.
  Use the check index to find the full scope name and problem details in the
  same selected local policy JSON rather than copying private source names.
- Optional `--scope-evidence` adds exact covered/measured counts for the
  same bounded displayed determinate project, patch, branch and function
  checks, including passing checks and reconciled empty patch/metric rows.
  The baseline column, available for relative project gates, is only the
  recorded percentage display, not a reconstructed baseline count. Separate
  scope/metric denominators are never pooled; an empty denominator is not
  zero percent. Inconclusive and non-coverage checks remain in the gate
  table, and all omitted checks stay available in the original local JSON.
- Observed coverage before/after covered and measured counts, percentages
  (two-place floor display), and changes. This may reveal a higher headline
  percentage caused by fewer measured lines, not improved test execution.
  It is advisory and may have different scope from strict policy.
- JUnit before/after test/failure/skip counts and existing PR-health selected
  regression and uncertainty observations. Exact caller labels, if supplied,
  must agree with the selected pair or that comparison is withheld.

Optional missing or unsupported saved comparisons explicitly say so and
**do not change the strict result**. Likewise, a valid advisory report of a
regression does not override a native/strict exit. If you need that
regression to gate a run, configure and execute the intended real policy or
native checks separately. Saved coverage/test files are selected local
observations, not automatically proven to share a producer, revision or
instrumentation scope with each other or the policy. A pin selects exact
bytes, not authenticity. The formatter uses fixed labels, counts, numeric
values and curated reason codes, but even aggregates may be private. It
never writes a file itself, opens raw source, posts to a forge, executes
report text, or authorizes a merge/publisher. Review locally before sharing.

For deeper source/line or test navigation, open the original comparison JSON
or specialist local report, e.g. [changed-line review](diff-review-summary.md)
and [JUnit test diagnostics](test-analytics-dashboard-preview.md).
The actual native regression `test_pr_local_summary` reproduces three
ordinary toy Git revisions using coverage.py and pytest JUnit: native and
policy success, native success with a failing coverage gate, and native test
failure despite passing coverage policy. No hosted CI, credentials or
external source retrieval is required.

## Opt in to local changed-line navigation

Add `--patch-git-root /path/to/local/repo` to show saved strict policy line
locations against the **selected immutable base and head**. The summary
independently reacquires the local merge-base diff (the selected base must
be its actual merge base, as for ordinary strict `--git-base` policy). It
reconciles the total patch counts with saved per-file line states and
requires every listed coordinate to be an actual added line at the selected
head. It shows bounded file/line rows for reported uncovered, partial, and
unmeasured states separately. **Unmeasured is not automatically uncovered**
(e.g. a comment or explicitly excluded source). The current working tree
need not be at the selected head, so open that exact revision before using
its coordinates. Paths are local display text, escaped where necessary;
check the original local policy JSON for long paths or omitted rows.

No source snippet is emitted. The opt-in list rechecks immutable Git
coordinates, not the native coverage producer or whether its observations
are complete. An inconclusive patch can still contain reported observations;
this does not certify a complete list of issues. If local Git, aggregate
counts or recorded locations cannot be reconciled, the location section says
unavailable and the authoritative strict result stays the same. The default
summary remains path-minimized and unchanged. This local navigation is not
an annotation publisher or source-overlay dashboard.

## Reproduce the whole local workflow

The [local PR review example](../examples/local-pr-review/README.md) creates
its own tiny Git project, runs genuine native coverage.py/Pytest reports,
saves a baseline, and reproduces a healthy check, a coverage-gate failure
with passing tests, and a native test failure with passing coverage gates.
It keeps exact command arrays, exit statuses, evidence selections, original
strict plans and local Markdown (including changed-line navigation) in one
new directory. No CI service or external project is needed.
