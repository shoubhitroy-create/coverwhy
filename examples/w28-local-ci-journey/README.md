# W28 Local CI Journey (Example)

Self-contained, offline, zero-mutation end-to-end local CI journey wired to W28's
real modules without duplicating their logic or creating a second PR publisher.

## What runs

1. **Pre-flight checks** — verifies Python >= 3.9, `coverage.py` >= 6.0, `pytest` >= 7.0,
   Go >= 1.20 (`GOPROXY=off`), Git >= 2.25, and pinned fixture files.
2. **Native execution + retention** — copies `fixture/` into a fresh isolated temp
   workspace inside `--out-dir` and runs Python shard A, Python shard B, and Go unit
   tests (two chronological JUnit runs so grouped analytics has 2 ordered runs).
   Artifacts are retained even when a native test fails.
3. **W28 selected-job manifest capture & review** — calls
   `examples/selected-job-aggregate/capture.py` and `review.py` to record SHA-256s
   and verify Python lines (`4/4`, branches `2/2`) stay separate from Go statements
   (`2/3`, branches unavailable).
4. **W28 grouped JUnit analytics** — calls `coverwhy_test_analytics.py` with
   `--same-scope --group-manifest ... --json` and `--show-shards` (forward-only
   relative paths under `reports/junit-runs/`), distinguishing `observed`, `missing`,
   `unavailable`, and `duplicate` shard states.
5. **Native coverage gates & handoff receipt** — calls `coverwhy_policy.py` for strict
   per-language gates plus a mixed-unit baseline proof (`total` and `component:mixed`
   stay `null` / `inconclusive`). Writes a redacted `coverwhy-local-ci-journey-v1`
   receipt linking W28's existing local PR review contract (`examples/local-pr-review/`
   and `docs/pr-local-summary.md`).

## Quick run

POSIX (Linux verified; macOS untested):

```sh
./examples/w28-local-ci-journey/run_journey.sh --out-dir /tmp/w28-journey-demo --scenario full_pass
```

PowerShell (static-only on Linux; `pwsh` unavailable — queued for Gemini Windows vetting):

```powershell
.\examples\w28-local-ci-journey\run_journey.ps1 -OutDir "$env:TEMP\w28-journey-demo" -Scenario full_pass
```

## Scenarios

| Scenario | Exit | Behavior |
|---|---:|---|
| `full_pass` | 0 | All steps pass; mixed Go+Python baseline remains `null` |
| `partial_group` | 1 | Omits `py-shard-b`; capture refuses partial inventory, JUnit marks `missing` |
| `duplicate_shard` | 1 | Reuses `run_01` bytes for `run_02` `py-shard-b`; JUnit marks `duplicate` |
| `native_failure` | 1 | Real pytest failure with passing coverage gates; artifacts retained |
| `wrong_workspace` | 2 | Pre-flight rejects mismatched workspace before running tests |
| `missing_tool` | 2 | Pre-flight rejects absent native tool with install hint |

## Related W28 docs

- Full walkthrough & platform matrix: [docs/w28-local-ci-journey-guide.md](../../docs/w28-local-ci-journey-guide.md)
- Existing local PR review contract (not duplicated): [examples/local-pr-review/README.md](../local-pr-review/README.md) & [docs/pr-local-summary.md](../../docs/pr-local-summary.md)
- Saved-report doctor (not duplicated): [docs/doctor.md](../../docs/doctor.md)
- Sharded local CI guide: [docs/local-sharded-ci-journey.md](../../docs/local-sharded-ci-journey.md)
