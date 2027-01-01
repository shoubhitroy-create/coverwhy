# Local saved-JUnit test analytics (source-only experimental preview)

This is an experimental source-checkout command, not a released CLI or a
hosted test analytics replacement. The published `coverwhy-tests history`
continues to provide failure transition and timing-history diagnostics. This
new preview adds bounded distribution and recurrence observations by exact
test identity and exact reported suite path.

From the reviewed checkout with Python 3.9 or newer:

```sh
python -m coverwhy_test_analytics --same-scope monday.xml tuesday.xml wednesday.xml
python -m coverwhy_test_analytics --same-scope --json --limit 50 monday.xml tuesday.xml wednesday.xml
```

Supply **explicit local JUnit XML files ordered oldest to newest**. `--same-scope`
is mandatory: you are asserting these reports belong to the same intended
project, test selection, runner and comparable timing settings. No CI account,
credentials, artifact upload, project code execution or network is used. This
preview does not authenticate commits, timestamps, execution order, producer
settings, source or job identity, completeness, or actual independent runs.
Retain native test gates. Do not compare unrelated projects merely because
names happen to match. A file is read once using the existing stable anchored
local-file reader and parsed using CoverWhy's established bounded JUnit
identity/outcome reader. No project paths inside XML are opened.

## Grouped shard manifest

For comparable disjoint test partitions, use a local JSON manifest instead
of positional reports. Keep an explicit entry for every chronological run;
omit an expected shard's key when its report is missing, and use an empty
object for a wholly missing run. For example, save this as `runs.json`:

```json
{
  "expected_shards": ["alpha", "beta"],
  "runs": [
    {"alpha": "01/alpha.xml", "beta": "01/beta.xml"},
    {"alpha": "02/alpha.xml"},
    {"alpha": "03/alpha.xml", "beta": "03/beta.xml"}
  ]
}
```

```sh
python -m coverwhy_test_analytics --same-scope --group-manifest runs.json
python -m coverwhy_test_analytics --same-scope --group-manifest runs.json --json
python -m coverwhy_test_analytics --same-scope --group-manifest runs.json --show-shards
```

Paths are explicit local files; relative paths are relative to the manifest
directory, not the invoking shell. The manifest is at most 64 KiB, the
expected shard names are fixed, and 2–32 ordered runs with at most 32 total
expected shard slots share the existing report and identity budgets.
A missing, unavailable, duplicate or overlapping shard withholds all
longitudinal observations for that run. Raw per-shard facts remain visible
in grouped JSON (`coverwhy-local-test-shards-v1`). For a quick terminal
review, `--show-shards` adds each declared run/shard name and its observed,
missing, partial, unavailable or duplicate report state. Locate a missing
report and select its actual file; do not substitute a previous report.
An observed shard may still belong to a partial group (for example, when
another shard is absent or exact test identities overlap). The group-level
issue is not a claim about what caused the absent or overlapping records.
The option changes neither the default text nor any JSON output, and is
only available in grouped text mode. The existing positional
command and its JSON schema remain unchanged. Neither mode is a test gate:
exit 0 means at least one observed report (one complete group in grouped
mode) and output, not passing tests; exit 2 means invalid input/output or no
observed report/group. The manifest is caller-asserted scope and order,
not verified execution provenance. Keep native test exits separately.

## What the observations mean

- **Run slots:** observed reports are structurally supported and have recorded
  testcase totals. Declared count discrepancies, empty reports and suites
  with unchecked declared test counts are explicitly partial. Broken,
  unsupported, unavailable or resource-limited inputs remain unavailable
  slots. Partial/unavailable reports never contribute longitudinal samples.
  Known retry, unknown, ambiguous and duplicate-identity records remain
  explicit per-run raw outcomes; other unambiguous records can still be
  observed. Byte-identical selected copies are marked as duplicates of the
  first slot and do not supply additional samples; distinct bytes do not
  prove independent executions. A copy does not create a gap or new sample.
- **Identity:** grouping is exact suite path (including packages), classname,
  report-provided file and test name. Names are never clipped, normalized or
  matched by similarity. Only keys with at least one unambiguous record form
  longitudinal identity rows; ambiguous and unidentifiable records remain
  visible in run totals. Ambiguous occurrences of otherwise known keys are
  not paired. `identity_slot`/`suite_slot` are unique within this export;
  display text may be clipped after matching, with explicit flags. Slots are
  not stable external test IDs. Output includes local labels/file strings;
  review before sharing.
- **Recurrence and candidate alternation:** valid single-record pass, failure
  and error observations form the explicit known-sample denominator. A
  recurrent adverse candidate has at least two known failure/error
  observations. An **alternation candidate** has at least two adjacent
  pass-to-adverse or adverse-to-pass changes in one uninterrupted known
  segment of distinct report contents. Missing identity, skipped, unknown,
  retry-marked, ambiguous, partial and unavailable evidence breaks that
  segment. Retry-marked failures are visible as marked raw outcomes rather
  than independent attempts or ordinary single observations. Counts and
  candidates are descriptive; no verified flakiness, cause, future failure
  probability, test deletion or merge conclusion follows. Distinct byte
  contents do not establish independent executions.
- **Durations:** only positive seconds from known, unambiguous, non-retry
  passing records supply samples. Zero or absent durations are counted
  separately. The exact fixed-point nearest-rank p50 and p95 are descriptive,
  not extrapolated; p95 is withheld below 20 samples. Per-test timing trend
  needs a continuous positive passing series with at least three samples in
  each chronological half, using the first observed occurrence of each
  distinct byte content. The candidate shift requires nonoverlapping ranges,
  at least 50% and 0.1 second p50 change; ties/overlap and gaps do not support
  a trend. Timing environments remain caller-asserted. Suite statistics pool
  observed test-record samples across exact reported suite groups, not actual
  suite wall time. An empty suite path is labeled root records, not a guessed
  suite. `test_identity_run_slot_counts` counts one state per eligible
  identity and supplied slot, distinguishing repeated, partial, absent and
  unknown states; these are not execution record counts.

JSON (`coverwhy-local-test-analytics-v1`) includes every supplied run slot,
summary counts over the bounded analyzed identities, per-test state sequence
and distributions, and suite summaries. Test rows prioritize alternation
candidates, separated slower candidates, recorded adverse counts and observed
p95 (or p50 for small samples). Display is limited per table (default 20,
maximum 100); omitted row counts are explicit, with totals preserved. Text
is a concise local overview. Neither format is a CI verdict.

Bounds: 2–32 explicit files, 4 MiB per file, 16 MiB series bytes, 30,000 parsed
records, 4,000 usable exact identities, 8 Mi characters of repeated identity
text across accepted reports, and the established reader's XML limits. Excess
record/identity budgets mark remaining slots unavailable rather than silently
sampling a truncated series. No directories, globs, linked paths, raw
archives, unrelated dialects or cross-runner name mapping. Exit 0 means an
advisory was emitted with at least one observed report, **not** passing tests;
exit 2 means invalid arguments, output failure or zero observed reports. The
latter still emits an explicit evidence report when input arguments are valid.

This preview is deliberately source-only. It changes no installed command,
package, release manifest, hosted service, existing history behavior or gate.
Native runner controls and deterministic fixtures are tested locally; not a
claim of managed Codecov parity or real-world adoption.
