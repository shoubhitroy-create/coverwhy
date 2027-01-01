# Compare Playwright projects in two JUnit reports

Private candidate feature: the strict two-file `coverwhy-tests` command
can keep projects distinct when Playwright's JUnit exporter writes its project
name only into each suite's `hostname` attribute.

Run equivalent completed test collections in the baseline and candidate.
For example, after saving their JUnit XML to `baseline.xml` and `candidate.xml`:

```sh
coverwhy-tests baseline.xml candidate.xml --suite-hostname-is-project --comparable --fail-on-regression
```

From a source checkout, substitute `python testhealth.py` for
`coverwhy-tests`.

The new option is deliberately explicit: in general JUnit reports, hostname
may be a changing machine name and is **not** a test identity. Select this
option only if the producer uses it as a stable project label in both reports.
Every suite must have a nonempty hostname and use a flat suite structure.
The exact project label is compared alongside the suite, classname, file
and testcase name. The comparison does not guess project labels, normalize
changing labels, or verify comparable CI execution. Exit 1 indicates a
reported gate violation, and exit 2 indicates incomplete/incomparable
evidence or an invalid report. The ordinary default remains unchanged.

The retained native Playwright 1.66.1 multi-project fixture in
`tests/fixtures/junit/playwright-projects.*.junit` has two projects and
reports 12 baseline records versus 10 candidate records. The explicit
option identifies 8 matched identities, 2 regressions, 2 recoveries,
2 newly skipped identities, 4 baseline-only and 2 candidate-only
identities, and 2 unchanged identities. Without the option seven
identity groups are ambiguous.

This mode is scoped to the strict two-file command and corresponding
`testhealth.read_report` API, not the advisory compare, history, browser,
grouped analytics or hosted features. Another approach is to configure
Playwright to include project names in testcase names
(`PLAYWRIGHT_JUNIT_INCLUDE_PROJECT_IN_TEST_NAME=1` in the retained fixture
generator's version), which does not require this mode.
