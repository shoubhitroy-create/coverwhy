# Local aggregate history (candidate)

The `coverwhy-history` command adds a durable, local SQLite ledger for saved
coverage and JUnit results. Unlike one-off comparisons, you can record successive
runs in different processes and examine a selected project/branch/scope over
time. No server, account, credentials, network calls, raw-report storage or
telemetry. It is not a hosted CI integration, source coverage overlay, artifact
store, or replacement for existing native CI gates. Use a trusted local
filesystem; do not import database files from strangers, run external SQLite
clients concurrently, or allow unrelated processes to replace the database,
lease, sidecars or input files while the command runs.

## Start a history

Use the candidate's installed `coverwhy-history` entry point (or `python -m
coverwhy_history` from the matching checkout). Initialization uses the legacy v1
schema by default; opt in to named flags as described below. Both recognized
schemas have the same application ID and transactional records. Initialization fails if the path exists;
choose a new path in a trusted directory. New database files use mode 0600 on
POSIX (on Windows rely on your directory ACL). The store uses rollback-journal
SQLite, not WAL. **Reserve its namespace:** the `-journal`, `-wal`, `-shm` siblings
and `.coverwhy-history.lock` lease cannot be used for reports or unrelated files.
Every CLI operation, including read-only queries, requires a trusted **writable**
parent directory for a transient exclusive lease; concurrent CoverWhy operations
wait up to 15 seconds rather than interfering with a writer. Reports and database
files cannot alias those reserved paths, and hardlinked database files are refused.
The CLI refuses existing unexpected sidecars (even dangling symlinks), stale leases
or unsupported WAL-mode headers rather than asking SQLite to automatically recover
or delete something unrelated. A crash may leave an old lease/journal. Stop any
active users and inspect/recover a trusted copy or backup before trying again; the
CLI never removes an ambiguous file. A lease is removed only when its original
inode and token still match. Back up the database after writers close, and keep the
file under your own retention policy. No automatic expiry,
mutation, or deletion; do not commit it to a public repository.

```sh
coverwhy-history init --db history.sqlite
coverwhy-history record --db history.sqlite --project demo --branch main \
  --scope unit-linux --run-id run-1 \
  --commit aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --observed-at 2026-01-01T00:00:00Z --ci-state passed --complete --reference \
  --coverage old/lcov.info --tests old/results.xml
coverwhy-history record --db history.sqlite --project demo --branch main \
  --scope unit-linux --run-id run-2 \
  --commit bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb \
  --observed-at 2026-01-02T00:00:00Z --ci-state failed --complete \
  --coverage new/lcov.info --tests new/results.xml
coverwhy-history trend --db history.sqlite --project demo --branch main --scope unit-linux
```

These are synthetic identifiers/times; replace them with your permitted report
paths and caller-supplied metadata. Coverage accepts a single saved Go profile,
coverage.py JSON, LCOV, Cobertura, explicitly selected native gcov intermediate JSON v2 or native ungrouped JaCoCo XML; tests accept a single compatible JUnit XML
file (not a dashboard or TRX). Files must be regular, non-symlink files no larger
than 32 MiB. Multiple shards must already have been combined correctly; this
command does not merge reports. It stores only aggregate coverage and test
record counts, format, completeness state and explicit run metadata. It never
stores test identities, failure messages, report paths, source code or raw report
bytes. Project/branch/scope/run labels, commit IDs, timestamps and aggregates may
still be private; choose opaque labels without PII and do not share the output or
database without permission. On a failed parse, the command fails and leaves the
ledger unchanged; inspect a permitted report with the existing native analysis
commands for detailed diagnostics.

Supply a full 40/64-digit hexadecimal commit ID and an explicit UTC second
resolution timestamp. Labels must be bounded ASCII IDs; `scope` is your stable
identity for the same collection settings, flags, runner and workload. Change
this label when the selected population/collector settings change. Git ancestry,
commit membership, actual CI status and completeness are not independently
verified. Only use `--complete` when you can attest the intended reports are
complete and comparable; a passed job alone is not sufficient. Report-level integrity issues, any coverage parser note (including summary/identity
warnings and potentially benign notes), duplicate or unknown JUnit records, zero
coverage denominator or omitted reports are not clean observations. History marks
a noted coverage report incomplete and withholds percentage and trend/reference
claims. It deliberately stores no raw parser note text; inspect a permitted report
with the native comparison tool for the specific warning. Existing test and coverage gates
remain authoritative. Failed CI runs may be stored and compared if the caller
attests completed comparable collection and the parser's observations support
it; they are never eligible baseline references.

For a run with neither report, explicitly record its gap rather than silently
skipping it:

```sh
coverwhy-history record --db history.sqlite --project demo --branch main \
  --scope unit-linux --run-id missing-run \
  --commit cccccccccccccccccccccccccccccccccccccccc \
  --observed-at 2026-01-03T00:00:00Z --ci-state failed --no-reports
```

The legacy (unflagged) unique key is project, branch, scope and run ID. Repeating precisely the
same stored aggregate observation and caller metadata is idempotent. A conflict
for that key is rejected; use a different run identity for a real separate run,
even if the commit is the same. This is aggregate equality, not raw report byte
identity. Distinct CLI operations serialize through the namespace lease and SQLite transactions.
Queries read the database in read-only mode, but create and release their transient lease.

## Read trends and locate an earlier explicit reference

`trend` outputs deterministic JSON. It returns the latest 1,000 observations by
default, displayed chronologically; optional `--since` (inclusive), `--until`
(exclusive) and `--limit` 1–1000 bound the query. It explicitly flags truncation.
Each row gives exact integer counts, a display-only percent when measurement is
observed, and adjacent deltas when both observations are reported with matching
formats/series and both complete attestations. Same-time groups suppress delta
order rather than guessing. Missing/incomplete evidence, a different format or
unattested completeness suppresses deltas. The code never bridges a recorded
gap. No similar-name inference, branch folding, automatic interpolation, source
line/identity claim, or causal conclusion. A rising fraction can accompany an
unchanged number covered and a shrinking denominator; the delta exposes both
counts and the denominator/file-count signals. The output does not assert that
any specific tests passed or disappeared, or that equal counts imply equal scope.


### Compare explicitly selected historical endpoints

Use `compare` when you want the net difference between two specific runs, not
only the adjacent changes in a trend. For example, compare the start and end
of a release cycle, even if other records are present between those runs:

```sh
coverwhy-history compare --db history.sqlite --project demo --branch main --scope unit-linux \
  --base-run-id run-1 --head-run-id run-2
```

The result is separate `coverwhy-history-endpoint-comparison-v1` JSON with
both selected observations, exact endpoint count and percentage-point deltas,
and the number of recorded observations **strictly between** their timestamps
in that same series. The base must be earlier than the head; tied times,
reversed time order and missing selected endpoints yield explicit statuses and
no deltas. Both reports must be observed and marked complete, and coverage
formats must match. Evidence restrictions are applied separately to coverage
and test deltas. An optional `--flag` selects a named-suite series in a v2 DB.

By default, a valid endpoint query returns exit 0 even when its selection or
metric-family evidence is not comparable. For a caller that requires an actual
delta before using the result, explicitly opt in:

```sh
coverwhy-history compare --db history.sqlite --project demo --branch main --scope unit-linux \
  --base-run-id run-1 --head-run-id run-2 --require-comparable coverage > endpoint.json
```

The option requires a delta with `status: observed_delta` in the requested
family. Bare `--require-comparable` (or `--require-comparable any`) requires at
least one of coverage or tests; `coverage` and `tests` require that one family,
and `both` requires each. A caller needing coverage specifically should choose
`coverage`, not `any`, because a valid test-record delta does not make
incompatible coverage comparable. If the requirement is not met, exit 2
is returned **after emitting the same endpoint JSON** with independent family
statuses. Missing endpoints, tied or reversed timestamps, unavailable reports
and incomplete/unattested evidence therefore cannot be mistaken for a
successful required comparison. Invalid selections or query errors also
return 2 and may have no JSON. Without the option, the existing behavior and
JSON bytes are unchanged.

This is evidence availability, not a coverage threshold or CI quality gate.
An observed coverage decline or adverse test-record delta still satisfies the
comparison requirement. Keep the native test exit status and configured
coverage gates responsible for quality decisions.

This is an endpoint difference, not a continuous trend or verified release
trajectory. It does not bridge gaps in `trend` or `audit-trend`: intermediate
runs might be missing, incomplete, or changing in either direction, and even
zero intervening records cannot establish that no other runs occurred. The
caller chooses both IDs; neither ancestry nor completeness is inferred. Use
`audit-trend` to reconcile an expected inventory when the actual timeline is
important. The existing offline history page and history-exchange preview still
consume their respective trend exports, not this new endpoint schema.


### View the same aggregate history locally

Save a v1 trend export without changing the database:

```sh
coverwhy-history trend --db history.sqlite --project demo --branch main --scope unit-linux > history.json
```

Use UTF-8 output. In Windows PowerShell 5, replace `> history.json` with
`| Out-File -Encoding utf8 history.json`.
Open [the offline history page](history.html) from the matching source checkout.
For the installed candidate, get the local file URL:

```sh
python -c "from pathlib import Path; import coverwhy_workbench_assets as a; print(Path(a.__file__).with_name('history.html').resolve().as_uri())"
```

Open that URL in your browser, then select the saved JSON file. Up to 1,000
observations and 8 MiB of versioned v1 trend JSON are read locally; no SQLite,
raw reports or other schema are accepted. The view checks the aggregate counts,
order, percentage rounding, and adjacent delta consistency. It does not
authenticate the caller's metadata or attest the actual measurement scope.
Missing/incomplete observations are not plotted as zero; independent fraction and
count bars are per observation, and different report formats are not compared.
The view uses no server, external assets, browser storage or telemetry; use
Clear history to remove the current file's contents from the displayed page.
Private labels and aggregate metrics still deserve the same care as the export.

### Locate an earlier explicit reference

```sh
coverwhy-history baseline --db history.sqlite --project demo --branch main \
  --scope unit-linux --family coverage --format lcov --before 2026-01-02T00:00:00Z
```

Lookup only selects caller-marked `--reference` observations whose native CI was
reported passed, completeness attested and selected evidence fully observed.
`--before` excludes the specified instant. For coverage use the exact format;
for JUnit use `--family tests` without a format. `--commit FULL_SHA` can require
an exact recorded revision. Ambiguous equally recent eligible rows, no eligible
row, or a 10,000-reference scan limit return an explicit status and never invent
a baseline. The resulting observation is aggregate metadata, **not** a raw
baseline report and not proof of Git ancestry, validity or merge readiness. For
raw baseline bundles see the existing `coverwhy-baseline` command.

Exit 0 normally means a JSON result (including a gap or unavailable reference); exit 2
means invalid data/arguments, conflict, local database operation failure, or
an unmet opt-in comparison requirement as described above. This
is diagnostic history, not a new CI gate. Native test and coverage gates remain
responsible for pass/fail.

## Scope and verification

The feature covers durable local branch/run records, same-scope aggregate
trends, explicit missing evidence and reference metadata. It does not provide
Codecov's hosted cross-repository dashboard, per-file source overlays, automatic
Git/CI ancestry selection, pseudo-base/carryforward, team-level access or
individual test history and flakiness analytics. There is no long-running
server, hosted CI test or claim to full Codecov parity. Regression tests in
`test_coverwhy_history.py` invoke the CLI with synthetic, non-PII fixtures and
check the boundaries above.


## Optional named-suite history and historical references

A named flag is a caller-assigned suite/workload label, such as `unit` or
`integration`, not a file path filter or a component. Use the same project,
branch, collection/configuration scope and flag for a comparable sequence of
reports. Two flags can overlap in their measured source; their aggregate counts
must not be added together. If code membership, instrumentation or collection
settings change, use a new scope (or a new flag for a renamed workload). A
same-named flag does not prove source identity, equivalent Git ancestry, or
identical tests. No source lines, paths or raw coverage data are retained.

Opt in explicitly for a new DB, or migrate a trusted existing v1 DB:

```sh
coverwhy-history init --db flagged-history.sqlite --flags
# Alternatively, back up your closed v1 database first, then:
coverwhy-history migrate --db history.sqlite
```

Migration takes the existing namespace lease, verifies the recognized v1
schema, and transactionally adds a distinct `flag_runs` table and index. All
legacy `runs` rows, their keys, and legacy CLI/JSON meaning are preserved; they
are **not** assigned to any flag by inference. `migrate` on an already-v2 store
is idempotent. Commands using `--flag` require v2. Unflagged commands operate
only on their original namespace and retain the v1 output schema even in a v2
DB. An older binary that recognizes only v1 will refuse the v2 DB; keep your
backup and use the matching newer candidate, not a manual schema downgrade.
Same lease/sidecar safety applies, including refusing ambiguous recovery files.

Record flags separately with the same run ID, exact commit and a shared UTC
snapshot timestamp for that collection. Each flag has its own immutable
aggregate observation key `(project, branch, scope, flag, run_id)`.

```sh
coverwhy-history record --db flagged-history.sqlite --project demo --branch main \
  --scope linux-v1 --flag integration --run-id run-1 \
  --commit aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --observed-at 2026-01-01T00:00:00Z --ci-state passed --complete --reference \
  --coverage integration/lcov.info
coverwhy-history record --db flagged-history.sqlite --project demo --branch main \
  --scope linux-v1 --flag unit --run-id run-2 \
  --commit bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb \
  --observed-at 2026-01-02T00:00:00Z --ci-state passed --complete \
  --coverage unit/lcov.info
# Only if the integration job was intentionally not run; not for a failure,
# unknown timeout, lost report or missing upload:
coverwhy-history record --db flagged-history.sqlite --project demo --branch main \
  --scope linux-v1 --flag integration --run-id run-2 \
  --commit bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb \
  --observed-at 2026-01-02T00:00:00Z --no-reports --omitted
coverwhy-history trend --db flagged-history.sqlite --project demo --branch main \
  --scope linux-v1 --flag integration
```

The intentionally omitted record must have neither report, neither complete nor
reference attestation, and unknown CI state. `--omitted` is the caller's explicit
assertion; an ordinary missing/failed gap is **not** an intentional omission.
`trend --flag` or `baseline --flag` returns only that named series, with v2
schema, `flag`, and `omitted` fields. A recorded omission remains a gap in every
trend. The standard `baseline --flag` query still selects earlier explicitly
marked references under the existing baseline semantics; never treat it as a
current report.

For a specified exact run, inspect an explicit list of expected flags:

```sh
coverwhy-history flag-evidence --db flagged-history.sqlite --project demo --branch main \
  --scope linux-v1 --run-id run-2 --commit bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb \
  --observed-at 2026-01-02T00:00:00Z --format lcov \
  --expected-flag unit --expected-flag integration --reference-max-age-seconds 86400
```

This distinct, read-only JSON schema
`coverwhy-local-flag-evidence-v1` inspects 1–32 unique supplied flags (not an
independently authenticated inventory or proof that no other flags exist).
Actual coverage requires an observed, passed, complete current record with the
exact requested run identity and format. Missing, failed, untrusted or
incomplete current evidence is `unknown`; `current` is null. Omitted evidence
has `current` null regardless of prior history. Without
`--reference-max-age-seconds`, no historical reference is returned at all. With
an explicit bounded age (1–7,776,000 seconds, at most 90 days), only the
immediately preceding unique observed-in-time record of an intentionally
omitted flag may be shown as `historical_reference_only` if it is a marked,
passed, complete, observed same-format reference in the exact flag/branch/scope.
A failed, ordinary gap, incomplete, unmarked, same-time ambiguous, second
intentional omission, wrong-format or stale immediately prior observation blocks
older fallback. Each historical reference displays the distinct origin run ID,
origin commit, origin observed timestamp, age in seconds and historical coverage
counts. It never sets `current` or mutates a DB record. Actual observations
show their own run/commit/time separately. The output's
`aggregate_current_coverage` is always null: even two observed flags can overlap
and missing or omitted flags cannot be reconstructed. There is no carryforward
merge, gate, source validation, deletion/rename inference, CI upload integration,
or favorable aggregate. Exit 0 means the read-only query completed, not a CI
success, completeness certificate, or proof that the older report still
represents current source. Keep your native gates authoritative.

## Audit a trend against the CI runs you expected

Ordinary `trend` compares adjacent **stored observations**, not necessarily
adjacent builds. If CI ran A, B, C but the history collector missed B entirely,
`trend` can show a delta from A to C. To check this, get the complete expected
run list for the selected project/branch/scope from your CI records. Pass each
run's ID, full commit and UTC observation timestamp (the same timestamp convention
used when recording it). Optionally select one named flag with `--flag`.

```sh
coverwhy-history audit-trend --db history.sqlite --project demo --branch main --scope unit-linux \
  --expect run-A aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 2026-01-01T00:00:00Z \
  --expect run-B bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 2026-01-02T00:00:00Z \
  --expect run-C cccccccccccccccccccccccccccccccccccccccc 2026-01-03T00:00:00Z
```

The separate versioned JSON result gives one row per expected run. If B is absent,
its observation is null (not zero); the A→B and B→C deltas are withheld.
An ID recorded under a different commit or timestamp is a mismatch; it never
substitutes for the requested run. Additional records within the inclusive time
window are listed and suppress the comparisons they interrupt. Tied observation
times also suppress order-dependent comparisons. Other branches, scopes and
flags do not fill gaps. A row with a matching identity can still have uncollected
or incomplete reports; each metric family independently retains the ordinary delta
rules. Even `inventory_status: matched` does **not** certify a passing or healthy run.

The inventory is caller supplied; if CI and the inventory both omit a run, no local
comparison can detect it. Distinct IDs and full provenance are required, including
unique attempt IDs for retries. Both input and in-window ledger records are capped
at 1,000. An overfull recorded window yields `window_over_limit` and no partial
comparisons; split the interval. Exit 0 means a JSON result, not CI success.
This command neither discovers remote runs nor writes missing rows. Its JSON is
not a legacy viewer export. No database migration is needed for unflagged series.

## Native gcov v2 aggregate history (private candidate)

Record a saved GCC/gcov v2 intermediate JSON report, raw or a single gzip
member, using explicit `--format gcov-json`. Auto-detection is unchanged.
History counts only unique reported physical source lines: a positive count
is an executed line, not proof of full block or branch coverage. Duplicate
C++ instantiation rows are not collapsed into a physical-line score. A
report with no measured line identities is rejected; explicitly use
`--no-reports` to record an absent observation. Zero executed with a nonzero
measurement is a real observed zero. Native JSON v1 remains outside history.

Only same-format, observed/complete-attested records may yield an aggregate
difference. History stores aggregate counts, not source or branch identities.
Its local HTML viewer labels gcov counts as reported physical source lines.
Local portfolio endpoints and checkpoints accept the distinct
`gcov-source-lines` cohort; this does not provide new coverage gates,
producer provenance or hosted support.

## Native ungrouped JaCoCo history (private candidate)

Use `coverwhy-history record --format jacoco --coverage saved/jacoco.xml`
with the existing explicit project, branch, scope and run metadata. The
native parser interprets measured source lines: a line with a covered
instruction is covered, not necessarily fully covered in branches or
instructions. Existing parser notes or incomplete source evidence withhold
the observed percentage. Named groups are not implicitly mapped, and
`jacoco` and `jacoco-grouped` histories remain distinct report formats.
Use the separate mapped grouped workflow below for multi-module reports.

The existing complete-attested same-format requirements apply to trend,
baseline (`--format jacoco`), endpoint comparison and history exchange.
The page labels values as JaCoCo reported source lines. No new policy,
portfolio, automatic detection or hosted integration is introduced by this
change. Native JaCoCo 0.8.16 retained source reports verify the ordinary
single-module line observations 5/7 to 9/11 against their root LINE counters.

## Native JaCoCo grouped aggregate history (private candidate)

Use the exact caller-supplied display alias map also used by
`coverwhy-jacoco-groups`. Derive a history series key from the native report
and that map:

```sh
coverwhy-history jacoco-scope --coverage saved/grouped.xml \
  --jacoco-mapping saved/group-aliases.json --collection java-main
```

Copy the returned `scope` (a `jacoco-grouped:<digest>:<collection>` label)
to the normal record command. Choose a stable collection label, maximum 48
characters. Each saved grouped report must supply its own matching map.

```sh
coverwhy-history record --db history.sqlite --project demo --branch main \
  --scope SCOPE_FROM_JACOCO_SCOPE --run-id run-1 --commit FULL_SHA \
  --observed-at 2026-01-01T00:00:00Z --ci-state passed --complete \
  --format jacoco-grouped --coverage saved/grouped.xml \
  --jacoco-mapping saved/group-aliases.json
```

The returned digest binds the canonical mapping digest and the sorted
group-qualified reported source membership, **not** authenticated source
identity, run integrity, producer provenance, or independent module
execution. Counts are aggregate native reported lines: two distinct groups
reporting the same source filename remain two separate reported members.
Only explicitly selected XML and mapping are opened; source paths named
inside the report are never opened. History stores the aggregate and scope
digest, not raw XML or member labels. The native XML remains unchanged. No class/method/instruction or
branch counts are inferred in history.

A changed mapping or group/source membership generates a different scope;
recording it into a prior series is refused. Query `trend`, `compare`,
`baseline --format jacoco-grouped` and history exchange with the exact stored
scope. The same declared file members can change their measured denominator;
the existing history delta explicitly records that change. A complete
attestation remains a caller assertion. Whole-report history only: this
does not add grouped flag references, policy or hosted integration. The local
history page labels the counts accordingly. Offline portfolio endpoints and
checkpoints accept the separate `jacoco-group-lines` unit only with this
exact unflagged mapping/member scope; generic, Go and GCOV counts are not
blended. A new mapping/member series cannot silently carry forward.
