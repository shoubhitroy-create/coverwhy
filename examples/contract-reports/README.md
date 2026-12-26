# Synthetic API contract report fixtures

These are independently constructed examples of the documented oasdiff and
Buf output shapes, not native runs of either producer. The test suite also
exercises actual producer-documentation and upstream formatter test snapshots.

```console
python -m coverwhy_contract_reports summarize --report oasdiff-changelog=examples/contract-reports/oasdiff-candidate.json --report buf-breaking=examples/contract-reports/buf-candidate.jsonl --policy examples/contract-reports/policy.json
python -m coverwhy_contract_reports compare --format oasdiff-changelog examples/contract-reports/oasdiff-base.json examples/contract-reports/oasdiff-candidate.json --same-scope --json
```

The summary reports two breaking observations and one additive observation.
The explicit synthetic SemVer policy's proposed 1.3.0 candidate is below the
observed major minimum. The comparison observes a producer fingerprint with
changed classification and one fingerprint supplied only in the candidate.
Neither result certifies real client breakage, producer completeness or
successful execution.
