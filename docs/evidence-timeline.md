# See when a recorded regression first appears (source preview)

When several saved CI and PR evidence summaries exist, look at explicit
chronological observations rather than comparing only the last two files.
CoverWhy Evidence Timeline locates a **recorded change window** from a
supplied comparable reference, distinguishes missing/unknown evidence,
shows recorded returns and subsequent departures, and identifies an
explicitly caller-marked potential prior baseline. It does not search Git,
run tests, fetch history, run a bisect, establish actual onset or root
cause, infer flaky tests, automatically select a good commit, or change
a CI gate.

```sh
python -m coverwhy_evidence_timeline examples/evidence-timeline/receipts.json
python -m coverwhy_evidence_timeline examples/evidence-timeline/receipts.json --json
```

The example has five **synthetic ordered receipts**, four series, one
gap and a caller-marked prior reference. Two series are local explicit
values and two are from actual saved PR-health outputs generated on the
existing synthetic JUnit examples. The repeated data is illustrative,
not actual historical runs or independent user adoption. There is one
recorded difference at run 3 after the reference at run 1, but run 2's
missing data means the tool cannot identify the first actual bad instant.
The reference observation returns at run 4 and another different value is
recorded at run 5. It neither proves a fix nor attributes either departure
to a commit.

## Prepare a receipt manifest

One UTF-8 JSON file, no linked file paths or automatic discovery:

```json
{
  "schema": "coverwhy-run-receipts-v1",
  "series": [
    {"id": "queue-depth", "kind": "number", "unit": "count",
     "required": true, "source": {"kind": "explicit"}}
  ],
  "runs": [
    {
      "id": "run-1",
      "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "observed_at": "2026-01-01T10:00:00Z",
      "scope": "same-workload",
      "complete": true,
      "known_good": true,
      "observations": [
        {"series": "queue-depth", "status": "observed", "identity_attested": true,
         "comparable": true, "value": "10"}
      ]
    },
    {
      "id": "run-2",
      "revision": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "observed_at": "2026-01-01T10:05:00Z",
      "scope": "same-workload",
      "complete": true,
      "known_good": false,
      "observations": [
        {"series": "queue-depth", "status": "observed", "identity_attested": true,
         "comparable": true, "value": "13"}
      ]
    }
  ]
}
```

The input order must already be strictly chronological by explicit UTC
second-resolution ISO timestamps. A duplicate timestamp, invalid date,
reordered time, duplicate run ID or malformed full 40/64-hex revision
label is rejected. Two saved executions of the same revision can legitimately
have different run IDs/times; a matching label is not verified Git
identity. The scope and revision strings are caller-supplied evidence
labels. The analyzer never verifies them or accesses the repository.
Use opaque IDs for runs, scopes and series. Neither IDs, revision labels,
absolute timestamps nor raw metric names appear in the report.

### Declared series

- Explicit number: unit `count`, `bytes`, `ns`, `ms`, `seconds`,
  `percent`, `percentage_points`, `ratio` or `unitless`. Values are
  finite exact decimal **strings**, bound to 12 decimal places and
  magnitude 10^15. No binary float, rounding, unit conversion or exponent
  syntax. Count and bytes use nonnegative integer values;
  time/ratio/percent are nonnegative; percent is at most 100.
- Explicit observation: kind and unit both `observation`; value
  `observed_present` or `observed_absent`. Only use the latter when the
  supplied actual evidence explicitly observes absence under comparable
  scope; not-collected never means observed absent.
- PR-health number: use source
  `{"kind":"pr-health","family":"tests","metric":"candidate_failed_tests","component":"value"}`,
  kind `number` and unit `count`. Specify an existing fixed family and
  known metric code belonging to that family. For scalar count metrics
  use component `value`; for exact "before -> after" count pairs
  choose `before` or `after`. Component mismatch is rejected, not
  automatically interpreted.
- PR-health observation: kind/unit `observation`; source
  `{"kind":"pr-health","family":"tests","component":"status"}`. Selected
  supported states are `review_observed`, `changes_observed`,
  `no_selected_change_observed`. Missing, invalid or needs-evidence rows
  and uncertain review rows are not comparable observations.

At least one declared series must be required. Repeated run identities or
series IDs are rejected; observations must use an exact declared series
ID at most once per run. Never reuse a series ID for a different metric,
test set, endpoint or decision criterion. The flags are your explicit
attestation of the same identity and comparison scope, not facts verified
by the analyzer. Different scope labels never pair.

For a projected series, put the complete already-saved
[`coverwhy-pr-health-v1`](pr-health.md) JSON object in the run's
`pr_health` field once. Use `health_slot` instead of `value` on its
observed receipt. For example:

```json
{"series":"test-failures","status":"observed","identity_attested":true,
 "comparable":true,"health_slot":1}
```

Select the exact ordinal slot in the saved summary; slot numbers may change
between reports. An explicit caller selection and identity attestation are
required each run. Family, metric-code, component, summary version, row
shape/status/count accounting and bounded metric values are checked. A
scope/provenance limitation or uncertainty from the selected PR-health row
remains even if the new receipt asserts comparability. The saved summary's
human-readable producer strings cannot enter the output. The projection
does not verify actual run provenance.

For unknown evidence use
`{"series":"queue-depth","status":"unknown","identity_attested":false,"comparable":false}`.
Use `not_collected` for explicitly uncollected evidence. Omit a series
observation entirely if no receipt was supplied. An unknown value cannot be
asserted comparable or given an invented numeric value. A reported value
with missing identity or comparability attestation, incomplete run, or
selected producer uncertainty remains an incomparable descriptive value.

## Read the resulting windows

The JSON includes all bounded ordinal run and series observations, with
scope slots and time relative to the first receipt. Consecutive
**comparable observed values within the same declared scope** are paired.
Each window records the two observation slots and the number of intervening
uncompared receipt slots. Different scope records, missing or unknown
observations, and unverified identity are not guessed. No output can
establish continuity between two capture points, even adjacent ones.

For the latest run's scope, use the last applicable **caller-marked**
reference observation when available (prefer the shared reference
candidate). Otherwise the first comparable observation is a numerical/
categorical reference only, explicitly *not known good*. The report shows
the first observed exact departure from that value and its last earlier
comparable equal point; later recorded return-to-reference and additional
departures are separate observations. Missing latest evidence is not a
return. Changes are exact observations, not statistical effects, threshold
violations, a fix, an estimated commit onset or intermittent test failure.

The prior baseline candidate for the latest target run is only the latest
earlier caller-marked run with matching scope, explicitly complete receipt
and comparable observations for **all required series**, which must also
be comparable in the latest target. A later marker with missing required
evidence does not override an earlier eligible one. The tool never assigns
a known-good marker from a passing-looking report. Optional series keep
their own incomplete evidence and may have another comparison reference.
It cannot certify the caller's good marker or instruct a rerun.

The largest numeric movement is ranked *within that declared series*.
The top grouped interval view identifies windows with the largest count of
selected changed series, not a total magnitude, severity score or causal
correlation. Two unrelated measurements are never added or equated.
Markdown retains twelve series and five top windows for quick local review;
JSON retains every bounded series, observation and comparable window,
and twenty grouped interval summaries with explicit omitted count.

## Bounds, privacy and verification

This source-only preview imports the existing PR-health safe JSON reader,
metric vocabulary, and output-stream quarantine helpers from the tested
source-preview tree. It reads only the explicitly named regular input
file, rejecting links, devices, remote paths, duplicate JSON keys,
non-finite values, malformed structure or unsupported receipt fields.
Limits include 8 MiB JSON, 120 runs, 32 declared series, bounded embedded
PR-health rows and exact numeric inputs. Output contains fixed vocabulary,
counts, anonymous ordinal references and selected numeric/category
observations, not arbitrary names, paths, report excerpts or revision
hashes. Even aggregate numeric information can be sensitive.

Exit 0 means advisory result emitted, including missing evidence or no
eligible reference. Invalid input or ordinary output failure exits 2;
nothing decides a gate. No file changes, subprocess or network use occur
at runtime. No default gate, policy or merge decision.

The checks exercise observed intervals with missing/unknown receipts,
scope/identity drift, conflicting or invalid saved PR-health projections,
actual prior marker selection, exact decimal arithmetic, chronological
ordering, privacy and bounded stress. They do not establish user adoption,
real-world history authenticity, browser behavior or production performance.
