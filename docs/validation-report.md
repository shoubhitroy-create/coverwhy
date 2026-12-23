# Real-World Integration Validation Report — CoverWhy `v0.4.0`

> **Transparency note:** The historical measurements below were made locally against **read-only clones** of public open-source repositories copied into `/tmp/coverwhy-realworld/` (and independently re-run into a clean empty `/tmp/coverwhy-repro-clean/` directory). None of the upstream repositories were modified, forked, pushed to, or contacted. **These six local validations are NOT six outside users, external adoption, or endorsements.**

## Test Environment & Reproducibility

- **Original run:** the CLI was installed from the v0.4.0 tag archive. The historical in-process benchmark and Action simulation used the harness checkout, not an independently pinned installation; treat those numbers as observations, not proof that every component came from the release.
- **Toolchains:** `go1.24.3 linux/amd64`, `Python 3.12.16`, `coverage.py 7.18.0`, `pytest`.
- **Current reproduction command (Linux/macOS):** the CLI, in-process benchmarks, and Action entry point now all come from the same immutable v0.4.0 commit, `246fec2287dd85f38ba59527ef6613e1137cc4d9`. The harness clones six pinned fixture commits and creates fresh virtual environments. It pins coverage.py 7.18.0 and records the resolved Python test dependencies and Go/Python versions in the output. Other dependency versions are not locked; coverage counts and timings can vary.

```bash
python3 scripts/validate_real_world.py
```

Each invocation prints a unique private directory containing its profiles and `results.json`. Use `--work-root DIR` to choose its **parent**; previous runs are not reused or deleted. Use a credential-free disposable environment: this suite downloads public sources, installs dependencies and executes upstream tests. The folders are not a security sandbox.

---

### Independent follow-up verification (23 Dec 2026)

The corrected harness passed 48 unit tests (one coverage.py-dependent skip in the bare-standard-library environment), both 100,000-item benchmark checks, all three exact Action-output assertions using genuine profiles, the real pluggy rename case, and negative controls for incorrect output, optimized Python, and substituted release code. Neither fresh end-to-end attempt of the amended harness completed all six fixtures: one stopped on MarkupSafe's editable installation, another on gjson's own tests before CoverWhy was invoked (a single standalone rerun passed). The historical table below is not a claim of a new six-of-six pass. Dependency variability remains a limitation.

## 1. Selected Active Public Repositories (Read-Only Clones)

### Go (3 repositories)

| Project | License | Pinned Commit SHA | Files / Pkgs | Independent Count | CoverWhy `v0.4.0` | Native `go tool cover -func` |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| [`spf13/pflag`](https://github.com/spf13/pflag) | BSD-3-Clause | `e062cfe08ba7bf3cbd5885707f88216b91df9017` | 43 / 1 | `1749/2282` | `76.64%` | `76.7%` *(see note below)* |
| [`tidwall/gjson`](https://github.com/tidwall/gjson) | MIT | `3a3364cd0856c1f81f8953ee676d74c58d33d7d1` | 1 / 1 | `1909/2013` | `94.83%` | `94.8%` |
| [`stretchr/testify`](https://github.com/stretchr/testify) | MIT | `87a7b9d57689f6579db2da795ab8deeab29cb724` | 23 / 8 | `2899/4580` | `63.30%` | `63.3%` |

> **Observed note on `spf13/pflag`:** `pflag.out` contains 1,534 unique blocks with zero duplicates totaling `1749/2282 = 76.6433%`. Both `go test` (`76.6%`) and CoverWhy (`76.64%`) match the raw coverprofile directly; `go tool cover -func` prints `76.7%` (a 0.057 pp difference from AST function-extent matching, not a CoverWhy bug).
>
> **Observed note on `tidwall/gjson`:** Two separate `go test -coverprofile` runs on the same commit produced `1909/2013` and `1911/2013` (a 2-statement variance inside `gjson`'s own test run). CoverWhy matched the exact profile written in each run.

### Python (3 repositories)

| Project | License | Pinned Commit SHA | Files | Executable Lines (`excl`) | CoverWhy Line % | Native `coverage.py` Line % | Branch Combined % (`num_branches`) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| [`pytest-dev/pluggy`](https://github.com/pytest-dev/pluggy) | MIT | `0484f3b0ac17c056a1ddcb0edf1cde924146b63f` | 13 | `889/889` (`69`) | `100.00%` | `100.00%` | `99.91%` (`249/250`) |
| [`tox-dev/platformdirs`](https://github.com/tox-dev/platformdirs) | MIT | `17cc55352f7b0392be5ef000e87e70afb51692fb` | 15 | `1818/1835` (`37`) | `99.07%` | `99.07%` | `98.57%` (`320/334`) |
| [`pallets/markupsafe`](https://github.com/pallets/markupsafe) | BSD-3-Clause | `4e111271b1494995708a9e878a10829b5e10c7ba` | 2 | `140/180` (`7`) | `77.78%` | `77.78%` | `77.48%` (`32/42`) |

In all three `--branch` runs, CoverWhy set `branch_data_ignored: true`, emitted an explicit executable-line-only notice, and matched `totals.percent_statements_covered` exactly rather than conflating `totals.percent_covered` (lines + branches).

---

## 2. Real-World Change Scenario Results

| Scenario | Repo | Before → After | Delta | Verdict / Observed Result |
| --- | --- | --- | ---: | --- |
| **Add tests (Go)** | `pflag` | `1749/2282` → `1753/2282` | `+0.175 pp` | `Real coverage gain: 4 more statements covered` (`scope_changed: false`) |
| **Delete subpackage (Go)** | `testify` (`-http`) | `2899/4580` → `2899/4570` | `+0.139 pp` | `No new statements covered (2899 -> 2899); total measured statements dropped by 10` (`scope_changed: true`) |
| **Exclude glob (Go)** | `pflag` (`--exclude '*bytes.go'`) | `1749/2282` → `1715/2224` | `77.11%` | Exact denominator shrinkage; identity diff `0.0 pp` |
| **Rename file (Go)** | `pflag` (`bytes.go` → `bytes_renamed.go`) | `1749/2282` → `1749/2282` | `0.000 pp` | Flagged `base-only` + `head-only`; `--strict-scope` exited `1` |
| **Multi-module dir (Go)** | `{pflag,gjson}` → `{pflag,testify}` | Added `testify.out` (`2899/4580`) | — | Flagged `missing_in_head: ["gjson.out"]`, `missing_in_base: ["testify.out"]`; `--min-coverage 95` exited `1` flagging both `testify.out` (`63.30%`) and `pflag.out` (`76.64%`) |
| **Add tests (Python)** | `pluggy` (`test_hookcaller.py` → full suite) | `643/889` → `889/889` | `+27.672 pp` | `Real coverage gain: 246 more executable lines covered` |
| **Omit OS modules (Python)** | `platformdirs` (`-windows.py`, `-macos.py`) | `1818/1835` → `1442/1449` | `+0.443 pp` | `Covered: 1818 -> 1442 (-376); total: 1835 -> 1449 (-386); Excluded: 37 -> 31 (-6)` (`scope_changed: true`) |
| **`# pragma: no cover` (Python)** | `markupsafe` | `140/180` → `140/178` | `+0.874 pp` | Zero new lines covered; `excluded_before: 7` → `excluded_after: 9` surfaced |
| **Rename file (Python)** | `pluggy` (`_warnings.py` → `_warnings_renamed.py`) | `889/889` → `889/889` | `0.000 pp` | Flagged `scope_changed: true`; `--strict-scope` exited `1` |
| **Cross-platform paths** | `pflag` (`C:/...` vs `C:\...`) | Exact `1749/2282` | `0.000 pp` | Exit `1` without `--normalize-separators`; exit `0` with `--normalize-separators` |
| **Exact `Fraction` boundary** | `pflag` (`174900/2282` vs `174901/2282`) | `1749/2282` | — | Exact numerator passed (`exit 0`); `+1/2282` failed (`exit 1`) |

---

## 3. GitHub Action Simulation & Failure Handling

Executed `python3 -I summary.py` with real profiles, `GITHUB_OUTPUT`, and `GITHUB_STEP_SUMMARY`:

| Check | Exit Code | Outputs | Summary Size |
| --- | ---: | --- | ---: |
| `go_pflag_compare` (`min-coverage: '75'`) | `0` | `before_pct=76.64`, `after_pct=76.82`, `changed=false`, `threshold_failed=false` | `703 B` |
| `py_pluggy_branch_single` (`min-coverage: '100'`) | `0` | `after_pct=100.00`, `delta=""`, `changed=false`, `threshold_failed=false` | `1,288 B` |
| `py_platformdirs_omit` (`strict-scope: 'true'`) | `1` | `before_pct=99.07`, `after_pct=99.52`, `changed=true`, `threshold_failed=false` | `938 B` |

Failure-handling matrix — **all 8 cases exited `2`** with actionable error messages:
- `mixed_go_py`: `incompatible coverage metrics: cannot compare Go coverprofile (statements) with Python coverage.py JSON (executable lines)`
- `xml_input`: `XML coverage reports are not supported; pass a Go coverprofile ... or Python coverage.py JSON ...`
- `lcov_input`: `LCOV reports are not supported; pass a Go coverprofile ... or Python coverage.py JSON ...`
- `nan_json`: `invalid JSON constant 'NaN'; expected strict RFC 8259 JSON`
- `dup_json_key`: `duplicate JSON key 'a.py'`
- `all_excluded`: `no measurable statements after exclusions`
- `missing_file`: `[Errno 2] No such file or directory`
- `bad_threshold`: `--min-coverage must be <= 100`

---

## 4. Large-Report Performance Benchmarks

Generated in `/tmp` (not committed):

| Workload | Files | Size (per side) | Parse Both | Compare (`--by-package`) | Static HTML Export | Full CLI Subprocess |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Go: **100,000 blocks** | 5,000 | `5.42 MB` | `1.823 s` | `0.037 s` | `0.006 s` (`187.7 KB`) | `1.616 s` |
| Python JSON: **100,000 lines** | 2,000 | `0.55 MB` | `0.110 s` | `0.012 s` | `0.002 s` (`80.6 KB`) | `0.217 s` |

Peak resident set size across the in-process benchmark run: **`91.0 MB`**.

---

## 5. Actual Defects Found vs Recommendations

- **Actual CoverWhy `v0.4.0` defects found in this suite:** **None reported in the original run.** The tables include observations rather than independent assertions for every value. In particular, the original harness did not gate on the Python rename result, Action outputs/summary, or CLI benchmark counts. The updated harness checks those explicitly; the numbers above are not new benchmark results.
- **Actual test-harness / documentation observations:**
  - `go tool cover -func` can differ from `go test` and raw coverprofile statement sums (`pflag`: `76.7%` vs `76.64%`).
  - Upstream `platformdirs` tests require `appdirs` + `pytest-mock` to run locally.
- **Recommendations (future optional work — not implemented here):**
  1. Add an opt-in Python branch-coverage metric (`--metric branches`) if maintainers request gating partial branches alongside executable lines.
  2. Add a small CLI flag or note for `--show-unchanged` when reviewers want full baseline tables in large audits.
  3. Continue gathering real external usage and feedback from Go and Python maintainers rather than relying on synthetic benchmarks.
