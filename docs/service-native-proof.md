# Native producer proof for the local aggregate service

Experimental, source-only. `tests/service-native/` holds tiny sources, the reports that real
tools wrote for them, and `manifest.json` with the exact tool versions, every command with its exit code,
commit IDs and SHA-256 checksums. `test_service_native_fixtures.py` runs those reports through
`coverwhy-check` and `coverwhy_service` build, ingest and query. It uses no toolchain or network.

Expected numbers come from `scripts/service_native_oracle.py`. It imports no CoverWhy module, has its own
small readers, and checks each result against the total the producer printed itself. For Go and gcov that
total is only a rounded percentage. This proves agreement on these small files, not on every report a
producer can write.

## Producers

| Ecosystem | Versions | Coverage | JUnit |
|---|---|---|---|
| Python | Python 3.13.18, coverage.py 7.18.1, pytest 9.2.0 | genuine JSON, LCOV, Cobertura; branch on | genuine |
| JavaScript | Node 22.24.0, c8 1.0.0 | genuine LCOV | genuine, Node's reporter |
| Go | Go 1.27.5 | genuine coverprofile | **missing**: `go test` writes none and no converter was used |
| C (no C++) | GCC and gcov 13.3.0, LCOV 2.0-1 | genuine gcov text, gcov JSON, LCOV | genuine, CTest 3.28.3; CoverWhy refuses it |
| Java | javac 21.0.13.1, Maven 3.9.11, JaCoCo 0.8.16, JUnit 5.14.5, Surefire 3.6.1 | genuine JaCoCo XML | genuine |
| .NET | SDK 8.0.134, coverlet.collector 6.0.4, JunitXml.TestLogger 7.1.0, xunit 2.9.3 | genuine Cobertura | genuine |

LCOV and the .NET SDK were installed with apt. Gradle was not used.

## Oracle numbers (base, then head)

Every number CoverWhy and the service report for these scopes is equal, except the one marked. For C, the service comparison uses
LCOV; `coverwhy-gcov` confirms line counts from plain gcov text. The private candidate also supports the explicit saved v1 JSON advisory comparison, which agrees with the retained native line and taken-branch counts; strict policy remains unchanged.

| Report | Lines or statements | Branch outcomes | Functions entered | Changed lines covered (head) |
|---|---|---|---|---|
| Python, all three formats | 16/19, 24/27 lines | 5/8, 11/14 | LCOV only: 3/3, 4/4 | 7/9 |
| JavaScript | 16/18, 23/25 lines | 3/5, 5/8 | 2/2, 3/3 | 6/8 |
| Go | 11/15, 16/23 **statements** | not reported | oracle only: 3/3, 4/4 | 4/8, 1 more partial |
| C, all three formats | 4/9, 11/13 lines | 3/6, 5/8 | 1/2, 3/3 (changed: see defect 1) | 3/4 |
| Java | 5/7, 9/11 lines | 1/4, 3/6 | 2/3, 4/4 | 3/4 |
| .NET | 4/11, 13/17 lines | 0/4, 4/8 | not reported | 4/6 |

Go function entries come from `go tool cover -func`; a coverprofile has no functions, so CoverWhy reports none.
Project and patch thresholds are tested at the exact two-decimal value (pass) and one hundredth above it (fail).

## Metric differences

- c8 measures every physical line, including comments, and counts V8 block ranges as branches with one outcome each.
- GCC counts emitted jumps, coverage.py line-to-line arcs, JaCoCo and Coverlet bytecode targets. They are not comparable.
- A Go line with both a run and an unrun block is partial, not covered. A policy that mixes Go with line formats has
  no total: the service stores that total as `incomplete`, and flags and components keep their own counts.
- `switch {` and `case` lines are outside every Go block, so a change to them makes the Go patch gate inconclusive.
- coverage.py writes an LCOV section without branch or function records for an empty `__init__.py`. That withholds the
  LCOV branch and function project gates. The JSON and Cobertura exports of the same run are not affected.
- A changed C prototype in an unreported header makes the patch gate inconclusive unless the header is ignored.

## Scenarios, as observed

| Case | `coverwhy-check` | Service gate |
|---|---|---|
| Genuine gain, 84.21% to 88.88% | pass | `passed` |
| Inflation, 84.21% to 89.02% with 6 unchanged lines lost: percentage gates only | **pass**, losses listed | **`passed`** |
| The same with `max_lost_lines: 0` | fail | `policy_failed` |
| All shards (Python, Go) | equals the unsharded run | `passed` |
| Shard missing, declared partial or wrongly declared complete | inconclusive | `policy_inconclusive`, counts withheld |
| One shard configured alone, declared 1 of 2 | pass | `policy_inconclusive`, counts withheld |
| No policy report | not run | `policy_unavailable`, scope `missing` |
| The same shard twice | inconclusive | the same JUnit file twice: build exit 2 |
| The same evidence twice; the same run ID with other evidence | not applicable | `duplicate`; `conflict`, exit 3, first kept |
| Stale report with baseline and diff | inconclusive | `policy_inconclusive` |
| Stale report without a diff, all its lines still exist | **pass** | **`passed`** |
| Stale: line past the end, or Go columns that do not fit | inconclusive | not run |
| Policy report commit differs from identity commit | pass for its own commit | build exit 2, nothing written |
| Zero denominator (empty Python file, Go package with only types) | inconclusive, no percentage | `policy_inconclusive`, `incomplete` |
| Renamed and edited file | pass, 16/19, no losses | `passed` |
| Eight reports given as the wrong format | inconclusive | not run; as policy or JUnit input: build exit 2 |
| Failing test, native declared failed / unknown / passed | pass | `native_failed` / `native_unverified` / `tests_contradict_native` |

## Known defects and limits

1. **False green in the changed-function gate.** A blank added line above an untouched function counts that function as
   changed. In `out/head/c/uncalled.info` the new function is never called: the producer has 0/1, CoverWhy says 1/2, and
   `functions.patch.min: "50"` passes. `test_function_patch_attribution` pins it; update that test with the fix.
2. **Stale reports.** Reports do not identify their source. Give `coverwhy-check` a baseline and a diff.
3. **Percentages hide losses.** Use `indirect.max_lost_lines`.
4. **CTest JUnit is refused.** Genuine files carry `status="run"`, which the JUnit reader does not accept.
5. `coverwhy-gcov` plain text mode still refuses extra branch rows (`gcov -b`). Private candidate `--format json-v1` reads retained GCC 13 JSON as advisory-only counts; strict v2 policy support is unchanged.

## Regenerating

```bash
python3 tests/service-native/regenerate.py --work EMPTY_DIR --python VENV_PYTHON --c8 C8_BINARY
```

It needs the tools above and downloads the pinned Maven and NuGet packages into `EMPTY_DIR`. Timestamps and durations
change on each run. In one repeat run the commit IDs and all oracle counts were the same.

Three substitutions are made after the tools finish. The manifest counts them per file and keeps the checksum of the original:

1. The path of `EMPTY_DIR` becomes `work`, so an absolute path reads `/work/repo/...`.
2. The value of an XML `hostname="..."` attribute becomes `localhost`.
3. Surefire's `<properties>` element becomes `<properties/>`; it held the user, home directory, class path and proxy settings.
