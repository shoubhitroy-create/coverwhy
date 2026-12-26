# CoverWhy Local Diagnostics for VS Code (source-only preview)

A simple editor-facing review of **explicitly selected saved evidence**.
Choose the question you want answered, pick reports, and read a short
local advisory panel. Existing test, coverage and CI tools still produce the
reports; CoverWhy does not run your tests, scanners, build or deployment.

This is an experimental development-host extension, not an installed
CoverWhy release, Marketplace listing, supported production extension or
native VS Code host-tested build. Nothing is automatically installed.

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

## Review your own saved reports

1. Choose **CoverWhy: Choose Trusted Local Backend**. Select the actual
   Python 3.9+ interpreter executable (on Windows, a real local
   `.exe`, not a `.cmd`/shell launcher), then the root of a trusted
   CoverWhy source checkout containing the diagnostic modules.
2. Verify the selected interpreter and checkout in the confirmation and
   approve only your trusted code. Both are stored together in the
   machine-local **user** setting, not in workspace config. The user
   setting survives until changed or removed; workspace/folder overrides
   are ignored. Selecting a backend alone does not execute it.
3. Choose **CoverWhy: Review Saved Reports**, then select the question and
   explicitly pick each input file in its baseline/current or single-log
   role. Review the execution confirmation and run. Cancel a running
   diagnostic from its progress notification if needed.

The curated routes invoke actual existing source modules; they do not
reimplement their analysis:

| Question | Selected saved evidence |
|---|---|
| Why did coverage change? | Two compatible Go, coverage.py JSON, LCOV or Cobertura reports |
| What changed in test outcomes? | Two supported JUnit XML reports |
| What changed in lint findings? | Two SARIF, Ruff or ESLint JSON reports |
| What signals appear in this CI log? | One saved UTF-8 CI job log |
| What signals changed between two logs? | Two saved CI job logs |
| Locate source diagnostics in a saved log | One log; explicit private path-hint mode |
| What changed in shipped package contents? | Two supported wheel or npm archives |

If a selected source module is missing (for example, in a production
release without the experimental module), the route is unavailable.
No downloads, auto-install, fallback generator, or invented data are used.
The existing diagnostic versions and supported dialects apply; formats
may be rejected. Only a bounded supported JSON projection is rendered.
For specialized diagnostics or raw detail, use the known source CLI
directly and inspect its documented limits.

## Review, inspect, and share deliberately

- **CoverWhy: Inspect a Reported Source File** is available through the
  command palette after loading compatible relative coverage/test/log
  location hints. Choose a workspace (if multiple), then a numbered
  location. The extension verifies an existing regular file inside that
  workspace and asks before opening it as text. Private path text appears
  in this *explicit confirmation only*; it isn't displayed in the general
  report panel or copied summary. Valid line/column hints can select a
  position; no source revision or identity is inferred. Absolute report
  paths, URLs, device/UNC paths, traversal, links and paths outside the
  selected root, hidden components, and non-source file suffixes (including ordinary secret/config files) are not navigable. If the recorded line no longer exists,
  the current file opens without selecting a guessed line.
- **CoverWhy: Preview and Copy Summary** displays the actual minimized
  text in a confirmation. It copies only after your explicit selection.
  Even aggregate metrics can be confidential. The extension never posts a
  comment, creates a check, contacts GitHub, or shares anything externally.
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
execution, background watching, workspace scanning, network calls,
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
malformed JSON, path containment, Unicode/Windows lexical paths and
seven actual Python route entrypoints on bundled or small generated
synthetic fixtures. VS Code interactions use explicit mocks. No native
VS Code executable/Extension Development Host or Windows desktop was
available in the verification environment; real editor UI, screen-reader,
theme, Windows filesystem/process and native host behavior remain to be
reviewed. There is no native-host or universal platform certification.

Official API references consulted for the implementation:

- [VS Code Workspace Trust extension guide](https://code.visualstudio.com/api/extension-guides/workspace-trust)
- [VS Code API reference](https://code.visualstudio.com/api/references/vscode-api) (commands, dialogs, progress cancellation, workspace settings, text documents, clipboard)
- [VS Code Webview API](https://code.visualstudio.com/api/extension-guides/webview)
- [First Extension and Extension Development Host](https://code.visualstudio.com/api/get-started/your-first-extension)

The parent repository's MIT license applies. No Marketplace account,
VSIX, package publication or release is required for this isolated source
preview.
