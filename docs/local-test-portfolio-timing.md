# Explicit earlier/later test timing windows across projects

This **unreleased private packaging proposal** adds the experimental
`coverwhy-portfolio-timing` command to the matching candidate wheel, not
the published PyPI v0.8.0 wheel. The advisory helper compares two manually chosen JUnit series per
project. Unlike the ordinary portfolio's automatic half-of-series timing
summary, this review requires an explicit earlier/later boundary:

```json
{
  "projects": [
    {
      "project": "api",
      "before_reports": ["api/old1.xml", "api/old2.xml", "api/old3.xml"],
      "after_reports": ["api/new1.xml", "api/new2.xml", "api/new3.xml"]
    }
  ]
}
```

```sh
coverwhy-portfolio-timing timing-projects.json --same-scope-per-project --disjoint-windows
```

From the matching source checkout, substitute `python coverwhy_test_portfolio_timing.py`
for the installed command. Reports are listed in supplied order, relative to the manifest or absolute.
A null slot is an expected but unprovided report. The caller asserts that
settings are comparable **within** the project and earlier/later windows
are disjoint; byte differences do not establish independent executions.
Exact repeated bytes within a window contribute no additional samples.
Exact copied bytes detected across windows block that project's comparison.

Partial and unavailable report slots block the affected project, not other
projects. Matching uses exact project-local unambiguous observed identities,
with separate one-sided counts. The existing single-project timing rule
requires a positive passing testcase-record duration for every observed
distinct slot and at least three positive samples per window; known failures,
zero/missing durations, absent identities and other evidence gaps do not
become timing samples. A slower/faster candidate requires non-overlapping
recorded ranges, at least 0.1 second p50 movement and a 50% ratio shift.
These are descriptive thresholds, not statistical significance or true causal
performance regressions.

The JSON includes project-local duration distributions, deltas and sample
counts. Portfolio totals sum identity/disposition counts, never durations
or cross-project percentile deltas. P95 deltas require at least 20 positive
observations in both windows, which cannot be supported by this preview's
32 total report-slot limit; no p95 delta is inferred. The optional `--limit`
bounds detail rows per project while summary counts remain complete.

The command exits 2 if a selected project is blocked or has no eligible
matched timing identities. A comparison with exclusions is explicitly
labeled, not a native test verdict or CI pass. At most eight projects and
32 combined report slots, with at least two in each window, and existing
bounded per-project parsing budgets apply.

## Optional producer project labels

For flat Playwright JUnit exports whose suite hostname attribute is a
stable producer project label (not a machine hostname), enable the existing
explicit identity mode inside that individual timing project entry:

```json
{"project":"browser-tests","suite_hostname_is_project":true,
 "before_reports":["before1.xml","before2.xml","before3.xml"],
 "after_reports":["after1.xml","after2.xml","after3.xml"]}
```

Both windows use the same explicitly asserted identity mode and the existing
flat, nonempty hostname requirements. Generic machine hostnames are ignored
by default (or explicit false). Unsupported project-qualified reports remain
unavailable; partial runs and exact repeated report bytes across a window
boundary still block the affected project's timing comparison. Identical
labels never establish repository identity or match unrelated portfolio
projects. Each exact matched producer-project testcase still requires
positive passing durations from every distinct observed slot and the existing
minimum of three samples per window; sparse reported identities alone do
not imply a timing change.
