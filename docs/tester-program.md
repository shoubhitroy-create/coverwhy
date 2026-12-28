# Independent Tester Program

CoverWhy is looking for honest technical feedback from developers willing to try it on one real repository for five minutes. There are **no incentives** for stars or positive reviews — negative feedback and *"native tooling / Codecov is better for us"* are genuinely useful.

## 5-Minute Testing Procedure

1. **Try the demo (no install):** open [the browser demo](https://shoubhitroy-create.github.io/coverwhy/) and press **Try the demo**. Coverage jumps from 40% to 80%, but the number of covered statements stays at eight.
2. **Choose your own saved reports:** use a previous and a current report from the same project, with comparable test and coverage settings. No test rerun, checkout change or CI setup is necessary if you already have the reports. Choose two files of the same format:

   | Format | Example filenames (replace with your own) |
   | --- | --- |
   | Go coverprofile (statement coverage) | `base.out`, `head.out` |
   | Python coverage.py JSON (executable-line coverage) | `base.json`, `head.json` |
   | LCOV (line coverage) | `base.lcov`, `head.lcov` |
   | Cobertura XML (line coverage) | `base.xml`, `head.xml` |

   Use **Previous report** and **Current report** in the browser if each file is 10 MiB or smaller, or try the CLI below. For help generating compatible reports, see [Try it](try-it.md).
3. **Try the published CLI v0.8.0 (Python 3.9+, no runtime dependencies).** If you already have `uvx`, run this in the folder containing your reports on Windows or POSIX:

   ```sh
   uvx coverwhy@0.8.0 --version
   uvx coverwhy@0.8.0 "base.out" "head.out" --explain
   ```

   Replace the two example filenames with your own paths. The version should be `coverwhy 0.8.0`. If you only have one report, pass just its path without `--explain` to inspect it (for example, `uvx coverwhy@0.8.0 "head.out"`).

   **Without uvx:** choose a new, unused virtualenv directory (the example name is `.cw-test-080`). No activation is necessary. Choose the commands for your shell.

   POSIX (Linux/macOS):

   ```sh
   python3 -m venv .cw-test-080
   ./.cw-test-080/bin/python -m pip install coverwhy==0.8.0
   ./.cw-test-080/bin/coverwhy --version
   ./.cw-test-080/bin/coverwhy "base.out" "head.out" --explain
   ```

   Windows (PowerShell):

   ```powershell
   py -3 -m venv .cw-test-080
   .\.cw-test-080\Scripts\python.exe -m pip install coverwhy==0.8.0
   .\.cw-test-080\Scripts\coverwhy.exe --version
   .\.cw-test-080\Scripts\coverwhy.exe "base.out" "head.out" --explain
   ```

   If the Windows Python launcher `py` is unavailable, use your installed Python 3.9+ command instead. See [PyPI v0.8.0](https://pypi.org/project/coverwhy/0.8.0/) and [the release notes](https://github.com/shoubhitroy-create/coverwhy/releases/tag/v0.8.0). If you created the environment, you can remove just that folder using your file manager when you are done; your project's environment is unaffected.

4. **Compare the explanation with your native tool.** Check covered and measured counts as well as rounded percentages. Did the measured scope change? Did the result help you decide what to check next? LCOV and Cobertura support line coverage, not branch totals. Upgrade from v0.7.0 for Cobertura gates: duplicate relative filenames under distinct source roots could have overstated coverage. v0.7.1 distinguishes files when the report provides enough evidence and fails affected threshold checks when necessary evidence is missing. v0.7.2 also marks incomplete LCOV line evidence and fails affected coverage thresholds when the report declares missing measured lines. An advisory comparison retains the observed counts. See [the v0.7.2 release notes](https://github.com/shoubhitroy-create/coverwhy/releases/tag/v0.7.2) and [the v0.7.1 upgrade notes](../CHANGELOG.md#071---2026-12-26). The trial command is advisory; it does not replace your existing CI gate or prove why a test or file is missing.

   **Historical v0.7.2 limitation:** with ambiguous same-named files under multiple Cobertura source roots, contradictory report totals can be masked and a coverage threshold can pass incorrectly. Retain your native coverage gate and corroborate CoverWhy’s advisory result with the native reports. v0.8.0 fails affected coverage-floor checks when contradictory or incomplete evidence is detected. Retain native gates; do not infer report completeness from the percentage alone.

## Reporting Bugs or Feedback

If you want to share feedback, open an issue via [**Bug report**](https://github.com/shoubhitroy-create/coverwhy/issues/new/choose) or post in [**Discussions**](https://github.com/shoubhitroy-create/coverwhy/discussions) with:

- OS, CoverWhy and report-producer versions, report format, and approximate repo size.
- Whether counts matched your native tool (share the counts, not private reports).
- What was confusing, broken, or missing.
- Whether you would run CoverWhy again on a real PR (and why / why not).

## Protecting Sensitive Data

- Local report comparisons require no uploads, accounts, tokens or telemetry. Reports and their output can still contain private project names, paths or other sensitive details.
- Public feedback does not require sharing your reports. **Do not paste private source code, credentials, internal paths or unreviewed exported reports.** If needed and appropriate to share, reduce the issue to a minimal anonymized fixture (`pkg/a.go` or `src/mod.py`) with dummy line numbers.
