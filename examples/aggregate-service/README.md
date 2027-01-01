# Aggregate evidence examples

Three small evidence files in the format described in
[service-evidence-contract.md](../../docs/service-evidence-contract.md). The
project, commits and run names are made up. The coverage counts are real output
of `coverwhy_policy` over the files in `project/`.

| File | What it shows | Derived gate |
|---|---|---|
| `passed.json` | Both reports arrived and the unit threshold is met | `passed` |
| `carried.json` | The integration report did not arrive; only older evidence exists | `policy_inconclusive` |
| `skipped.json` | The native job was skipped, so every scope is missing | `skipped` |

## Produce them again

From the repository root:

```sh
work=$(mktemp -d)
cp -R examples/aggregate-service/project "$work/project"
base=1111111111111111111111111111111111111111
head=2222222222222222222222222222222222222222

python -m coverwhy_policy --config "$work/project/coverwhy.json" --commit "$base" \
  --save-snapshot "$work/base.json" --json > "$work/passed-policy.json"
echo "exit $?"   # 0

rm "$work/project/integration.info"
python -m coverwhy_policy --config "$work/project/coverwhy.json" --commit "$head" \
  --baseline "$work/base.json" --json > "$work/carried-policy.json"
echo "exit $?"   # 1
```

Then build the evidence, passing the exit codes you just saw:

```python
from pathlib import Path
import sys
import coverwhy_service_contract as contract

work = Path(sys.argv[1])
base, head = "1" * 40, "2" * 40


def build(name, commit, run_id, observed_at, native, shards, report=None, code=None, junit=()):
    evidence = contract.build_evidence(
        policy_report=report, policy_exit=code, mode="strict", junit_reports=list(junit),
        identity={"project": "calc", "repository": "example/calc", "branch": "main",
                  "commit": commit, "run_id": run_id},
        observed_at=observed_at, native=native, shards=shards)
    (work / name).write_bytes(contract.canonical(evidence))
    print(name, contract.gate(evidence))


junit = (work / "project/junit.xml").read_bytes()
passed = {"status": "passed", "exit_code": 0}
build("passed.json", base, "run-1", "2026-01-01T10:00:00Z", passed,
      {"state": "complete", "expected": 2, "received": 2},
      (work / "passed-policy.json").read_bytes(), 0, [junit])
build("carried.json", head, "run-2", "2026-01-02T10:00:00Z", passed,
      {"state": "unknown", "expected": None, "received": 1},
      (work / "carried-policy.json").read_bytes(), 1)
build("skipped.json", head, "run-3", "2026-01-02T11:00:00Z", {"status": "skipped", "exit_code": None},
      {"state": "unknown", "expected": None, "received": 0})
```

The files here are indented for reading; the script writes canonical bytes. Both
forms parse to the same evidence with the same digest. The `policy-report`
digest and `tool_version` change with the CoverWhy version.
