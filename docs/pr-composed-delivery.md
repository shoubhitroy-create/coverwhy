# Composed local-run proof and selected delivery (source-only preview)

The [selected PR delivery](pr-selected-delivery.md) and [reviewed local-run
proof](pr-local-run-proof.md) previews are intentionally independent: a
selected receipt alone does not require evidence from the local native
process. This optional stricter local composer requires both independently
retained receipts and verifies the exact common request, native outcome,
raw artifact/policy commitments, and selected target before emitting a
single combined receipt. It does not replace the existing offline modes.

Supported scope is limited to the existing fixed
`python-unittest-coverage-json-v1` reviewed Python runner, its coverage.py
line report, one literal coverage artifact / one JUnit artifact, existing
bounded semantic policy scope, and actual native status 0 or 1. It does
not extend the local-process proof model to Go, Node, arbitrary runners,
other inputs, or native remote CI. It does not run or rerun native tests,
execute a publisher, read or modify a publisher journal, contact a service,
or prove freshness relative to a provider. No installed console script.

## Independent inputs

In trusted orchestration, separately retain (1) the actual stronger verified
`coverwhy-pr-local-run-proof-v1` receipt produced by `coverwhy_local_run_proof
verify`, and (2) the actual `coverwhy-pr-selected-delivery-receipt-v1` receipt
produced by `coverwhy_pr_selected_delivery`. Keep each exact raw SHA-256 pin
independently, the originally expected nonce and actual native return code,
as well as the original request/local run receipt, raw handoff spool, replay
manifest and semantic receipt, operator-selected target, ordinary semantic
guard and exact intent/query/check/comment files. The verified local receipt
commits to its original run request, run receipt, replay and semantic receipt
pins. The selected receipt separately commits to its selection and ordinary
guard pins. Those input pins are obtained from the two independently pinned
receipts, not freshly calculated from potentially changed input files.

```sh
python -m coverwhy_pr_composed_delivery \
  --verified-local-proof verified-local-proof.json \
  --expect-verified-local-proof-sha256 "$TRUSTED_VERIFIED_LOCAL_PIN" \
  --selected-receipt selected-delivery-receipt.json \
  --expect-selected-receipt-sha256 "$TRUSTED_SELECTED_RECEIPT_PIN" \
  --expect-nonce "$ORIGINAL_EXPECTED_NONCE" --native-exit "$ACTUAL_NATIVE_RC" \
  --request request.json --proof local-run-receipt.json \
  --replay-manifest replay.json --semantic-receipt semantic.json \
  --selection selected-target.json --guard ordinary-semantic-guard.json \
  --intent intent.json --root head-spool --handoff handoff.json \
  --query query.json --check check.json
```

Pass `--comment comment.json` only when the exact pinned intent includes it.
A locally consistent artifact and SHA pair is not independent trust. The
operator must independently trust both exact receipt digests, not calculate
both from arbitrary submitted bytes. The composer preserves the expected
nonce, but is not a global nonce/replay ledger.

The command re-executes *the existing offline verification functions* for
both chains using their actual pinned inputs (not the native tests or raw
semantic replay process). It requires exact canonical equality with both
retained receipts, and compares the complete ordinary semantic guard
projection, removing only the known local-proof-only fields. Shared exact
intent and canonical service-query/evidence, Check/comment pins, native and
policy outcomes must agree. The local verifier revalidates the request/run
identity and original coverage/JUnit artifact hashes/sizes, handoff and
reviewed policy bytes. The selected verifier revalidates explicit saved open
PR target/current selected sequence, selected observation order and query
identity/gate. A selected head, run/attempt, receipt or raw artifact mutation,
cross-run splice, mismatching proof nonce, invalid expected digest or
inconsistent result blocks rather than combining unrelated evidence.

A matching selected success gives exit 0; a matching failure preserves native
or policy failure. Invalid/missing/mismatched proof emits no receipt and exits
2 when actual native exit is zero, otherwise preserves the actual nonzero
native exit. This latter case is a blocked check, **not** a matched proof; a
valid composed receipt must actually be present. Do not replace original
native enforcement with a successful diagnostic.

The output `coverwhy-pr-composed-delivery-v1` identifies both exact receipt
pins and common plan, request, original run receipt, nonce, semantic,
selection, intent, handoff, service query/evidence, raw/canonical policy and
check/comment commitments. It explicitly reports both receipts reverified,
trusted local-process observation from the independent earlier local runner,
`local_process_reexecuted_by_composer:false`, `identity_authenticated:false`,
`remote_freshness_verified:false`, `publisher_authorized:false`,
`network_used:false`, and `journal_read_or_written:false`.

This is an independently selected saved-state consistency result, not live
PR freshness or an instruction to publish. No atomicity is established across
files or any later effect. Original trusted receipts and outputs must remain
available and independently pinned; same-UID tampering or an operator who
accepts a coherently fabricated receipt can still defeat hash-based trust.
Remote identity, CI runner and actual later publication require separate
independently reviewed controls. Use this as an optional extra offline gate,
not a new hosted CI claim.
