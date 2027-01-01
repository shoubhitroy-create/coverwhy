# Aggregate evidence contract v1

Experimental and source-only. `coverwhy_service_contract.py` turns one CI run
into one small JSON object that the local evidence service can store. The object
holds counts, identities and digests. It never holds source, file paths, test
names, problem text or report bodies.

- Field shapes: [service-evidence-v1.schema.json](service-evidence-v1.schema.json).
  The schema cannot express every rule below; `parse_evidence()` decides.
- Working examples: [examples/aggregate-service](../examples/aggregate-service/README.md).

## Who says what

| Part | Where it comes from |
|---|---|
| `identity`, `observed_at`, `native`, `shards` | The caller asserts it. Only its form is checked. |
| `scopes`, `policy` | Read from one `coverwhy-check --json` report and checked against its counts. |
| `tests` | Counted from JUnit XML by CoverWhy's `testhealth` parser. |
| `sources` | SHA-256 and size of each input file. |

A digest shows that two inputs had the same bytes. It does not prove that a test
ran, who ran it or on which commit. Someone who can write the policy report can
write a consistent false one.

## Build

```python
evidence = build_evidence(
    policy_report=report_bytes,   # or None
    policy_exit=0,                # exit code of the coverwhy-check process
    mode="strict",                # "advisory" if --advisory was used
    junit_reports=[junit_bytes],
    identity={"project": "calc", "repository": "example/calc", "branch": "main",
              "commit": full_commit_id, "run_id": "1234"},
    observed_at="2026-01-01T10:00:00Z",
    native={"status": "passed", "exit_code": 0},
    shards={"state": "complete", "expected": 2, "received": 2},
)
```

Run `coverwhy-check` with `--commit`. A report without a commit, or with another
commit, is refused.

| Mode | `policy_exit` must be | Stored `policy.exit_code` |
|---|---|---|
| `strict` | the report's own `exit_code` | the same value |
| `advisory` | 0, because `--advisory` exits 0 after any completed evaluation | the report's own `exit_code` |

If the policy never ran, pass `None` for both the report and the exit code. If it
crashed, pass its exit code (2 or higher) and no report. Both give
`"policy": null`; the crash code is not stored.

The report does not say whether `--advisory` was used. The builder refuses a
failed advisory run labelled `strict`, but it cannot detect a passing one.

## Scope states

| State | Counts | Meaning |
|---|---|---|
| `observed` | set | The reports arrived and nothing made the scope unreliable |
| `incomplete` | `null` | Something arrived, but the counts cannot be relied on |
| `missing` | `null` | No usable report arrived |
| `carried` | `null` | Only older evidence exists, from `carried_from` |

- `total` is always present. Without a policy report it is the only scope the
  builder writes, and it is `missing`.
- `observed` with `measured: 0` is a real zero denominator, for example a
  component that matches no measured file. Its percent is `null`. The builder
  accepts it only when the policy report lists no problem at all.
- A total that mixes statements and lines is `incomplete` with `unit: null`.
  The policy can still pass on the flags' own thresholds.
- Only flags can be `carried`. A total or component is then `incomplete`, or
  `missing` when no report arrived for any flag.
- With `partial` shards, every scope that would be `observed` is `incomplete`.
- An empty report file counts as nothing received.
- The policy engine allows flag and component names that start with `_`, `.` or
  `-`. Evidence labels do not, so such a report is refused. Rename the flag.

## What is recomputed

The builder does not accept a percent, status, verdict or gate that the report's
own counts contradict:

- Project, patch, branch and function minimums are recalculated exactly from
  counts, through the validator in `coverwhy_pr_check_preview`.
- `max_drop_pp` must fit the intersection of the possible exact drops implied by
  current counts, displayed baseline percent, and displayed drop. The threshold
  verdict must be possible somewhere in that intersection. A baseline of
  100.00% is exactly 100%; other rounded displays have bounded precision, so
  this detects contradictions but does not reconstruct the true baseline.
- `max_lost_lines` must equal the number of lost lines listed in the report.
- A `not_applicable` patch minimum needs a matching patch row whose status is
  `not_applicable`, zero measured/covered/uncovered/partial counts, and null
  percent and actual; a contradictory row cannot waive a gate.
- The verdict and exit code must follow from the checks and problems.

A gate that was removed from the configuration cannot be detected.

## Tests

`records` counts testcase records, not unique tests. `unknown` is never added to
`passed`. The state is `incomplete` when any of these is true:

- the same test identity appears more than once (a retry, or two environments);
- a suite's declared totals disagree with its records;
- a file has no testcase and declares no zero total;
- the shards are `partial` (an imported envelope with partial shards cannot
  claim an observed test summary).

The same JUnit bytes supplied twice are refused, not counted twice. Failed
or error records never count as success, whatever native status is claimed.

## Gate

The gate is derived each time, never stored. `gate_from_facts()` is the only
implementation of the order below; `gate()` validates the evidence and calls it.
Facts outside the contract raise an error. The first match wins.

| Gate | When |
|---|---|
| `native_failed`, `native_unverified`, `skipped` | Native status is failed, unknown or skipped |
| `tests_contradict_native` | Native status is passed, but the JUnit report has failed or error records |
| `policy_unavailable` | No policy report |
| `advisory_only` | The policy ran with `--advisory` |
| `policy_failed`, `policy_inconclusive` | The verdict is fail or inconclusive |
| `no_applicable_gate` | No threshold was actually met |
| `policy_inconclusive` | Every applicable threshold was met, but shards are `partial` |
| `tests_incomplete` | An otherwise passing strict gate has a supplied JUnit summary marked incomplete or containing unresolved (unknown) outcomes |
| `passed` | Everything else. The only pass. |

`unknown` shards do not change the gate, so read the shard state beside it.
Assert `complete` or `partial` when you know it.

**Private preview compatibility:** `tests_incomplete` is a new non-passing gate
reason, not a new evidence field. The gate is computed on read; older saved
v1 envelopes that supplied incomplete or unresolved test evidence can now
return a different reason. Update query clients to accept the expanded gate
enum. No data rewrite or new schema field is needed. This does not require
JUnit, assert that zero declared records mean tests ran, or count an unknown
outcome as a known failure. An opt-in policy requiring a JUnit report or a
minimum number of executed records is a separate decision, not this gate.

## Input limits

Evidence is one UTF-8 JSON object of at most 1 MiB and 512 scopes. Policy
reports are limited to 4 MiB and 4,096 gates, JUnit files to 32 MiB each.
Duplicate keys, unknown or missing keys, floats, `NaN`, booleans used as
numbers, integers over 10^15, a byte order mark, lone surrogates and deep
nesting are refused. Error messages are fixed text and never repeat input.

Key order and whitespace do not matter. `scopes` must be sorted by name, and
`sources` by role and digest. `evidence_digest()` hashes the canonical form.
