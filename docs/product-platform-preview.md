# Start here: CoverWhy local product preview

This is an **integrated experimental source and local-install preview**, not a
published version, a merged release, or a deployment permission. The existing
coverage, JUnit and baseline commands retain their previous behavior. Use a
trusted checkout or a locally built reviewed wheel. Do not run a Python module
from an unfamiliar repository that can shadow installed module names.

## One command

From the checkout:

```sh
python -m coverwhy_platform demo
python -m coverwhy_platform catalog
python -m coverwhy_platform catalog --json
python -m coverwhy_platform WORKFLOW --help
```

The demo opens reviewed static example reports, invokes the actual analyzers,
and shows why a coverage percentage can rise despite unchanged covered
statements, how to locate two compatible report files, and how to review
runtime and distribution evidence. The doctor, CI doctor and PR health
examples show current facts, an inconclusive job outcome and explicitly
missing required evidence without approving a merge. It runs no project tests, executable
artifact, build script, website request, database connection or deployment.

The installed preview uses `coverwhy-platform` in place of
`python -m coverwhy_platform`. The catalog is a fixed, versioned description
of available workflows, not a scan of a user's computer.

| Workflow | Example | Scope |
|---|---|---|
| coverage | `coverwhy-platform coverage old.out new.out --explain` | Existing coverage diagnostic and existing selected gates. |
| tests | `coverwhy-platform tests diagnose result.xml` | New test-failure advisory modes plus unchanged strict two-file gate. |
| workspace | `coverwhy-platform workspace scan LOCAL_DIRECTORY` | Selected local report discovery. [Discovery contract](workspace-contract.md). |
| doctor | `coverwhy-platform doctor LOCAL_DIRECTORY` | [First-run guide](doctor.md), current facts or reviewed exact-byte pair confirmation. |
| ci | `coverwhy-platform ci saved.log` | [CI doctor](ci-doctor.md), saved logs/explicit job evidence and suggested next checks. |
| pr-health | `coverwhy-platform pr-health --expect tests --report tests comparison.json` | [PR health](pr-health.md), selected explicit saved comparisons and expected-but-missing evidence. |
| logs | `coverwhy-platform logs diagnose ci.log` | [Saved CI log evidence](ci-preview.md), not live CI diagnosis. |
| diagnostics | `coverwhy-platform diagnostics report-demo` | [Saved technical diagnostics](diagnostic-use-cases.md), explicit selected files. |
| runtime | `coverwhy-platform runtime demo` | [Saved runtime/data/deployment workflows](runtime-deployment-preview.md). |
| workbench | `coverwhy-platform workbench` | [Local HTML workbench](product-workbench-guide.md). Open the reported local file yourself; no browser/server started. |
| editor | `coverwhy-platform editor` | [Source-only VS Code preview](../editor/coverwhy-vscode/README.md). Trusted source checkout required, no auto-install or Marketplace release. |
| baseline | `coverwhy-platform baseline verify --help` | Existing local baseline checks; network-fetch operation deliberately excluded from platform launcher. The original `coverwhy-baseline` remains unchanged. |

Pass existing route-specific flags unchanged. The launcher dispatches only
explicit reviewed Python modules; it never evaluates a shell command or
executes a suggested workspace pairing. A saved inventory/digest is not
proof of report provenance or comparable run scope. Confirm revisions,
workload, instrumentation, filters, shards and run completeness before a
comparison. Some old commands can write an explicitly requested local
manifest or HTML output; their existing controls remain intact.

Successful advisory output is not a passing test or a safe deployment.
Legacy coverage and strict test-health gates keep their exact prior exit
codes; each specialized route documents its own decision semantics.

## The five integrated practical interfaces

These are workflow-level improvements over the separate saved-report
engines, not an assertion that each supported format adds a new algorithm:

- **Doctor:** first-run report guidance grounded in current observations;
  reviewed exact-pair replay only after explicit comparable scope and
  fingerprint revalidation.
- **CI doctor:** one saved-log explanation; explicit log/step/job evidence
  correlation and missing evidence; comparison of two caller-paired saved
  CI runs with context limitations.
- **PR health:** organize selected specialist reports and explicit missing,
  invalid or uncertain evidence together without inventing a quality score.
- **Workbench:** local, bounded saved-report inspection, compatible CI
  summary comparison and explicit minimized preview before copying or
  downloading. The narrow raw-log quick scan is intentionally not the
  full CLI.
- **Editor preview:** view supported saved evidence in a VS Code
  development host, choose a trusted local backend for explicitly selected
  comparisons, navigate only reviewed local source hints, and preview
  summaries before copying. It remains source-only; the Python wheel does
  not install an extension.

The entrypoint and exact bundled resources make these workflows usable
together; the launcher does not redefine the older report engines.
Node model/backend tests, controlled producer fixtures and mocked editor
host tests are useful local checks, not native browser or VS Code release
verification.

## Optional local installation

The isolated preview keeps the existing release-candidate metadata
(`0.8.0rc1`) and the three existing console scripts. A fourth entrypoint,
`coverwhy-platform`, exposes integrated workflows. No external runtime
dependencies are added. It explicitly includes the reviewed workspace
package, reviewed flat modules and an exact set of static example files.
Example Python/shell/runner source files are deliberately not included as
wheel data; reproduction scripts remain in the source checkout. The exact
reviewed standalone browser workbench HTML/JS/CSS and existing offline
coverage/test page are bundled as static local assets. The source-only
VS Code extension remains outside the Python wheel; its native development
host has not yet been verified.

With reviewed local copies of build tools already installed, use a new
output directory and a fresh virtual environment:

```sh
python -m build --no-isolation --outdir preview-dist
python -m twine check --strict preview-dist/*
python tests/verify_platform_wheel.py preview-dist/coverwhy-0.8.0rc1-py3-none-any.whl
# In a separate trusted virtual environment, without repository source on PYTHONPATH:
python -m pip install --no-deps --no-index path/to/preview-dist/coverwhy-0.8.0rc1-py3-none-any.whl
coverwhy-platform demo
```

These commands are for a local preview only. Do not upload this wheel/sdist
as a release. The exact package verifier checks reviewed source bytes,
module/asset inventory, original license text, entrypoints, Python
compatibility, dependency-free metadata and every wheel RECORD digest.
The existing public PyPI package is not changed by this work.

## Privacy and offline boundary

Use explicit saved files where possible and dedicated report directories
for workspace discovery. Each tool documents its own limits and output
privacy; original coverage/test commands can display local paths and
test identities, and some test diagnostics can display sanitized messages.
New diagnostics minimize raw identifiers by default; metrics, counts,
relative paths, run labels and even anonymized shape remain sensitive.
Do not share active secret-containing config, raw HAR/log/report payloads,
private repository paths or unreviewed exports. Opt-in identifier views
are local evidence, not anonymization.

The launcher provides no automatic networking, live troubleshooting,
package installation, report-generation commands, editor process,
database query, or project code execution. The existing explicit
`coverwhy-baseline fetch-artifact` command remains an independently chosen
operation and is not routed through this offline preview.

## Exact-source and release-readiness checks

1. Run `python -m unittest -q` against the complete integrated source tree.
   Keep the old strict test/coverage semantics, expected failures and
   intentional platform-specific skips visible.
2. Run `python -m unittest -q test_platform_entrypoint test_workspace_formats
   test_workspace_kits test_v080_cli test_coverwhy_ci_preview
   test_coverwhy_product_preview test_coverwhy_expansion_preview`
   for combined entrypoint and parser-boundary tests (use test module
   names present in the checkout). The workspace private strict JUnit
   byte reader is tested against the integrated test engine, including
   malformed totals, no reopen, and actual isolated child parsing.
3. Run the preview package verifier on a clean wheel and install it in
   a fresh environment outside the checkout. Test the three original
   scripts and the installed platform launcher: legacy JSON/exit-code
   parity, strict JUnit and advisory diagnosis, packaged demo resources,
   workspace pair/scan and saved log comparison. Check pure-wheel
   metadata with no runtime dependencies. Rebuild from the sdist.
4. Before claiming native support, run the complete current test suite and
   packaging matrix on Linux, Windows, Intel macOS and Apple silicon,
   including Python 3.9 through current supported interpreters. In
   particular verify Windows path aliases/reparse handling, encoding,
   ZIP bytes, coarse CPU timer fixtures, closed output pipes, and
   real installed parser isolation; verify macOS linked-temp handling and
   native launcher behavior using a regular local runner directory.
   A missing/cancelled runner is not a code pass.
5. Run the existing browser parity/first-use checks and the workbench
   model tests (`python -m unittest -q test_product_workbench`). If the
   actual reviewed browser executable is installed, run
   `python tests/browser_product_workbench.py --browser chromium` or the
   documented available browser; a missing executable is not a passed
   browser check. For the editor source suite, from
   `editor/coverwhy-vscode` set COVERWHY_TEST_PYTHON to the actual trusted
   local interpreter and run `node --test test/*.test.js`; then verify the
   native editor development host manually. Source-only, mocked host and
   saved-fixture tests are not native editor/browser/exporter/Apple silicon
   or independent real-user adoption evidence.

The integration preserves original source branches and their tests. It
is a review candidate, not an authorization to merge or publish.
