# Review local test evidence across projects

> **Private packaging proposal:** the experimental `coverwhy-portfolio-tests` installed command is available only in this matching candidate wheel, not the published PyPI v0.8.0 wheel. Its source invocation below remains supported. All evidence limits are unchanged.


This offline experimental preview provides a side-by-side inventory of test outcomes,
evidence gaps, alternation and recurrent-adverse candidates, and timing samples
across separately declared local repository/project series.

Create an explicit manifest. Relative report paths are resolved relative to
the manifest file; absolute paths may also be supplied. A null slot means a
report was expected in the selected series but not supplied:

```json
{
  "projects": [
    {"project": "repo-one", "reports": ["one/before.xml", "one/after.xml"]},
    {"project": "repo-two", "reports": ["two/before.xml", null, "two/after.xml"]}
  ]
}
```

From the source checkout:

```sh
python coverwhy_test_portfolio.py projects.json --same-scope-per-project --json
```

Provide the reports oldest first within **each** project's comparable
collection and timing scope. Do not confuse comparable settings within a
project with comparability across unrelated projects. The existing local
test analytics engine reuses exact identities only within a single project.
A copied report is excluded from new samples within that project. Reused
names or bytes across different project declarations are separate labeled
observations, not proof of independent executions.

The portfolio reports all projects and totals; no displayed sampling or
truncation of the counts is needed. Partial and unavailable reports cannot
supply passing or adverse samples. An identity absent from an observed
report is distinct from an unavailable report slot. Skipped, unknown, retry,
ambiguous and duplicate states are not included in known pass/adverse counts.
Per-project positive passing-record distributions exclude zero or absent
durations; pooled portfolio output sums sample counts, not percentiles.
Alternation and recurrent-adverse counts describe evidence, not causal
flakiness, reliability probabilities, or statistically significant changes.

The command exits 2 when the explicitly selected evidence is incomplete or
the input is unreadable; 0 indicates a descriptive result without detected
evidence gaps, not a successful test gate. Its project inventory, order,
comparability and execution independence are not independently verified.

Limits: eight projects and 32 report slots in total, with the existing
per-project bounded reader budgets. At least two slots per project.
No hosted dashboard, credentials, live CI, external writes, or native test
execution are performed by this preview.

## Optional repeated outcome-change review

Add `--outcome-review` to the JSON command for a versioned, project-local
mixed-outcome review. This optional section reports the count of exact
identities with at least two known comparable record observations, those
with at least four known observations, and those with both passing and
adverse observations. Sparse mixed observations remain visible rather than
being promoted to adequate sample evidence.

A repeated-outcome-change candidate requires one uninterrupted known
segment containing at least four known observations, two passing and
two adverse observations, and at least two adjacent changes between those
polarities. Missing identities, partial or unavailable reports, skipped,
unknown, ambiguous and retry-marked states break segments. A byte-identical
copied report contributes no observation and is skipped. Candidate details
name the qualifying original slot range and its counts; each project
retains at most 20 mixed-identity detail rows, with complete summary counts.

The mode does not infer a causal flaky test from repeated changes:
different code, environment or settings could explain them. It never
matches tests across projects or counts confirmed flaky tests. Native
test verdicts and the existing incomplete-evidence exit status stay intact.

## Optional partial-record diagnostic review

Add `--partial-review --json` to view observed testcase records that were
excluded from longitudinal analytics because a declared report total is
inconsistent or another completeness condition is not met. For example, a
pytest subtest report may count several individual executions but list only
parent testcase identities. The diagnostic shows the observed parent record
outcomes and bounded declared-versus-recorded container examples without
guessing the missing subtest identities. Nested count examples can overlap
and cannot be summed.

Only directly adjacent supplied slots with at least one partial report are
considered, using exact listed testcase identities within the declared project.
If an adjacent report is unavailable, a byte copy, or contains retry-marked
records, the pair is left un-compared. No gaps are bridged. The existing
test-health comparison supplies observed change categories; one-sided and
ambiguous records remain uncertain. Timing changes are not shown for these
partial pairs. Changed-record details are limited to 20 per pair, with
complete listed-record change counts.

Each reviewed pair remains inconclusive; the overall portfolio continues
to exit 2 for incomplete evidence. No record from this section contributes
to eligible longitudinal outcomes, duration trends, recurrence, or repeat
candidate counts. The default report is unchanged. This mode can be
combined with the separate `--outcome-review` JSON option: its repeated
outcome review still excludes partial observations.

```sh
coverwhy-portfolio-tests projects.json --same-scope-per-project --json --partial-review
```

The optional output schema is `coverwhy-local-test-portfolio-partial-review-v1`,
or `coverwhy-local-test-portfolio-outcome-and-partial-review-v1` when both
review options are enabled.

## Optional producer project labels in Playwright JUnit

For a Playwright JUnit reporter that uses each flat suite's hostname
attribute as a **stable project label** rather than a worker host name,
enable the same explicit identity mode as the strict two-report comparator
in the individual project manifest entry:

```json
{"project":"browser-tests","suite_hostname_is_project":true,
 "reports":["before.xml","after.xml"]}
```

Only that declared series treats hostname as part of its exact testcase
identity. The ordinary default (or explicit false) ignores generic machine
hostnames and remains unchanged. The hostname meaning is asserted by the
caller, not independently verified. Every suite must provide the existing
strict parser's supported flat project-qualified layout and nonempty
hostname; unsupported reports remain unavailable rather than falling back
to an unqualified identity. Count disagreements still make a report partial,
and partial records do not enter longitudinal observations.

This also applies to project-local outcome and optional observed-only
partial-record reviews; identity paths may display a producer project
segment. These labels do not establish different repositories, distinct
executions, or a match across declared portfolio projects.
