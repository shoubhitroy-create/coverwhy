# Offline managed PR comment update planner (candidate source-only)

This helper plans a **local** create, update, no-op, skip or block for one
managed PR issue comment per GitHub repository, PR number and workflow ID.
It is not a comment publisher, check-run publisher, GitHub App, CI job or
hosted Codecov replacement. No network, access token, API call, deletion,
permission request or public operation is implemented. Use reviewed candidate
output from the separate offline GitHub Checks handoff; the published 0.8.0
package does not contain these candidate source-only helpers.

## Trusted inputs

Use the exact current tested PR head and reviewed base-policy commit, trusted
repo/PR/workflow ID, monotonically increasing run number within that workflow
and actual run-attempt number, trusted numeric publisher-account author ID,
actual native process exit, and exact reviewed check-body SHA-256. The latter
binds the minimized check body to the separate completed recipe marker
(status.json); it does not authenticate an artifact's origin. Use a fresh
trusted complete comment inventory and current PR metadata; a stale event,
wrong repository/PR/head/base, missing marker or mismatched body digest is
not a publishable intent. Separately inspect the native test job and strict
policy exit. Do not use PR-controlled secrets or an elevated
pull_request_target job that runs untrusted PR code.

Supply a saved GitHub-shaped pull_request event JSON with repository.full_name,
number, action, pull_request.number/state/head.sha/base.sha/base.repo.full_name.
The caller also prepares the following **trusted local envelope** around the
complete current issue-comment list (all pages, no filtering away possible
managed comments):

```json
{
  "schema": "coverwhy-saved-pr-comment-inventory-v1",
  "repository": "owner/repo",
  "pull_request": 7,
  "current_head_sha": "FULL_ACTUAL_CURRENT_HEAD_SHA",
  "complete": true,
  "comments": [
    {"id": 123, "body": "existing comment text", "user": {"id": 456},
     "issue_url": "https://api.github.com/repos/owner/repo/issues/7"}
  ]
}
```

The planner opens only selected local JSON files. The caller's comparable
current-head, completeness and trust assertions are not independently
verified by any API. File reads are bounded, duplicate JSON keys and final
symlinks/hardlinks rejected. Untrusted prior comment text is never copied
into the resulting proposed body.

```sh
python -I -B integrations/github-pr-comment/plan_comment.py \
  --repository owner/repo --pr 7 --head "$CURRENT_TESTED_SHA" \
  --policy-commit "$TRUSTED_POLICY_SHA" --workflow-id "$WORKFLOW_ID" \
  --run-number "$RUN_NUMBER" --run-attempt "$RUN_ATTEMPT" \
  --author-id "$TRUSTED_PUBLISHER_ACCOUNT_ID" --native-exit "$NATIVE_EXIT" \
  --expect-body-sha256 "$REVIEWED_CHECK_BODY_SHA" \
  --event /private/pull-request.json --inventory /private/current-comments.json \
  --status /private/trusted-gate/status.json --check-body /private/trusted-gate/check-run.json \
  --confirm-trusted-inputs
```

## Deterministic retry / deduplication contract

- Create intent only if no expected-author managed marker exists in the
  complete inventory. Ignore lookalike markers from other authors, never
  update their IDs. Different workflow IDs get different stable marker keys.
- Exact one managed marker, same head/run/attempt/receipt and exact body:
  no-op. Refresh the inventory after an uncertain create/update response,
  then run again. Do not blindly retry a create from an old empty inventory.
- Newer run/attempt: update that same validated comment ID using a new fixed
  body and expected prior body SHA. A later attempt with equal visible
  summary still advances the embedded run watermark, preventing stale
  attempts from overwriting it. New target head must be the trusted current
  tested head; do not relabel merge-commit evidence.
- Older run/attempt, stale event or closed/inactive PR event: skip, no body.
  Duplicate trusted markers, modified/malformed managed body, conflicting
  same-run receipt/head, incomplete/duplicate/cross-PR list or contradictory
  check metadata: block, no body. Never automatically delete old comments.
- Native failure is preserved. A valid create/update/no-op failure plan
  returns the actual recipe effective exit; native nonzero wins refusal.
  Other blocked/skip cases fail closed (nonzero); retain the original native
  and check outcomes independently.

The proposed body rebuilds fixed status/exit fields from validated metadata,
does not copy diagnostic/report text, paths, test names, arbitrary body
summary, raw policy digest or prior comment text. It includes a stable marker
with head, run/attempt, minimized check-body digest and proposed body hash.
The plan's comment ID and expected previous body SHA are local conditional
update preconditions, not an authorization.

Any **separate authorized publisher** must serialize per managed identity,
refetch current PR head and the complete current comment inventory, verify the
trusted producer/run/repository and expected before-state/digest, and apply
only the approved local intent. If the prior write response is lost, refetch
rather than blindly retry. This planner cannot prevent simultaneous two
publishers from using the same stale empty list. Do not pass secrets to forks
or untrusted report processing; do not infer permission from this artifact.
No publisher is implemented.

## Local acceptance

```sh
python -I -B integrations/github-pr-comment/verify_plan.py \
  --source /absolute/reviewed/integrated/candidate \
  --native-fixtures /absolute/reviewed/source/examples/branch-line-adapters \
  --saved-success /private/pr-recipe-success/trusted-gate \
  --saved-failure /private/pr-recipe-failure/trusted-gate \
  --receipts /private/new-comment-plan-receipt.json
```

The tests use previously captured actual native test success/failure recipe
outputs, additional small real local Git histories with saved native LCOV
and controlled exit codes, and locally authored GitHub-shaped event and
comment inventory fixtures. They do not fetch or post comments or prove live
GitHub retries/permissions. This helper remains source-only.
