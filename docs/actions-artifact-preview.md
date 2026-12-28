# Is the downloaded file the CI artifact I expected?

**Isolated source/local preview wheel.** The fifth-wave reviewed local preview also routes these same arguments as `coverwhy-platform actions-artifact`; no published-release claim or new bundled example asset. This is a local advisory check for an explicitly
selected GitHub Actions artifact receipt, workflow-run receipt and expected
identity. It helps distinguish a wrong run/revision/artifact, a same-name
replacement, incomplete saved metadata, a saved expired flag, and changed
bytes. It does not fetch anything or authenticate an artifact.

## Try the example

From a trusted CoverWhy source checkout:

```sh
python -m coverwhy_actions_artifact \
  examples/actions-artifact/artifacts.json \
  examples/actions-artifact/expectation.json \
  --run examples/actions-artifact/run.json \
  --archive examples/actions-artifact/example-download.zip \
  --confirm-independent-digest
```

The small example is a **controlled synthetic fixture** shaped like the
documented native GitHub REST responses; its ZIP is locally generated, not
a fetched GitHub artifact. System `sha256sum` independently checked the exact
160-byte original ZIP. The expected reference is fixed to that original,
and the regression tests check altered copies separately. The matching
recorded artifact ID, name, run ID, commit and saved run attempt are
observations. The selected ZIP matches the independently supplied expected
SHA-256. The overall result is still **inconclusive** because the native
artifact receipt does not establish which run attempt created the artifact.

## Review your own saved evidence

1. From outside this tool, obtain the appropriate local saved JSON from
   GitHub's [Get an artifact or List artifacts for a workflow run endpoints](https://docs.github.com/en/rest/actions/artifacts)
   and, when available, the [Get a workflow run or run attempt endpoint](https://docs.github.com/en/rest/actions/workflow-runs).
   Keep these local; do not supply a token, login or URL to this analyzer.
   The tool accepts a single saved artifact object **or one native listing
   page** with `total_count` and `artifacts`. It never requests additional
   pages or authenticates saved metadata.
2. Write a separate local expectation from information you have independently
   reviewed (the actual intended run/revision and artifact ID from a
   trusted record, for example). Do not generate it from the suspect
   artifact receipt or the file under test just to make the comparisons
   match. Prefer an explicit artifact ID: different IDs can have the same
   name, including when an artifact is replaced.

   The strict expectation schema permits these fields:

   ```json
   {
     "schema": "coverwhy-actions-artifact-expectation-v1",
     "run_id": 24680,
     "artifact_id": 12345,
     "artifact_name": "synthetic-coverage",
     "head_sha": "0123456789abcdef0123456789abcdef01234567",
     "repository_id": 42,
     "run_attempt": 2
   }
   ```

   The numbers, name and SHA in this example are synthetic. `run_id` and
   at least one of `artifact_id` / `artifact_name` are required.
   The other fields are optional; absent fields are not asserted.
   Use the full revision SHA and the workflow repository ID, not an inferred
   fork or branch name. IDs and attempts are positive JSON integers. If an
   ID is known, the name is an additional expected label, not a replacement
   selector. A saved run-attempt number is checked against that independent
   run receipt; the artifact's native `workflow_run` object reports run ID,
   repository ID and head SHA but not an artifact-bound attempt. No timestamp,
   branch name, URL or invented nested attempt field fills that gap.
3. Inspect metadata first:

   ```sh
   python -m coverwhy_actions_artifact artifacts.json expected.json \
     --run run.json --json
   ```

   A missing run receipt, missing independently expected revision or missing
   native linkage leaves uncertainty. Wrong or contradictory values are
   exposed separately. A repeated ID in a saved page blocks selection;
   name-only selection is unresolved if duplicated or the saved page count
   differs from the recorded total. A same-name record with a different ID
   does not satisfy the expected ID. One ID observed in a partial page may
   still provide literal observed-field comparisons, but the page is
   incomplete evidence. Not observed in a supplied page/list does not mean
   the artifact is absent on GitHub now. Likewise the `expired` field
   describes the saved receipt, not current live availability.

## Optional independent byte-integrity check

Only when you possess an independently reviewed expected SHA-256 for the
**exact downloaded file bytes**, add a `download_digest` object to your
expectation (see the complete synthetic example). Its three exact fields
are:

```json
{
  "sha256": "465720412137afdd9af6f29e703b9c6923ea3c52d48e94e40f29999a95b0262c",
  "scope": "exact-downloaded-file-bytes",
  "receipt_same_scope": true
}
```

Use the real independent reference instead of the synthetic sample digest.
The reference could be a trusted separately saved publisher digest whose
byte scope you have verified. **Do not calculate the expected hash from
the same suspect download.** Set `receipt_same_scope` to false unless you
also have evidence the saved native artifact digest covers those exact
same file bytes. GitHub documents [artifact digest validation](https://docs.github.com/en/actions/tutorials/store-and-share-data)
and [the upload action's artifact-digest output](https://github.com/actions/upload-artifact/blob/main/README.md);
the offline analyzer does not assume an extracted report, rebuilt/repacked
ZIP, direct uploaded file, or archive downloaded by a particular client
has identical byte scope.

After reviewing the independently supplied digest and its scope, run:

```sh
python -m coverwhy_actions_artifact artifacts.json expected.json \
  --run run.json --archive downloaded.zip --confirm-independent-digest
```

The selected local file is read only after the explicit independent
expectation, confirmation and noncontradictory selected identity checks.
Such a file is hashed as-is, never extracted, opened as code, repacked,
or interpreted as an archive. A matching SHA-256 proves only equality to
the supplied byte fingerprint, not that the receipt or fingerprint is
authentic. A contradictory native SHA-256 is reported separately only
when the caller explicitly confirms that the native digest has the same
byte scope. The native `size_in_bytes` is displayed as a recorded number,
not compared against the local file length without an independent size
scope. Local file length is shown only when exact bytes were read.

## Boundaries

- `recorded_checks_match` means only the supported requested recorded
  fields matched; `review_needed` identifies a known discrepancy,
  ambiguity or recorded expiry; `inconclusive` means insufficient evidence
  (including artifact-to-attempt uncertainty). None is an approval or CI
  gate. The tool always leaves provenance, authenticity, current availability
  and whole-run completeness unverified.
- Artifact inputs use the documented native Get/list object's known field
  names; no arbitrary generic manifest or further artifact schema is
  inferred. Only documented identity/expiry/digest/size fields are
  interpreted. Workflow-run receipts use a bounded projection of the
  native run record: ID and at least one native run-number/attempt/workflow-ID
  marker, optional full head SHA, repository ID, attempt. Ancillary
  fields (actor, URLs, messages, conclusions and unrelated metadata) are
  never followed or reported. The analyzer does not decide whether CI
  succeeded.
- Each selected JSON receipt is bounded to 2 MiB (expectation 64 KiB),
  at most 1,000 artifact records, nesting 32, 100,000 JSON nodes and
  bounded integer/string tokens. Duplicate object keys, malformed
  numeric/identity fields, unsupported artifact shapes and invalid
  expectation schemas are refused. Large recorded byte sizes beyond
  exact JavaScript integer precision use decimal strings. The optional
  selected file is limited to 64 MiB and read via the existing anchored
  single-regular-file boundary. Links, hardlinks, device/special files,
  ambiguous or remote paths and private-path patterns are refused.
  POSIX mount provenance and native Windows/macOS behavior have not
  been independently established. Selected files are separate stable reads,
  not an atomic filesystem snapshot; use stable local receipts and files.
- The analyzer follows no API/download URLs, contacts no service, runs no
  external command, writes no files, opens no credentials and extracts
  nothing. It emits fixed status labels and bounded counts, no raw
  artifact names, IDs, revisions, hashes, paths, URLs, receipt contents or
  file bytes. Saved inputs remain private; even aggregate observations may
  warrant review before sharing. Exit 0 means an advisory result was
  produced (including mismatches); exit 2 means unusable input or a
  confirmed selected local file that could not be read.

This preview has been exercised using the documented field semantics and
synthetic local examples, not a new live GitHub receipt or actual end-user
artifact adoption.
