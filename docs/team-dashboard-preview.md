# Team coverage observations: shareable local HTML preview

This experimental source-only tool creates a self-contained HTML file from explicitly selected `coverwhy-history trend` or `coverwhy-history audit-trend` JSON exports. It does not change the existing history database, import histories, implement a shared server, add users, authenticate reports, or require deployment. It is **not** part of the published v0.8.0 CLI; the existing history commands are unchanged.

Starting with saved reports but no history database? Initialize one once first
(use `--flags` if you plan to record named flags). Set the shell variables to
your actual run identity, full commit, and UTC observation time:

```sh
python -m coverwhy_history init --db history.sqlite --flags
python -m coverwhy_history record --db history.sqlite --project app --branch main --scope unit \
  --run-id "$RUN_ID" --commit "$COMMIT" --observed-at "$OBSERVED_AT" \
  --coverage coverage.json --tests junit.xml --ci-state unknown
```

Repeat recording for each saved run with its actual metadata. Supply
`--ci-state passed` or `failed` only when known, and `--complete` only when
the intended scope was fully captured. Add `--flag integration` for a
separate named series. These are caller declarations, not verified executions.
The commands below require already recorded observations.

From the trusted private candidate source directory, create actual JSON files using the existing history command (replace the example labels with the exact context you recorded):

```sh
python -m coverwhy_history trend --db history.sqlite --project app --branch main --scope unit > unit.json
python -m coverwhy_history trend --db history.sqlite --project app --branch main --scope unit --flag integration > integration.json
python -m coverwhy_team_dashboard \
  --series app main unit - unit.json \
  --series app main unit integration integration.json \
  --output team-coverage.html
```

Each `--series` takes project, branch, scope, flag (a literal `-` for the unflagged series), and a selected JSON file. Named flag exports require the existing opt-in flag schema. The tool checks every record's context; a valid empty trend export is explicitly bound to the caller's selected context because the existing format has no context outside rows. An audited inventory includes context itself. The ordinary `--series` input supports those existing JSON schema versions, not arbitrary raw coverage reports or portable exchange JSON; see the explicit `--exchange` mode below. Repeated exports for one series require an explicit separate reconciliation; they are refused here rather than implicitly combined. Different branches, flags and scopes stay separate. Never sum their totals or infer a union.

To show expected run gaps, use the existing `audit-trend` command with one `--expect RUN_ID FULL_COMMIT YYYY-MM-DDTHH:MM:SSZ` per actual expected run. It reconciles only the caller's inventory and local records, not live CI. Missing/mismatched expected runs and unlisted records are displayed without invented coverage. Tied times, truncated windows, incompatible coverage formats, unavailable or incomplete evidence and unattested comparability do not produce new delta claims. Counts and deltas are rechecked against the existing history arithmetic. An attested scope is not an independent verification of test execution. Coverage numbers show statements for Go and lines for compatible line formats; changes in the denominator are displayed alongside covered counts. Saved JUnit testcase counts and observed outcomes are shown separately from caller-declared CI state; a recorded failure/error remains visible even if CI was declared passed. Counts are report observations, not a verified count of executed tests. Actual test execution, identity, coverage quality and complete capture remain unverified.

Open the resulting HTML intentionally in a browser. The document has keyboard-accessible series links, captioned and labelled tables, horizontally scrollable narrow-screen tables, and does not fetch external CSS, scripts, fonts, or analytics. Ordinary aggregate-only views have no JavaScript. Optional file detail uses a fixed local filter/sort script; neither mode has a server, authentication or telemetry. You can choose to share or host the file, but this is a visible static document, not access-controlled collaboration. Use the appropriate private sharing channel. A `--title` string is escaped and public within the file.

By default, series and run identifiers are opaque presentation labels. `--show-labels` explicitly reveals project, branch, scope, flag, run IDs and full commit commitments. Do not enable it for unauthorised sharing; even the default UTC times and aggregates can reveal confidential information. The output never includes source paths, raw report records or input paths. The exporter validates then creates a new file without overwriting an existing file. Input files are bounded to 8 MiB each, up to 16 selected series with 5,000 expected/observed/unmatched record rows total. The input files are ordinary local selected files, not an authenticated history store.

Verification (controlled samples, not adoption):

```sh
python -B -m unittest -v test_team_dashboard
# Optional local browser smoke test using an installed Chromium binary:
COVERWHY_TEAM_BROWSER=/path/to/chromium python -B -m unittest -v test_team_dashboard
```

The suite generates actual history exports with the existing history CLI using small controlled coverage profiles. It exercises valid trend and audit, gaps, unlisted and mismatched run commitments, tied/truncated time ordering, scope/branch/flag mismatch, duplicate identities/series, forged counts/deltas, escaped Unicode title, default privacy, and refusal to overwrite. The optional real-browser test verifies local rendering, accessible headings/navigation/table structure, mobile scrolling and no external page requests. No independent user trial or hosted CI claim.

## Explicit portable history exchange input

With the separate experimental source-only `coverwhy_history_exchange.py`
preview available, reconcile saved aggregate exports for **one exact context**
first. Then explicitly select the resulting `coverwhy-history-exchange-v1`
JSON for rendering:

```sh
python -m coverwhy_history_exchange --project app --branch main --scope unit member-a.json member-b.json > reconciled.json
python -m coverwhy_team_dashboard --exchange app main unit - reconciled.json --output reconciled.html
```

Use `--flag NAME` in the exchange command and `NAME` in the dashboard
context for named flags. `--exchange` can coexist with `--series` only for
**distinct** project/branch/scope/flag contexts; duplicate contexts are
refused, never implicitly merged. Ordinary `--series` still accepts only
existing trend/audit exports. Without the optional exchange module, ordinary
inputs remain independent and the new mode fails closed.

The adapter checks bounds, context, canonical run and claim metadata,
selected observation digests against their available aggregate bodies,
row state/order and derived deltas using the exchange's explicit state
machine. Withheld alternatives have only digest commitments, not their
original observations; no signature, authenticity or independent contributor
claim follows. Distinct normalized export counts are not counts of users or
CI runs. Explicitly recovered run records are labelled as reconciliation of
saved claims, not newly observed execution. Conflicting commitments,
unavailable expected runs and uncertain order remain explicit; adjacent
comparisons never bridge those gaps. Uniquely selected incomplete or
unattested records show available saved observations as noncomparable;
conflicting alternatives never display guessed metrics. Claim digests and
conflicting original bodies are not published in the HTML. Default private
label handling remains unchanged.

## Optional repository → branch → run → file drill-down

Aggregate history and exchange exports do not contain file identities or
line coverage. They cannot reconstruct missing files or source-level
evidence. Attach an explicitly selected, separately saved policy v2 snapshot
for a selected run if you have one. Capture that snapshot at the corresponding
source revision using the private candidate's existing policy command, with
your actual coverage policy config and saved reports. For example:

```sh
python -m coverwhy_policy --config coverwhy.json --commit "$COMMIT" \
  --advisory --save-snapshot run1-snapshot.json
python -m coverwhy_team_dashboard \
  --series app main unit - unit.json \
  --detail app main unit - run1 unit run1-snapshot.json \
  --output team-files.html
```

Each `--detail` supplies the same project, branch, scope and flag context,
then the exact saved run ID, the snapshot flag name, and the selected snapshot
file. Repeat for other selected runs; this also works with `--exchange`.
The snapshot flag must exactly match a named history flag; unflagged history
accepts only a single-flag snapshot, explicitly selected by its flag name.
The snapshot's declared commit, format, covered/measured totals and file count
must match the saved history observation. Unavailable or conflicting runs
cannot have attached detail, and historical carried flags are rejected.
This is a consistency check, not proof of snapshot/report provenance or
independent execution; matching totals do not authenticate scope.

Open the repository, branch, series, run and file disclosures using mouse or
keyboard (Enter/Space). The normal file view displays measured uncovered counts and
saved line coordinates (or Go statement block coordinates), not unmeasured
lines or repository-wide file inventory. If source/measurement digests are
unavailable, coordinate evidence is withheld. Incomplete or unattested
evidence remains explicit. Missing runs and runs without selected snapshots
show that file inventory and missing-file counts are unknown. Bounds: 32
attachments, 8 MiB per snapshot, 32 MiB total, up to 4,000 files and 200,000
coverage cells per selected flag. At most 100 file rows per run and 100 cells
per file, with 10,000 displayed cells overall; omitted row counts are explicit.

By default no source files are read; live Git directories or report references
are never read by the dashboard. Snapshot contents are validated using the
existing saved policy snapshot reader, after a bounded single capture of the
selected file. Source text is not embedded unless the explicit overlay below
is selected; source digests are never embedded and file paths are hidden by default.
`--show-labels` additionally reveals saved file paths if deliberately selected.
Even anonymous measured coordinates and counts can be sensitive. This remains
a local static preview, not a hosted repository browser, access-control
service, or authenticated CI record.

### Optional explicit selected source overlay

For a small saved line-coverage file, the dashboard can additionally show
explicitly selected local source text alongside the saved line status. This is
opt-in and requires both the selected run snapshot and `--show-labels`:

```sh
python -m coverwhy_team_dashboard \
  --series app main unit - unit.json \
  --detail app main unit - run1 unit run1-snapshot.json \
  --source-overlay app main unit - run1 src/example.py selected-example.py \
  --show-labels --output team-source.html
```

The source overlay supplies the same selected series and run, the exact saved
snapshot file path key, then a separate explicitly chosen local source file.
The dashboard does not open the saved path or report reference. It captures the
chosen source bytes once and verifies that their SHA-256 matches both validated
saved source and measurement digests. Complete scope-attested observed line
coverage is required; Go block snapshots, carried/incomplete records, files
outside the displayed snapshot set and mismatched source revisions are refused.
The bounded plain UTF-8 LF/CRLF source must have no more than 200 lines and
64 KiB, with at most four explicit overlays. Only printable source characters
and tabs are supported. Saved measured line numbers must
fit the source. The local read-only table shows covered, measured uncovered and
**not in measured report (unknown)** as distinct text states, not guesses about
execution of unreported lines. The summary lists raw covered, measured uncovered
and unknown counts. Open the measured-uncovered jump index with Enter/Space,
then choose an exact missed line and use its return link to the index. These
static links work without scripting, retain every original source row and
never include unknown or covered lines in the measured-uncovered index.
There is no source retrieval or coverage state inference from absent records.
Source text is embedded only in this deliberate
mode; review the resulting HTML before sharing. The ordinary snapshot view
without source overlays still embeds no source text or source digest. For explicit
attachments, the collapsed run summary counts its selected overlays and the
corresponding file summaries mark selected source availability. These are
attachment indicators, not additional coverage measurements. The file detail section also
provides direct links to each explicitly selected overlay, including its exact
selected project, branch, scope, run and file label. Activate a link with Enter
to expand the relevant disclosures and focus the source summary. If that file
was hidden by a file filter, only its own run’s filter is cleared; other runs
retain their filters. The links use the fixed local script; without scripting,
follow the fragment and open the ordinary disclosures as needed.

### Filter, sort and adjacent measured evidence

Filter the already displayed file labels within each run (using the anonymous
file slots by default); sort them by slot, measured count, or measured uncovered
count. These controls do not load omitted files. The fixed inline script is
restricted by its exact CSP hash, uses no external resources, and is not needed
to open the disclosures. File slots are consistent across attached snapshots
in the same selected series only, never across different contexts.

Adjacent file inventories are compared only for consecutive eligible observed
history rows with matching complete, scope-attested snapshots and the same
saved measurement configuration digest (and exact snapshot schema). A gap,
unmatched or unattested row, a missing attachment or differing measurement
configuration suppresses the comparison. File identities compare exact saved
paths; newly present/absent report files are not proof of repository addition
or deletion. Missing counts are never turned into uncovered counts. Changed
source digests withhold coordinate comparison. On byte-identical declared
source, compare only common measured line/block coordinates (and matching
statement weights for Go); report newly hit/unhit separately from coordinates
present on only one side or incompatible weights. At most 20 changed common
coordinate rows are displayed per file; omitted counts remain explicit.
The snapshot format does not authenticate exporter version, instrumenter
settings or source provenance. Without the explicit source overlay above, no source text is embedded.

## Compare explicitly selected saved aggregate service runs

The separate experimental `coverwhy_service` source-only module can record
native/coverage/JUnit results in SQLite and produce a selected `query run` JSON
file. See [local aggregate evidence service](aggregate-service.md). Each
`--service-run` takes nine arguments: project, repository, branch, full commit,
run ID, scope, canonical aggregate digest, exact saved query byte digest, file.
No live service, token or network is required. Pins do not establish current
service authorization; a saved query may remain available after a capability
is revoked. Always retain original CI exit
codes; ingest success is not a passing gate. The query digest and aggregate
SHA-256 pins must come from independently trusted metadata for real workflows.
Computing both after editing untrusted files proves consistency, not authenticity.

```sh
python -m coverwhy_team_dashboard --service-history \
  --service-run "$PROJECT" "$REPOSITORY" "$BRANCH" "$FIRST_COMMIT" "$FIRST_RUN" total "$FIRST_AGGREGATE_SHA" "$FIRST_QUERY_SHA" first.json \
  --service-run "$PROJECT" "$REPOSITORY" "$BRANCH" "$SECOND_COMMIT" "$SECOND_RUN" total "$SECOND_AGGREGATE_SHA" "$SECOND_QUERY_SHA" second.json \
  --output selected-review.html
```

Use exact caller-selected values and separate saved `query run` responses. A
series requires at least two pinned records from the identical project,
repository, branch and scope, supplied explicitly oldest to newest. The
ordinary `--service-run` mode without `--service-history` still renders only
independent cards. With the opt-in, each row links to its existing saved-run
card. It is **not** a complete expected-run inventory: unselected runs can
exist between observations, and no missing unselected run can be inferred.
A selected scope absent, missing, incomplete or carried is a gap; no count
movement is calculated across it. Carried scopes show that a saved historical
origin was recorded in run cards, selected history and portfolio coverage cells;
`--show-labels` additionally displays the exact saved carried-forward origin
commit. The default presentation omits that commitment, and neither mode
presents a carried origin as current measured counts or an authenticated
execution. Tied timestamps block all comparisons
incident to the tied records rather than inferring chronology. A conflict,
native failure/skip/unknown, nonpassing service gate, unresolved/incomplete
JUnit evidence, unknown or partial shards, zero denominator, or reported shared
sources also blocks selected comparison. Within an identical selected history
context, a repeated same-role SHA-256 report commitment blocks comparison on
both sides of the affected observation, even where only some source commitments
overlap and saved shared-source flags do not report them. The asserted byte
length is not a distinct digest identity. A repeated policy-report commitment
leaves independent coverage execution unverified; a repeated JUnit-report
commitment leaves independent test execution unverified. Identical report bytes
can legitimately recur across independent executions, so this limitation is not
proof of copying or failed execution. Raw saved counts remain visible where
otherwise available, and stronger native/gate/conflict limitations are preserved.
No overlap across different repository/branch/scope groups is used to infer a
cross-group comparison.
Different units are not compared. The selected count chart plots covered and
measured raw counts on one zero-based same-unit scale, using circles/solid
lines and squares/dashed lines respectively. Its horizontal positions follow
the table order, not elapsed time. It connects only already-eligible adjacent
selected rows, leaves ineligible positions as labeled gaps, and does not infer
comparisons from isolated points. It omits the chart if no comparable adjacent
pair exists or eligible units differ; the exact accessible table remains
available. Rounded chart geometry is illustrative, not a new score, coverage
percentage trend, or a substitute for the exact counts and limitations. No
source agreement or CI provenance is established; even eligible rows only
compare reported count movement. The
exact fraction determines direction; percentage-point display is truncated
toward zero, so a nonzero movement can display 0.00. The counts of covered and
measured units are displayed separately; a denominator change is not evidence
of better tests. No overall CI or merge recommendation is made.

Default labels are opaque and links use local anchors. `--show-labels` reveals
selected identifiers and both pins in existing cards. Aggregate values and UTC
times may themselves be sensitive. The static output is keyboard navigable,
uses contained horizontal table scrolling, and performs no external requests.

## Explicit selected multi-repository portfolio

The optional `--service-portfolio` mode displays separate rows for selected
project/repository/branch/scope groups. Select at least two distinct exact
project/repository identities; supply each independently pinned saved `query
run` file using its own `--service-run` arguments as above. The operator can
use the [exact-repository local query facade](service-scoped-local.md) to
prepare the saved query files for each configured identity, keeping pins and
scope selection in trusted orchestration. It is a local read interface, not
an authentication or tenant authorization mechanism. The dashboard never
queries a service, discovers repositories, or fetches additional files.

```sh
python -m coverwhy_team_dashboard --service-portfolio \
  --service-run "$PROJECT_A" "$REPO_A" "$BRANCH_A" "$COMMIT_A" "$RUN_A" total "$AGGREGATE_SHA_A" "$QUERY_SHA_A" a.json \
  --service-run "$PROJECT_B" "$REPO_B" "$BRANCH_B" "$COMMIT_B" "$RUN_B" total "$AGGREGATE_SHA_B" "$QUERY_SHA_B" b.json \
  --output selected-portfolio.html
```

Each group appears in first-selected order. Within each group, supply
observations oldest to newest; interleaving unrelated groups is allowed. The
latest *selected* observation's individual coverage, caller-declared native
status/exit, JUnit counts/state, saved service gate, shard inventory and
rejected conflict count are shown. A tied latest time displays no chosen
latest fact and links to each tied selected record; no fallback to an older
passing record. Missing, incomplete, carried and conflicting coverage stays
without current counts. Each group with more than one selected observation
has the same within-group conservative comparison rules described above,
including withholding unit mismatch and edges incident to gaps, conflicts,
native failures or unknown execution. Links refer to existing saved-run cards,
not reconstructed or newly downloaded data.

A portfolio does not compute a cross-repository percentage, average, total,
ranking, unified CI gate or claim organizational completeness. Unselected
runs and repositories might exist; the query pins neither authenticate CI
execution nor authorize a publisher. Portfolio and single-context service
history are mutually exclusive options. Default labels show stable opaque
repository/group numbers and scope kind; explicit labels expose exact selected
project/repository/branch/scope and run IDs in the table and digests in existing
cards. Both modes reveal selected times and metrics: assess sharing yourself.
The table is static, keyboard accessible and horizontally scrollable on small
screens. Nothing is fetched externally.
