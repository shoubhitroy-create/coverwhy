# Reconcile saved final Check Run annotations offline

This source-checkout adapter compares the original
[offline assembly](check-annotation-plan.md) with a saved final Check Run
and the saved annotation listings for that run. It does not call GitHub,
authenticate, create/update a check, append annotations, or read a token.

The independently authorized publisher must save these private inputs:

1. The exact assembly JSON bytes and its digest from
   `coverwhy_check_annotation_plan`, including the trusted tested head and
   patch digest, from the same trusted producer.
2. A final single completed Check Run response obtained *after* the
   intended updates, from a verified successful HTTP operation for the
   intended repository, installation, and check-run ID. The caller must
   know the numeric check ID independently; it is not taken from the
   untrusted files.
3. The raw JSON **array** of
   [List check run annotations](https://docs.github.com/en/rest/checks/runs#list-check-run-annotations)
   for each page of that same run, saved in page order. Record the exact
   requested page size, follow the API's pagination until no next page
   remains, and ensure all pages refer to the same final run without
   intervening updates. Obtain responses only through an independently
   trusted, authorized process.

GitHub's create/update/[Get Check Run](https://docs.github.com/en/rest/checks/runs#get-a-check-run)
responses contain an annotation count in the output metadata, not the full
annotation records. A matching count alone is **not** a receipt for their
content. The separate list endpoint is paginated (page size at most 100);
its array bodies do not identify the run, head, page number, or pagination
headers. The caller must declare that all the indicated pages were
captured for the intended run. This adapter cannot independently check
HTTP status, endpoint identity, permissions, headers, replay or freshness.

For a known two-page result collected with a page size of 50:

```sh
verify=0
python -m coverwhy_check_annotation_receipt \
  --assembly "$work/assembly.json" \
  --expected-assembly-sha256 "$ASSEMBLY_SHA256" \
  --head "$HEAD_SHA" \
  --expected-patch-sha256 "$PATCH_SHA256" \
  --expect-id "$CHECK_RUN_ID" \
  --response "$work/final-check-run.json" \
  --per-page 50 \
  --page "$work/annotations-page-1.json" \
  --page "$work/annotations-page-2.json" \
  --pages-complete \
  > "$work/annotation-receipt.json" || verify=$?
# Preserve the original policy/native/preview status independently.
```

Use one `--page` argument for each page actually captured, in order. Even
when there are no annotations, supply the saved empty first-page array.
If the last page was full, the caller's independent no-next-page
observation is still necessary. No certificate or independent proof of
pagination is inferred from this flag. If the publisher did not acquire
all pages, do not declare `--pages-complete`.

## Consistency contract

- Expect the exact original assembly digest, full declared head and
  independently expected patch digest. Revalidate the fixed original
  check-body projection and its conclusion plus the assembly's exact
  create/update batch shapes, sizes, global ordering and count. Updates
  cannot change the original title, summary or check conclusion. This
  checks the assembly structure; it does not reconstruct or independently
  authenticate the original report or patch.
- Match the requested head, independently expected check-run ID, completed
  status, fixed name, original conclusion, title and summary in the saved
  final Check Run response, using the same local core projection as the
  [check receipt adapter](pr-check-receipt.md). Require its output
  annotation count to equal the complete assembled annotation count.
- Require the declared page count and individual page sizes to match the
  final count and requested size. Compare the multiset of all listed
  annotations exactly against the assembled annotations, so missing,
  extra, duplicated or changed rows cannot be hidden by equal counts.
  Read order need not match creation order. Compare sent path (including
  case and punctuation), start/end line, level and fixed message. Because
  this assembly never sends columns, titles or raw details, expect absent
  or null columns and absent/null/empty title and raw details. Auxiliary
  response metadata such as blob URLs, text, app or future extension
  fields is unverified, ignored and never followed. This is not a
  comprehensive server response schema validator.
- Bounded explicit unlinked JSON files only; duplicate object keys and
  non-finite JSON rejected. The assembler's original size bound applies,
  and the final Check Run response and all saved list page bytes each have
  a 4 MiB bound (the list bound is aggregate). The assembly limit caps
  intended annotations at 100, and the list page size is 1 through 100.
- Output is a deterministic redacted local projection of the expected
  digests, head, check ID, conclusion, annotation and page counts. Output
  contains no source/report paths, messages, raw server URLs, tokens or
  arbitrary response text. Network/authenticity/report provenance remain
  explicitly unverified, and pagination completeness is explicitly a
  caller declaration. The output never claims that individual batch
  requests were submitted, accepted or applied in order.

A matching final success projection exits 0; a matching final failure
projection exits 1 and still emits the receipt. Inconsistent, incomplete,
unusable or malformed inputs exit 2 with a fixed diagnostic and no receipt.
An ordinary missing-annotations result cannot be accepted as successful.
Keep the original strict test/policy/preview verdict and exact native exit
code independent of this consistency-only receipt.

Even with a matching ID and full matching content, supplied local documents
may be forged, stale, or copied from another equivalent snapshot. Do not
treat the output as evidence GitHub accepted a check, as proof of complete
source coverage, as proof of individual update operations or as authorization
to publish anything. No hosted operation or independent hosted validation
is included.

Local replay uses actual local policy, candidate-diff, annotation, preview
and assembly commands with controlled reports/patches, and separately
created test fixtures in the documented API response shapes:

```sh
python -m unittest test_coverwhy_check_annotation_receipt
```
