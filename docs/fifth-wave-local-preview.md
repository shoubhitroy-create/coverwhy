# Two saved CI artifact review workflows

This isolated local source/package preview extends the
[four report and source workflows](fourth-wave-local-preview.md).
No published-release, actual live service, native-platform or adoption claim.
The 588 existing specialist selectors are unchanged. One new family is
registered (`actions-artifact`, bringing the top-level catalog to 45); one
existing family (`report-archive`) gains a confirmed paired-report review.
These are two task utilities, not a feature per flag, digest field or report.
ZIP/run-pack/report preservation address related developer decisions. The
first-use guide has sixteen curated topics, still only four older reviewed
bundled sample workflows.

## Compare two saved report ZIPs

Do not extract either archive or guess that identical filenames mean
the same report scope. Select two ordinary local report-only ZIPs from the
intended comparable saved CI captures. Review the supported members and
pairing evidence first:

    coverwhy-platform report-archive inspect BEFORE.zip --json
    coverwhy-platform report-archive inspect AFTER.zip --json
    coverwhy-platform report-archive plan BEFORE.zip AFTER.zip --json

Exact relative member-name matching and compatible saved-report signatures
are necessary, not proof of comparable scope. Repeated identical member bytes,
one-sided, ambiguous, partial or unsupported reports stay explicit rather than
being combined. When you have reviewed the intended same logical reports, jobs,
producer settings and scope, request your private reviewed plan digest:

    coverwhy-platform report-archive plan BEFORE.zip AFTER.zip --confirm-scope --local-view --json

Only after reviewing that exact plan:

    coverwhy-platform report-archive compare BEFORE.zip AFTER.zip --confirm-scope --confirm-plan PLAN_DIGEST --json

Use the actual displayed local token. If either archive's exact bytes or
ordering changes, obtain a new reviewed plan rather than reusing a token.
No member names, contents or individual digests are printed; the local-view
plan digest is sensitive. Each eligible pair is separately diagnosed with
the trusted saved-report engine, never summed. A changed denominator with no
additional covered statements and a matched newly skipped testcase are
distinct observations, not evidence one caused the other.

The exact controlled Go example shows 8/20 → 8/10 with no increased covered
statements; a separate controlled JUnit pair records one newly skipped test.
The producer replay tests also compare previously captured coverage.py,
LCOV, Cobertura and JUnit native fixture reports. Scope is caller-asserted,
not verified. File reads are stable individually, not an atomic transaction
across both archives. Actual safety limits and supported archive structures,
bounded trusted-worker time/memory policies, and precise handling of
decimal-string counts above 2^53−1 are in
[the report ZIP contract](report-archive-viewer.md).

## Review a saved GitHub Actions artifact receipt

This does **not** download or query GitHub, follow links, take credentials or
authenticate receipts. Choose a native, separately saved Get artifact object
or List artifacts page and an independently reviewed expectation document.
The optional run record describes a saved workflow run. It cannot resolve
artifact-to-run-attempt linkage that is not established by the native receipt.

    coverwhy-platform actions-artifact ARTIFACTS.json EXPECTED.json --run RUN.json --json

The expectation uses the exact
`coverwhy-actions-artifact-expectation-v1` schema described in
[the artifact receipt contract](actions-artifact-preview.md).
Use independently established run/revision and artifact identities; prefer
explicit IDs rather than a name that may have been reused. Optional exact
downloaded-file byte validation requires a separately reviewed expected
SHA-256 for **those exact bytes**, plus explicit digest scope confirmation:

    coverwhy-platform actions-artifact ARTIFACTS.json EXPECTED.json --run RUN.json --archive DOWNLOAD.zip --confirm-independent-digest --json

Don't derive the expected hash from the suspect download itself. The tool
hashes selected bytes as-is, not an unpacked, repacked or interpreted archive.
The controlled source example uses synthetic GitHub-native-shaped metadata
and a 160-byte locally generated ZIP with a separately fixed digest.
Matching metadata and digest still yield inconclusive for a requested
attempt because the artifact lacks native binding to that attempt. Modified
bytes are separately detectable. No claim of current live availability,
authenticated provenance or a successful release follows from a match.

Both utilities are advisory. A useful review result can exit 0 while containing
negative or inconclusive observations; invalid inputs and unavailable actual
comparison processing exit 2. They never relax the existing strict coverage
or JUnit gate behavior. Use `coverwhy-platform guide show report-archive plan`
or `coverwhy-platform guide show actions-artifact review` for exact command
templates. The second `review` is a guide topic, not an analyzer subcommand.
These are explicit local evidence operations: no extraction or producer
execution, no network, no write to the selected inputs, no automatic claim of
CI success. New source fixtures are not installed sample assets; choose your
own intended ordinary supported local non-secret saved evidence.
