# W28 Mixed-Language Monorepo CI Example

This strictly additive example exercises a real multi-language monorepo offline
against exact CoverWhy W28 (`fb2c6e3788c119117f8b5e444c951c9f649eb993`). Zero
network calls, zero npm/Maven/Go downloads, and zero fake coverage reports.

## Services & Verification Matrix

| Service | Language | Producer / Runtime | Format | Unit | Offline Status |
| --- | --- | --- | --- | --- | --- |
| `services/py-pricing` | Python | `coverage.py` 7.17 + `unittest` + `pytest` JUnit | `coverage-py` | `lines` | Real local execution (`8/9`, `88.88%`; branches `5/6`, `83.33%`) |
| `services/go-ledger` | Go | `go test -count=1 -coverprofile -json` (`GOPROXY=off`) | `go` | `statements` | Real local execution (`5/6`, `83.33%`) |
| `services/node-billing` | JavaScript | `node` v22 `--test --experimental-test-coverage` (zero npm) | `lcov` | `lines` | Real local execution (`8/12`, `66.66%`; functions `1/1`, `100.00%`) |
| `services/native-calc` (C) | C | `gcc` 13.3 `--coverage -O0` + `gcov` text | `gcov-text` | observed physical source-line rows | Real local execution via `coverwhy_gcov.py` (`5/6`) |
| `services/native-calc` (C++) | C++ | `g++` 13.3 `--coverage -O0` + `gcov` text | `gcov-text` | observed physical source-line rows | Optional; real local execution via `coverwhy_gcov.py` |
| `services/java-tax` | Java | `javac` / `java` 21; JaCoCo runtime jars absent | `jacoco` | `lines` | Plain Java tests run; JaCoCo honestly marked `unavailable_offline_coverage_tool` |

## Important Honest Findings

1. **GCC 13.3 `gcov -j` vs W28 JSON v2**: `gcov -j -b -c -t` on GCC 13.3.0 emits
   `"format_version": "1"`, which W28's `coverwhy_gcov.py --format json-v2` and
   `coverwhy_policy.py` (`format: gcov-json`) strictly reject (requiring GCC 14+
   `"format_version": "2"`). Plain `.gcov` text mode works cleanly with GCC 13.3
   and is the mode executed here. We never rewrite version numbers to fake v2.
2. **Java JaCoCo offline**: Only Gradle's plugin adapter
   (`gradle-jacoco-8.8.jar`) is installed offline; `org.jacoco.agent` and
   `org.jacoco.cli` are absent. See `services/java-tax/README.md` for copyable
   Maven/Gradle recipes and pointers to existing repo fixtures.
3. **Incompatible metrics stay separate**: `run_monorepo.py` invokes W28's real
   `examples/selected-job-aggregate/{capture.py,review.py}` and keeps
   `mixed_combined_percent: null`. Go statement coverage (`go-ledger`) is
   excluded from the line-only subset; `gcov-text` is observed separately via
   `coverwhy_gcov.py`.
4. **Native failure preservation**: Distinct `native_test_exit`,
   `coverage_gate_exit`, and `effective_exit` fields ensure passing coverage
   never masks a failed native test job. Artifacts are retained even on failure.

## Quickstart (Fresh Temp Copy)

```sh
TMP="$(mktemp -d)"
cp -r examples/w28-monorepo-ci "$TMP/monorepo"
python3 "$TMP/monorepo/run_monorepo.py" \
  --workdir "$TMP/monorepo" \
  --output-dir "$TMP/run-out" \
  --repo-root "$(pwd)" \
  --commit fb2c6e37 \
  --base-ref main
```

Wrappers:
- `run_monorepo.sh`: thin POSIX wrapper (`bash -n` validated).
- `run_monorepo.ps1`: static-only PowerShell wrapper (`pwsh` unavailable / untested offline on Linux).

## CI Templates (`ci/`)

All four templates are **`static_yaml_validated`** (`ruby -ryaml` + `yq`) and
**`hosted_unverified`** (not run on hosted CI providers):

- `ci/github-actions-monorepo.yml` (minimal `contents: read`, `pull_request` only, verified repo SHAs only, `if: always()` artifact retention)
- `ci/gitlab-monorepo.yml` (`when: always`, `needs`, explicit expected shards)
- `ci/circleci-monorepo.yml` (`persist_to_workspace`/`attach_workspace`, `when: always`)
- `ci/azure-monorepo.yml` (`condition: succeededOrFailed()`, explicit artifact publish)
