# Quickstart & Safe Migration on a Real Python Project

Walk through CoverWhy on a real small Python project — [`examples/quickstart-python-ci/`](../examples/quickstart-python-ci/) — and adopt it **alongside Codecov** without disrupting existing required checks or branch protection.

> **Version boundary:**
> Commands marked **`coverwhy==0.8.0`** work with the published PyPI package (`coverwhy==0.8.0`, SHA-256 `e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b`).
> Commands marked **private W7 candidate** (`coverwhy-check`, `coverwhy-ci`, `coverwhy-history`, and `coverwhy.json`) are unreleased source-tree commands and are **not** in published `coverwhy==0.8.0`.
> CoverWhy is offline, zero-account, and tokenless — it does **not** claim hosted Codecov parity (no SaaS dashboard, PR comment bot, or cross-workflow carryforward service).

---

## Try the Sample Project First (5 Minutes)

[`examples/quickstart-python-ci/`](../examples/quickstart-python-ci/) contains a tiny invoice/shipping package (`pricing.py`, `shipping.py`, `test_pricing.py`, `test_shipping.py`) and authentic reports generated natively with `Coverage.py 7.17.3` and `pytest 9.2.0` (recorded in [`reports/PROVENANCE.json`](../examples/quickstart-python-ci/reports/PROVENANCE.json)).

| Scenario | Comparison | What happens |
| --- | --- | --- |
| Clean improvement | `base` → `head-improved` | `54/67 (80.60%)` → `67/67 (100.00%)`, **`+19.403 pp`**, same 2 files, 17/17 tests pass |
| Changed-denominator trap | `base` → `head-scope-drop` | `54/67 (80.60%)` → `39/39 (100.00%)`, **`+19.403 pp`**, `-15` covered lines, `shipping.py` dropped — flagged by `coverwhy --strict-scope` (exit `1`) and private W7 `coverwhy-check` (`INCONCLUSIVE`, exit `1`) |
| Failing test behind green coverage | `base` → `head-regression` | `67/67 (100.00%)` line coverage hides 3 failing `SAVE10` tests — caught by `coverwhy-tests --comparable --fail-on-regression` (exit `1`) and private W7 `coverwhy-ci --native-exit-code 1` (exit `1`, `gate_status="native_failed"`) |
| Missing CI shard | `shards-base` → `shards-missing` | `shard-pricing.json` reports `39/39 (100.00%)` while `shard-shipping.json` is absent — caught by `coverwhy --strict-scope` (exit `1`) and private W7 `coverwhy-ci --expect` (exit `2`, `missing_artifact`) |

Follow [`examples/quickstart-python-ci/README.md`](../examples/quickstart-python-ci/README.md) to run every command locally or regenerate the reports with `generate_reports.py`.

---

## Migrating Alongside Codecov Safely (Stage 0 → Stage 1 → Stage 2)

Do **not** disable Codecov, remove `codecov.yml`, or change branch protection on day one. For the full feature-parity table and troubleshooting matrix, see [`migration-from-codecov.md`](migration-from-codecov.md).

### Stage 0: Shadow Observation (Zero CI Risk)

**Goal:** Confirm that CoverWhy reads your *already-generated* reports cleanly without altering any existing check.

1. Keep your existing Codecov upload step, PR comments, status checks, and branch protection **100% untouched**.
2. Keep your existing coverage configuration; if base and head run in different checkout roots, set `relative_files = true` in both runs so file paths match.
3. Run published `coverwhy==0.8.0` locally or as a non-required shadow step on saved `coverage.json` (and optional `junit.xml`):

```bash
coverwhy base/coverage.json head/coverage.json \
  --format coverage-py --explain \
  --tests base/junit.xml head/junit.xml
```

4. Check for surprises before moving to Stage 1:
   - File lists match expected source modules (no unexpected absolute-path mismatches).
   - Multi-shard suites are kept distinct rather than overwritten or summed naively.
   - `coverage.py` version matches between base and head (see `PROVENANCE.json` in the quickstart sample for what to record).

### Stage 1: Read-Only Advisory CI Check

**Goal:** Surface explainable coverage diffs on pull requests while leaving Codecov authoritative.

1. Run on `pull_request` with `contents: read` only — **no `CODECOV_TOKEN`, no write tokens, no `pull_request_target`**.
2. Capture `coverage.json` and `junit.xml` even when tests fail (`if: always()` / `when: always`).
3. Keep coverage gating **advisory** (omit `--min-coverage`, `--max-drop-pp`, and `--strict-scope` on `coverwhy==0.8.0`), **while still preserving native test failures** so green coverage never masks a red pytest run.
4. For GitHub Actions workflow templates pinned to immutable `v0.8.0`, see [`quickstart.md`](quickstart.md).
5. Exit criteria before enabling strict gates:
   - Zero unexplained `Files only in the base/head report` alerts across a representative PR window (e.g., 2–4 weeks).
   - Shards are consistently named and verified complete.
   - Team agrees on which thresholds are advisory vs required.

### Stage 2: Strict Local Gating (Opt-In)

**Goal:** Turn on deterministic fail-closed checks once baseline and shard completeness are proven.

- **With published `coverwhy==0.8.0`:**
  - Add `--strict-scope` to fail (exit `1`) whenever files or shard reports appear/disappear unexpectedly.
  - Add explicit decimal thresholds (`--min-coverage`, `--max-drop-pp`).
  - Gate JUnit regressions with `coverwhy-tests base/junit.xml head/junit.xml --comparable --fail-on-regression` (exit `1` on regression; exit `2` if `--comparable` is omitted).
- **With private W7 candidate tools (unreleased, NOT in `0.8.0`):**
  - Use [`coverwhy-check`](coverage-policy.md) with `coverwhy.json` for flag/component/branch-outcome policy checks and baseline snapshots.
  - Use `coverwhy-ci --mode strict --expect <shard> --native-exit-code "$RC"` to reject missing shards (exit `2`) and propagate failed native tests (exit `1`).
  - Use [`coverwhy-history`](local-history.md) to keep an optional local SQLite ledger of aggregate counts without a server.

**When to keep Codecov:** Many teams keep Codecov permanently for hosted cross-commit dashboards, PR comment bots, and async carryforward orchestration, while running CoverWhy alongside it for fork-safe, zero-secret, deterministic diff explanations.

---

## Honest Boundaries

- **Line counts vs branch/function coverage:** Published `coverwhy==0.8.0` compares **executable line counts only** for `coverage.py` JSON (even when `branch = true` is present). Private W7 `coverwhy-check` adds opt-in `branches` gates for `coverage-py` when branch data is recorded, and does **not** support `functions` gates for `coverage-py` (only `lcov` and `jacoco` provide function-entry evidence).
- **No hosted service or SaaS parity:** CoverWhy has no account, upload API, token, central database, or live PR comment bot.
- **No silent repair:** Missing shards, changed denominators, and incompatible report formats fail loudly instead of carrying forward stale numbers.
- **Related docs:** [`quickstart.md`](quickstart.md) · [`migration-from-codecov.md`](migration-from-codecov.md) · [`coverage-policy.md`](coverage-policy.md) · [`local-history.md`](local-history.md)
