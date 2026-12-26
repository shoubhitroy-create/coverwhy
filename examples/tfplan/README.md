# Synthetic infrastructure-plan examples

These JSON files mimic the documented Terraform/OpenTofu plan representation.
They were manually assembled for reproducible, offline tests; neither
Terraform nor OpenTofu generated or applied these files.

```console
python -m coverwhy_tfplan inspect examples/tfplan/candidate.json
python -m coverwhy_tfplan compare examples/tfplan/base.json examples/tfplan/candidate.json
```

Expect one newly destructive matched record, one previously destructive
matched record, and one candidate-only destructive record. No resource names,
paths, private values or provider information should appear in the report.
The ordinal references identify records within these synthetic JSON files.

See [the analysis guide](../../docs/tfplan-triage.md) for interpretation,
privacy constraints, supported producer metadata and official format links.
