# CoverWhy Local Diagnostics for VS Code (source-only preview)

A simple editor-facing review of **explicitly selected saved evidence**.
Choose the question you want answered, pick reports, and read a short
local advisory panel. Existing test, coverage and CI tools still produce the
reports; CoverWhy does not run your tests, scanners, build or deployment.

This is an experimental development-host extension, not an installed
CoverWhy release, Marketplace listing, supported production extension.
See the verification section for editor-host and platform evidence limits.
Nothing is automatically installed.

## Try it without running Python

1. Use a trusted copy of this source checkout. In desktop VS Code, open
   **the folder containing this README** (`editor/coverwhy-vscode`).
2. Review the source and debug configuration. Run **Run CoverWhy source
   preview** from Run and Debug (or F5) to start an Extension Development
   Host. Use a separate temporary VS Code profile if you want to avoid
   affecting personal settings/extensions. No dependency download or build
   step is needed.
3. In that host, open the Command Palette (Ctrl+Shift+P on Windows/Linux or
   Cmd+Shift+P on macOS). Choose **CoverWhy: Review Existing Diagnostic
   JSON** and select this extension's `examples/coverage-result.json`.
   The saved example shows covered units 8 → 8 and measured units 20 → 10.
   The percentage rose; no extra covered units were recorded.

The same command accepts `examples/pr-health-result.json` for a saved
cross-report PR evidence review. It shows recorded review observations,
missing evidence, uncertainty and fixed metric hints separately. It
does not fetch a PR, infer report authenticity or make a merge decision.

The same import command also accepts a source-only
`coverwhy_pr_check_preview` saved local plan (`kind: coverwhy-pr-check-preview`).
For example, the [native local PR review example](../../examples/local-pr-review/README.md)
generates three `reports/<case>/check-plan.json` files. Import those to
distinguish a zero native exit with failed coverage gates from a nonzero
native exit with passing coverage gates. The local review and preview/copy
show the abbreviated recorded head, native, policy and preview exits,
local conclusion, and recorded gate counts; unavailable counts are not
zero. Check the full head and baseline in the originating artifacts and
open the matching saved policy JSON for changed-line and threshold detail.
Only the abbreviated revision is copied, and even that may be private.
This plan is not an actual PR check, independently verified run or
merge decision. A hosted request-body JSON is not this saved plan.

In the expanded source preview, the same **Review Existing Diagnostic JSON**
command can also import a supported saved `coverwhy-check` schema-v1 policy
result or a `coverwhy-scope-evidence-preview-v1` selected-job evidence result
(the latter is a source-preview output, not a released command). Policy
results show recorded pass/fail/inconclusive/not-applicable gate outcomes
and their native counts. Selected-job results distinguish caller-recorded
zero/nonzero/unavailable native exit information from coverage evidence.
Views can overlap; never add their totals to estimate project coverage.
These imports do not run the underlying gate or test, prove provenance,
or provide source-line navigation. Keep the full originating result
privately for complete details.

Saved source-preview portfolio JSON can be imported through the same
command: [coverage portfolio endpoint comparisons](../../docs/portfolio-analytics-preview.md)
(`coverwhy-portfolio-endpoints-v1`) and
[project-scoped JUnit portfolios](../../docs/local-test-portfolio-preview.md)
(`coverwhy-local-test-portfolio-v1`). The panel and copy preview keep line
coverage separate from Go statements, show the recorded summed covered and
measured counts and comparable/expected cohort sizes, and withhold the
entire cohort when its saved comparison is incomplete or its observation
windows overlap. There is no blended coverage number. Test portfolio
reviews show project-local identity and report-slot statuses, separate
missing/unavailable/partial/duplicate states, known adverse observations,
and timing sample counts without claiming unique tests, independent runs
or cross-project timing percentiles. Project names are withheld; open the
original saved JSON privately to identify individual projects. These are
import-only local observations, not a hosted dashboard or quality gate.

The [combined local portfolio review](../../docs/portfolio-review-preview.md)
(`coverwhy-local-portfolio-review-v1`) is also importable. It combines the
two saved observation families for the same caller-declared project labels
while preserving their different meanings. The editor shows whether
endpoint and JUnit-window observations are independently incomplete,
including the endpoint JUnit record counts separately from window-local
identity observations. A matching project-label set does not establish
repository identity, equivalent scope, or which JUnit window slot belongs
to any coverage endpoint. The panel retains ordinal project statuses,
keeps the original two individual imports available, and offers next
checks for withheld cohorts and incomplete windows. There is no merged
coverage/test score, timing correlation, cross-project percentile, or
actual hosted workflow.

The combined review's explicit `--endpoint-records` output
(`coverwhy-local-portfolio-review-v2`) additionally shows each selected
project's base/head JUnit record counts from the same stored history
observations. The panel distinguishes missing endpoint, not-collected
report, incomplete recorded counts (including recorded zero), and observed
but unattested counts; reported CI state remains a caller record. None
binds raw JUnit reports to endpoint revisions or window slots. Source-only
`coverwhy_test_portfolio --json --outcome-review` output
(`coverwhy-local-test-portfolio-outcome-review-v1`) is also importable:
mixed outcomes, insufficient samples and repeated-outcome-change candidates
are shown separately per project, with one representative recorded mixed
example and the candidate segment requirement. Names stay private; the
original saved JSON retains more examples. Confirmed flaky tests remain
not established. The prior individual and combined imports are unchanged.
The explicit combined outcome-review formats
(`coverwhy-local-portfolio-review-v3` and `coverwhy-local-portfolio-review-v4`)
also project these window-local observations; v4 additionally contains
the separately selected endpoint history record counts. V3 does not
silently imply that endpoint record details exist. Both still require
the exact declared project-label cohort, with no verified endpoint-window
binding or confirmed flaky test outcome.

Saved [project-scoped timing portfolios](../../docs/local-test-portfolio-timing.md)
(`coverwhy-local-test-portfolio-timing-v1`) can also be imported. Compare
matched and one-sided observations, project-local slower/faster candidate
counts, excluded/blocked comparisons and the before/after report-slot
counts. One representative recorded identity per timing disposition
includes the positive passing sample counts and recorded p50 delta when
available. The extension does not run a timing comparison or calculate
a pooled cross-project percentile. A no-separated-shift outcome is
not proof of timing equivalence, and unavailable evidence stays distinct
from zero. Project and test identity names remain in the original report.
For the optional editor timing projection fixture test, set
`CW_EDITOR_TIMING_RECEIPT_DIR` to a directory containing the retained
fresh native timing report (`native-timing.json`) and the corresponding
missing-window result (`native-missing.json`); the tests pin their
particular expected observations.

Saved [fixed-cohort portfolio checkpoints](../../docs/portfolio-trend-preview.md)
(`coverwhy-portfolio-checkpoints-v1`) can also be imported. The editor shows
every ordinal checkpoint with its separate weighted line/Go statement
cohorts, recorded observation time ranges, endpoint JUnit records and
saved adjacent deltas. An incomplete cohort withholds its totals and any
adjacent delta; overlapping time ranges also withhold their delta, even
when both checkpoint totals are observed. No interpolation or gap bridge
is inferred. The Markdown copy groups checkpoint metrics by ordinal,
without project names or revision identities. Timestamp ranges themselves
may be private. The optional targeted test uses
`CW_EDITOR_TREND_RECEIPT_DIR` containing the retained native Go trend
(`native-go.json`) and actual controlled mixed/gap and overlap CLI results
(`mixed-gap.json`, `overlap.json`).

## Review your own saved reports

1. Open the local project folder containing your saved reports in the
   Extension Development Host. This may be a different folder from the
   trusted CoverWhy source checkout.
2. Choose **CoverWhy: Choose Trusted Local Backend**. Pick one of:
   - **Installed CoverWhy CLI** (coverage and JUnit): select the actual
     `coverwhy` executable, e.g. the installed virtual environment's
     `bin/coverwhy` on Linux/macOS or `Scripts\coverwhy.exe` on Windows.
     The JUnit executable `coverwhy-tests` must be installed alongside it.
     After explicit approval this runs a version probe, not a diagnostic.
   - **Trusted CoverWhy Source Checkout + Python** (all preview routes):
     select the actual Python 3.9+ interpreter executable (on Windows,
     a local `.exe`, not a shell launcher), then the trusted CoverWhy
     repository root that contains `coverwhy.py` and `testhealth.py`.
     Do not select your project root unless it is also the CoverWhy checkout.
     Configuring source mode does not run Python.
   Inspect the canonical paths in the confirmation. Nothing is installed
   automatically. The selected backend is saved in the machine-local
   **user** setting; workspace/folder overrides are ignored.
   For an already installed local CLI, `command -v coverwhy` (POSIX)
   or `(Get-Command coverwhy).Source` (PowerShell) finds its path.
   Use the executable picker, with no surrounding shell quotes.
3. Choose **CoverWhy: Review Saved Reports**, then select the question and
   explicitly pick each input file in its baseline/current or single-log
   role. Review the execution confirmation and run. Cancel a running
   diagnostic from its progress notification if needed.

The curated routes invoke actual existing source modules; they do not
reimplement their analysis:

| Question | Selected saved evidence |
|---|---|
| Inspect one coverage report | One supported saved coverage report |
| Diagnose one JUnit XML test run | One supported JUnit XML report |
| Why did coverage change? | Two compatible Go, coverage.py JSON, LCOV or Cobertura reports |
| What changed in test outcomes? | Two supported JUnit XML reports |
| What changed in lint findings? | Two SARIF, Ruff or ESLint JSON reports |
| What signals appear in this CI log? | One saved UTF-8 CI job log |
| What signals changed between two logs? | Two saved CI job logs |
| Locate source diagnostics in a saved log | One log; explicit private path-hint mode |
| What changed in shipped package contents? | Two supported wheel or npm archives |

The first four routes support both backend modes; lint, CI log,
location hints and package content review require source mode.
The workflow picker labels these requirements before you select report files.
On first use, configure a trusted backend before choosing reports. If you
choose a source-only workflow with an installed CLI configured, the preview
explains how to switch modes without asking for report files. No backend is
switched automatically.
If a selected source module is missing (for example, in a production
release without the experimental module), the route is unavailable.
No downloads, auto-install, fallback generator, or invented data are used.
The existing diagnostic versions and supported dialects apply; formats
may be rejected. Only a bounded supported JSON projection is rendered.
For specialized diagnostics or raw detail, use the known source CLI
directly and inspect its documented limits.

## A first-use example with real local reports

In a trusted Python project with pytest and coverage.py already available,
run your ordinary tests yourself (the extension does not run them).
For example, from a project containing `app.py` and tests:

```sh
mkdir -p "baseline reports" "candidate reports"
python -m coverage run --source app -m pytest --junitxml="baseline reports/results.xml"
printf 'native test exit: %s\n' "$?"
python -m coverage json -o "baseline reports/coverage.json"
# Make your intended change; keep the same test selection and settings.
python -m coverage run --source app -m pytest --junitxml="candidate reports/results.xml"
printf 'native test exit: %s\n' "$?"
python -m coverage json -o "candidate reports/coverage.json"
```

In PowerShell, create the folders using
`New-Item -ItemType Directory -Force "baseline reports","candidate reports"`.
Use your own installed Python command (for example
`& "C:\My Env\Scripts\python.exe"` in PowerShell). Keep the reports
separate and record each actual test process exit immediately after
its command (PowerShell: `$LASTEXITCODE`) before running the coverage
export. A failing test may still produce a coverage report;
export it if the native producer finished writing it. A coverage export's
exit code is not the previous test runner's exit code.

Open **CoverWhy: Review Saved Reports**, select the coverage comparison,
then select the baseline and candidate JSON in that order. Compare the
corresponding JUnit files using **What changed in test outcomes?**.
Alternatively, **CoverWhy: Discover Saved Reports in Workspace** lets you
select one discovered report or explicitly compare two distinct reports
of the same detected format. It does not infer ordering or comparability.

Interpret the results separately:

- Coverage counts use the native units (e.g. coverage.py lines, Go
  statements). If fewer units are measured, a higher percentage need
  not mean more code was covered. A single report has no baseline.
- No change in coverage does not prove the test run passed. In a local
  native example, both reports recorded 4/4 lines, but JUnit recorded
  one test regression. Another selected-subset run recorded 3/4 lines
  and one baseline-only test identity. An absent identity is not proof
  a test was removed, and even internally consistent XML does not
  establish complete expected test execution.
- This editor preview is advisory. A recorded failure or incomplete
  report is evidence to investigate, not a trusted deployment verdict.
  A separate policy/gate command can enforce its configured rules;
  inspect that command's documented result and actual exit code in the
  terminal. Do not translate this panel's successful diagnostic
  execution into an independent test or policy pass.
- A source file hint opens the current workspace file, not a verified
  historical revision. The preview does not prove that a current
  source line is measured or covered by a saved report.

## Review, inspect, and share deliberately

- **CoverWhy: Inspect a Reported Source File** is available through the
  command palette after loading compatible relative coverage/test/log
  location hints. Choose a workspace (if multiple), then a numbered
  location. The extension verifies an existing regular file inside that
  workspace and asks before opening it as text. The default picker uses
  numbered hints. In the expanded source preview an explicit opt-in
  private-path picker can reveal searchable relative paths for this
  selection only, followed by the same validation and confirmation.
  Private path text is not displayed in the general report panel or copied
  summary. Valid line/column hints can select a
  position; no source revision or identity is inferred. Absolute report
  paths, URLs, device/UNC paths, traversal, links and paths outside the
  selected root, hidden components, and non-source file suffixes (including ordinary secret/config files) are not navigable. If the recorded line no longer exists,
  the current file opens without selecting a guessed line.
- **CoverWhy: Preview and Copy Summary** displays the actual minimized
  text in a confirmation. It copies only after your explicit selection.
  Even aggregate metrics can be confidential. The extension never posts a
  comment, creates a check, contacts GitHub, or shares anything externally.
- **CoverWhy: Preview and Copy Markdown Summary** uses the same explicit
  preview-and-copy confirmation for a sectioned Markdown reviewer handoff.
  It formats the existing validated projection rather than the raw report;
  every projected metric, uncertainty, unavailable state and next check
  stays visible. Combined portfolio coverage endpoints and JUnit windows
  have separate headings; other project-level rows have a detail heading.
  The exact Markdown text is previewed before it is copied to the local
  clipboard, and nothing is posted or automatically saved or shared.
  Plain-text copy remains available.
- **CoverWhy: Clear Private Review**, cancelling a run, or closing the
  panel clears the current model. New runs/imports clear old evidence.
  Never interpret a rejected, cancelled or partial input as a clean result.

The read-only panel uses normal editor theme colors, headings, an evidence
table, explicit limits, and no executable content. It is not a test report
collector or dashboard with historical state. PR summary imported JSON is
recognized by its versioned producer schema and fixed vocabulary
(`src/pr-health-vocabulary.json` is the producer's reviewed vocabulary
snapshot from PR-health producer commit `709465666f0f6c4bdfce169198df2b9b367bcf7e`). It retains each row's status, provenance and uncertainty counts
along with bounded known reason hints and exact integer metrics; omitted
details are counted. Raw report labels/messages, path strings, revisions,
log text, source code and tokens are not copied.

## Trust and resource boundaries

This is ordinary local extension code, not a sandbox for untrusted
interpreters or source checkouts. You must trust the code in the selected
CoverWhy checkout and the interpreter, including future changes there.
A basic native-binary header check rejects script wrappers; it does not
prove executable identity or safety.
Other VS Code extensions or the OS may act on files that you choose to
open. This preview doesn't inspect those extensions or prevent OS-level
concurrent changes.

Restricted Mode, remote or virtual workspaces are not supported. No startup
execution, background watching, automatic workspace scanning, network calls,
telemetry, credential access, package extraction/installation, writes to
selected inputs, or automatic report collection. A selected local path on
an OS-mounted filesystem is still subject to the filesystem's behavior.

The launcher only runs fixed allowlisted source-module files with constructed argument
arrays, an explicitly chosen absolute interpreter, trusted checkout as
working directory, `shell:false`, Python isolated/no-site/no-bytecode mode,
and a small environment (no inherited PATH, PYTHONPATH or credential
variables; Windows system-root variables only as needed). It never executes
a script discovered in a project or takes shell arguments from report text.
The chosen files must be regular, explicit local files; unsupported path
aliases and links are rejected. Validation is repeated for navigation
after confirmation, but there is no claim of atomic protection against
adversarial concurrent filesystem changes.

Input files are capped at 16 MiB each before the backend's own limits.
Process output/imported JSON is capped at 2 MiB, stderr 64 KiB, run time
30s. Child cancellation/timeout/output excess stops the direct process and
discards partial output; the fixed trusted diagnostic modules do not
launch process trees. JSON parsing rejects malformed/duplicate object
keys, excessive depth/nodes/string lengths, and non-integer lexical
tokens in displayed count fields. A truncated, inconsistent or unsupported
result is unavailable rather than a success verdict. The webview uses a
default-deny CSP, HTML escaping, scripts disabled and no external or
local resource roots; no command URIs. Private location hints are retained
only in memory (max 60) and only opened after explicit choice. Saved JSON
origin and scope are not authenticated; the UI recognizes a narrow schema
subset rather than fully verifying producer semantics. The supported legacy
coverage result is unversioned; explicit incompatible schema markers or
file-row count sums greater than the corresponding report totals are rejected.
If an explicitly supplied JUnit schema-v1 comparison records inconsistent
declared suite totals, the local panel and preview identify that uncertainty
and show the corresponding baseline/candidate suite counts. Listed outcomes
do not prove the true skip or failure counts when totals disagree.
The JUnit comparison panel and copy preview also preserve the recorded
identity mode, matched identities and recovery counts. An older saved report
without a matched count says "Not recorded". The explicit candidate
`--suite-hostname-is-project` CLI option treats suite hostnames as stable
project labels by caller assertion, not verified project identity. If your
trusted local CLI supports that option and your producer writes stable project
labels to suite hostname, generate saved comparison JSON in your terminal
and use **CoverWhy: Review Existing Diagnostic JSON** to import it. Do not
enable this for machine hostnames which change between runs. The extension's
built-in comparison remains the ordinary default; actual project or test
names remain withheld.

## Verification

Zero runtime/npm dependencies. From this extension directory:

```sh
npm test
```

To also run actual backend entrypoints, set `COVERWHY_TEST_PYTHON` to a
trusted absolute Python executable **for the test command only**:

```sh
COVERWHY_TEST_PYTHON=/absolute/path/to/python node --test test/*.test.js
```

PowerShell equivalent:

```powershell
$env:COVERWHY_TEST_PYTHON = 'C:\Path\To\python.exe'
node --test test/*.test.js
Remove-Item Env:COVERWHY_TEST_PYTHON
```

The tests exercise real Node subprocesses, limits/timeouts/cancellation,
malformed JSON, path containment and Unicode/Windows lexical paths.
With `COVERWHY_TEST_PYTHON` set, one ordinary Node test checks all nine
fixed source-mode route commands on bundled or small generated fixtures.
Set `COVERWHY_TEST_CLI` to the absolute path of an already installed
`coverwhy` executable to exercise the four installed-CLI routes
(coverage single and comparison, JUnit single and comparison); this is
a separate test and not support for every source-mode route.
The project-identity import replay uses retained genuine Playwright XML:
set `COVERWHY_TEST_PYTHON` for the candidate source comparison; optionally
set `CW_EDITOR_PROJECT_IDENTITY_TEST_CLI` to a trusted installed candidate
`coverwhy-tests` executable that supports the explicit project-label mode.
Older published CLIs are not expected to support that new opt-in.
To replay the local PR-check import against genuine native results, run the
[local PR review example](../../examples/local-pr-review/README.md) in a
new directory with local pytest/coverage.py and set
`CW_EDITOR_LOCAL_PR_DEMO_DIR` to that output directory for the Node tests.
The portfolio projection tests optionally use `CW_EDITOR_PORTFOLIO_RECEIPT_DIR`:
place the controlled coverage endpoint results from the portfolio CLI
fixtures (`mixed.json`, `incomplete.json`, `overlap.json`), a retained
native Go cohort comparison (`native-coverage.json`), and retained
native JUnit project portfolio (`native-tests.json`) in that directory.
The tests pin the expected counts of these particular evidence fixtures.
The combined review projection optionally replays exact local review CLI
fixtures from `CW_EDITOR_COMPOSED_PORTFOLIO_DIR`: the controlled complete,
coverage-gap, endpoint-junit-gap, window-gap and label-mismatch outputs
from the portfolio review tests, plus the native Go endpoint and retained
pytest/Node window composition (`native-both.json`). These are saved
reports, not live provider data.
The optional endpoint and outcome projection replay uses
`CW_EDITOR_OUTCOME_ENDPOINT_DIR` with the local v2 endpoint review fixture
outputs (`observed.json`, `missing.json`, `not-collected.json`,
`empty.json`, `unattested.json`), and the standalone outcome-review
fixtures (`outcome-controlled.json`, `outcome-native.json`,
`outcome-gap.json`) generated from the actual source CLI. The expected
counts pin those specific normal evidence fixtures. Place actual composed
native-window outcome review v3 and v4 reports in the same directory
(`native-v3.json`, `native-v4.json`) to replay their distinct projections.
The Markdown handoff tests optionally replay retained composed native v4
and native-Go/JUnit endpoint-window reports (`native-v4.json` and
`native-both.json`) from `CW_EDITOR_MARKDOWN_NATIVE_DIR`; ordinary
coverage and confirmation-flow tests also run without that fixture directory.
The Node test suite uses explicit mocks for VS Code interactions;
a passing Node test is not itself an Extension Development Host test.
A separate local Linux adapter replay used real pytest and coverage.py
reports with space-containing paths in both source and installed CLI modes.
Actual Linux Extension Development Host launch was blocked by the
local display/runtime environment in the separate verification attempt.
Native Windows/macOS, actual editor UI, theme and accessibility
verification require independent exact-candidate platform receipts.
There is no universal platform certification.

Official API references consulted for the implementation:

- [VS Code Workspace Trust extension guide](https://code.visualstudio.com/api/extension-guides/workspace-trust)
- [VS Code API reference](https://code.visualstudio.com/api/references/vscode-api) (commands, dialogs, progress cancellation, workspace settings, text documents, clipboard)
- [VS Code Webview API](https://code.visualstudio.com/api/extension-guides/webview)
- [First Extension and Extension Development Host](https://code.visualstudio.com/api/get-started/your-first-extension)

The parent repository's MIT license applies. No Marketplace account,
VSIX, package publication or release is required for this isolated source
preview.

## Installed CLI Mode & Workspace Discovery (Local DX Preview)

In addition to a trusted source checkout, **CoverWhy: Choose Trusted Local Backend** supports **Installed CoverWhy CLI** mode (`mode: "cli"`):

- Select your already-installed `coverwhy` executable (`coverwhy.exe` on Windows, `coverwhy` on macOS/Linux). Nothing is downloaded or installed automatically.
- Only after you explicitly approve the selected executable, the extension detects the CLI version via `coverwhy --version`. Declining trust or a diagnostic does not start a version probe. It uses the sibling `coverwhy-tests` executable in the same directory for JUnit XML diagnosis and comparison (`coverwhy>=0.8.0` required for single-run `coverwhy-tests diagnose`).
- **CoverWhy: Discover Saved Reports in Workspace** performs an explicit, user-triggered bounded scan (skipping `.git`, `node_modules`, virtualenvs, symlinks, hidden files, and secret-like filenames) and lists discovered coverage/JUnit reports for single-file inspection or an explicit two-file same-format comparison. The user chooses baseline first and candidate second. It never guesses which two reports are comparable, never auto-pairs files, and never renders unproven missed/covered editor line decorations.

### Local Install & Uninstall (No Marketplace Required)

Cross-platform via Node.js (works on Windows without changing PowerShell ExecutionPolicy, and on macOS/Linux):

```sh
node scripts/install-local.js
node scripts/install-local.js --uninstall
```

Or via shell wrappers (`powershell -ExecutionPolicy Bypass -File .\scripts\install-local.ps1` / `sh ./scripts/install-local.sh`). Pass `--extensions-dir <path>` to test inside a temporary VS Code extensions folder.

### Offline Fallback

If you prefer not to run the VS Code extension (or are in Restricted Mode / remote SSH), run the same published CLI commands directly in any local terminal:

```sh
coverwhy base.out head.out --explain
coverwhy-tests diagnose results.xml
coverwhy-tests compare old.xml new.xml
```
