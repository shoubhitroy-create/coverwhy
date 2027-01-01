# Go raw inventory + semantic intent preview (source only)

The ordinary semantic intent guard verifies an independently pinned receipt of
an exact local raw policy replay. It can accept a coherent pair of Go reports
that both omit the same instrumented block: it is not an independent native
instrumentation completeness check. `coverwhy_go_inventory` can strengthen
selected report equality only when a separately known comparable reference
exists; its standalone receipt is not automatically tied to the baseline and
current reports used in the semantic replay.

The optional `coverwhy_pr_go_inventory_intent` composes these two existing
checks. It supports only the existing native semantic replay subset: Go,
statement units, one literal report in one flag on each selected revision,
no multi-shard or other-format comparisons. Start with the saved semantic
replay manifest, its independently retained pin, semantic receipt and pin,
and all usual intent/query/check/handoff evidence. For each side, separately
retain the authoritative comparable reference profile and independently
selected manifest pin, and save the existing `coverwhy_go_inventory` receipt
with its pin. This composition re-executes the two inventory checks on the
exact candidate bytes selected by the baseline and current semantic
manifests; each report's path, byte size, SHA-256 and selected commit must
match, and each receipt must be canonical-equal to the recalculated receipt.
The existing semantic guard revalidates its ordinary projection and native
statements declaration. A different or syntactically invalid receipt,
missing/extra Go inventory, unsupported format or mismatched pin cannot
satisfy the stronger intent.

```sh
python -m coverwhy_pr_go_inventory_intent replay.json \
  --expect-replay-sha256 "$REPLAY_PIN" \
  --semantic-receipt semantic.json --expect-semantic-receipt-sha256 "$SEMANTIC_PIN" \
  --intent intent.json --root head-spool --handoff handoff.json \
  --query query.json --check check.json --native-exit "$ACTUAL_NATIVE_EXIT" \
  --baseline-root base-spool \
  --baseline-reference-manifest base-reference.json \
  --baseline-expect-reference-manifest-sha256 "$BASE_REFERENCE_MANIFEST_PIN" \
  --baseline-reference-report base-independent.out \
  --baseline-inventory-receipt base-inventory.json \
  --baseline-expect-inventory-receipt-sha256 "$BASE_RECEIPT_PIN" \
  --current-reference-manifest head-reference.json \
  --current-expect-reference-manifest-sha256 "$HEAD_REFERENCE_MANIFEST_PIN" \
  --current-reference-report head-independent.out \
  --current-inventory-receipt head-inventory.json \
  --current-expect-inventory-receipt-sha256 "$HEAD_RECEIPT_PIN"
```

Optional `--comment` carries the ordinary saved comment intent. A valid
composition retains the ordinary semantic decision, including native/policy
failure or non-success service state; it does not turn a failing gate green.
If any input is invalid or either reference comparison mismatches, no
composed receipt is emitted: exit 2, except a supplied actual native failure
exit remains authoritative. The result records selected receipt, manifest,
reference and candidate SHA-256 values and exact selected revisions, and
`native_profile_completeness_proven:false`,
`report_to_commit_provenance_verified:false`,
`native_execution_verified:false`, `remote_freshness_verified:false`.

The independently selected reference must be known independently to be
complete for its corresponding source revision, native producer, intended
instrumentation scope/configuration and path convention. The two revisions
may differ; do not simply reuse base evidence for head. A pin or manifest
commit claim does not establish this external provenance. An equally
incomplete reference still matches an incomplete candidate; a coherent
incomplete pair can still pass when the selected references are themselves
incomplete. This boundary is intentional and tested. The tool revalidates
selected byte digests, not an atomic filesystem snapshot, native test
execution, fresh provider state or publisher authorization. No remote
operation, API or automatic policy/publisher integration is provided.
