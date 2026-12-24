# Troubleshooting & FAQ

Short answers to common installation, report-generation, CI, and interpretation errors.

## Installation & Environment Errors

### `command not found: coverwhy` / package not found on PyPI
- **Why:** CoverWhy is not yet published on PyPI or TestPyPI (both currently return 404). Install from a pinned GitHub commit archive or release instead.
- **Fix (Unix / macOS):**
  ```bash
  python3 -m venv .venv
  .venv/bin/pip install "https://github.com/shoubhitroy-create/coverwhy/archive/980b9d4fbe83786b241580693df8a34ea61cb485.zip"
  .venv/bin/coverwhy --version
  ```
- **Fix (Windows PowerShell):**
  ```powershell
  py -3 -m venv .venv
  .\.venv\Scripts\pip.exe install "https://github.com/shoubhitroy-create/coverwhy/archive/980b9d4fbe83786b241580693df8a34ea61cb485.zip"
  .\.venv\Scripts\coverwhy.exe --version
  ```
- **Note:** `pipx install coverwhy` and `uvx coverwhy` will only work **after** production PyPI publication is complete. For now, pass the GitHub archive URL directly (or wait for the PyPI release announcement).

### Wrong version printed by `coverwhy --version`
- **Why:** An older editable install or global copy is earlier on `PATH`.
- **Fix:** Check `which -a coverwhy` (Unix) or `Get-Command coverwhy -All` (PowerShell), or invoke the specific venv binary (`.venv/bin/coverwhy`).

## Report & Input Errors

### `No such file or directory: 'coverage.json'`
- **Why:** `coverage run` writes a SQLite `.coverage` data file, not JSON. CoverWhy reads JSON (`.json`) or Go coverprofiles (`.out`, `.cov`).
- **Fix:** Run `coverage json -o coverage.json` after tests finish (no extra plugin needed). For `pytest-cov`, run `pytest --cov --cov-report=json:coverage.json`.
- **Do not infer:** Missing output usually means the report-export step never ran, not that coverage is 0%.

### `empty coverage profile` or `no measurable statements`
- Your Go test run produced only `mode: set` (e.g. no packages with tests ran, or all files were filtered out by `--exclude`).
- For Python, `files` was empty or every file had zero `executed_lines` and zero `missing_lines`.
- **Fix:** Confirm `go test -coverprofile=base.out ./...` or `coverage run -m pytest && coverage json -o base.json` actually executed measurable source files.

### Report-generation failure (tests failed before writing coverage)
- **Why:** If `go test` or `pytest` aborts on collection errors or missing dependencies, the profile may be missing or truncated.
- **Fix:** Keep test runs failing loudly (`set -euo pipefail` in CI) and never compare a partial or stale file from a previous run.

### `file lists differ` / exit `1` with `--strict-scope`
- A file (or module report in directory mode) exists in only one side due to deletion, rename, build tags, `--source`/`--omit`, or a missing profile.
- `--strict-scope` is opt-in. Remove it if scope changes are expected, or check the listed `base-only` / `head-only` entries.

### Path mismatch (`base-only` + `head-only` for the same file)
- **Why:** Base and candidate were measured from different checkout directories (e.g. `baseline/` vs `candidate/`), so absolute paths differ. Or Windows vs POSIX separators differ.
- **Fix:** Set `relative_files = true` under `[run]` in `.coveragerc` (or `[tool.coverage.run]` in `pyproject.toml`) for Python. Pass `--normalize-separators` when comparing reports generated on Windows and Linux.
- **Do not infer:** A paired `base-only` and `head-only` entry does not mean the file was deleted and rewritten.

### Incompatible configuration (e.g. different `--source`, `--omit`, or `branch = true`)
- **Why:** Changing `omit`, `exclude_lines`, build tags, or `coverage.py` versions between base and head moves lines in/out of the denominator even when tests did not change.
- **Fix:** Use the same coverage config and compatible tool versions on both revisions. Check the `Excluded lines:` notice in CoverWhy's output.

### `cannot compare ... with ...` (exit `2`)
- Go coverprofiles report **statements**; Python `coverage.py` JSON reports **executable lines**. CoverWhy refuses to mix them.
- Pass `--format go` or `--format coverage-py` only when auto-detection cannot tell, not to force incompatible formats together.

### `line N appears in both executed_lines and ...` (exit `2`)
- `executed_lines` and `missing_lines` can never legitimately overlap (a malformed report).
- On `coverage.py < 7.13.1` with `branch_coverage: true`, `excluded_lines` can occasionally overlap `executed_lines` — fixed on `main` (included in `0.6.0`; `0.5.1` was never tagged). See the [Python compatibility case study](case-studies/python-coverage-compatibility.md).

### `XML coverage reports are not supported` / `LCOV reports are not supported`
- CoverWhy supports Go coverprofiles (`.out`, `.cov`) and Python `coverage.py` JSON (`.json`).
- Generate JSON from `coverage.py` with `coverage json -o coverage.json`.

### `path collision after normalizing separators` (exit `2`)
- With `--normalize-separators`, two distinct entries in the same profile mapped to the same normalized path (for example `pkg\a.go` and `pkg/a.go`). Inspect the duplicate entries before merging.

### Missing cached baseline / cache miss in CI
- **Why:** First run on a new default-branch commit, expired artifact retention, changed config/lockfile hash, or a fork PR without an accessible artifact.
- **Fix:** Treat a missing baseline as an explicit fallback (run the baseline suite or post an advisory "no verified baseline yet" notice). Never silently substitute the "latest" unrelated artifact. See [`cached-baseline.md`](cached-baseline.md).

### Browser UI says report exceeds 10 MiB
- The offline browser interface caps inputs at 10 MiB to keep tab memory responsive. Use the CLI (`coverwhy base head`), which streams Go profiles line-by-line (1,000,000 Go blocks ran in `10.66 s` / `92.18 MB` peak RSS in benchmarks).

### Deliberate threshold failure / rounding looks equal (exit `1`)
- CoverWhy uses exact `Fraction` arithmetic. For example, `19,999 / 25,000` is `79.996%`, which fails `--min-coverage 80` (and `8,468 / 8,470` is `99.976%`, which fails `--min-coverage 100` — see the [opentype case study](case-studies/go-opentype.md)).
- Note: exit `1` means a coverage check (`--min-coverage`, `--max-drop-pp`, or `--strict-scope`) failed intentionally; exit `2` means an invalid input or error.

### `BrokenPipeError`?
- Fixed in `v0.5.0`: piping output through `head` or `less` exits cleanly while preserving the coverage exit code (`0` / `1`).

## Advisory First, Enforce Later (and Clean Rollback)

1. Start **advisory**: omit `min-coverage`, `max-drop-pp`, and `strict-scope` so CoverWhy only writes a GitHub Actions job summary (or terminal output) without changing your existing merge gate.
2. Observe real PR diffs to learn normal scope churn (renames, generated files, deletions).
3. Only after you trust the signal, optionally add `max-drop-pp`, `min-coverage`, or `--exclude` globs.
4. **Rollback:** remove the single workflow step (`uses: shoubhitroy-create/coverwhy@...`) or run `python3 -m pip uninstall coverwhy`. CoverWhy creates no repository secrets, webhooks, or external apps.

## Frequently Asked Questions

### How does CoverWhy differ from Codecov or Coveralls?
CoverWhy has no server, no account, no token, no upload, no PR comment bot, and no historical dashboard. It compares two local reports (or inspects one) and writes text, JSON, escaped static HTML, or a GitHub Actions job summary. If you want cross-PR trends, coverage badges, multi-language support (JS/Java/Rust), or PR comment threads, use Codecov, Coveralls, or `diff-cover`.

### Does CoverWhy support branch coverage?
Not yet as a scored metric. Python `coverage.py` JSON reports with `meta.branch_coverage: true` are detected and flagged with an explicit notice while CoverWhy compares **executable lines** only (never silently mixing line and branch percentages).

### What does "Line/Statement identity is unknown without source/diff data" mean?
Without `--diff` and `--source-root`, CoverWhy only sees per-file aggregate counts from base and head. A flat `6/7 -> 6/7` report can still hide swapped covered lines (see [`examples/walkthrough/python-swapped-lines/`](../examples/walkthrough/README.md)). CoverWhy refuses to claim the same lines stayed covered unless source-aware diff mapping verifies it.

### Does Go mode support `--diff`?
No. Go coverprofiles record statement blocks rather than Python-style executable lines, so `--diff` is Python `coverage.py` JSON only and rejects Go profiles with exit `2`.

### How do I protect private source code or coverage reports?
- The CLI runs strictly offline with zero telemetry or network calls.
- The browser UI runs locally under CSP `default-src 'none'` — files never leave your browser tab.
- When reporting a bug or trial feedback, minimize or anonymize file paths and code; never paste confidential source code or tokens.

### How do I uninstall CoverWhy?
```bash
python3 -m pip uninstall coverwhy
```
To remove the GitHub Action, delete the `uses: shoubhitroy-create/coverwhy@...` step from your workflow file. No repository secrets, webhooks, or external apps are created.
