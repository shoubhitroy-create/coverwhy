# Local test analytics window comparison (source-only experimental preview)

Generate two **full** `coverwhy-local-test-analytics-v1` exports, using the
[source-only local JUnit analytics preview](local-test-analytics-preview.md).
Select an earlier window and a later window of nonoverlapping saved report
executions with the same intended project, collection, runner and timing
settings. Keep all expected reports available in each window. Export with
`--limit 100` (maximum) so all exact identity and suite rows are present:

```sh
python -m coverwhy_test_analytics --same-scope --limit 100 --json b1.xml b2.xml b3.xml > baseline.json
python -m coverwhy_test_analytics --same-scope --limit 100 --json h1.xml h2.xml h3.xml > candidate.json
python -m coverwhy_test_analytics_compare --same-scope --disjoint-windows baseline.json candidate.json
python -m coverwhy_test_analytics_compare --same-scope --disjoint-windows --json baseline.json candidate.json
```

For a local interactive view, save the comparison JSON to a file:

```sh
python -m coverwhy_test_analytics_compare --same-scope --disjoint-windows --json baseline.json candidate.json > comparison.json
```

Open [the standalone offline test-window dashboard](local-test-window-comparison.html)
from the matching source checkout and choose `comparison.json`. No server,
account, network, telemetry, or browser storage is used. Cohort counts,
available versus excluded timing observations, one-sided identities, local
run slots and per-test duration drill-down remain explicit. It accepts only
bounded, consistent comparison result JSON, including valid blocked or
rejected comparison results, not the input window exports or raw XML. A
local JSON result does not authenticate the underlying executions or prove a
causal/statistically significant regression. It is a source-only preview,
not a packaged or hosted dashboard.

### Inspect the actual saved outcome sequence

To inspect per-test outcomes in the caller's supplied order, export the
explicit local trajectory schema rather than reconstructing a sequence from
counts:

```sh
python -m coverwhy_test_analytics_compare --same-scope --disjoint-windows --outcome-trajectory --json baseline.json candidate.json > trajectory.json
```

Open the same offline dashboard, select `trajectory.json`, and open a test.
The earlier and later panels now list the original validated outcome state of
each supplied slot, including missing records, skipped/unknown outcomes,
ambiguous identities, and retry-marked raw outcomes. A repeated exact report
is marked as a duplicate of its earlier slot, not another passing observation.
A one-sided identity has a trajectory only for the window in which its
identity was observed; the other window has no inferred sequence. If the
whole-window comparison is blocked, rows and their trajectories remain
withheld. Older comparison JSON is still accepted, but shows only counts and
an honest prompt to regenerate trajectory evidence; order cannot be inferred.

The optional schema `coverwhy-local-test-window-comparison-trajectory-v1`
adds these ordered states directly from the validated input export, not from
timing summaries. It preserves comparison statuses, row limits and all
cohort/count/denominator decisions. Explicit report file labels are omitted
**after** complete exact identity matching, with distinct comparison-local
numbered identity slots even if displayed test/class/suite labels coincide.
No new paths, raw XML, execution timestamps or raw per-run timings are
included. Other report-provided labels may still contain sensitive strings;
this is not a sanitized sharing format. The dashboard hides explicit file
labels in older comparison JSON unless deliberately revealed on a selected
row. No historical timing or causal flakiness is inferred from a slot color
or outcome change. The default comparison JSON schema and text output do not
change; the new option requires `--json`.

The two positional JSON files are **earlier baseline then later candidate**.
`--same-scope` asserts comparable project and settings. `--disjoint-windows`
asserts the two ordered windows' selected executions do not overlap. These
are caller assertions, not verified execution identity or ordering. The
exports deliberately omit report digests and verified timestamps, so this
adapter cannot authenticate distinct executions, overlapping raw runs or
which window occurred first. Even equal window JSON projections cannot
establish separate execution evidence and are blocked even if their display
limits or local row ordering/slot labels differ cosmetically. Never claim a
new independent test execution because the JSON bytes differ. This tool reads
only the two explicitly selected stable bounded local exports, not their
raw XML, source paths, credentials or project code, and never uploads data.
It does not replace native CI gates or offer hosted Codecov parity.

## Cohorts and admissible evidence

The adapter validates the frozen `coverwhy-local-test-analytics-v1` schema,
counts, exact identity/suite row keys, run slots, duplicate-of references,
state sequences, retry/outcome counts, raw-record count bounds and supported
percentile projections. Unknown/malformed schema and duplicate JSON keys,
ambiguous repeated identity/slot keys, clipped display identities and omitted
test or suite rows are rejected. If an export cannot carry its full identity
cohort within the original preview's 100-row maximum, select a truly
comparable smaller intended scope and generate both exports again. The
adapter never guesses the missing cohort. It does **not** reconstruct or
independently verify already exported raw timing samples, median/tail
measurements or CI artifact authenticity; this is a consistency check of saved
structured aggregate evidence.

Matching uses the complete exact reported suite hierarchy (kind/name/package),
classname, file and testcase name, not export-local slot number or clipped
text. Names that appear in only one window are explicitly one-sided
observations, not evidence of test addition, deletion or changed identities.
Counts include baseline/candidate cohort sizes, exact matched identities,
one-sided identities, and matched known adverse/known pass-or-adverse
observations by window. These latter observations exclude skips, retries,
unknown/ambiguous, missing, partial/unavailable and duplicate record slots;
they are descriptive and cannot establish test flakiness or future risk.
Partial or unavailable **whole report slots**, fewer than two structurally
observed distinct reports per window, no exact matched identities or an
identical export projection block the entire comparison. Valid blocked
windows retain their cohort and run-slot summaries, but no matched timing
claim or pooled known-outcome comparison is emitted.

## Timing comparison

The eligible **matched timing denominator** counts only identities with an
unambiguous positive, non-retry passing duration in every structurally
observed distinct slot in both available windows, with at least three such
samples per window. Duplicate byte-content slots inside an export are not
additional samples. Missing, skipped, failure/error, unknown, retry-marked,
ambiguous, zero or absent timing evidence excludes that matched identity;
other eligible matched identities remain visible. A slower/faster candidate
requires a nonoverlapping observed duration range (candidate minimum strictly
above baseline maximum, or the reverse), a p50 change of at least 50% and
0.1 second. Tied or overlapping samples and smaller changes do not support
that candidate label. P95 and p50 deltas are descriptive when eligible; p95
is available only if both exports have at least 20 positive passing samples.
No absent value is treated as zero, no intermediate change from an earlier
window is inferred, and no claim of statistically significant or causal
regression or future failure probability is made. A non-candidate label does
not prove that performance stayed constant.

JSON schema `coverwhy-local-test-window-comparison-v1` exposes both original
run-slot summaries, matched/test observation cohorts, exact sample denominator,
reason counts, eligible slower/faster and no-separated-shift counts, and the
matched/one-sided rows. The original per-window slot IDs are explicitly scoped
to their respective input exports. `--limit` caps displayed rows per cohort
(default 20, max 100) while preserving full matched and one-sided cohort
counts. Text is a concise advisory summary. Local labels/file strings may be
private; review before sharing.

Explicit file size cap is 8 MiB per JSON export; the frozen source preview's
resource and row limits are validated. Strict JSON and integer/count types,
no part of the source filesystem is opened from exported identities. No
package or installed command changes. Exit 0 means an advisory comparison
with at least one eligible matched timing observation was emitted. Exit 2
means arguments/input validation failed, a whole window was blocked, no
matched timing evidence was available, or output failed. A valid blocked or
insufficient-evidence comparison is emitted explicitly to JSON/text; a
malformed input is rejected without exposing its contents. Exit codes do not
certify successful tests, statistically significant results or merge safety.
