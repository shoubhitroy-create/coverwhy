# CoverWhy Local Self-Service Evaluation Pack (One Page)

Test CoverWhy on **your own project's saved reports** in five minutes with zero account creation, zero upload tokens, and zero data leaving your machine.

> **Honesty notice:** Running this checklist internally verifies usability; only independent developers running CoverWhy on real reports from their own projects count as external adoption. Do not upload confidential reports or private file paths when sharing feedback.

---

## 1. Five-Minute Project Evaluation Checklist

1. **Install published `v0.8.0` in an isolated venv** (or open the offline browser page `https://shoubhitroy-create.github.io/coverwhy/` — zero install, zero network uploads):
   ```sh
   python -m venv .venv-cw && .venv-cw/Scripts/python -m pip install coverwhy==0.8.0
   ```
   *(macOS/Linux: `.venv-cw/bin/pip install coverwhy==0.8.0`)*
2. **Inspect one existing report first (no baseline required):**
   - Coverage (Go, `coverage.py` JSON, LCOV, or Cobertura XML): `coverwhy current-report`
   - JUnit XML (single file or runner directory): `coverwhy-tests diagnose results.xml`
3. **Compare two comparable saved runs** (same runner, flags, and OS):
   - Coverage: `coverwhy base-report head-report --explain --by-package`
   - JUnit XML: `coverwhy-tests compare base.xml head.xml`
   - Combined PR summary: `coverwhy-tests changes --tests base.xml head.xml --coverage base-cov head-cov`
4. **Verify at least one truth-check question on your own repo:**
   - [ ] Did CoverWhy match your native runner's covered/measured counts?
   - [ ] Did it distinguish real newly covered code from denominator/file-scope changes?
   - [ ] Did it surface missing, newly skipped, or grouped test failures cleanly?
   - [ ] Did it run safely alongside your existing native tests and CI gates without weakening them?
5. **Clean rollback:** `pip uninstall -y coverwhy` (and delete `.venv-cw`). Nothing in your repository was modified.

---

## 2. Optional Redacted Pilot Verdict Template

If you choose to share feedback (e.g., on GitHub Discussions), redact proprietary paths, test names, and error messages first:

```text
CoverWhy version: 0.8.0 (PyPI) / [candidate commit]
OS & shell: [Windows PowerShell / macOS zsh / Linux bash]
Producer & format: [e.g. pytest + coverage.py JSON / Vitest LCOV / dotnet Coverlet Cobertura / go test]
Command(s) run: [e.g. coverwhy base.json head.json --explain]
Time to first useful result: [e.g. ~2 minutes]
Outcome: [Matched native counts? Surfaced a real scope/missing-test issue? Confusing error?]
Would you run it again locally or in CI? [Yes / No / What blocked it]
```

---

## 3. Concise Developer-Experience Comparison vs. Codecov

Grounded in official Codecov documentation (documentary comparison where live Codecov SaaS execution is unavailable; see [`docs/migration-from-codecov.md`](migration-from-codecov.md) for the full CI contract):

| Dimension | CoverWhy (`v0.8.0` + Local DX Candidate) | Codecov (Documented SaaS) | Verdict |
|---|---|---|---|
| **Time to first local result** | `pip install coverwhy==0.8.0` + 1 command (or drop files into offline `docs/index.html`); **0 accounts, 0 tokens, 0 uploads**. | Requires repository OAuth/GitHub App onboarding, `CODECOV_TOKEN` (except select public tokenless uploads), CI upload step, and remote processing. | **Proven local strength** (CoverWhy) |
| **Fork-PR & air-gapped privacy** | Runs strictly offline with `contents: read` and zero secrets; stdlib-only Python (`0` runtime deps). | Cloud upload by default; self-hosted requires dedicated server, DB, and OAuth setup. | **Proven local strength** (CoverWhy) |
| **Denominator & missing-test honesty** | Explicitly flags coverage `%` jumps caused by shrunk scope, inconsistent JUnit totals, and missing/newly skipped tests. | Aggregates uploads; carryforward/path fixes can obscure missing shards unless carefully configured. | **Proven local strength** (CoverWhy) |
| **Changed-line / patch coverage** | Supported offline for Python `coverage.py` JSON, LCOV, Cobertura, and explicit `--diff` JaCoCo/Clover; **no Go patch-line diff in `v0.8.0`**. | Native `coverage.status.patch` across broad languages directly on PRs. | **Partial parity** |
| **Editor / IDE experience** | Zero-Marketplace local VS Code preview (`editor/coverwhy-vscode`): installed CLI mode, safe workspace discovery, single/paired advisory webview, verified relative file navigation; **no unproven inline gutter decorations**. | Official browser/VS Code extensions pulling hosted coverage overlays from Codecov API. | **Partial parity (privacy-first)** |
| **Hosted PR comments, flags, carryforward & historical fleet analytics** | Not a hosted SaaS: no central cross-commit coverage DB, no async `after_n_builds` fan-in, no live GitHub App PR bot, no hosted flag/component lifecycle. | Full hosted PR comments, flags, virtual components, carryforward across decoupled workflows, and multi-month trend charts. | **Remaining gap (out of scope for offline CLI)** |
