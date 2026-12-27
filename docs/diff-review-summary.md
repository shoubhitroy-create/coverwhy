# Read changed-line coverage as a review, not a merge verdict

This preview accepts a saved JSON changed-line report and produces a compact Markdown review using:

```sh
python -m coverwhy_diff_review_summary review.json
```

The renderer does not run a test, read source paths from the report, invoke Git, or replace a coverage gate. It parses only the explicitly selected local report. The JSON remains the full evidence; use it for all per-file records and source warnings. Output lines and files are deliberately bounded. Path controls and Markdown delimiters are escaped rather than turned into links or executable workflow commands.

## Two-report Python example

From the preview checkout root, the controlled example is reproducible without an existing repository or a test runner:

```sh
python -m coverwhy examples/diff-review-summary/base.json examples/diff-review-summary/head.json --diff examples/diff-review-summary/changes.patch --json > review.json
python -m coverwhy_diff_review_summary review.json
```

The supplied fixture is synthetic and designed to isolate three effects: a patch addition is uncovered, a mapped unchanged line lost coverage and another mapped line left measurement. The actual CLI result is:

- Overall: 3/4 measured executable lines covered before, 2/4 after.
- Changed additions: line 3 uncovered (0/1 changed lines measured and covered).
- Existing mapped coverage loss: head line 2, separate from changed lines.
- Existing mapped coverage gain: head line 4.
- Head line 5 no longer measured; do not classify it as a failed test or a coverage loss.

This is the additional information a two-report review provides beyond a candidate-only patch percentage. It does not identify what individual test caused a change or guarantee source/report revision provenance.

## Real CI workflow

Run your native test suite separately at each selected revision, save comparable reports, then generate the explicit Git patch matching those two revisions. For example, `git diff -M BASE HEAD > changes.patch` (replace BASE and HEAD with actual revisions). For Python coverage.py JSON, run `coverwhy base.json head.json --diff changes.patch --json`. A supplied source root may resolve supported multiline statement identity with the existing checks; unresolved identities must remain unresolved. Keep overall candidate and changed-line gates as distinct policies. If your current preview provides `--min-changed-coverage`, continue to use the analyzer exit code for that policy rather than the renderer exit code.

For shell CI, once the changed-line gate is available in your tested preview, a failure-preserving pattern is:

```sh
rc=0
coverwhy base.json head.json --diff changes.patch --min-changed-coverage 80 --json > review.json || rc=$?
if [ "$rc" -le 1 ]; then
    python -m coverwhy_diff_review_summary review.json || exit 2
fi
exit "$rc"
```

This is a standalone shell example, not a change to the production GitHub Action. If posting the Markdown to a CI summary, first check the artifact's paths and confidentiality according to your project's policy. Do not publish reports from private source environments inadvertently.

The candidate-only LCOV/Cobertura changed-line preview can also supply its saved JSON here. In that mode the summary distinguishes explicit uncovered lines, absent measurements, unresolved identities, and opaque files. Its displayed fraction refers to the observed **measured subset**, not an estimate of all changed source. A candidate report alone cannot identify loss of coverage on pre-existing code or explain a change in total coverage. Use native branch/function gates where relevant. Matching candidate source text is not evidence that the coverage report came from the same revision.

## Understand the published and preview boundaries

The released baseline is v0.7.2; the separate preview, gate and multiformat work must pass integration and platform checks before any release claim. The example above was replayed against the preview checkout through the actual Python CLI. See [functional comparison and acceptance roadmap](diff-cover-parity-review.md) for the scope of remaining gaps.

The candidate-summary renderer accepts validated JaCoCo and OpenClover line evidence and independently projects recorded branch outcomes for Java, LCOV and Cobertura. The branch table is a different producer metric from changed-line coverage; it shows missed outcomes and incomplete evidence separately, never assuming that passing line coverage implies passing branch coverage. Exact fractional thresholds are supported. Local Git receipts and scope selection counts are advisory metadata; an explicit non-applicable gate is rendered as N/A, not a pass, only with the recorded immutable-scope decision and zero selected candidate additions.
