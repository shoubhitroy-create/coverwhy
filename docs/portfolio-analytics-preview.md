# Offline portfolio endpoint analytics (source preview)

> **Private packaging proposal:** the experimental `coverwhy-portfolio-coverage` installed command is available only in this matching candidate wheel, not the published PyPI v0.8.0 wheel. Its source invocation below remains supported. All evidence limits are unchanged.


This optional, standalone source module compares explicit base/head history
observations across a **fixed, caller-selected cohort of distinct repositories**.
It does not discover repositories or CI jobs, import databases, aggregate
source files across repositories, provide hosted collaboration, or verify a
project's identity. This is not part of the published CoverWhy CLI. Use the matching private candidate wheel or source checkout and your own authorized local history data.

## Select exact endpoint pairs

First record the intended history in the existing local history store and
create one [explicit endpoint comparison](local-history.md) per repository.
For example (replace the illustrative run IDs and labels with your own):

```sh
python -m coverwhy_history compare --db api.sqlite --project api --branch main \
  --scope unit-linux --base-run-id release-1 --head-run-id release-2 > api.json
python -m coverwhy_history compare --db web.sqlite --project web --branch main \
  --scope unit-linux --base-run-id first --head-run-id second > web.json
python -m coverwhy_portfolio_analytics \
  --member api main unit-linux - lines release-1 release-2 api.json \
  --member web main unit-linux - lines first second web.json > portfolio.json
```

Each repeated `--member` takes exactly eight fields: project, branch, scope,
flag (`-` for unflagged), expected coverage unit (`lines`, `statements`, `gcov-source-lines` or `jacoco-group-lines`),
base run ID, head run ID, and local endpoint-comparison JSON file. For a named
suite, use the flag name both in the original history comparison and in its
member selection. Use **one project label for each actual distinct repository**
and only one branch/scope/flag per project; repeated labels are refused. Labels
are explicit caller assertions. Aliases for one repository can still double
count, so do not use multiple labels for the same repository. Include every
intended member, even if its selected history endpoint is unavailable.
For grouped native JaCoCo, use `jacoco-group-lines`, unflagged (`-`), and
the exact mapping/member scope returned by `coverwhy-history jacoco-scope`.
Changed mappings or group/source membership require a new history series;
do not compare those series as a continuous cohort. Group-qualified counts
are summed only across explicitly distinct repository selections, not a
source-level union or an assertion of module provenance.

This tool consumes only `coverwhy-history-endpoint-comparison-v1` results; it
does not accept raw coverage, ordinary history trends, exchange JSON, arbitrary
service records, or a previous portfolio result. It validates saved observations
against the exact selected contexts/IDs and independently calculates deltas from
the observed counts rather than trusting input advisory deltas. The input
endpoint's intervening count is not carried into the portfolio; it cannot prove
a complete timeline.

## Read the weighted cohort result

The output is deterministic `coverwhy-portfolio-endpoints-v1` JSON with three
distinct reports:

- `members`: explicit selected observations, units and independently checked
  endpoint deltas, including incomplete/unknown evidence;
- `coverage_cohorts`: one fixed-membership cohort per compatible unit. Go
  weighted statements, GCOV v2 reported physical source lines, and JaCoCo
  group-qualified reported lines are never summed with generic line
  measurements or each other;
- `test_cohort`: reported JUnit test-record counts across the complete selected
  repository set, never a claim of distinct executed tests or actual CI success.

For example, if the two line-report members measure 1/2 and 2/8 covered lines at
base, the weighted cohort is **3/10 = 30%**, not the mean of 50% and 25%.
If the same repositories report 2/2 and 4/8 at head, the cohort is 6/10 = 60%,
a +30 percentage-point difference and +3 covered lines. The exact covered and
measured totals are shown along with display percentages and denominator-change
signals. Different compatible line-report formats can participate across
different repositories; a member changing its own coverage format between
endpoints is not comparable. Different scopes must not be treated as a
continuous sequence. This is a weighted count of report metrics, **not** a
source-level union or a quality ranking across repositories.

If any intended member of a coverage unit has missing endpoints, incompatible
format/unit, incomplete evidence, or no complete attestation, the entire unit
aggregate has `status: incomplete_cohort` with `expected_members`,
`comparable_members` and explicit `unavailable_members`. No subset score is
published; base/head totals and delta are null. Other independently complete
unit cohorts can still be compared. JUnit counts are evaluated independently,
and their full cohort is withheld if any selected member lacks comparable
observations. A recorded failed CI status remains metadata, not a coverage gate.

For a complete cohort, all base timestamps must precede all head timestamps
(`latest base < earliest head`), else its aggregate is withheld with
`overlapping_endpoint_windows`. This allows independently selected release
periods without pretending they are synchronized snapshots. Even nonoverlapping
windows do not establish actual CI completeness, Git ancestry or continuous
history. Unrecorded runs, changing repository coverage scope and source
identities remain unknown.

## Preview limits and verification

Use 2–16 explicit local comparison files, at most 1 MiB each and 8 MiB
combined. No raw paths or source/test identities are emitted; the output still
exposes caller-chosen project, run, commit, timestamp and aggregate metadata.
Inspect before sharing. The module only reads the selected local exports,
prints bounded JSON and does not modify history databases. Exit 0 is a report
including any withheld cohorts; exit 2 is an invalid selection or local read,
parse or write failure. It is not a CI pass/fail gate.

Run the ordinary CLI acceptance tests from the same source checkout:

```sh
python -B -m unittest -v test_portfolio_analytics
```

They record independent controlled local histories with line and weighted Go
statement report fixtures and JUnit outcomes, check weighted arithmetic against
known counts, explicit missing/overlapping cohorts, format/unit incompatibility,
named flags, deterministic ordering and unchanged databases. No hosted Codecov
execution, independent user adoption or authenticated multi-repository service
is claimed.
