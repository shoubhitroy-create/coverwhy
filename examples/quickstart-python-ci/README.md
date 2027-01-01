# Quickstart: Real Small Python Project (`pricing.py` + `shipping.py`)

This self-contained Python sample demonstrates how to run CoverWhy offline on **real `coverage.py` JSON and `pytest --junitxml` reports**, and why headline percentages alone can lie.

- **No account, no upload token, no SaaS, no PR comment permissions.**
- **Not a hosted Codecov replacement** and does not claim Codecov parity (no hosted dashboards, server-side carryforward, or PR comment bots).
- **Exact provenance:** Every file under [`reports/`](reports/) was generated natively by running `coverage` and `pytest` inside temporary copies of this directory; see [`reports/PROVENANCE.json`](reports/PROVENANCE.json) (`"provenance": "native"`, `Coverage.py 7.17.3`, `pytest 9.2.0`, `Python 3.12.3` on `Linux x86_64`).

> **Published `coverwhy==0.8.0` vs private W7 candidate:**
> Sections 1–3 start with commands available in **published `coverwhy==0.8.0`**.
> Commands explicitly labeled **private W7 candidate** (`coverwhy-check`, `coverwhy-ci`, `coverwhy-history`, and [`coverwhy.json`](coverwhy.json)) exist only in this W7 source tree and are **not** in published `coverwhy==0.8.0`.

---

## Project Layout

| Path | Purpose |
| --- | --- |
| [`pricing.py`](pricing.py) | Invoice discount, tax, and total calculation (39 statements, 24 branches) |
| [`shipping.py`](shipping.py) | Shipping rate and free-shipping eligibility (28 statements, 16 branches) |
| [`test_pricing.py`](test_pricing.py) | High-coverage baseline tests for `pricing.py` (12 tests) |
| [`test_shipping.py`](test_shipping.py) | Intentionally partial baseline test for `shipping.py` (1 test) |
| [`pyproject.toml`](pyproject.toml) | Sets `branch = true` and `relative_files = true` so paths stay portable |
| [`generate_reports.py`](generate_reports.py) | Reproducible offline generator writing authentic reports to a new directory |
| [`coverwhy.json`](coverwhy.json) | **Private W7 candidate** policy config for `coverwhy-check` (NOT in `0.8.0`) |
| [`reports/PROVENANCE.json`](reports/PROVENANCE.json) | Toolchain versions, commands, exit codes, and SHA-256 digests |

---

## 1. Run Locally with Published `coverwhy==0.8.0`

Install the pinned, hash-verified published wheel (no runtime dependencies).
Save the following single line in a new file named `requirements-coverwhy-0.8.0.txt`:

```text
coverwhy==0.8.0 --hash=sha256:e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b
```

From the directory containing that file, run:

```bash
python3 -m pip install --only-binary=:all: --require-hashes --no-deps -r requirements-coverwhy-0.8.0.txt
```

If your Python executable is named `python` or `py` instead of `python3`, substitute that name.

*(When running directly from this source checkout without installing a wheel, replace `coverwhy` with `python3 ../../coverwhy.py` and `coverwhy-tests` with `python3 ../../testhealth.py`.)*

### Compare a clean improvement (coverage + optional JUnit)

```bash
coverwhy reports/base/coverage.json reports/head-improved/coverage.json \
  --format coverage-py --explain \
  --tests reports/base/junit.xml reports/head-improved/junit.xml
```

Observed output summary (exit `0`):
- `Diagnosis [better]: Coverage increased. More executable lines are covered (54 -> 67).`
- `54/67 (80.60%) -> 67/67 (100.00%) executable lines  +19.403 pp`
- `Test records: 13 -> 17 (+4).` (`17 passed, 0 failing, 0 skipped, 0 unknown`)

### Catch a changed-denominator trap (`--strict-scope`)

```bash
coverwhy reports/base/coverage.json reports/head-scope-drop/coverage.json \
  --format coverage-py --explain --strict-scope
```

Observed output summary (exit `1` because `--strict-scope` detects file-list mismatch):
- `Diagnosis [caution]: The percentage increased because less code was measured. The number of covered executable lines went down.`
- `54/67 (80.60%) -> 39/39 (100.00%) executable lines  +19.403 pp`
- `Covered executable lines: 54 -> 39 (-15).`
- `Measured executable lines: 67 -> 39 (-28).`
- `Files only in the base report: 1, with 15 of 28 executable lines covered (shipping.py).`

### Catch a failing test behind green coverage (`coverwhy-tests`)

```bash
coverwhy-tests reports/base/junit.xml reports/head-regression/junit.xml \
  --comparable --fail-on-regression
```

Observed output summary (exit `1`):
- `baseline: 13 records; passed 13, failure 0, error 0, skipped 0, unknown 0`
- `candidate: 17 records; passed 14, failure 3, error 0, skipped 0, unknown 0`
- `regression: 3` (`test_apply_discount_save10`, `test_apply_discount_vip_bonus`, `test_invoice_total_happy_path`)
- `Decision (1): previously passing test regressed`

*(Note: omitting `--comparable` makes `coverwhy-tests --fail-on-regression` exit `2` with `comparable completed run scope not asserted`.)*

### Catch a missing CI shard (`--strict-scope`)

```bash
coverwhy reports/shards-base reports/shards-missing \
  --format coverage-py --strict-scope
```

Observed output summary (exit `1`):
- `Missing in head:` `- shard-shipping.json`
- `Warning: thresholds did not cover 1 report(s) missing in head: 'shard-shipping.json'. A missing CI shard or partial report can cause this.`

---

## 2. Connect Saved CI Artifacts

Produce portable JSON coverage and optional JUnit XML from your existing test command (no changes to Codecov or existing gates):

```bash
# In your repository's pyproject.toml (or .coveragerc), keep relative_files = true
coverage run -m pytest --junitxml=junit.xml
coverage json -o coverage.json
```

Then save `coverage.json` and `junit.xml` as CI job artifacts (including on failed runs, e.g., `if: always()`) and pass saved `base` and `head` artifacts to `coverwhy` and `coverwhy-tests`. See [`docs/quickstart-real-project.md`](../../docs/quickstart-real-project.md) for the staged coexistence plan.

To regenerate authentic sample reports locally, use a Python environment that
already has `coverage` and `pytest` installed (optional native report-generation
dependencies, not CoverWhy runtime dependencies):

```bash
# Uses this Python interpreter's coverage.py and pytest; prints a fresh temporary output path.
python3 generate_reports.py
# Or choose a new directory under an existing parent:
python3 generate_reports.py --out-dir ./quickstart-reports-new
```

Neither command overwrites or deletes an existing output, including the committed
`reports/`. An explicit output directory must not exist; use a new path on retries
and after a failed generation (which may leave a partial new directory). Output
symlinks and a symlink output parent are refused. The generated
`PROVENANCE.json` records the actual invoking Python, coverage.py and pytest
versions and platform, canonical coverage subcommands (executed using
`python -m coverage`) and fresh artifact SHA-256 digests. The historical committed
provenance above stays unchanged: regenerations on different toolchains can have
different metadata and byte digests even when line/branch observations, scenario
outcomes and JUnit testcase identities match.

---

## 3. Score vs Evidence Integrity

Every scenario below starts from the same baseline (`54/67` executable lines, `80.60%` in `coverwhy` / `78.5%` combined line+branch reported by `coverage.py`). Look at the **headline percentage jump**:

| Scenario | Files measured | Executable lines | Headline delta | Native pytest exit | Real improvement? |
| --- | --- | --- | --- | --- | --- |
| `base` | `pricing.py`, `shipping.py` | `54/67` (`80.60%`) | — | `0` | Baseline |
| `head-improved` | `pricing.py`, `shipping.py` | `67/67` (`100.00%`) | **`+19.403 pp`** | `0` | **Yes** (+13 covered lines, same scope, 17/17 pass) |
| `head-scope-drop` | `pricing.py` only | `39/39` (`100.00%`) | **`+19.403 pp`** | `0` | **No** (-15 covered lines, `shipping.py` dropped!) |
| `head-regression` | `pricing.py`, `shipping.py` | `67/67` (`100.00%`) | **`+19.403 pp`** | **`1`** | **No** (`SAVE10` bug broke 3 tests!) |
| `shards-missing` | `shard-pricing.json` only | `39/39` (`100.00%`) | n/a (incomplete) | `0` (shard 1) | **No** (`shard-shipping.json` missing!) |

**Key takeaway:** Both `head-improved` and `head-scope-drop` show the exact same **`+19.403 pp` (`80.60% → 100.00%`)** jump. A single percentage hides denominator shrinkage, missing shards, and failing tests. Always inspect covered/measured counts, file scope, and native test exit codes together.

> **Metric honesty note:** `coverwhy==0.8.0` compares **executable line counts only** for `coverage.py` JSON (even when `branch = true` is present in the file). It does **not** report aggregate branch or function coverage scores. Note also that `coverwhy` displays `54/67` as `80.60%` (rounded to nearest), while private W7 `coverwhy-check` floors display percentages (`80.59%`).

---

## 4. Optional Strict Policy Gating (**Private W7 Candidate Only**)

> **WARNING:** The commands in this section use **private W7 candidate** entry points (`coverwhy-check`, `coverwhy-ci`, `coverwhy-history`) and [`coverwhy.json`](coverwhy.json). They are **not** available in published `coverwhy==0.8.0`.

When running from this W7 checkout, invoke them via `python3 ../../coverwhy_policy.py`, `python3 ../../coverwhy_ci.py`, and `python3 ../../coverwhy_history.py` (or their console scripts if installed from W7 source):

### Policy check with `coverwhy-check` (`coverwhy.json`)

```bash
python3 ../../coverwhy_policy.py --config coverwhy.json
```

`coverwhy.json` enforces:
- `flags.unit.project.min`: `"80"` (executable line coverage)
- `flags.unit.branches.project.min`: `"70"` (opt-in branch-outcome gate supported in private W7 `coverwhy-check` for `coverage-py` when `branch = true` was collected; **`functions` is NOT supported for `coverage-py`** — only `lcov` and `jacoco` identify functions in `coverwhy-check`)

On `head-scope-drop` compared against a `base` snapshot, `coverwhy-check` returns exit `1` (`INCONCLUSIVE`) because `shipping.py` left `unit` while still existing in the source tree.

### Native exit-code propagation & expected shards with `coverwhy-ci`

```bash
# Preserves native pytest failure (exit 1) even though coverage is 100.00%
python3 ../../coverwhy_ci.py \
  --coverage-base reports/base/coverage.json \
  --junit-base reports/base/junit.xml \
  --coverage-head reports/head-regression/coverage.json \
  --junit-head reports/head-regression/junit.xml \
  --mode strict --native-exit-code 1 --native-test-status failed \
  --min-coverage 80 --json

# Rejects missing shard (exit 2, diagnostic_status="missing_artifact")
python3 ../../coverwhy_ci.py \
  --base reports/shards-base \
  --head reports/shards-missing \
  --expect shard-pricing.json \
  --expect shard-shipping.json \
  --mode strict --json
```

### Local aggregate trend with `coverwhy-history`

```bash
python3 ../../coverwhy_history.py init --db /tmp/quickstart-history.sqlite
python3 ../../coverwhy_history.py record --db /tmp/quickstart-history.sqlite \
  --project quickstart-python-ci --branch main --scope unit-py312 \
  --run-id run-1-base --commit 1111111111111111111111111111111111111111 \
  --observed-at 2026-12-01T00:00:00Z --ci-state passed --complete --reference \
  --coverage reports/base/coverage.json --tests reports/base/junit.xml
python3 ../../coverwhy_history.py record --db /tmp/quickstart-history.sqlite \
  --project quickstart-python-ci --branch main --scope unit-py312 \
  --run-id run-2-improved --commit 2222222222222222222222222222222222222222 \
  --observed-at 2026-12-02T00:00:00Z --ci-state passed --complete \
  --coverage reports/head-improved/coverage.json --tests reports/head-improved/junit.xml
python3 ../../coverwhy_history.py trend --db /tmp/quickstart-history.sqlite \
  --project quickstart-python-ci --branch main --scope unit-py312
```

`coverwhy-history` stores only aggregate counts in a local SQLite file (no network, no tokens, no raw reports, and no hosted trend dashboard).
