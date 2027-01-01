# Fixed local Go execution + independently selected reference inventory

The fixed reviewed native Go runner can record a local process, its actual
exit and exact Go coverage/test-event bytes; it cannot prove native
instrumentation completeness. The independent Go block inventory verifier
can compare one selected report with a separately known comparable complete
reference; its result alone cannot establish that the candidate came from
an observed local execution. This optional source-only composition links
those two selected receipts without creating a remote or PR authorization.

Start with the original `coverwhy_local_go_run_proof` request, raw receipt,
retained output-parent run directory, independently retained SHA pins,
expected nonce and actual native exit. Separately select a trusted reference
profile externally established as complete for the **same** reviewed tested
commit, exact Go module bytes, selected producer, fixed native runner scope
and instrumentation configuration/path convention. Retain the independently
selected `coverwhy_go_inventory` reference manifest and inventory receipt;
that inventory receipt must have been generated against the candidate from
the selected local proof, not another report. In addition retain an
independent context assertion containing exactly these fields, selecting
the SHA of the raw reference manifest:

```json
{"schema":"coverwhy-local-go-reference-context-v1","tested_commit":"<same full commit>","module_path":"example.test/module","module_sha256":"<exact go.mod SHA256>","producer":{"runner":"go-root-native-count-json-v1","go_sha256":"<selected executable SHA256>","go_version":"<selected Go version>"},"scope":"root-dot-count-no-cgo-local-toolchain-v1","reference_manifest_sha256":"<independent raw reference manifest SHA256>"}
```

The scope identifier refers to the existing fixed root-module native
`go test` count-mode invocation, cgo disabled, no alternate test selection
or inherited Go configuration, and local toolchain/module resolution. It
is **a trusted operator assertion**, not proof this was the actual producer
or scope of the reference. The fixed local runner does not implement CI
policy or `coverwhy.json` gate semantics; the context pins the `go.mod`
module configuration actually consumed by that fixed runner. The selected
producer executable digest is not a whole-toolchain attestation. Do not
obtain fresh pins from potentially changed evidence or use a reference from
another revision/configuration just because its raw counts are the same.

```sh
python -m coverwhy_local_go_inventory_proof \
  --request request.json --expect-request-sha256 "$REQUEST_PIN" \
  --expect-nonce "$NONCE" --receipt local-run.json \
  --expect-receipt-sha256 "$LOCAL_RECEIPT_PIN" \
  --expect-native-exit "$ACTUAL_EXIT" --output-parent native-runs \
  --reference-context reference-context.json \
  --expect-reference-context-sha256 "$CONTEXT_PIN" \
  --reference-manifest independent-reference.json \
  --reference-report independent-reference.out \
  --inventory-receipt inventory.json \
  --expect-inventory-receipt-sha256 "$INVENTORY_RECEIPT_PIN"
```

The verifier revalidates the existing selected local-run proof, including
its original native exit, artifact byte lengths and raw hashes, and exact
observed native coverage/event facts. It does not rerun tests. The reference
context must exactly equal the observed proof's selected tested commit,
module path/digest, producer and fixed scope, together with the independently
pinned reference-manifest digest. It then re-executes native inventory
verification on the exact Go coverage SHA from the proof and the selected
reference manifest/report, and requires the independently pinned inventory
receipt to be canonical-equal to the recalculated matching receipt. Native
failure remains exit1 even on matching reference. For invalid input or
mismatch, no composed receipt (exit2, or supplied actual native failure
exit1 preserved).

Selected reference equality does not prove reference capture or completeness.
If a truly complete candidate is paired with an incomplete selected
reference, comparison refuses; if the chosen reference and candidate are
both incomplete in an identical way, equality alone cannot prove either
complete. The independent local-run receipt/pin is necessary but only a
trusted observation, not a global nonce ledger, independent authentication
or cryptographic provenance; re-pinning a fabricated receipt defeats that
trust assumption. An authentic historical proof with identical bytes and
its expected nonce is not proof of remote freshness. No hostile-code or
network sandbox, new source execution, JUnit conversion, semantic PR or
selected delivery lineage, provider operation or publisher authorization
is claimed. No automatic policy/publisher integration.
