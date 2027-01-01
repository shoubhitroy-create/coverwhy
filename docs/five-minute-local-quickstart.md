# Five-Minute Local Quickstart (By Producer)

Run CoverWhy locally on your own coverage or JUnit XML reports in under five minutes — **no account, no upload token, no external service, and zero runtime dependencies**.

> **Release vs. Candidate Clarity**
> - **Published `v0.8.0`** (`pip install coverwhy==0.8.0`): `coverwhy`, `coverwhy-tests diagnose|compare|history|changes|demo`, `coverwhy-diff`, `coverwhy-baseline`.
> - **Next-major candidate:** some additional tools are packaged in the reviewed candidate wheel, while the source-only editor and development-host setup remain separate. The following onboarding examples use a trusted source checkout: readable `coverwhy_doctor` terminal summaries, single-report workspace hints, and the VS Code extension's installed-CLI mode + workspace report discovery (`editor/coverwhy-vscode`). The examples below retain historical v0.8.0 pins; do not advertise candidate commands as published v0.8.0 or assume a newer release is published without verified artifacts.
> - For hosted CI provider templates and Codecov coexistence/migration details, see [`docs/migration-from-codecov.md`](migration-from-codecov.md) and [`examples/workflows/README.md`](../examples/workflows/README.md).

---

## Step 0 · Install Published `v0.8.0` Locally (60 seconds)

```sh
python -m venv .venv-coverwhy
# Windows PowerShell: .venv-coverwhy\Scripts\Activate.ps1
# macOS / Linux:      source .venv-coverwhy/bin/activate
pip install coverwhy==0.8.0
coverwhy --version        # expected: 0.8.0
coverwhy-tests demo       # offline sample with invented data
```

Rollback at any time: `pip uninstall -y coverwhy` or delete `.venv-coverwhy`.

---

## Step 1 · Single-Report First Look, Then Optional Comparison

Always start with **one saved report** you already have, then save a second comparable run (same test selection, build tags, and settings) to explain what changed. CoverWhy never guesses which two reports are comparable.

### Python (`pytest` + `coverage.py`) — *Natively verified on Windows*

```sh
# 1. Produce coverage JSON (or Cobertura XML) + JUnit XML with your existing suite
coverage run -m pytest --junitxml=base-junit.xml
coverage json -o base-cov.json

# 2. Single-report diagnosis (published v0.8.0)
coverwhy-tests diagnose base-junit.xml
coverwhy base-cov.json

# 3. After a change, run again and compare both artifacts together
coverage run -m pytest --junitxml=head-junit.xml
coverage json -o head-cov.json
coverwhy base-cov.json head-cov.json --explain
coverwhy-tests changes --tests base-junit.xml head-junit.xml --coverage base-cov.json head-cov.json
```

### JavaScript / TypeScript (`node --test`, Vitest, Jest) — *Node.js 24.24.0 natively verified on Linux; Vitest/Jest verified via bundled fixtures*

For the native Node.js runner, write LCOV and JUnit **from the same invocation**. Running the suite twice can produce different test outcomes, especially when a test is flaky. The following commands require a Node.js version that supports the native LCOV reporter and multiple simultaneous reporters (verified with Node.js 24.24.0).

```sh
# Native Node.js test runner (zero extra npm packages)
# Save both reports from the same test execution on the base revision.
node --test --experimental-test-coverage --test-reporter=junit --test-reporter-destination=base-junit.xml --test-reporter=lcov --test-reporter-destination=base.info

# Inspect one report before comparing.
coverwhy-tests diagnose base-junit.xml

# After changing code or tests, run the same selection/settings again.
node --test --experimental-test-coverage --test-reporter=junit --test-reporter-destination=head-junit.xml --test-reporter=lcov --test-reporter-destination=head.info

# Published v0.8.0: compare corresponding pairs from the two runs.
coverwhy base.info head.info --explain --tests base-junit.xml head-junit.xml
```

Keep the native test command's exit status (a failed suite is still a failed suite). Save the reports even on failure if your runner produced them. Node.js JUnit output may omit machine-readable expected totals; `coverwhy-tests diagnose` can correctly report completeness as unknown even if every recorded test passed. The published LCOV comparison measures lines, not branch coverage.

If you already use Vitest or Jest, retain your project's existing test selection, coverage provider and reporter configuration. For example, with the relevant project dependencies already installed:

```sh
# Vitest
npx vitest run --reporter=junit --outputFile=base-junit.xml --coverage --coverage.reporter=lcov
# Jest (configure jest-junit's output file in your project)
npx jest --reporters=jest-junit --coverage --coverageReporters=lcov
```

Save the generated `lcov.info` (usually under `coverage/`, subject to your configuration) and JUnit XML before the next run overwrites them.

### .NET (`dotnet test` + Coverlet Cobertura / JUnit) — *Verified via bundled Coverlet fixtures & native `dotnet` CLI probe*

```sh
# Produce Cobertura XML (Coverlet collector; avoid TRX for coverwhy-tests)
dotnet test --collect:"XPlat Code Coverage"
# Optional JUnit XML via JunitXml.TestLogger:
# dotnet test --logger "junit;LogFilePath=TestResults/base-junit.xml"

# Published v0.8.0 single & paired comparison
coverwhy base-coverage.cobertura.xml head-coverage.cobertura.xml --explain --normalize-separators
```

### Go (`go test -coverprofile`) — *Verified via bundled Go fixtures & upstream Linux Go runs (Go not installed on this Windows verification host)*

```sh
go test -coverprofile=base.out ./...
# After changes:
go test -coverprofile=head.out ./...
coverwhy base.out head.out --by-package --explain
```

> Go mode compares statement counts by file and package; it does not compute changed-line or branch coverage.

### Java (Maven Surefire / Gradle JUnit & Cobertura/JaCoCo) — *Verified via bundled Maven/Gradle/JaCoCo fixtures (JDK not installed on this Windows host)*

```sh
# Maven / Gradle JUnit XML (pass file or folder)
coverwhy-tests diagnose target/surefire-reports
coverwhy-tests compare base-surefire/ head-surefire/

# Cobertura XML comparison (or explicit --format jacoco --diff PATCH in v0.8.0)
coverwhy base-cobertura.xml head-cobertura.xml --explain
```

### C / C++ (`lcov` / `gcovr` Cobertura XML) — *Verified via bundled GCC/Clang fixtures (GCC not installed on this Windows host)*

```sh
# Export LCOV or Cobertura XML from your existing C/C++ build
# gcovr --cobertura -o base.xml
coverwhy base.info head.info --explain
# Next-major candidate note: explicit native GNU gcov JSON v1/v2 advisory parsing lives in `coverwhy-gcov`; no advisory output is a strict gate.
```

---

## Step 2 · Optional Unreleased Candidate Onboarding Helpers (Source Checkout)

From a trusted source checkout of the candidate tree:

```sh
# Human-readable bounded report discovery & single-report summary (never runs project tests)
python -m coverwhy_doctor .
python -m coverwhy_workspace scan .

# Local VS Code preview (no Marketplace required; uses your installed coverwhy CLI or source checkout)
node editor/coverwhy-vscode/scripts/install-local.js
```

---

## What Makes CoverWhy's Output Different

| Failure Mode Hidden by Raw Percentages | What CoverWhy Surfaces Locally |
|---|---|
| Coverage jumped `40% -> 80%` with `8 -> 8` covered units | Flags **denominator shrink** (`scope_changed: true`) and lists missing files rather than showing green. |
| Build stayed green while 16 tests silently skipped or vanished | `coverwhy-tests compare` lists `Only in the older report` and `Newly skipped` explicitly even when remaining tests pass. |
| Incompatible formats or Go `set` vs. `count` modes | Refuses silent mixing and exits `2` with concrete next checks. |
| Declared JUnit totals disagree with recorded `<testcase>` rows | Marks completeness **inconsistent** so truncated XML is never mistaken for a clean run. |
