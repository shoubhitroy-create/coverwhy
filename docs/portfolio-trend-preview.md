# Local fixed-cohort portfolio checkpoints (private package candidate)

The unreleased candidate's standalone `coverwhy-portfolio-trend` command (also
available as `python -m coverwhy_portfolio_trend` in the matching source checkout)
extends explicit local
portfolio endpoint counts to multiple **caller-ordered checkpoint selections**.
It uses saved local history observations and the existing reviewed portfolio
arithmetic, without a server, account, report upload, source coverage union,
team permissions or automatic CI discovery. This is not a hosted trend or a
synchronized CI snapshot. The command is not part of the published PyPI v0.8.0 wheel.

## Select the fixed cohort

Export one [local history trend or audit-trend](local-history.md) per distinct
repository/branch/scope/flag. For example, use `coverwhy_history trend ... >
api-history.json`. An audit-trend can explicitly record expected runs
missing from the local store.

Create a selection manifest (paths relative to the manifest or explicit local
paths):

```json
{
  "members": [
    {
      "project": "api", "branch": "main", "scope": "unit-linux",
      "flag": null, "unit": "lines", "format": "lcov",
      "history": "api-history.json"
    },
    {
      "project": "web", "branch": "main", "scope": "integration",
      "flag": "unit", "unit": "lines", "format": "cobertura",
      "history": "web-history.json"
    }
  ],
  "checkpoints": [
    {"label": "release-1", "runs": {"api": "a1", "web": "w1"}},
    {"label": "release-2", "runs": {"api": "a2", "web": null}},
    {"label": "release-3", "runs": {"api": "a3", "web": "w3"}}
  ]
}
```

Then:

```sh
coverwhy-portfolio-trend selection.json > checkpoint-report.json
```

Use one label for each **actual distinct repository**, one exact history
series per project and a declared stable coverage unit/format. Units are
`lines` for LCOV, Cobertura and coverage.py JSON, `statements` for Go
weighted statements, `gcov-source-lines` for native GCOV JSON v2
reported physical source lines (positive execution count, not fully executed
blocks or line instances), or `jacoco-group-lines` for native grouped JaCoCo
reported lines. Grouped JaCoCo entries must declare format `jacoco-grouped`,
an unflagged whole-report history (`flag: null`), and the exact derived
mapping/member scope from `coverwhy-history jacoco-scope`. A changed map or
group/source membership belongs to a different series and is a gap in the
current selection, not an adjacent delta. Different line-format producers across repositories may
participate in the same unit, but a member changing its own format loses
comparability with that declared series until explicitly selected under a new
cohort. Labels, settings and completeness are caller assertions, not verified
actual identity or collector equivalence.

Every checkpoint must explicitly list all the same project labels. A run ID
must identify a saved observation from that series; if no report was selected,
use null. A specified run not in the export or an inventory-known expected
missing run is retained as a gap, not zero. The same non-null run ID may not be
selected at multiple checkpoints in one project, so old observations cannot
silently carry forward. The selection order is explicit and independent of
the underlying export's timestamp order.

## Read checkpoint totals and adjacent deltas

The `coverwhy-portfolio-checkpoints-v1` report contains each project's saved
observation (when available), selection and independent coverage/JUnit
eligibility states, and per-checkpoint coverage-unit and JUnit-record cohorts.
Each cohort declares expected and observed members, unavailable-member
reasons and actual saved observation timestamp range if available.

Weighted coverage totals sum covered and measured counts within the unit
only when every member declared for that unit has an observed report of its
expected format and a complete attestation. Otherwise the whole affected
unit's totals are null with `incomplete_cohort` status. There is no
available-subset score. For example, 1/2 and 2/8 measured line reports form
3/10 = 30%, not the average of the two coverage percentages. Go weighted
statement counts, GCOV v2 reported physical source lines and JaCoCo
group-qualified reported lines remain separate from one another and generic
line cohorts. No source-level union is implied.

Each complete checkpoint provides a selected group of actual observations;
it does **not** imply a common CI timestamp. A delta between adjacent
checkpoints is calculated from exact weighted counts only if both selected
cohorts are complete and their saved time ranges are strictly disjoint and
forward-ordered (previous latest < next earliest). Overlapping or reversed
time ranges withhold the delta, without erasing valid checkpoint totals.
If the middle checkpoint is missing a member, neither adjacent comparison
can bridge it; a later pair of consecutive complete checkpoints can compare.
There is no interpolation, implicit forward fill or complete history claim.

The independent JUnit cohort sums saved report-record counts only when every
selected repository has complete attested observed JUnit evidence. These are
record tallies, not verified unique tests or timing-window observations.
A coverage gap need not invalidate an independently complete JUnit cohort,
or vice versa. A failed caller-reported CI state remains metadata rather than
a coverage verdict. No timing or overall cross-family performance score is
calculated.

Both ordinary and audited history exports are validated using the existing
exchange reader. An export marked limited/truncated remains explicitly
limited; a requested run missing from it cannot be presumed unexecuted.
Only selected observations support checkpoint totals; unknown and unselected
runs cannot establish continuous history or actual repository ancestry.

## Shareable local Markdown summary

Render the same advisory checkpoint result in human-readable Markdown:

```sh
coverwhy-portfolio-trend selection.json --markdown > checkpoint-report.md
```

The Markdown view is a projection of the already-computed JSON, not a second
aggregation or a performance score. It lists explicit series and limited
history exports, each ordinal checkpoint and prior selection, separate weighted
line/statement totals with stored adjacent deltas, real saved timestamp ranges,
unavailable member reasons and independent JUnit-record cohorts. It also shows
per-project requested run, saved observation time and caller-reported CI and
completeness metadata, selection and family-evidence states. A withheld total
or delta remains visibly withheld; missing JUnit evidence is not zero records.
Overlapping windows do not yield a delta even when their selected totals are
available. Default JSON still supplies full saved observations, commitments and
recorded counts. No synchronized timeline, timing-window alignment, carried
report, interpolated value or gap-bridging delta is inferred.

The Markdown option is a local report for authorized sharing, not a hosted or
access-controlled workflow. Review labels, times and aggregate data before
sharing. Exit statuses and default JSON output remain unchanged. Test ordinary
Markdown projection with `python -B -m unittest -v test_portfolio_trend_markdown`.

## Limits and verification

Select 2–16 projects, 2–16 distinct ordered checkpoints, a manifest up to
64 KiB, and one bounded history export per project (1 MiB each, 8 MiB total).
The tool reads explicit local exports only, writes deterministic bounded JSON
to stdout and emits no input file paths. Output metadata, labels and counts may
remain private; inspect before sharing. Exit 0 yields a report even when some
cohorts are incomplete or deltas withheld; exit 2 means incompatible or invalid
selection, local input/output failure, or limits exceeded. Neither is a CI gate.

Run `python -B -m unittest -v test_portfolio_trend` using the matching source
checkout. Ordinary tests model actual local history CLI exports, weighted
line/statement counts, named flags, audit-known gaps, incomplete reports,
format changes and overlapping windows, and independent JUnit record outcomes.
Native retained Go report replay is local controlled engineering evidence, not
a claim of real independent user adoption or Codecov hosted verification.
