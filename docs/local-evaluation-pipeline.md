# Experimental local service-facing evaluation, without a service

The source-only `coverwhy_local_evaluation` command joins the exact local report inventory validator and the strict native aggregation preview. It emits a small **redacted typed JSON response**, not an HTTP endpoint, job scheduler, database, account/authentication system, upload service, coverage gate or hosted product. No raw report text, paths, private flags, source identifiers, line coordinates, or report bytes are included in the response.

## Run on independently trusted inputs

Use the complete expected manifest described in [local ingress validation](local-ingest-manifest.md). Independently establish the approved local report directory, the trusted source checkout corresponding to its declared scope/head and actual native test process exit. Do not accept a source path, trusted scope identity, expected inventory, config, or native exit from an arbitrary untrusted server upload. The local pipeline checks exact report byte size and digest, and reuses the bounded strict source aggregation parser; it cannot independently prove those reports came from that checkout, that a test ran, or that the caller's declaration is authorized.

    python -m coverwhy_local_evaluation inventory.json \
      --report-root ./artifacts --source-root ./checkout \
      --native-exit "$ACTUAL_NATIVE_TEST_EXIT" > evaluation.json

The roots are explicit independently approved local directories. The trusted native process exit is a required caller-supplied integer 0..255, not inferred from a JUnit file or a passing coverage measurement. Existing narrow per-format aggregation and source mapping limitations apply. The aggregate adapter temporarily stages the already verified immutable report bytes in privately named temporary files, then uses the strict parser. No original report paths are reopened by aggregation, there is no retained spool, and no new durable file is written by default.

When a producer's report paths need explicit mapping, provide a trusted local mapping-only config with exactly these fields (the default has empty path fixes/ignore and false separator normalization):

    {
      "schema": "coverwhy-local-evaluation-config-v1",
      "path_fixes": [{"from": "fixtures/", "to": "src/fixtures/"}],
      "ignore": [],
      "normalize_separators": false
    }

Add `--mapping-config local-mapping.json`. Lists retain declaration order; no commands, thresholds, carryforward, or report discovery are accepted. The existing strict adapter interprets mappings and scope selection; it may decline the input. Its local preview caps are smaller than the ingress caps (16 flags, 64 reports, 32 MiB current report bytes, bounded source lookups and measured identities), so complete byte validation is not proof of aggregate validity.

## Typed, redacted status

The `coverwhy-local-evaluation-v1` envelope has deterministic domain-separated hashes for the declared project/repository/branch/scope (`workspace_id`), canonical expected inventory + mapping config + native exit (`request_id`), and the mapping config itself (`mapping_config_sha256`). Exact native checkout content or path location is not authenticated by those identifiers; relocating the trusted source/report directories does not itself change an ID. Invalid input without a validated identity has null IDs. These are caller-local identifiers, not authorization credentials, proof of tenant isolation, or durable replay protection.

`ingress` exposes just the private canonical receipt digest, inventory digest, completeness and verified/expected counts. `measurement` exposes per-format native covered/measured counts and separate line-subset metrics, fixed issue-type counts, and no raw flag names or per-file information. Go statement measurements are never added to ordinary line counts. The native line subset and experimental reported hit/partial/miss/unknown summary remain separate; an inconclusive score is null. For conflicting cross-format paths, observed counts from independent valid formats may remain visible while the incomplete common line denominator and its classification counts/score are null. Unavailable/malformed inventory or a semantically invalid aggregate withholds the entire measurement rather than reporting a partial native score. The experimental metric is not equivalent to Codecov or authenticated executable-line semantics.

| evidence_status | Local process exit with native exit 0 | Meaning |
|---|---:|---|
| measurement_available | 0 | Local diagnostic processed valid per-format evidence; one or more experimental/line metrics can be explicitly unavailable/not applicable. Not a gate or proof of passing tests. |
| partial_metrics | 1 | Valid independent measurements exist but common line scope is inconclusive, e.g. different line formats share a path. |
| incomplete_inventory | 1 | A declared expected report is unavailable/unsafe, wrong length or digest; all measurements withheld. |
| aggregate_inconclusive | 1 | Complete byte inventory but invalid/incomplete native parsed evidence; all measurements withheld. |
| invalid_request / invalid_inventory / inventory_conflict | 2 | Invalid input/config/root, malformed or duplicate expected inventory, or conflicting trusted prior receipt. |
| aggregate_unavailable | 2 | Strict aggregation preview refuses the input or its limits; no measurement projection. |
| receipt_output_failed | 2 | Requested private receipt cannot be safely published; evaluation fails closed and withholds measurements. |

A nonzero native process exit **always takes precedence**: top-level `status` becomes native_failed and exit code remains that actual caller exit, even if evidence is also invalid, incomplete, or its receipt destination is blocked. The separate `evidence_status` still explains the measurement state, and valid observations may be shown without changing native failure. A validly parsed command with invalid evidence yields typed redacted JSON rather than raw exception text. CLI grammar and ordinary stdout-device errors remain conventional command errors.

`policy_evaluated:false`, `gate_verdict:null`, `identity_verified:false`, `report_provenance_verified:false`, and `network_verified:false` are explicit. An exit 0 on this diagnostic cannot replace strict coverage policy or native test controls.

## Optional private receipt, deterministic retry

To save the original exact canonical ingress receipt, explicitly choose a **new private JSON file outside both approved source and report roots**:

    python -m coverwhy_local_evaluation inventory.json \
      --report-root ./artifacts --source-root ./checkout \
      --native-exit "$ACTUAL_NATIVE_TEST_EXIT" --receipt-out ./private-evidence/receipt.json

That output deliberately retains the private manifest's relative paths and declared project/run identities, so do not publish or share it as the redacted response. The destination must have an existing safe parent, must never overwrite another file, and is exclusive-published from a completed temporary file. A partial inventory receipt can be saved for a later resume; malformed inventory has no receipt to write. The receipt is an ingress result, not later semantic aggregate success. No implicit receipt output occurs. On an exceptional late output-cleanup failure the caller should verify any newly existing receipt before use; a failed response never claims measurements are usable.

Pass an independently trusted earlier private receipt as `--previous-receipt ./private-evidence/receipt.json` for a retry/resume of the exact same declared inventory. Reordered input JSON and the same bytes/config/native exit preserve workspace/request IDs and receipt bytes; newly arrived files may change the evidence status while the declared request identity stays the same. No duplicate count, implicit new run, durable global ledger or concurrent multi-tenant transaction is implemented. The caller must independently trust the prior receipt and exact expected metadata.

The source tests exercise actual saved native Python coverage.py JSON/LCOV/Cobertura, Java JaCoCo, and Go coverprofile fixtures, independent mixed-format refusal, valid zero/unknown metric semantics, missing/wrong bytes, malformed/duplicate declarations, native failure precedence, mapping and output constraints, immutable exact receipt retry/resume, and digest-valid malformed semantic input. These are local controlled native-artifact replays, not new production CI test executions or hosted evidence.
