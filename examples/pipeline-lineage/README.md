# Controlled CSV ETL receipt example (synthetic)

The receipts here come from the real deterministic **synthetic** CSV transformation in `test_coverwhy_lineage_changes.py`. That test helper explicitly creates, writes, reads, hashes and filters its own small local CSV fixtures; no user data, real pipeline task, or external workflow is run. The production analyzer opens only the saved JSON receipts, never the referenced artifacts.

The three declared stages (`extract`, `transform`, `publish`) record whole-artifact SHA-256, a recorded schema digest, row counts and observed partition IDs. The transform filters inactive rows. Two comparisons use different controlled candidate runs:

```sh
python -B -m coverwhy_lineage_changes compare examples/pipeline-lineage/before.synthetic.json examples/pipeline-lineage/filter.synthetic.json --json
python -B -m coverwhy_lineage_changes compare examples/pipeline-lineage/before.synthetic.json examples/pipeline-lineage/missing.synthetic.json --json
python -B -m coverwhy_lineage_changes impact examples/pipeline-lineage/filter.synthetic.json extract --artifact raw --json
```

- **Filter run:** an inactive input row was added (raw 3 → 4 rows); the transform's whole-input digest changes, but its filtered output bytes/digest remain equal. Exactly one such stage observation is reported, never a staleness or causal conclusion. Both declared consumer edges have matching recorded metadata within each run.
- **Missing run:** partition B is actually removed from the raw and clean fixture files, and publish is explicitly skipped (there is no published fixture file). The two newly missing common required partition observations are raw and clean; one previously recorded common expected artifact is absent from the new stage's output record. The skipped stage is not counted succeeded; missing artifact and missing partition observations are not conflated.
- **Impact:** from the declared extract/raw output, transform is a direct downstream stage and publish is transitive-only. This is a possible declared data path, not actual row propagation.

No raw identifiers, digests or data values are present in the analyzer's output; IDs in these example input files are fictional local receipt aliases. Advisory findings are not default gates.
