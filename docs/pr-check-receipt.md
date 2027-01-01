# Compare a saved GitHub Check Run receipt offline

This source-checkout adapter checks the consistency of two private local JSON
files. It does not call GitHub, sign in, read a token, create or update a
check, establish HTTP success, or change a branch-protection rule.

- The original, unmodified create body from
  [the PR check preview](pr-check-preview.md), using its
  `--format github-check-run` option.
- A JSON object saved by a separately authorized consumer from the GitHub
  REST [Create a check run](https://docs.github.com/en/rest/checks/runs#create-a-check-run)
  or [Get a check run](https://docs.github.com/en/rest/checks/runs#get-a-check-run)
  response. The publisher must independently verify the HTTP result and
  target repository, installation and check-run identity. This adapter
  does not obtain either API response.

Supply the actual expected tested PR head independently of either JSON file.
When the authorized publisher captured the check-run numeric ID separately,
provide that ID too. The optional expectations for name, terminal status and
conclusion add exact-match constraints; they are not values copied from the
untrusted response. The formatter's check name is fixed and its status is
always completed.

```sh
verify=0
python -m coverwhy_pr_check_receipt \
  --head "$HEAD_SHA" \
  --request "$work/check-body.json" \
  --response "$work/saved-check-run.json" \
  --expect-id "$CHECK_RUN_ID" \
  --expect-name "CoverWhy / native tests and coverage policy" \
  --expect-status completed \
  --expect-conclusion "$EXPECTED_CONCLUSION" \
  > "$work/check-receipt.json" || verify=$?
# The original strict native/policy/preview result is separate; preserve it.
```

The adapter admits only the original small create-body projection, with
fixed name/title/summary, exact head, completed status and a success or
failure conclusion consistent with the numeric fields of the formatter's
summary. It does not re-run the tests, audit raw coverage, verify the
original native process exit itself, or support a caller-modified create
body with extra fields.

The saved result must be a direct single completed Check Run object, not a
webhook envelope, array, list endpoint result, or queued/running check. It
must contain a positive numeric ID within the supported signed 64-bit
range, the matching head/name/status/conclusion, the matching exact output
title and summary, and a non-null real completion timestamp in the
documented UTC seconds form. A reported start timestamp must be null or a
valid UTC seconds timestamp not later than completion. These are strict
local completeness requirements, not a claim of hosted acceptance for
every API version. Title/summary comparison is exact, not normalized.
Other response metadata (for example URLs, app/PR information, annotations,
text and unknown server extension fields) is ignored, unauthenticated
and never copied or followed. This is a documented core-field projection,
not an exhaustive validation of the entire API response schema. It does
not prove annotation content, app ownership, or repository association.

The request is limited to 4 KiB and the response to 4 MiB. Both must be
explicit, unlinked local UTF-8 JSON files with no duplicate object keys
or non-finite numbers. Invalid input emits a fixed diagnostic without
echoing paths, values or report text. Output is a small deterministic
JSON receipt with the matched fixed fields, the request's **declared**
native/policy exit codes, and explicit false authentication/network
verification fields. Only the numeric check ID, expected head and fixed
status fields are projected from the match; no raw Markdown, URLs,
timestamps, app details or report content is exported.

## Exit contract

| Exit | Meaning |
| --- | --- |
| 0 | Matching completed success projection |
| 1 | Matching completed failure projection |
| 2 | Malformed, inconsistent, incomplete or unusable input/output |

A matching failure still emits a receipt and is never a passing check.
A mismatch emits no receipt. The receipt status is only a local consistency
result, not the original test process exit code or a policy/merge verdict;
retain the original preview/native exit separately.

A saved response can be forged or stale. Without a separately trusted ID,
even two identical same-head reruns cannot be distinguished. Binding an
expected ID only compares the declared ID against that external expectation;
it does not verify the source or freshness of the saved document. Do not
give a PR-supplied workflow elevated credentials or use a saved receipt as
proof GitHub accepted a check, that a check is current, that it came from a
specific App, or that a required check passed. No API operation or hosted
verification is included in this adapter.

Local replay uses real offline policy and preview CLI outputs together
with controlled fixtures in the documented response object format:

```sh
python -m unittest test_coverwhy_pr_check_receipt
```
