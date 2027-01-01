# Compare JUnit test health between revisions (experimental)

> This page describes the strict comparison, which can act as a CI gate. To understand a failing run, or to see what changed in plain words, start with [Explain test reports](test-reports.md) (0.8.0 candidate).

This opt-in command does not require coverage and does not change the
existing coverage CLI, API, browser, or Action. Install CoverWhy from the
reviewed revision containing this feature (not an older release).

```sh
coverwhy-tests baseline.xml candidate.xml
coverwhy-tests baseline.xml candidate.xml --json
```

The output identifies a previously passing record that now fails or errors,
a recovered failure/error, a newly skipped test, resumed tests, persistent
failures, changes in failure/error kind, and records present in one report
only. No category asserts a source-level addition or deletion, or explains
the cause of a failure. Exact counts are of **reported records**, not all
tests that could have run. Empty and missing reports differ; malformed
input is an error. Unchanged records are counted rather than listed.

## Contract and gates

Identity is an exact tuple of the named suite hierarchy (including package
attributes), classname, file and testcase name. Parameter names are
preserved verbatim. Missing class and file, unnamed suite identity, or
multiple records at the same exact identity are ambiguous; all ambiguous
records retain outcome/duration evidence, without pairing attempts by
order. No automatic retry detection, case folding, rename inference,
slash normalization, sharding, or cross-runner identity mapping.
File references are strings, never paths opened by the parser.

If a trusted runner emits absolute POSIX paths, explicitly strip each
checkout root: `--base-file-root /work/base --head-file-root /work/head`.
Only exact prefix boundaries are mapped; distinct raw file names that
collide after mapping are rejected. No filesystem resolution or hidden
guessing. Use the same runner and suite names on both revisions.

JUnit XML cannot prove that a report represents all collected tests.
Confirm the baseline/head revisions, matching collection filters,
runner/version, operating system, dependencies, environment, command and
execution semantics, and that both runs completed. Use optional
`--base-revision`, `--head-revision` and `--scope-label` for caller-provided
labels; they are not verified against the reports. Keep actual run
provenance externally. With that verification:

```sh
coverwhy-tests baseline.xml candidate.xml --comparable --fail-on-regression
coverwhy-tests baseline.xml candidate.xml --comparable --fail-on-skip
coverwhy-tests baseline.xml candidate.xml --comparable --comparable-timing \
  --fail-on-slowdown --min-base-seconds 0.1 --min-change-seconds 0.1 --change-pct 50
```

- Exit 0: advisory output, or selected gates satisfied. **Not** a statement
  that all tests pass. Candidate-only failures and persistent failures are
  reported but are not pass-to-failure regressions.
- Exit 1: selected gate violation on caller-asserted comparable data.
- Exit 2: invalid or missing XML, invalid options or an inconclusive gate
  (no comparable scope assertion, no matched identity, empty report,
  ambiguous identity, unknown outcome, or unavailable eligible timing).
- `--fail-on-regression` is also inconclusive (exit 2) when a previously passing record is absent and a
  new failing or errored record appears in the same suite, class and file (unreleased). The two may be one
  test under a changed name. A regression proven by matched records still exits 1, with both reasons.
  unittest-xml-reporting does this when a `subTest` fails: `test_x` becomes
  `test_x (i=1)`. A real rename that also fails is treated the same way.
- `--fail-on-skip` does the same when a previously passing record is absent and a new skipped record
  has the same class and file (or the same suite and class when no file is written).
  A skip inside a unittest-xml-reporting `subTest` looks like this.
- These two checks also exit 2 if a passing record is absent and a new identifiable failing or skipped record
  has the same testcase name in a different scope, as when a pytest test moves to another module.
  Neither a unique name nor several possible destinations prove source-level identity. The records remain
  baseline-only and candidate-only, not matched. A new adverse outcome with a different name outside the
  original scope is still a candidate-only record, not a proven regression or newly skipped test.
- These checks cannot tell a rename or move from a removal and addition: even unrelated removed and added
  tests can share a name or scope, so the selected gate may be inconclusive rather than falsely reassuring.
  A retained same-name record or a new test without a missing passing identity does not trigger the move guard.
- Use `coverwhy-tests old.xml new.xml --comparable --fail-on-missing` to require
  every baseline test identity in the candidate. A missing identity exits 1 even
  if another test replaced it. Renames can trigger this rule. New identities
  alone are allowed. Uncertain matches or no common identities still exit 2.
  This cannot detect shards absent from both reports or prove why a test is absent.
- Other scope or count changes are advisory, not arbitrary blocking thresholds.
  A report whose declared aggregates contradict its records is invalid.

Timing compares paired passing tests only, including faster and slower
observations beyond the selected floors. Baseline duration must be
positive, at least the minimum baseline; absolute duration change and
percentage magnitude must meet their thresholds, inclusively. Defaults
are 0.1 s, 0.1 s and 50%. A zero can reflect rounding. Both reported times must
be positive, including after rounding. History also requires three positive
passing times per half of the ordered distinct reports and withholds the
entire timing trend for identities with a recorded zero duration. If no matched passing pair meets the baseline
minimum with two positive times, `--fail-on-slowdown` exits 2 (inconclusive), not 0.
The reported eligible matched-passing count is distinct from the count
with durations present. Exact fixed-point arithmetic uses up to 12 decimal
places and no exponent notation; JSON seconds are decimal strings, and
displayed percentages are rounded to three decimal places. The gate uses
unrounded integer ratios. A single pair cannot establish a statistically
significant slowdown, a flaky test, or causality. Suite wall times are not
summed; the timing method and environment must be asserted separately.

## Supported interchange subset

JUnit-style XML is a family of conventions, not one schema. Unnamespaced
`testsuite` (including nested suites) or `testsuites` roots and direct
testcase children are supported. Pass means no outcome child; one
`failure`, `error` or `skipped` child overrides it. Explicit status must
agree with the child; recognized rerun/flaky child tags mark the record
unknown, unless a `failure` or `error` child comes only with `rerunFailure`/`rerunError`: then every
attempt failed and the record counts as failing (v0.6.3 reported these as unknown). Unsupported structures or outcome attributes are rejected.
Counts for tests/failures/errors/skipped are checked where present against
descendant records; nonzero disabled aggregates are unsupported. Totals do not establish run completeness.
Producer-specific retries, suite errors without testcase records,
multi-file report merging, TRX, XML namespaces and alternate time units
are intentionally not supported.

Native report generators: run `python tests/testhealth_native.py node`
with Node's built-in JUnit reporter, `python tests/testhealth_native.py python`
with pytest 8.3.4, `python tests/testhealth_native.py java` with Maven
Surefire 3.5.2 and JUnit 4.13.2, or
`python tests/testhealth_native.py go` with Go and
`go install github.com/jstemmer/go-junit-report/v2@v2.1.0`.
Each runs real synthetic suites and independently asserts statuses,
transitions and timing; see the workflow's per-producer result before
claiming compatibility. Jest, Vitest, Gradle and .NET exporters have not
been established by these fixtures. Native .NET TRX is not JUnit XML.
Do not equate parsing similar synthetic XML with testing a producer.

Optional public-project validation uses `python tests/testhealth_public.py pflag`
(or `gjson`, `pluggy`). It fetches only the fixed parent/head commits listed in
that script, runs in disposable secret-free jobs with a reduced environment,
and compares report outcome counts with native test-event or terminal counts.
Consult job outcomes: a failed project is not a compatibility pass. These
are compatibility demonstrations, not independent users.

Primary reference documentation:
[pytest JUnit settings](https://docs.pytest.org/en/stable/reference/reference.html#confval-junit_family),
[Node test reporters](https://nodejs.org/api/test.html#test-reporters),
[Maven Surefire](https://maven.apache.org/surefire/maven-surefire-plugin/),
[Go JUnit exporter](https://github.com/jstemmer/go-junit-report),
[.NET test command](https://learn.microsoft.com/en-us/dotnet/core/tools/dotnet-test-vstest).
Existing CI test report viewers (e.g. Surefire's report tool) already make
single-run test results readable; the focus here is portable two-revision
comparison without a service or coverage data.

## Tools checked with `--tests`

We generated reports with each tool and compared them with results written down first. Fixtures: `tests/fixtures/junit/`.

| Tool | Result |
| --- | --- |
| pytest 7.4, 8.4, 9.2; pytest-xdist 3.9 | Works. `xfail` shows as skipped. A file skipped as a whole is counted, not matched to its tests |
| Vitest 1.6, 3.2, 5.1; jest-junit 16, 17; Node 22; Bun 1.4 | Works |
| Playwright 1.66 | Works for one project. With several projects, set `includeProjectInTestName: true` on the `junit` reporter (or `PLAYWRIGHT_JUNIT_INCLUDE_PROJECT_IN_TEST_NAME=1`) for both runs; without it the tests share names and cannot be matched. Compare the same projects: the project is otherwise only in `hostname`, which is not used, so a Chromium run and a Firefox run look like the same tests |
| Robot Framework 7.5, Cucumber 13.3, jasmine-reporters 2.5, behave 1.3 | Works |
| pytest-rerunfailures 16.7, pytest subtests, mocha-junit-reporter 2.2, Mocha `xunit` | Works, with a note that the tool's totals differ from its listed tests |
| Jest `todo` with jest-junit 17 | The report lists a `todo` as a passing test, so turning a test into `todo` does not show as newly skipped. Only the totals disagree. This is a caution whenever either report’s own totals disagree, even if both have the same number of mismatches |
| unittest-xml-reporting 4.0 | Suite names contain the run time, so nothing matches. Run it with `--outsuffix ci`. A failing or skipped `subTest` is listed under a different name from the passing test |
| avocado, subunit, and tape or ava converters | Tests cannot be matched reliably |

`coverwhy-tests` is stricter: because it can fail a build, it rejects reports whose totals disagree with their tests.
If fewer than half of the tests in the smaller report (of two or more) can be matched, the diagnosis says that test changes
are not reliable.
A test file that stops loading shows its tests as absent. With Vitest, `--fail-on-regression` then exits 2,
because the file's error is listed in the same suite. Jest with jest-junit's default settings writes no record
for that file, so the gate still passes.

## Additional report keys

These keys are additive. They describe what the reports contain; none of them proves a test was deleted or renamed.

| Key | Meaning |
| --- | --- |
| `baseline` / `candidate`: `executed_records`, `retry_marked_records`, `duplicate_identities`, `duplicate_records`, `suites_without_tests_count` | Per-report record counts |
| `presence`: `newly_absent_identities`, `new_identities`, `newly_absent_by_baseline_outcome`, `record_count_changed_identities`, `unmatched_failure_scopes`, `unmatched_skip_scopes` | Identity differences between the reports |
| `presence`: `unmatched_failure_names`, `unmatched_skip_names` | Distinct testcase names suggesting possible adverse moves outside scopes covered by the same-scope guard; no identity matching |
| `possible_identity_changes[]`: `assessment`, `differs`, `baseline_scope`, `candidate_scope`, `matching_names`, `baseline_only_in_scope`, `candidate_only_in_scope` | Unverified hints that records moved to another scope |
| `possible_identity_changes_omitted` | Hints beyond the output limit |

## Privacy and input bounds

The sum of suite, class, file and test names across all testcase records is limited to 32 MiB.

Standard-library streaming Expat parser, no runtime dependencies, no
external entity/schema resolution or remote fetch, no report content
execution. DTDs, custom entities, processing instructions, malformed XML,
conflicting statuses, unsafe identity control characters, impossible
counts and invalid durations fail closed. Bounds: 32 MiB XML, 32 XML
levels, 500,000 elements, 100,000 testcase records, 2,048 characters per
identity component. The platform's Python/Expat must be security-patched;
these bounds are not an absolute sandbox or guarantee against all parser
bugs. No stdout/stderr, properties, failure messages, traceback or
attachments are emitted. Names/classes/files may still contain private
data; review before sharing. Text and JSON escape terminal controls;
neither is automatically safe to embed in HTML/Markdown. No browser or
HTML view in this increment. No network use by comparator.

## Python API

```python
from testhealth import read_report, compare_reports, gate_result

before = read_report("baseline.xml")
after = read_report("candidate.xml")
report = compare_reports(before, after, comparable=True)
code, reasons = gate_result(report, fail_on_regression=True)
```

JSON schema version 1 includes caller labels, raw outcome counts,
comparison confidence, changed records and timing changes. It does not
contain coverage. Run the existing coverage analyzer separately if useful;
do not infer causality from coincident test and coverage changes.

## Read-only CI recipe

Use an existing `pull_request` workflow with minimum `contents: read`,
no secrets, and a trusted pinned CoverWhy executable. Have your own
unprivileged runner generate/verify reports from the exact base/head
commits and matching collection configuration before this step; a
failed report generation or missing shard is not a valid input. This
step does not fetch artifacts or modify the existing cached baseline
workflow. Do not run untrusted candidate code in privileged workflows.
For advisory output only, omit `--comparable` and the gate.

```yaml
- name: Compare verified test reports
  shell: bash
  env:
    BASE_REV: ${{ github.event.pull_request.base.sha }}
    HEAD_REV: ${{ github.event.pull_request.head.sha }}
  run: |
    set -euo pipefail
    set +e
    coverwhy-tests baseline.xml candidate.xml --json --base-revision "$BASE_REV" \
      --head-revision "$HEAD_REV" --comparable --fail-on-regression > test-health.json
    status=$?
    set -e
    # Only numeric counts in the job summary: never raw untrusted names.
    if test -s test-health.json; then
      python - <<'PY' >> "$GITHUB_STEP_SUMMARY"
    import json
    d = json.load(open("test-health.json", encoding="utf-8"))
    print("## Test health (reported records)")
    for key in ("regression", "recovered", "newly_skipped", "baseline_only", "candidate_only"):
        print(f"- {key}: {d['change_counts'][key]}")
    print(f"- Decision: {d['decision']['exit_code']}")
    PY
    fi
    exit "$status"
```

Existing `coverwhy` and `coverwhy-baseline` entry points are unchanged.
Run the local benchmark on Linux with `python tests/testhealth_benchmark.py 100000`
(repeat in fresh processes for latency and peak RSS).
No integrated HTML, combined coverage metric or automated shard merge is
claimed. Use this deliberately narrow model before expanding support.
