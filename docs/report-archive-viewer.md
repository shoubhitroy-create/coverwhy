# Inspect or compare downloaded CI report ZIPs (isolated local preview)

You downloaded a CI artifact containing saved coverage and test reports, but
are not sure what is inside. Instead of extracting the ZIP, inspect it locally
with this additive preview tool. From this source checkout:

```sh
python -B -m coverwhy_report_archive inspect path/to/ci-reports.zip
python -B -m coverwhy_report_archive inspect path/to/ci-reports.zip --json
```

On Windows, replace `python` with your trusted Python launcher if needed and
quote paths containing spaces. Choose a regular, local, **report-only** ZIP
that you intentionally saved. Do not use deployment secrets, job credential
bundles or arbitrary downloaded sources. This does not fetch a CI artifact for
you. It does not modify/extract the archive or run a job. The isolated fifth-wave local preview wheel routes the same arguments with
`coverwhy-platform report-archive`. This is not a published-release claim.

## What you get

The viewer recognizes native Go coverprofiles, coverage.py JSON, LCOV,
Cobertura XML and compatible JUnit XML with the same saved-report readers used
by the first-run doctor. It reports each regular member separately. For example,
a JSON coverage report may say 4 of 4 executable lines covered and a pytest
JUnit report may show five test records: three passed, one failed and one
skipped. These are observations from saved files, **not a claim that all tests
ran or passed**. That numerical example is checked against the previously
captured producer fixtures under `tests/fixtures/v071` and `tests/fixtures/junit`.

- Coverage: measured and covered statements or lines, reported file count,
  uncovered-file count, excluded count where supplied and branch-data
  limitation. Incomplete records explicitly remain partial. In JSON and the
  Python result model, `covered` and `measured` counts up to 2^53−1 are
  numbers; larger nonnegative counts are exact decimal strings, avoiding
  rounding on JavaScript and other binary64 JSON consumers. Convert either
  representation to an arbitrary-precision integer before numeric comparison;
  do not compare their strings lexicographically. Text output preserves digits.
- JUnit: reported outcomes, aggregate-count inconsistencies, duplicate
  identities, retry/unknown indications and undeclared suite counts. Failure,
  skipped or absent records are not silently treated as passing.
- A candidate report with malformed, incomplete or unsupported content is
  `unusable` unless the existing reader supports a clearly marked partial
  observation. The tool never suppresses it as an apparent successful run.
  Conventional candidate names such as `*.coverprofile`, `coverage`,
  `coverprofile`, `coverage.txt`, `cover.txt` and `lcov` remain unavailable
  report evidence even when their contents are empty or damaged. Names
  indicate candidates only, not a verified report format or run identity.
- Unrecognized unrelated members are listed as `not_recognized`; no report
  contents, names or guesses about their meaning are printed.

Opaque member numbers are 1-based regular-file slots in local ZIP header
order. Directory entries are counted, but do not get slots. Slots and counts
are specific to that selected ZIP; they are not stable identifiers across
repacked archives. No filenames, directory paths, test identities, file lists,
raw messages, exception excerpts or member/archive digests are included in
text or JSON. Even aggregate results may disclose private project facts, so
review before sharing.

A ZIP may contain multiple shards, repeated reports, different jobs, old and new
snapshots, or incompatible producer settings. The viewer never sums different
reports, treats repeated bytes as independent runs, guesses baseline/current,
compares slots across archives or certifies shared provenance. It cannot infer
what is absent from the artifact. Confirm the intended CI run, settings and
completeness yourself, then use the existing direct report comparison commands
on explicitly saved comparable files if needed. It is not a merge/deployment
gate. `observations_only` means at least one usable current observation without
an unusable/partial candidate, not a healthy run. `needs_evidence` means there
are no readable current reports or a candidate report is unusable/partial; in
either status check the per-member review reasons. A nonzero failure count does
not change the viewer's exit status: 0 means the advisory was emitted, not that
tests or coverage passed. Invalid command arguments, unsafe/malformed ZIPs or
I/O failures exit 2 with a fixed error rather than emitting a partial inventory.

## Deliberately narrow intake

- One explicitly chosen local, regular, stable, unlinked file through the
  existing anchored evidence reader. No URLs, stdin, traversal, symlinks,
  hardlinks, unsafe ancestor paths or Windows device/remote mapped roots.
- Compressed ZIP ≤16 MiB; ≤128 central entries (including directories);
  central directory ≤512 KiB; each expanded regular member ≤8 MiB; total
  expanded contents ≤32 MiB. Smaller report-only bundles are appropriate
  for larger jobs. No limit overrides.
- Single-disk, non-ZIP64 STORED or DEFLATED ZIPs, including supported ordinary
  streaming data descriptors. CRC and actual expanded size are verified
  for every member, including unrelated entries and directory records. Raw
  local/central names, flags, sizes and descriptors must agree; malformed
  layouts, extra streams, encryption, links, special files, ambiguous case
  and Unicode alias paths, traversal, and file/directory conflicts are refused.
- Known nested archive names or recognized archive signatures are refused;
  no nested archive is ever opened, regardless of name. Extra ZIP metadata
  is limited to ordinary bounded timestamp and simple UID/GID fields; unknown
  extra records are refused because they may alter path or link semantics.
- Private/sensitive name patterns are rejected before member payload processing.
  This deliberately conservative filter can decline legitimate names and is
  **not a secret detector**. The compressed file is selected by the user and
  read once as bounded bytes; each member must be decompressed to validate
  CRC. Only candidate report content is sent to existing in-memory parsers.
  A single member is processed at a time. No member is exported to disk;
  unrecognized bytes are not rendered or followed as paths or URLs.
- Unsupported report dialects remain unsupported (e.g. TRX, raw `.coverage`
  databases, GOCOVERDIR binary artifacts), and a recognized saved report is
  not proof of complete instrumentation, stable identities or actual tests.

## Local developer verification

`python -B -m unittest -v test_coverwhy_report_archive` creates temporary
synthetic ZIP wrappers around existing native Go, coverage.py, pytest-cov,
Node and JUnit exports and compares their observations to the trusted direct
engine. It also creates adversarial byte fixtures; it never downloads or
executes projects or publishes anything. The integrated launcher, installed
wheel and native Windows/macOS are separate release verification tasks.

## Compare two report ZIPs (confirmed source preview)

If you deliberately downloaded an earlier and a later report-only CI ZIP,
review their pair plan before comparing anything. You do not need to extract
either archive. Start with a redacted review:

```sh
python -B -m coverwhy_report_archive plan baseline.zip candidate.zip
```

Every regular member is represented by an opaque slot local to its own ZIP.
Only the **same exact relative member name** can form a pair, and the strict
supported report signatures must agree (including coverage format/unit and
Go mode). The viewer never matches by slot number, basename, suffix,
case-folding or guessed job name; reversing ZIP member order does not change
which exact names pair. Case/Unicode alias candidates remain unmatched.
As in run-pack planning, known generic ordinal filenames such as
`report-001.xml` and `report_002.out` remain unresolved (`opaque_ordinal_identity_unverified`) even
if their paths match; a numbered label alone does not establish stable
source or job identity, and does not prove the reports are unrelated either.
The archive planner has no per-member override. If you independently know
which two saved reports correspond, explicitly select those actual report files
with the existing direct doctor after verifying their provenance locally.
The individual ZIP validation still rejects duplicate or ambiguous paths,
unsafe metadata, nested archives, links, invalid checksums and private-name
patterns. Plan output shows eligible pairs, old-only/new-only members,
possible aliases, unusable/partial reports, incompatible formats and
repeated-report-byte warnings. No report pair has been compared yet.

If you have established that both archives came from comparable jobs with
comparable report settings, look at the reviewed plan while explicitly
asserting that scope and requesting its **private** confirmation digest:

```sh
python -B -m coverwhy_report_archive plan baseline.zip candidate.zip --confirm-scope --local-view
```

Use `--json` if you need the structured plan; the default view never exposes
the digest, and even local view exposes only this digest, not member names.
The digest is a content-derived private comparison fingerprint, not a
signature, authentication token or assurance of CI provenance. Keep it
local. Review the exact member layout with your own trusted archive viewer
if you need to identify a slot. A caller's scope assertion is not proof that
identically named reports are comparable or represent complete runs.

Copy the full value printed as `Private plan digest`, replacing the literal
`PLAN_DIGEST` below:

```sh
python -B -m coverwhy_report_archive compare baseline.zip candidate.zip --confirm-scope --confirm-plan PLAN_DIGEST
```

Before any paired diagnosis, CoverWhy reads both explicit local ZIP files
again, validates every member's actual decompressed size/CRC and rebuilds the
entire plan. The confirmation binds the exact bytes of both whole archives
(including unrelated records and ZIP layout), ordered baseline/candidate
roles, exact member names, signatures/statuses and explicit scope assertion.
A stale token, wrong order, changed archive/member, incompatible plan or
unconfirmed scope is refused rather than silently comparing another pair.
No path or file identity is inferred for an archive member. A byte-identical
copy of the ZIP is the same evidence for this purpose, not proof of a distinct
execution. File reads are individually stable snapshots, not an atomic
transaction across two files; after capture the comparison uses those held
bytes only, and never reopens user member paths. No report extraction, project
execution, server contact, automatic CI retrieval or results written to disk.

### Reading a comparison

Each eligible pair is diagnosed separately by the trusted direct saved-report
engine. Coverage shows exact measured/covered counts before and after and
reports denominator-driven changes. JUnit shows observed matched transitions,
counts and presence/identity uncertainty. The result intentionally withholds
changed source/testcase names. For example, the repository's illustrative Go
case is 8/20 to 8/10: same covered count, smaller measured scope. The actual
native pytest-cov fixture pair changes from 16/19 to 17/23; the native pytest
JUnit fixture pair contains a matched newly skipped test. These are local
fixture observations, not evidence of real adoption or guaranteed project
coverage.

A same-name report pair with byte-identical members across the two ZIPs
exposes `same_report_bytes: true` in the plan and comparison, even if the
containers differ in layout, compression or unrelated members. It can still
be compared as two copies of saved observations, but retains a review note;
identical bytes do not establish distinct executions.

Repeated identical report bytes under multiple member names in either ZIP
(including a copy under an unfamiliar suffix) withhold affected pairs; the
analyzer cannot establish independent report scope from duplicate contents.
Unrecognized unrelated same-name members are visible but not compared.
Unmatched, incompatible, partial and ambiguous evidence remains explicit;
unknown or duplicate testcase identities within a successfully parsed JUnit
pair retain review notes and cannot become inferred matched regressions.
No unlike totals or cross-member coverage percentages/test counts are added.
There is no inference that the disappearance of a recorded file/testcase
means deletion, omission of execution or a causal change. No result certifies
merge safety, test completeness, security, successful CI or report provenance.

`compared_selected_pairs` is an observation status, not passing tests;
`compared_selected_pairs_with_notes` and `evidence_incomplete` call attention
to uncertainty/review facts. A plan with no eligible pairs or no asserted scope
cannot produce a confirmation digest. Valid advisories (including unresolved
members and recorded failures) exit 0; unsafe input, missing/stale confirmation,
no eligible confirmed pair, or actual diagnosis-processing failure exit 2.
In the last case, any unaffected comparisons remain visible and the failed
pair is explicitly `diagnosis_unavailable`. Invalid argument/error messages
do not expose input values or the digest. JSON coverage pair `baseline` and
`candidate` arrays are [covered, measured], with ordinary integers or exact
decimal strings beyond 2^53−1 just like single-report output; no rounded
percentage substitutes for those exact integers.

### Pair-specific limits and tests

The original per-archive limits still apply. The two compressed archives
together may be at most 24 MiB, their declared/validated expanded members at
most 48 MiB, and their combined entries at most 192. Both structural plans
are validated against these limits before member parsing. Only one expanded
member at a time is retained during inventory; selected pair members are
read from the held compressed snapshots for the existing trusted comparison
worker. The worker takes only two byte buffers, never member paths or a
project command. It uses the doctor's existing Linux address-space ceiling
(384 MiB), a wall timeout of at most 25 seconds per comparison and a combined
90-second comparison-phase budget. Native Windows/macOS have the input and
wall limits but not that Linux memory ceiling. A stopped/unavailable worker
leaves an explicit unresolved row and processing exit 2. Use smaller deliberately
prepared report bundles for larger jobs. Unsupported report formats and
incompleteness are not converted into successful totals. These limits are
not an independent sandbox for arbitrary user data.

Run `python -B -m unittest -v test_coverwhy_report_archive_pair` for actual
entrypoint/confirmation, trusted-engine parity, and structural/privacy
regressions on the existing native Go, coverage.py, LCOV, pytest-cov and JUnit
fixtures. The Go native fixture is compared with itself; the changed
Go denominator demonstration is explicitly synthetic. The LCOV 2.0 and
2.3.1 fixtures are native exports of the same captured GCC run; the Python,
Cobertura and JUnit pairs preserve native changed-report evidence. No native
producer packages or toolchains are required for this replay. This comparison
addition is included in the isolated fifth-wave local preview package; supported
release platforms still require their own actual acceptance evidence.
