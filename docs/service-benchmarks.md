# Service and policy benchmarks: method

`scripts/service_benchmark.py` runs two or more CoverWhy checkouts on the same generated inputs. This page describes the
method only. No measured results are recorded here yet.

```sh
python scripts/service_benchmark.py base=PATH candidate=PATH service=. --json result.json
```

Add further checkouts as more `NAME=PATH` arguments. The first one that supports a case is the reference for that case.
Run it on an otherwise idle Linux or macOS machine. To check only that it works, use `--lines 1200 --service-runs 5`; do
not quote timings from such a run.

## Cases

| Case | Command | Input |
| --- | --- | --- |
| `compare-lcov` | `coverwhy --format lcov --json` | Two LCOV reports of the same files |
| `policy-lines` | `coverwhy-check`, line gate | One LCOV report |
| `policy-metrics` | `coverwhy-check`, line, branch and function gates | One LCOV report with those records |
| `policy-flags` | `coverwhy-check`, line gate | Four flags, each with a full report of all files |
| `policy-one-shard`, `policy-many-shards` | `coverwhy-check`, line gate | The same records in one file, or split by source file into up to eight |
| `service-ingest` | `coverwhy_service ingest` | All evidence files in one command, into a new empty store |
| `service-query-runs`, `service-query-history` | `coverwhy_service query` | A store filled by the same checkout, one page of up to 200 |

- Coverage cases run at 100,000 and 500,000 measured lines by default (`--lines`). That is the size of one full set of
  files: `policy-flags` reads four times as many records, and `compare-lcov` twice as many.
- Service cases do not depend on the line count, because the service stores only aggregates. Their size is
  `--service-runs` evidence files (default 200) with 40 scopes each.
- A checkout without the needed module is `unsupported` for that case. The public base has no `coverwhy_policy.py`, so
  `compare-lcov` is the only case that compares it with later checkouts.
- `policy-many-shards` splits files between shards. It does not measure overlapping shards that report the same files.

## Measurement

- Inputs come from a fixed `--seed`. Reports and sources are identical for every checkout; each checkout makes its own store.
- Every sample is a new process. Order alternates: A B, B A, A B, B A. At least four rounds, always an even number.
- Wall time includes Python startup. CPU is user plus system time, and peak memory is the maximum resident size, both
  from `wait4` for that one process. On Linux the peak cannot read lower than the size of the harness, which is printed.
- The table shows medians, and the fastest and slowest wall time. The JSON file has every sample, the commit, the number
  of modified or untracked files, a digest of each checkout's top-level modules, and the machine's load before and after.
- Standard output is hashed for every sample. If a run fails, its output changes between rounds, or two checkouts
  print different bytes, that comparison is **invalid**: no ratio is given and the command exits 1.
- If the wall-time ranges of two checkouts overlap, the result says there is no clear difference. This is a simple check,
  not a statistical test.

## First and repeated processes

`first_process` in the JSON file is one run before the rounds, with no compiled bytecode for that checkout yet. The rounds are
repeated processes with bytecode present. **Neither is a cold disk cache.** The inputs were just written, so they are normally
in memory. The harness never drops the system's page cache, because that affects the whole machine. First runs are not
alternated, so do not compare them between checkouts.

## Profile

`--profile NAME` also runs `policy-lines` of that checkout under `cProfile`, separately from the timed runs. The profiler
slows Python calls much more than C code, so use its ranking as a hint and never as a time.

## What this does not show

Generated LCOV with 500 short lines per file is not a real project. Other formats, diffs, baselines, concurrent use, HTTP
serving and other machines are not measured. Equal output on these inputs does not prove equal behaviour on others.
