# Local diagnostics workbench (experimental source preview)

Open [the workbench](product-diagnostics-workbench.html) in a modern local
browser, with the bundled `product-workbench/` assets beside it. No
install, account, token, CDN, internet connection, or local server is needed
for the intended file-based workflow. The product has no network requests,
storage, tracking, or automatic writes. It is a source preview, not a
released or hosted service.

The workbench lets a developer:

1. Drop or select a supported saved diagnostic, open a plain-language
   observation and inspect its structured details without reading raw
   producer output.
2. Compare two complete single CI marker summaries produced with the
   same catalog, **only after explicitly asserting comparable job, step,
   capture scope and verbosity**. The browser cannot verify this assertion.
   Incompatible, already-comparative or uninspected evidence is not compared.
3. Do a limited no-install plain CI log quick scan, then use the full
   offline CLI when more evidence is needed.
4. Inspect saved PR-health evidence by recorded family, metric counts,
   review/change/uncertainty reason codes and recorded provenance, without
   treating it as a merge decision or combining incompatible quantities.
5. Prepare a local, bounded private summary, review exactly what it contains,
   and explicitly download or manually copy it. No automatic publishing.

Configuration contract results, CI reports and PR-health summaries are
different supported interpretations of existing structured data, not new
parsers for every source format. Synthetic presets let a first-time user try
the flow without supplying private reports.

## Exact accepted structured formats

Input is valid UTF-8 JSON, at most 512 KiB per file, with strict recognized
schema/field shapes, bounded structure, unique object keys, exact integer JSON numeric fields and consistent
supported counts. Schema acceptance is **not authentication or proof of
accuracy**. The current workbench accepts:

- `python -m coverwhy_logs diagnose FILE --json` or
  `python -m coverwhy_logs compare BASE HEAD --json`: CI log schema v1,
  recognized marker categories, counts, bounded line pointers, and recorded
  timing observations. Timings are producer totals or elapsed log groups,
  not active work or complete job duration. Raw log lines are never shown.
- `python -m triage_output support`: minimized CI support report schema v1,
  which contains fixed marker signatures and counts, no timings or
  line references. Feed it the saved CI log report on standard input.
- `python -m coverwhy_config_contract check CONTRACT EXAMPLE --json` and
  `evolve BASE CANDIDATE --json`: configuration contract report v1. All
  matched, missing, unknown and declared difference observations refer to
  explicit caller-supplied contracts, not actual code defaults or runtime
  behavior. No key names or values are shown.
- `python -m coverwhy_pr_health ... --json`: exact supported PR-health v1
  report structure and frozen family/metric/reason vocabulary. Repeated
  reports from the same family stay distinct numbered slots. Unknown
  producer fields or reason codes are rejected instead of reflected.
  Scope/provenance remain caller/producer claims, not verified truth.
  Reviews and uncertainties can coexist. This is not a gate, score,
  permission to merge, or causal analysis.

For example, generate report files locally from the source checkout:

```sh
python -m coverwhy_logs diagnose saved.log --json > saved-diagnostic.json
python -m coverwhy_logs compare baseline.log candidate.log --json > compared-diagnostic.json
python -m coverwhy_config_contract check contract.json template.env.example --json > config-diagnostic.json
```

Choose **Primary report** to open one file. The optional secondary slot
lets you inspect another independently. Two validated *single* CI reports
from the same full catalog (including separately minimized support
reports), or two narrow quick-scan reports from the same subset, can be
compared with scope attestation and no skipped/uninspected lines. All
matching-line differences remain observations only. The browser does not
match arbitrary slots or merge aggregate reports.

Unknown JSON, native coverage JSON, Go coverprofiles, LCOV, JUnit and other
raw XML are not interpreted here. Use the [existing offline coverage and
test report page](index.html) for **its** supported formats/limits. It is a
separate same-origin/local page, not embedded or reimplemented. Other
CoverWhy experimental CLI report formats are not automatically accepted.

## Limited raw CI-log quick scan

Explicitly enable the plain-text option before selecting a file. The quick
scan is intentionally restricted to five marker families derived from the
same source classifier catalog: Python missing module, pip no matching
distribution, npm DNS and timeout codes, and nonzero process exit markers.
It handles supported standalone printable ASCII lines (LF/CRLF, tab
normalization) and retains only fixed marker categories, counts and bounded
line numbers. It does not parse arbitrary prefixes, timestamps, runner
annotations, terminal control sequences, private-key blocks, wrapper logs,
timing, source traces or the remaining classifier families. Non-ASCII,
oversized, decorated or structurally unsupported logs are sent to the CLI,
never silently truncated. No recognized marker is not evidence of success.

The checked-in catalog is generated from exact fixed source rules; tests
compare its supported plain-text subset to real `coverwhy_logs` CLI output
using synthetic logs. The entire log engine is not a JavaScript port and
the subset is not a claim of full classifier parity.

## Privacy and bounds

The browser never renders raw input strings, filenames, paths, log
excerpts, arbitrary JSON labels, config names/values or exception reasons.
It creates DOM text nodes from fixed catalog labels and bounded numeric or
status data. Inputs are kept only long enough to produce projected
observations; changing/clearing a file drops the current projection and
invalidates any prepared export. A new async selection cannot replace a
later one. There is no persistent storage. Use only user-approved saved
files; a browser file chooser is the local selection mechanism.

The preview is a bounded plain-text export of the selected observation,
omitting raw line pointers and detailed timing values. It is not a proof of
anonymity: numeric evidence, problem categories and fixed reason codes can
still reveal internal activity. Read the preview before sharing. The
download button appears only after preview and initiates a local text-file
download on explicit user action. No external share, post, upload, or
automatic file write happens.

Bounds: 512 KiB input per report, 32 JSON depth, 80,000 JSON value nodes,
bounded strings/numeric evidence and format-specific row limits. Narrow
text scan uses the source 100,000 physical-line and 4,096-character
recognition limits. Oversized/invalid inputs are refused rather than
silently cut. The preview has a 64,000-character detail budget with omitted
count. The existing full offline CLI supports different limits.

## Validation and current limitations

The checked-in deterministic sample generators derive source marker rules
and PR-health vocabulary from their exact producers (PR-health vocabulary
at verified source commit `709465666f0f6c4bdfce169198df2b9b367bcf7e`). The standalone model
test exercises actual Python CLI output through Node, including supported
metric/count parity, duplicate-field and hostile-data rejection, privacy,
scope abstention, and incompatible-identity abstention. Static UI checks
cover explicit input labels, unique IDs, local asset references, restrictive
content policy and primary text contrast. The browser harness exercises
real drag/drop and file inputs, stale reads, mobile width, keyboard
navigation, preview/download, and blocked external requests when an
existing Playwright-compatible Chromium or Firefox is available:

```sh
python -m unittest test_product_workbench
python tests/browser_product_workbench.py --browser chromium
python tests/browser_product_workbench.py --browser firefox
```

No browser binaries are downloaded by these tests. Native Chromium, Firefox,
WebKit, screen-reader behavior and real visitor comprehension were not
verified in the source environment for this candidate: the Chromium launcher
has no underlying binary and no cached Playwright browser exists. The
native harness is supplied for a verified browser environment. A static
contrast/label audit and Node execution are not a substitute for that real
browser and assistive-technology validation.
