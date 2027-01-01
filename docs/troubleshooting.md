# Troubleshooting & FAQ

Short answers to common installation, report-generation, CI, and interpretation errors.

## Installation & Environment Errors

These installation examples target v0.8.0. Do not use the optional `coverwhy-baseline fetch-artifact` command below v0.6.3.

### `command not found: coverwhy`
- **Why:** The virtual environment's `bin/` (or `Scripts\`) directory is not active on `PATH`, or `coverwhy` is not installed yet.
- **Fix (Unix / macOS):**
  ```bash
  python3 -m venv .venv && .venv/bin/pip install coverwhy==0.8.0
  .venv/bin/coverwhy --version
  # Or isolated one-off/global CLI:
  pipx install coverwhy==0.8.0
  ```
- **Fix (Windows PowerShell):**
  ```powershell
  py -3 -m venv .venv; .\.venv\Scripts\pip.exe install coverwhy==0.8.0
  .\.venv\Scripts\coverwhy.exe --version
  ```

### Wrong version printed by `coverwhy --version`
- **Why:** An older editable install or global copy is earlier on `PATH`.
- **Fix:** Check `which -a coverwhy` (Unix) or `Get-Command coverwhy -All` (PowerShell), or invoke the specific venv binary (`.venv/bin/coverwhy`, or `.\.venv\Scripts\coverwhy.exe` in PowerShell).

## Report & Input Errors

### `No such file or directory: 'coverage.json'`
- **Why:** `coverage run` writes a SQLite `.coverage` data file, not JSON. For ordinary coverage comparisons, CoverWhy reads coverage.py JSON, Go coverprofiles, LCOV tracefiles and Cobertura XML, not the raw `.coverage` database.
- **Fix:** Run `coverage json -o coverage.json` after tests finish (no extra plugin needed). For `pytest-cov`, run `pytest --cov --cov-report=json:coverage.json`.
- **Do not infer:** Missing output usually means the report-export step never ran, not that coverage is 0%.

### `missing or invalid profile mode` or `no measurable statements`
- A zero-byte or non-profile file fails with `missing or invalid profile mode` (exit `2`).
- A header-only Go profile (`mode: set`, e.g. no packages with tests ran or all files excluded by `--exclude`) fails with `no measurable statements`.
- For Python, `files` was empty or every file had zero `executed_lines` and zero `missing_lines`.
- **Fix:** Confirm `go test -coverprofile=base.out ./...` or `coverage run -m pytest && coverage json -o base.json` actually executed measurable source files.

### File exists, but a command says the report is missing (or prints help)
- **Why:** Relative paths are resolved from the current directory. A filename starting with `-` may also be interpreted as an option: for example, a bare `-head coverage.info` can print help and exit `0` rather than analyze a report.
- **Fix:** Quote paths containing spaces and use an explicit relative path for option-like names. For example, `coverwhy "./-base coverage.info" "./-head coverage.info" --explain` in a POSIX shell, or supply all options before `--` and the report paths after it.
- With a virtual environment on Windows PowerShell, an example is `.\.venv\Scripts\coverwhy-tests.exe diagnose '.\reports with spaces\results.xml'`.

### JUnit XML is not a coverage report, or diagnosis shows no failures
- Use `coverwhy-tests diagnose "results.xml"` for one saved JUnit XML report. A successful diagnosis exits `0` even if failures are reported, or the XML contains no tests. It is not a passing-test verdict.
- A missing or malformed JUnit XML report fails with exit `2`. Check the actual emitted path and regenerate complete JUnit XML; do not invent absent test records.
- Keep your native test command's status. For an explicit regression gate on two known comparable XML reports, use `coverwhy-tests OLD.xml NEW.xml --comparable --fail-on-regression`. Only assert comparability when the runner, scope and test identities have actually been checked.

### Report-generation failure (tests failed before writing coverage)
- **Why:** If `go test` or `pytest` aborts on collection errors or missing dependencies, the profile may be missing or truncated.
- **Fix:** Keep test runs failing loudly (`set -euo pipefail` in CI) and never compare a partial or stale file from a previous run.

### `file lists differ` / exit `1` with `--strict-scope`
- A file (or module report in directory mode) exists in only one side due to deletion, rename, build tags, `--source`/`--omit`, or a missing profile.
- `--strict-scope` is opt-in. Remove it if scope changes are expected, or check the listed `base-only` / `head-only` entries.

### Directory threshold reports an unmeasurable or missing head report
- Since v0.6.4, a base report replaced by a non-report head file fails requested thresholds (exit `1`); regenerate the head report rather than treating it as zero coverage.
- Truly absent head reports warn during threshold evaluation; use `--strict-scope` when missing reports must fail the check. Unreadable folders fail the comparison (exit `2`).

### Path mismatch (`base-only` + `head-only` for the same file)
- **Why:** Base and candidate were measured from different checkout directories (e.g. `baseline/` vs `candidate/`), so absolute paths differ. Or Windows vs POSIX separators differ.
- **Fix:** Set `relative_files = true` under `[run]` in `.coveragerc` (or `[tool.coverage.run]` in `pyproject.toml`) for Python. Pass `--normalize-separators` for genuinely equivalent Windows/POSIX separators. It does not make two different absolute checkout roots equivalent; regenerate reports with matching project-relative identities.
- **Do not infer:** A paired `base-only` and `head-only` entry does not mean the file was deleted and rewritten.

### Incompatible configuration (e.g. different `--source`, `--omit`, or `branch = true`)
- **Why:** Changing `omit`, `exclude_lines`, build tags, or `coverage.py` versions between base and head moves lines in/out of the denominator even when tests did not change.
- **Fix:** Use the same coverage config and compatible tool versions on both revisions. Check the `Excluded lines:` notice in CoverWhy's output.

### `cannot compare ... with ...` (exit `2`)
- Go coverprofiles report **statements**; Python `coverage.py` JSON reports **executable lines**. CoverWhy refuses to mix them.
- Even LCOV and Cobertura reports from the same producer cannot be mixed in one comparison. Export both revisions in the same format and with matching instrumentation.
- Pass `--format` when auto-detection cannot tell, not to force incompatible formats together.

### `line N appears in both executed_lines and ...` (exit `2`)
- `executed_lines` and `missing_lines` can never legitimately overlap (a malformed report).
- On `coverage.py < 7.13.1` with `branch_coverage: true`, `excluded_lines` can occasionally overlap `executed_lines` — fixed in CoverWhy `0.6.0` (on PyPI). See the [Python compatibility case study](case-studies/python-coverage-compatibility.md).

### `XML coverage reports are not supported` / `LCOV reports are not supported` (v0.6.4 and earlier)
- Upgrade to 0.8.0 for LCOV and Cobertura XML. Versions through 0.6.4 accept Go coverprofiles and coverage.py JSON. In v0.8.0, raw JaCoCo and OpenClover XML require their explicit source-aware diff routes; JUnit XML is test-health data, not coverage.
- Generate JSON from `coverage.py` with `coverage json -o coverage.json`.

### `separator normalization collision` (exit `2`)
- With `--normalize-separators`, two distinct entries in the same profile mapped to the same normalized path (for example `pkg\a.go` and `pkg/a.go`). Inspect the duplicate entries before merging.

### Go totals differ from `go tool cover -func`
- **Wrong checkout:** `go tool cover -func=base.out` parses source files from your *current* working tree. Running it against a `HEAD` checkout shifts line boundaries and can silently report the wrong baseline total (observed as a fake `-1.3 pp` drop on `nahaktarun/godevtool` `b3cfb54 -> dc9d8c2`). Always run `go tool cover -func` inside the matching checkout. CoverWhy reads saved profiles directly without needing old source files.
- **Level offset (`0.1–0.3 pp`):** Even on matching checkouts, raw coverprofile sums can differ slightly from `go tool cover -func` because `cmd/cover` maps blocks to AST function extents (see the [`spf13/cast` case study](case-studies/spf13-cast.md)). Both CoverWhy and `go test -cover` statement counts stay consistent when comparing profiles generated the same way.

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
4. **Rollback:** remove the single workflow step (`uses: shoubhitroy-create/coverwhy@...`), uninstall from the same environment (`.venv/bin/pip uninstall coverwhy` or `pipx uninstall coverwhy`), or delete the temporary venv (`rm -rf .venv`). CoverWhy creates no repository secrets, webhooks, or external apps.

## Frequently Asked Questions

### How does CoverWhy differ from Codecov or Coveralls?
CoverWhy has no server, no account, no token, no upload, no PR comment bot, and no historical dashboard. It compares two local reports (or inspects one) and writes text, JSON, escaped static HTML, or a GitHub Actions job summary. If you want cross-PR trends, coverage badges, multi-language support (JS/Java/Rust), or PR comment threads, use Codecov, Coveralls, or `diff-cover`.

### Does CoverWhy support branch coverage?
Ordinary v0.8.0 comparisons score lines or statements, not a mixed line/branch percentage. Separate changed-branch outcomes are available with a source-aware diff and explicit `--format lcov`, `cobertura`, `jacoco` or `clover` (see [native LCOV/Cobertura evidence](../examples/branch-line-adapters/README.md) and [native Java evidence](../examples/java-line-adapters/README.md)). For example, from compatible saved LCOV reports and the matching candidate source:

```bash
coverwhy base.info head.info --format lcov --diff pr.patch --source-root . --changed-branches
```

An optional `--min-changed-branch-coverage 50` requests a separate gate; missing or unverifiable branch evidence is not a pass. This is changed-branch evidence, not a hosted project-wide branch dashboard or branch scoring of ordinary coverage.py JSON.

### What does "Line/Statement identity is unknown without source/diff data" mean?
Without `--diff` and `--source-root`, CoverWhy only sees per-file aggregate counts from base and head. A flat `6/7 -> 6/7` report can still hide swapped covered lines (see [`examples/walkthrough/python-swapped-lines/`](../examples/walkthrough/README.md)). CoverWhy refuses to claim the same lines stayed covered unless source-aware diff mapping verifies it.

### Does Go mode support `--diff`?
No. Go coverprofiles record statement blocks rather than executable-line identities, so `--diff` rejects Go profiles with exit `2`. In v0.8.0 the source-aware diff routes also support coverage.py JSON, LCOV and Cobertura, plus explicitly selected JaCoCo and OpenClover XML with the required source/path mappings; see the examples above.

### How do I protect private source code or coverage reports?
- Saved-report diagnostics run locally without uploading reports or sending
  telemetry. The separately invoked `coverwhy-baseline fetch-artifact` command
  downloads selected GitHub Actions evidence over the network and may use a
  read-only token.
- The browser UI runs locally under CSP `default-src 'none'` — files never leave your browser tab.
- When reporting a bug or trial feedback, minimize or anonymize file paths and code; never paste confidential source code or tokens.

### How do I uninstall CoverWhy?
```bash
# Inside the same virtualenv (Unix/macOS) — or delete the venv folder (rm -rf .venv):
.venv/bin/pip uninstall coverwhy
# Windows PowerShell:
.\.venv\Scripts\pip.exe uninstall coverwhy
# If installed with pipx:
pipx uninstall coverwhy
```
To remove the GitHub Action, delete the `uses: shoubhitroy-create/coverwhy@...` step from your workflow file. No repository secrets, webhooks, or external apps are created.
