# Local fixed-cohort portfolio review (source preview)

> **Private packaging proposal:** the experimental `coverwhy-portfolio` installed command is available only in this matching candidate wheel, not the published PyPI v0.8.0 wheel. Its source invocation below remains supported. All evidence limits are unchanged.


This standalone composition tool puts the existing
[weighted coverage endpoint portfolio](portfolio-analytics-preview.md) and
[project-scoped JUnit windows](local-test-portfolio-preview.md) in a single
read-only JSON report. It calls those actual local helpers, retains both
complete output objects, and checks that their explicit sets of project labels
are exactly equal. A project label is a caller declaration, not an
authenticated repository identity.

Prepare one selected coverage endpoint comparison JSON per project, using
`coverwhy_history compare` as described in the coverage portfolio guide.
Separately prepare the existing test portfolio manifest with each same
project label and its ordered JUnit report paths (or null report slots).
Then run, for example:

```sh
python -m coverwhy_portfolio_review \
  --member api main unit-linux - lines release-1 release-2 api.json \
  --member web main integration - lines first second web.json \
  --test-manifest test-windows.json --same-scope-per-project > review.json
```

The eight fields of each repeated coverage member and the JUnit manifest
follow the original helper contracts. The test scope assertion concerns
only comparable JUnit settings within each project's series, not alignment
with the coverage endpoints. The selected project set must satisfy both
helpers' bounds (2–8 distinct declared labels). A label present only on
one side, even if the number of labels matches, rejects the selection.

## Intentionally different evidence scopes

The `coverwhy-local-portfolio-review-v1` report contains:

- an exact declared-label cohort check and per-project review index;
- `coverage_endpoint_report`: the original fixed-unit weighted count report
  with explicit branches/scopes/flags, IDs, timestamps and coverage/JUnit
  endpoint-delta statuses;
- `junit_window_report`: the original separately ordered project-local
  identity, outcome and timing-slot report.

The coverage branch, scope, flag and endpoint IDs remain visible, but the JUnit
window manifest does not name actual branch, scope ID, run IDs, commit IDs or
timestamps. Its scope is `caller_asserted_within_project_only`, and its
`endpoint_alignment` is always `not_established`. Exact label equality does
not establish a matching repository, test population, scope, commit or
observation window. A JUnit report slot must not be called the base or head
coverage run, even if exactly two are supplied. No correlation or common
timeline is computed. Endpoint JUnit report-record counts and separate
longitudinal JUnit identity-slot observations are not interchangeable. No
combined score or pooled cross-project timing percentile is produced.

### Optional companion records from the selected history endpoints (v2)

For the compact per-project evidence behind the endpoint JUnit delta, add
`--endpoint-records` to the same review command. This selects
`coverwhy-local-portfolio-review-v2` JSON and adds
`projects[].endpoint_junit_records`, with separate requested/run IDs, caller
asserted commit and UTC timestamp, reported CI state, completeness attestation,
JUnit report state and recorded aggregate counts for each selected endpoint.
The endpoint delta is the same independently calculated count delta already
in the coverage endpoint report, not a longitudinal timing delta.

The companion records come from the **same selected local history observation**
as the coverage endpoint. A missing endpoint has no observed commit, time, CI
state, completeness or counts. An existing row with no JUnit collection has
`report_state: not_collected` and null counts, rather than zero. An incomplete
or unattested report retains its descriptive recorded counts and noncomparable
delta status; a recorded zero in an incomplete report cannot establish that
zero tests were executed. CI state remains a caller assertion, not a test result.

Local history stores aggregate counts, not raw JUnit report identities,
content hashes or per-test timing samples. The separate ordered window has
no endpoint identifiers. Therefore the companion's
`raw_report_binding_verified` is always false and
`window_alignment` is always `not_established`; no slot is called the
selected endpoint even if counts match. An actual endpoint-to-window evidence
binding would require additional recorded metadata from both sources.
The underlying coverage and ordered-window reports and overall evidence
status are unchanged. The default v1 schema and output remain unchanged;
only consumers explicitly accepting the v2 schema should use the new option.

The combined status is `evidence_incomplete` when either existing report
has unavailable/inconclusive evidence, including a withheld coverage-unit
cohort or endpoint JUnit cohort. Complete evidence in one report does not
fill a gap in the other. A status of `observations` describes only the
selected outputs, not verified CI execution or population completeness.
Exit 0 yields observations; exit 2 yields an advisory incomplete report or an
input-rejected status. Unlike a CI gate, neither result asserts that code is
safe to merge or release. This is a private experimental diagnostic report,
not part of the published CLI; no hosted collaboration, accounts, publication,
or data upload. Project labels and aggregate evidence may still be private.

## Shareable local Markdown summary

Add `--markdown` to the same command and redirect to a Markdown file:

```sh
python -m coverwhy_portfolio_review \
  --member api main unit-linux - lines release-1 release-2 api.json \
  --member web main integration - lines first second web.json \
  --test-manifest test-windows.json --same-scope-per-project --markdown > review.md
```

The Markdown option renders the already-composed report; it does not calculate
new totals or combine coverage and test metrics. It includes fixed-unit
weighted coverage cohorts and unavailable-member reasons, selected per-project
endpoint IDs and UTC times, reported CI and attestation states, endpoint JUnit
record counts and delta status, and a **separate** ordered JUnit window summary
with observed/partial/unavailable/duplicate slots and project-local timing
samples. Withheld cohorts remain withheld rather than printing a smaller
available-subset percentage. An optional outcome-change review, if present in
the composed window report, is summarized as descriptive candidates only.

The default JSON remains unchanged and retains the complete underlying reports,
including full commit commitments and optional detail rows. Markdown is a
human-readable private summary, not a hosted report or access-controlled
sharing mechanism. Review the selected labels, UTC times and aggregate metrics
before sharing. The same advisory exit codes remain in force; an incomplete
review still produces a Markdown report with explicit gaps, and a rejected
selection emits only a rejection summary, no metrics.

Markdown verification: `python -B -m unittest -v test_portfolio_review_markdown`.

Verification: `python -B -m unittest -v test_portfolio_review` exercises actual
local history CLI exports, controlled weighted coverage/JUnit inputs and
retained native JUnit producer fixtures. It compares both nested objects
against the direct helper CLI results, checks exact cohort equality and
independent missing-evidence status, and confirms read-only database bytes.
