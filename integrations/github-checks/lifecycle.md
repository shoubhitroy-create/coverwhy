# End-to-end offline PR check lifecycle

This is a **source-only local example**, not an installed GitHub App,
configured required check, actual authorized publisher, dispatched workflow,
or proof that GitHub accepts a request. It runs only its own controlled
project, not arbitrary PR-supplied code. It sends no HTTP request and uses no
API token.

The example connects the reviewed candidate's existing components:

1. A small actual Git repository has a reviewed base commit with a coverage
   policy and an unchanged test, then a candidate commit with changed
   application code. Real coverage.py branch instrumentation runs the local
   test and exports its own LCOV file. Keep the actual native exit and exact
   tested commit, report bytes and patch SHA independently of any response.
2. The [trusted gate recipe](README.md) applies the reviewed base policy
   against the exact tested checkout, using an isolated trusted
   interpreter/source outside the tested repository. Verify its completion
   marker, exact head and minimized body digest: preserve the real gate
   status, never substitute a synthetic success. Keep raw policy, test and
   report logs private.
3. Independently project the saved native report onto the exact selected
   source patch. Assemble the fixed check body and bounded advisory
   annotation plan, with trusted body, annotation and patch digests. The
   annotation plan does not change the check's conclusion. See the
   [offline annotation assembly](../../docs/check-annotation-plan.md).
4. The example writes **controlled synthetic** saved final Check Run and
   pagination array fixtures, with a fake check ID, in the documented REST
   shapes. They model the inputs a separately authorized publisher would
   return after completing its work. The example does not simulate an
   actual server acknowledgment or supply credentials.
5. Independently compare both the original check body with the saved final
   response and the assembly with all saved annotation listings. The
   [check receipt](../../docs/pr-check-receipt.md) confirms the core
   projection; the [annotation receipt](../../docs/check-annotation-receipt.md)
   also checks exact list contents and declared pagination completeness.
   Change an annotation's line without changing its count: the receipt
   must now refuse the input. Exit statuses and counts remain local
   consistency evidence, not a hosted verification.

## Run the controlled example

Use a reviewed candidate source tree containing these modules, and an
existing trusted Python interpreter with coverage.py already installed.
No dependency download is performed. Choose a new absolute private output
directory under an existing real parent outside the tool source.

```sh
"$TRUSTED_PYTHON" -I -B "$TRUSTED_SOURCE/integrations/github-checks/verify_lifecycle.py" \
  --python "$TRUSTED_PYTHON" \
  --tool-source "$TRUSTED_SOURCE" \
  --output-dir "$PRIVATE_OUTPUT"
```

The ordinary fixture exercises 3/4 native lines, 1/2 native branch
outcomes, the covered function and changed-line policy. It produces two
advisory annotations: the changed conditional with a missed branch and
the uncovered changed return line. Two list pages contain one result each.
Native tests, strict gate and receipt verdicts are success; the deliberately
wrong listing is rejected. A completed example exits 0.

For a second fresh output directory, append `--fail-native`. This actually
fails the controlled native test after executing the same covered path,
rather than inventing a failure exit. The valid coverage report may still
pass the strict thresholds; the finalized check and both matching receipts
must stay failure. A completed failure control exits 1 to preserve that
native/gate status. Other unexpected acceptance failures return 2. No
actual check is created.

The private output contains the small Git fixture, raw native report,
captured producer and gate output/logs, candidate patch, annotation plan,
assembly, synthetic response fixtures, both local receipts and
`acceptance.json` with exact local identities and exit statuses. Do not
upload this directory or treat its synthetic responses as evidence of
usage or hosted check delivery. Preserve the original native and gate exit
rather than replacing them with a later verification command's return.

## What an authorized live workflow still needs

A separately reviewed maintainer-authorized integration must implement the
actual [Checks API](https://docs.github.com/en/rest/checks/runs) operations
under a minimal-permission GitHub App installation. Configure a protected
trusted workflow; do not give write credentials to PR code, a fork job or
an unreviewed checkout. Bind repository/installation, current event,
actual head, intended policy/patch, current-run artifact digests and the
real response check-run ID outside PR-controlled report text. Check real
HTTP responses and follow authenticated pagination for the same completed
run, then retain the exact response bodies and trusted metadata for the
receipts. The saved arrays do not prove their source, freshness, identity
or HTTP status.

Live integration must also select/update the intended run on a rerun and
enforce its own idempotency and concurrency discipline. Creating a second
run or blindly retrying an annotation append can duplicate data; the
offline assembly and list receipt do not send or deduplicate API actions.
Recheck the actual current PR head before any authorized write, preserve
native/policy failure, handle missing/partial results without creating
favorable conclusions, and require explicit maintainer-controlled app
identity/branch-protection rules before using a check as required.
The example does not establish a check permission, required status, sticky
comment, fork association or hosted parity. Those remain separate live
engineering and authorization steps.
