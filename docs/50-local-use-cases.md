# CoverWhy experimental local product workflows: 50 additional use cases

This isolated product preview connects five practical interfaces and twelve
additional specialist diagnostics to the previously developed saved-report
engines. The list counts **distinct developer questions/workflows**, not
file formats, flags, presentation choices, package registration, test
counts, or repetitions of the earlier [technical diagnostics](diagnostic-use-cases.md)
and [runtime/deployment diagnostics](runtime-deployment-preview.md).

Start with [the local platform guide](product-platform-preview.md).
Run `python -m coverwhy_platform catalog` in the trusted checkout (or
`coverwhy-platform catalog` from a separately built local preview wheel).
Each command below has route-specific help and explicit bounded input
contracts. Some cases require a caller-prepared normalized interchange;
the preview does not imply automatic collection or a native exporter for
every tool.

## First-run and day-to-day interfaces (1–11)

| # | Developer question | Evidence or limit |
|---|---|---|
| 1 | What can I learn from my first saved report? | Doctor shows current coverage/test facts, not invented history. |
| 2 | Can I safely replay a reviewed report comparison? | Doctor checks explicit scope and both reviewed report fingerprints before replay. |
| 3 | What recorded signals help me triage this saved CI failure? | CI doctor groups and prioritizes observed log signals; job result stays unknown without evidence. |
| 4 | Which saved job/step/log evidence is linked, and what is missing? | Explicit metadata mapping, missing-log evidence, no inferred success. |
| 5 | What changed between these two deliberately paired CI receipts? | CI doctor respects caller-paired context, with uncertainty where evidence is missing. |
| 6 | Which selected PR comparison findings and missing reports need review? | PR health combines explicit supported evidence and missing/invalid/unknown rows, not a quality score. |
| 7 | Can I inspect supported local evidence without installing a CLI? | Static workbench accepts selected bounded files, no backend or network. |
| 8 | Can I compare two compatible CI summaries interactively? | Workbench requires deliberate pairing and scope confirmation. |
| 9 | Can I review a minimized summary before sharing it? | Browser and editor preview before copying/downloading; grouped as one workflow. |
| 10 | Can I use the backend from an editor on selected reports? | Source-only VS Code preview invokes a trusted explicitly chosen Python backend with fixed arguments. |
| 11 | Can I navigate to a deliberate local source location? | Editor validates a path in the selected workspace, requires confirmation, rejects unsafe targets. |

Native browser and native VS Code development-host behavior remain separate
verification requirements. The local workbench model and mocked editor host
tests, including actual backend process calls, are not native UI certification.

## Saved command, environment and chronological evidence (12–18)

| # | Developer question | Evidence or limit |
|---|---|---|
| 12 | Which matching execution cases changed termination despite unchanged success totals? | Saved command-behavior example shows one zero-to-nonzero and one reverse transition. |
| 13 | Did captured stdout/stderr behavior change despite similar size or line counts? | Exact bounded observations and warning-prefix changes; no raw output or assumed complete partial stream. |
| 14 | Which explicitly expected command behaviors changed? | Contract satisfaction transitions on captured receipts; never executes a command. |
| 15 | Did recorded interpreter, tool, configuration or provenance evidence drift? | Environment compares curated runtime facts and declared metadata, not a full machine scan. |
| 16 | Do saved runtime/tool facts meet my explicit compatibility requirements? | Defined version subset and category comparisons; missing evidence stays inconclusive, no dependency resolver. |
| 17 | Where were the observed departures and returns in a comparable saved evidence series? | Timeline reports observed windows, preserves gaps, does not infer exact onset or Git history. |
| 18 | Is a caller-marked earlier reference eligible for comparison? | Timeline checks required evidence before selecting a marked reference; not independent known-good certification. |

Commands: [command-behavior](command-behavior-changes.md),
[environment](environment-changes.md), [timeline](evidence-timeline.md).
Use explicit saved receipts; the environment snapshot is an optional curated
current-interpreter descriptor, not a general machine inspection.

## Response and documentation evidence (19–26)

| # | Developer question | Evidence or limit |
|---|---|---|
| 19 | Does a saved response conform to its explicit structural/literal contract? | Selected observed bodies and status; not a live server or general JSON Schema validator. |
| 20 | Which exact response violations changed rather than merely their total? | Paired saved examples show different observed violation identities at comparable locations. |
| 21 | Do the same saved examples satisfy a changed contract? | Observed example-specific compatibility only, not a deployed client guarantee. |
| 22 | Which comparable saved link checks turned from reachable to broken? | Saved status transitions; rate limit/timeouts unknown, disappearing link not proven fixed. |
| 23 | Which recorded redirect, anchor or local-file facts changed? | Compare details where supplied; missing detail remains unknown. |
| 24 | Do documented command/option/example declarations still appear in implementation evidence? | Explicit saved inventories from controlled toy examples, not runtime command inspection. |
| 25 | Which declared documentation version/pin records disagree or disappeared? | Literal named declaration comparison, no inferred semantic version. |
| 26 | Which declared snippets have matching current validation evidence? | Fingerprint-linked results uncover stale, missing, failing or skipped observations; never executes snippets. |

Commands: [response-contract](response-contract-preview.md),
[documentation](documentation-evidence-preview.md). Controlled response and
declaration generators demonstrate the input contract; HTTP and snippet
status examples include synthetic records.

## Build and source architecture evidence (27–34)

| # | Developer question | Evidence or limit |
|---|---|---|
| 27 | Which saved build output records are new or repeated? | Explicit same-lineage Ninja log suffix and compatible recorded command-hash evidence; no cache-hit inference. |
| 28 | Which recorded output intervals changed or overlap? | Latest output timing with explicit invocation context; not necessarily complete build duration. |
| 29 | Which declared build dependency edges, missing-input records or cyclic groups changed? | Explicit saved graph, not runtime file existence. |
| 30 | How did observed cache event outcomes and their denominator change? | Explicit saved hits/misses, partial or differently scoped observations withheld. |
| 31 | Which declared source modules and dependency relationships changed? | Saved logical graph with additions/removals and degree observations. |
| 32 | Which source-module cycles appeared or changed membership? | Exact cyclic components, not proof of runtime import failure. |
| 33 | Which explicit source-layer boundary rules have new or continuing violations? | Exact rule/edge exemptions; unknown relationships remain unreviewed. |
| 34 | Which modules are reachable from this recorded dependency root, or depend on it? | Direct/transitive reach over declared paths, not proof of full real source impact. |

Commands: [build-evidence](build-rebuild-evidence.md),
[architecture](architecture-changes.md). Ninja history/cache/graph examples
are minimized synthetic records; the controlled architecture fixture uses
native Python AST observations, not a general source scanner.

## Evaluation, change context and recorded application errors (35–43)

| # | Developer question | Evidence or limit |
|---|---|---|
| 35 | Which paired sample scores/grades regressed despite an unchanged overall mean? | Six synthetic eval samples show three regressions and three improvements; no model runs. |
| 36 | Which stable evaluation cohort declined while the global paired mean held? | Exact same-member observed cohort; no statistical significance or fairness claim. |
| 37 | Which paired recorded token, cost and latency observations changed? | Comparable declared accounting/settings only; no pricing lookup, unit guessing or provider call. |
| 38 | Does an explicitly bound finding overlap recorded patch changes? | Actual native Git fixture, synthetic normalized finding records; line/file/outside/unknown are classification outcomes of the same workflow. |
| 39 | Which explicitly bound findings from distinct domains share a same-side file/module? | Exact canonical mapping, no guessed joining of local aliases or statistical/causal claim. |
| 40 | Which recorded error families changed despite the same total number of events? | Synthetic sanitized releases with exact fingerprint observations; not proof of fixed/new bugs. |
| 41 | Which recorded severity, handling or environment cohorts changed? | Explicit cohort observations; not independently confirmed process crashes. |
| 42 | Which recorded frame/context associations changed within a matched error family? | Explicit token membership, not raw stacks, execution order or causality. |
| 43 | Did affected-session/user fractions change when their recorded denominators changed? | Affected sessions 5/100→5/50; separate user fraction and required population definition, no event-to-user inference. |

Commands: [eval](eval-changes.md), [context](context-changes.md),
[crash](crash-changes-preview.md). Error-event fixtures use a controlled
caught-exception producer and deliberately synthetic metadata; native
production crash capture and SDK interoperability are not claimed.

## Release compatibility and pipeline lineage (44–50)

| # | Developer question | Evidence or limit |
|---|---|---|
| 44 | Which expected native platform, architecture or required checks are unverified? | Explicit candidate/check matrix; provider labels and cancelled jobs are not native passes. |
| 45 | Does recorded native evidence match this candidate and its expected artifact? | Commit/tree/receipt identity, distinct packaging/install digest, prior identical-tree evidence distinguished from fresh execution. |
| 46 | Which native compatibility results changed versus merely became unverified? | Synthetic before/after distinguishes pass-to-failure, failure-to-pass, and prior pass with new evidence gap. |
| 47 | Which declared pipeline stages, required outputs or known required partition observations are missing? | Missing report/unknown status versus observed failure or absent known partition; never guesses zero. |
| 48 | Do explicit whole same-run producer and consumer artifact metadata contradict? | Compare exact known digest/schema/count/partition facts; subset/prior/external references not verified as the same data. |
| 49 | Which saved pipeline metadata or declared contract changed across comparable runs? | Controlled CSV fixture changes whole input while filtered output stays equal; this observation is not proof of stale data or bad caching. |
| 50 | Which downstream declared stages might need review for a selected artifact? | Explicit artifact-rooted graph, direct/transitive paths and uncertainty; not proof of actual data propagation. |

Commands: [compatibility](release-compatibility-matrix.md),
[lineage](lineage-changes.md). Platform matrix examples are synthetic, not
a native macOS/Windows verification result. The lineage examples involve
a controlled synthetic local CSV transformation; the runtime analyzer
never reads or transforms those artifacts.

## Evidence and safe use

The twelve new routes have focused regression tests and reviewed static
examples. The integrated launcher replays the actual source analyzers and
tests the same bundled evidence from a clean local install. Keep prior and
candidate inputs explicitly compatible and review uncertain or partial
observations. All twelve diagnostics are advisory and have no default
failure gate. Legacy explicitly selected coverage and test-health gates
retain their prior meaning. Nothing in this list constitutes independent
adoption, production deployment safety, root-cause proof, verified live
service behavior, or publication of a new distribution.

Each input contract has its own privacy and resource limits. Default
outputs minimize private names and payloads where documented, but counts,
numeric evidence, labels and even anonymized structure can still be
sensitive. Review before sharing. The tool never runs discovered commands,
projects, test suites, model requests or deployments to obtain these inputs;
prepare the explicit evidence using your own trusted capture process.
