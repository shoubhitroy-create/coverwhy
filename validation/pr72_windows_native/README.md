# CoverWhy PR #72 — Native Windows & First-Time Developer Validation Packet

> **Scope & Provenance Statement:** Strictly additive native Windows acceptance evidence for PR #72 (`integration/product-platform-final-residual-fixes`) at exact commit **`8a2ed91a3e4dd0d042b447a6d9e122b21bf40f9a`** (tree **`91a857dabe06faf34439926dc9fe4c2e0be532ec`**). Zero production modules, CSP policies, global interpreters, or editor settings were modified. **macOS verification and reviewed release remain outstanding.** Zero external adoption is claimed.

---

## 1. Exact Native Windows Validation Matrix

| Batch | Surface / Environment | Tool / Runtime | Result | Saved Evidence File |
| :---: | :--- | :--- | :---: | :--- |
| **Build** | Wheel build & strict verifier (`tests/verify_platform_wheel.py`) | `uv build --wheel` + Python `3.13.18` | **PASS** (`355` members, `requires_dist: []`) | `wheel_sha256: 033d3e57c0d0dc54ad117606422a0cb34b3181903cb25f04854fc05215b4fa75` |
| **Batch 1** | Windows `uv pip install` (default hardlink, `st_nlink=2`) outside checkout | Python `3.13.18` & `3.12.16` | **2/2 PASS** (hardlink defect fixed; user hardlink guard preserved) | `results/batch1_uv_install.json` |
| **Batch 2** | Native Windows Chrome workbench (CSP-safe locator waits, `390x844` + `1280x800`) | Google Chrome `159.0.8154.110` | **10/10 PASS** (`0` external requests, `0` console/page errors) | `results/batch2_native_chrome.json`, `results/screenshots/*.png` |
| **Repo Harness** | Unmodified `tests/browser_product_workbench.py --browser chromium` | Google Chrome `159.0.8154.110` | **FAIL (Exit 1 — Harness CSP Defect)** | `results/repo_browser_harness.log` |
| **Batch 3** | Real Desktop VS Code Extension Development Host (isolated profile) | VS Code `1.151.1` (Electron `43.8.13`) + Python `3.13.18` | **10/10 PASS** (`RC=0`, `5,160 ms`) | `results/batch3_native_vscode.json`, `results/vscode_host.log` |
| **Batch 4** | 12 Genuine Local Producer & Novice Workflows (`coverwhy_platform`) | Python `3.13.18` & `3.12.16` | **12/12 PASS** on both 3.13 & 3.12 | `results/batch4_genuine_and_novice.json` |

---

## 2. Genuine Defects & Findings Reported to Moot (No Core Edits Made)

1. **CONFIRMED RESOLVED (`P1` from PR #69):** Windows `uv pip install` default hardlinks (`st_nlink = 2`) no longer break `coverwhy-platform demo` on Python 3.12 or 3.13, while `coverwhy-platform workspace scan` still blocks explicit user hardlinks.
2. **CONFIRMED OPEN HARNESS DEFECT (`tests/browser_product_workbench.py`):** Running PR #72's own `tests/browser_product_workbench.py --browser chromium --executable "C:\Program Files\Google\Chrome\Application\chrome.exe"` fails with `EvalError` at line 106 (also present at lines 80 and 97) because `page.wait_for_function("document.querySelector(...)")` evaluates a string under native Chrome's strict CSP (`script-src 'self' file:`, no `'unsafe-eval'`). The workbench CSP itself is **working as intended**; only the Playwright test helper needs CSP-safe locator waits (demonstrated passing 10/10 in `batch2b_chrome_finish.py`).

---

## 3. Batch 4 — Per-Case Genuine Producer & Novice Results (12/12 PASS)

All artifacts in `fixtures/genuine/` were generated locally using native `coverage.py`, `pytest`, `ruff`, `uv lock`, `git diff`, Python `csv.writer`, and `sqlite3` `PRAGMA` (except `NOV-05`, which is an explicitly labeled synthetic corrupt JSON file).

| Case ID | Workflow / Scenario | Provenance | Steps | Exit | Observed Result |
| :---: | :--- | :--- | :---: | :---: | :--- |
| `WF-01` | Misleading coverage jump (removing uncovered module) | Genuine `coverage.py` JSON | 1 | `0` | `delta_pp=+42.05`, `diag=caution`: warns that both covered lines and reduced measured scope raised the percentage. |
| `WF-02` | Newly failing test regression (`test_discount`) | Genuine `pytest` JUnit XML | 1 | `0` | `change_counts.regression=1` (`test_discount`), advisory exit `0`. |
| `WF-03` | One-shot CI failure log explanation | Genuine `pytest` stdout/stderr log | 1 | `0` | Detected `pytest.failed` at line 12; `overview.verdict=inconclusive` (refuses to invent job outcome without metadata). |
| `WF-04` | Dirty-baseline Ruff lint regression (`F401` base + new `F841`) | Genuine `ruff` SARIF | 1 | `0` | `same_at_location=2`, `only_in_candidate=1` (`F841` isolated). |
| `WF-05` | Hidden dependency downgrade (`packaging 24.2 -> 24.1`) | Genuine `uv.lock` | 1 | `0` | `unique_name_identity_changed=1`, exact `24.2 -> 24.1` reported. |
| `WF-06` | Git unified diff context inspection | Genuine `git diff` | 1 | `0` | `diagnostics changes summarize --json` parsed patch cleanly. |
| `WF-07` | Data quality CSV diff (duplicate key & changed row) | Genuine Python `csv.writer` | 1 | `0` | `runtime data` validated schema and diffed before/after CSVs cleanly. |
| `NOV-01` | Novice: `doctor` on empty folder | Genuine empty directory | 1 | `0` | `status=missing`, returned `7` actionable `next_steps`. |
| `NOV-02` | Novice: `doctor --file` on single report (no baseline) | Genuine `coverage.py` JSON | 1 | `0` | `mode=file`, `status=current` (does not fabricate a diff). |
| `NOV-03` | Novice: incompatible formats (`coverage.json` vs `junit.xml`) | Genuine `coverage.py` vs `pytest` | 1 | `2` | Safely rejected with exit `2`: *"The two reports use different formats, units or coverage modes."* |
| `NOV-04` | PR health: expected `tests` report missing | Genuine coverage JSON + missing tests | 1 | `0` | `rows=2`, `missing=1`, `advisory_only=True` (never presented as pass). |
| `NOV-05` | Novice: malformed JSON passed to `coverage` | Synthetic corrupt JSON | 1 | `2` | Cleanly rejected with exit `2`, zero Python traceback. |

---

## 4. Reproducing This Packet

```console
python validation/pr72_windows_native/batch1_uv_install.py --only uv_default_py313
python validation/pr72_windows_native/batch4_genuine_and_novice.py
python -m unittest test_validation_pr72_windows_native.py -v
```
