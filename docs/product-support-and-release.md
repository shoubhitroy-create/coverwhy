# Support boundaries and release verification

**v0.8.0 is the published historical reference for the examples in this guide.** The current source checkout contains a next-major candidate with additional reviewed package commands; neither these notes nor candidate verification establish publication of a new version. Check the official release and package registry before describing it as published. Specialist workflows remain experimental. Do not infer that all features are available from GitHub Marketplace, VS Code Marketplace or the live page.

| Surface | Intended support | Evidence and limits |
|---|---|---|
| Previous v0.7.2 (historical) | Existing saved Go, coverage.py executable lines, LCOV, Cobertura, strict two-report JUnit and explicit baseline operations | Use the [published v0.7.2 tag](https://github.com/shoubhitroy-create/coverwhy/tree/v0.7.2), existing [format contract](formats.md) and [test-health guide](test-health.md). Preserve old command options, JSON and exit codes. |
| Published v0.8.0 core | Single-report test diagnosis, advisory compare/history/combined coverage/test review, additional offline test browser view | [Migration and test-report guide](migration-v0.8.0.md) / [producer limitations](test-reports.md). These modes are not replacements for the existing strict gate. See [PyPI v0.8.0](https://pypi.org/project/coverwhy/0.8.0/) and [the release tag](https://github.com/shoubhitroy-create/coverwhy/releases/tag/v0.8.0). |
| Next-major package candidate | Local coverage policy/migration, history, GCOV and CI, portfolio coverage/trend/test/timing/review/preparation, grouped JaCoCo, and local PR preview/summary | The declared console scripts and reviewed package manifest define the package boundary. They remain candidate capabilities until publication is independently verified. Separate native units, withheld incomplete observations and caller-declared identity limits apply. No hosted PR result, production authentication, independent user adoption or Codecov parity is inferred. |
| Integrated local product preview | One explicit `coverwhy-platform` launcher; workspace discovery, first-run doctor, saved CI diagnosis, selected PR evidence | [Start here](product-platform-preview.md). Workflows use selected saved evidence, no automatic external collection, user-code execution or merge approval. |
| Additional diagnostics preview | Earlier [technical](diagnostic-use-cases.md) and [runtime/deployment](runtime-deployment-preview.md) families plus [50 additional use cases](50-local-use-cases.md) | Interpret observations only, including explicitly marked unknown or partial evidence. Many specialist workflows require caller-prepared normalized saved data. Supported examples are not proof of arbitrary native producer interoperability. |
| Local UI preview | Bundled static workbench for explicitly supported schemas; source-only VS Code development host | [Workbench](product-workbench-guide.md) / [editor](../editor/coverwhy-vscode/README.md). Not all specialist CLI reports are UI adapters. Native browser, accessibility and actual VS Code host checks remain their own verification steps. |

## Historical native platform evidence for v0.8.0

The exact release revision has native hosted Linux, Windows and Apple Silicon macOS verification. Intel macOS has a manual report only; this does not establish the hosted native Intel matrix. Do not treat provider labels or queued jobs as completed tests. These historical results do not transfer to the expanded candidate; its exact native matrix must be reviewed separately.

## Layered local architecture

The existing coverage and strict JUnit engines keep their numerical and
gate contracts. The new launcher uses a fixed module allowlist rather than
dynamic plugins or a shell. Specialist modules each define a bounded
saved-input schema and versioned observations. Existing workspace
safe-open, log and JSON parsing boundaries are reused where appropriate.
PR-health, workbench and editor accept only deliberately supported report
contracts; a canonical binding is required before correlating locations
from different reports. An advisory report does not authorize a merge or
a deployment.

Default output minimizes private names as each input/output contract
specifies; counts, numeric evidence and scope metadata may still be
sensitive. Keep report collection external and explicit. The launcher
does not route the existing network baseline-fetch command. The local
environment route can optionally snapshot a narrowly allowlisted current
interpreter descriptor; it does not enumerate environment variables or
general machine data. The package-manager hardlink exception is confined
to digest-verified bundled workspace demo files copied into fresh local
regular files, not arbitrary caller inputs.

Maintainers should retain explicit schemas and current entrypoint
behavior. Extract shared input, output and privacy helpers through
small parity-tested changes as needed rather than replacing working
engines with a broad redesign.

## Verification and release sequence

The separate [non-publishing release preflight](release-preflight.md) verifies
exact candidate identity, the native matrix and local distribution artifacts.
It does not change the production publishing workflow or authorize a release.

1. Freeze the intended Git commit and tree; review the exact source,
   scope and limitations. Keep the production Action/PyPI pins and live
   release references unchanged while preview verification is ongoing.
   Resolve actual test failures without weakening test assertions, and
   record documented expected failures or genuinely unavailable host
   evidence separately.
2. Check the exact candidate's full and focused source tests,
   producer compatibility, syntax, static checks and local evidence
   examples. Verify hosted Linux 3.9–3.14 source tests and native
   Windows 3.12/3.13, Intel macOS 3.12/3.13 and Apple-silicon macOS
   3.12 cells. Record actual tested commit and runtime architecture;
   provider labels, queued or cancelled jobs alone are not evidence.
   These are planned acceptance checks, not an assertion that every
   platform or Python/OS combination passed.
3. Build a wheel and sdist from that exact reviewed tree; run
   `twine check --strict` and the exact
   `tests/verify_platform_wheel.py` inventory/RECORD verifier. Test the
   reviewed artifacts from new clean environments outside the source
   tree. Verify all reviewed console entrypoints, existing gate exit codes, new
   specialist route outputs, local examples, trusted-demo hardlink
   installation, static workbench assets and source-only editor
   boundary. Native macOS packaging/install checks are separate from
   native source tests. See [the exact local install procedure](product-platform-preview.md).
4. Keep the broad preview explicitly experimental until its producer,
   native-host and accessibility evidence warrants a stronger support
   promise. Have a human maintainer review the release and approve the
   actual scope and known limitations. Passing synthetic examples,
   internal regression suites and local builds does not establish
   independent user adoption.
5. Only after release approval, choose an unused version and stage the
   corresponding exact version/tag, metadata and release notes (for
   example an unused prerelease if the current version is already
   published). Retest the exact versioned source and artifact plan.
   Use the existing authorized publication process; verify the official
   package index, published tag/release and actual artifact digests
   before changing production pins or advertising it as published.

No wheel, tag or package release is created by this documentation.
Do not upload an experimental development artifact under a previously
published version. If a released version later proves defective, keep
historical tags immutable, explain the affected scope, use the official
index's yanking process when appropriate, and publish a separately
reviewed uniquely versioned correction with a verified safe previous-pin
recommendation. Do not silently replace a released artifact or recommend
known-vulnerable historical operations as a rollback.
