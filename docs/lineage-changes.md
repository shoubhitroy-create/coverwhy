# Compare saved data-pipeline and artifact lineage receipts (source preview)

When a data pipeline unexpectedly stops, loses a partition, or a consumer reads a different artifact than its producer recorded, a CI job status or CSV quality comparison alone may not explain the evidence. This offline source-preview analyzer checks **explicit saved execution receipts**: declared stages, expected artifacts/partitions, recorded execution outcomes, producer/consumer references, digest/schema/row/partition metadata, and possible declared downstream data paths. It never runs a workflow, opens the data artifacts, hashes actual input/output files, resolves external dependencies, or infers actual data corruption, root cause or stale processing.

## 1. Save one receipt per intended run

Use trusted pipeline/exporter observations or explicitly prepared receipt data. There is no pipeline-tool-specific exporter, filesystem scan or command execution in this module. Give each stage, artifact, partition, run and scope an opaque short logical ID (portable ASCII letters/digits, `.`, `_`, `-`, ≤64 characters, starting with a letter or digit). Paths, URLs, traversal, credential-like labels and arbitrary record content are rejected. Do not use secrets as identifiers or hashes. A scope ID and completion flag are **producer/user assertions**, not independently proven. Use intended matching scope IDs for baseline/current and distinct saved run IDs.

The exact `coverwhy-pipeline-receipt-v1` JSON schema is illustrated below with two stages and fictional metadata. Hash values shown are examples, not actual observations:

```json
{
  "schema": "coverwhy-pipeline-receipt-v1",
  "scope": {"id": "daily-etl", "complete": true},
  "run_id": "run-001",
  "stages": [
    {"id": "extract", "required": true, "expected_outputs": [{"artifact": "raw", "required_partitions": ["day-a"]}]},
    {"id": "load", "required": true, "expected_outputs": [{"artifact": "clean", "required_partitions": ["day-a"]}]}
  ],
  "edges": [
    {"producer": "extract", "consumer": "load", "artifact": "raw", "same_run": true}
  ],
  "executions": [
    {"stage": "extract", "status": "succeeded", "inputs": [], "outputs": [
      {"artifact": "raw", "digest": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "schema_digest": null, "rows": 100, "partitions": ["day-a"]}
    ]},
    {"stage": "load", "status": "succeeded", "inputs": [
      {"producer": "extract", "artifact": "raw", "producer_run": "run-001", "extent": "whole", "digest": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "schema_digest": null, "rows": 100, "partitions": ["day-a"]}
    ], "outputs": [
      {"artifact": "clean", "digest": null, "schema_digest": null, "rows": 90, "partitions": ["day-a"]}
    ]}
  ]
}
```

- `stages` is the declaration of expected stage scope; `required` is explicit, not inferred from whether a step typically runs. `expected_outputs` declares intended artifact IDs and their required partition subset. An empty list is no declared output; `required_partitions: null` means no required partition assertion. `[]` states no specified required partition IDs. Other actual partitions can still exist.
- `edges` are explicitly declared producer→consumer relationships for a specific producer output artifact. Both stages and the producer's expected output must be declared. `same_run: true` requires the consumer's reference to this receipt's producer run; false permits a prior/external run reference but does not validate it. This does not define execution order or establish that the edge actually ran.
- `executions` are actual saved records, at most one per declared stage. Statuses are exactly `succeeded`, `failed`, `skipped`, `not-run`, `unknown`. A declared stage with no execution record remains `record-missing`, never assumed skipped or succeeded. A failed/skipped stage may still list artifact evidence; that is not automatically valid or invalid data. Optional stages are not included in required-stage outcome success counts.
- Outputs use `artifact`, `digest`, `schema_digest`, `rows`, `partitions`. Inputs additionally use `producer` (declared or explicitly recorded producer alias, or `null` for external), `producer_run` (opaque run ID or null), and `extent`. The extent `whole` means the metadata describes the same complete artifact, not the processed result. `subset`/`unknown` may indicate filtered or projected consumption; these **cannot** be asserted equal to the producer's whole-artifact metadata. Digests/schema digests are lowercase 64-digit SHA-256 identifiers or null. Rows are exact integer counts 0 through 10^15 or null; partitions are an exact unique list when recorded, null if unknown. Empty partition observations `[]` are known empty, not null. Schema values/field names/record content are never accepted. These are claims from the receipt producer; the actual bytes/schema are not opened here.
- Expected outputs, stages, edges, execution and input/output identities must be unique within their respective records. Artifact identity is qualified by producer stage, not a global filename. Output records not in declared expectations and actual input references not matching declared edges are observations, not silently ignored. Unknown producer aliases are reported as unlisted references. Internal producer references from a different run may be legitimate when explicitly allowed; required same-run differences are reported as different-run references, not automatic stale/corrupted-data conclusions.

## 2. Inspect and compare evidence

```sh
python -B -m coverwhy_lineage_changes inspect RECEIPT.json --json
python -B -m coverwhy_lineage_changes compare BASE_RECEIPT.json HEAD_RECEIPT.json --json
```

The stage view distinguishes missing record, explicit failure/skip/not-run, unknown and reported success. Expected output evidence distinguishes a recorded stage with absent expected output from no stage record, and actual recorded partitions missing declared required partitions from unknown partition metadata. A failed etc. stage with output metadata remains a failed etc. execution record: matching metadata does not make it succeeded.

For comparable snapshots (same declared scope and contract, distinct recorded run IDs, complete scope asserted and no unknown or missing execution records), the baseline/current view reports exact status transitions, required previously succeeded stages not now reported succeeded, and previously recorded common expected output observations that are now absent in the candidate stage record. Required partition observations are only counted newly missing if the partition was required by both declarations, observed in the baseline output, and absent from the candidate's known partition list. A missing output or unknown partition list is **not** treated as a complete list of missing partitions. Stage, output, required partition set and edge contract changes are presented separately. Scope changes, ambiguous same run IDs, incomplete or missing records cause `limited-receipt-comparison`; all results remain observations, not proof of actual comparable run scope.

### Producer/consumer consistency

The analyzer evaluates declared edges and observed internal input references. A known current-run reference, a recorded producer output, and `extent: whole` allow equality checks of the supplied digest, schema digest, row count and partition set. If any two known field values disagree, the report lists contradictory field *categories*, not the values/digests. A partial match or unknown evidence is not a full metadata match. Other distinct states include absent producer/consumer record or output/input reference, unknown producer run, different-run required reference, allowed prior/external reference not verified locally, unlisted producer, undeclared input, and nonwhole consumption. External inputs are counted separately; no external artifact is queried. Even `recorded-metadata-match` establishes only the equality of recorded fields, not actual artifact correctness, successful execution, verified schema or integrity. The comparison tracks new/changed and continuing issue observations and status transitions.

### Per-stage data metadata and equal output observation

The metadata view compares matching artifact identity records: exact digest/schema equality states, known row-count changes, and counts of partition IDs entering/leaving a recorded set, without printing raw digests/partition IDs or row contents. A missing record is a distinct observation, not treated as zero rows. Different or subset/unknown input extents are explicitly not comparable as the same whole input. The analyzer also identifies when at least one matched, known whole-input digest changed between receipts while the stage's nonempty exact output identity set has all known equal recorded digests. This is **not** an inference of stale outputs, incorrect caching, causality or corruption. For example, the [controlled CSV fixture](../examples/pipeline-lineage/README.md) adds an inactive input row and correctly filters it out, leaving the actual output bytes unchanged. The tool does not replay that transformation.

## 3. Trace possible downstream declared artifact impact

```sh
python -B -m coverwhy_lineage_changes impact HEAD_RECEIPT.json extract --artifact raw --json
```

This traces explicitly declared artifact edges rooted at the named stage. `--artifact` optionally restricts the first-hop root output; it must be a declared output. The selected root is excluded from downstream counts. After the first hop, other downstream declared outputs may be reached (the saved receipt does not prove row-level dependence from the chosen input). Root re-entry in a cycle does not unlock unrelated first-hop root artifacts. Direct and transitive-only stages and shortest declared path lengths are exact over the followed graph; each traversed edge includes its recorded lineage status and producer/consumer statuses. Unknown/undeclared relationships, incomplete evidence and reachable cycles are flagged; cycles are graph structure, not a claim about execution schedule. Unverified and permitted different-run edges remain possible declared relationships. This is a potential data-lineage review aid, never actual propagation or a deployment decision.

## Private bounded output

JSON `schema: coverwhy-lineage-review-v1` is an advisory object with `kind` (`inspect`, `compare`, `impact`), `status`, `advisory_only: true`, exact observation summaries, bounded rows, review suggestions and limitations. Compare contains `scope`, `baseline`, `candidate`, `contract_drift`, `stage_transitions`, `required_previously_succeeded_now_not_succeeded`, `baseline_outputs`, `candidate_outputs`, `expected_output_drift`, `lineage`, `metadata_changes`; inspect exposes `current`, `stages`, `outputs`, `lineage`; impact exposes selected root/first artifact ordinals, reachable stages/edge counts and recorded verification statuses. Status values `observed-receipt`, `limited-receipt`, `observed-comparison`, `limited-receipt-comparison`, `possible-declared-impact-only`, `invalid-input`. Exit 0 means an advisory report, including recorded failures, contradictions or missing data; invalid/unavailable bounded input or output failure exits 2. There is no default gate.

Output uses `sN` and `aN` ordinals for stage and artifact identities: sort the union of the selected receipt(s)' declared stages plus actually referenced non-null producer IDs, and the union of declared/recorded artifact IDs, each independently in lexicographic order, numbering from 1. These ordinals are consistent within a report, not stable across unrelated receipt sets. Map locally using your own input receipt if needed. No raw run/scope/stage/artifact/partition IDs, raw SHA values/schema data/record content are printed, even in JSON. Row counts and aggregate facts can still be private, so review before sharing. Detail lists show at most 1,000 rows with exact `count` and `omitted`; aggregate counts are not truncated. No third-party or network access.

Inputs are explicitly named bounded regular UTF-8 JSON files (8 MiB each), at most 4,096 stages/execution records, aggregate 32,768 stage/artifact/edge records and 100,000 partition identities per receipt. All exact count fields are bounded; duplicate keys and floating/nonfinite/oversized numeric values fail explicitly. The existing workspace safe-open boundary rejects private-named/linked/special files and unsupported network paths, but cannot guarantee race-free hostile filesystems; use stable local receipt files. No source, workflow, artifact or data path can be supplied within the schema or followed. The example receipts are generated by actual **synthetic** local CSV fixture operations in tests only. Publication, integration and real external pipeline exporters remain separate decisions.
