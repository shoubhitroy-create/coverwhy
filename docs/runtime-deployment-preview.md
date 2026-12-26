# Experimental saved-runtime and deployment diagnostics

This independent **source-checkout preview** extends the question "what
changed, and what evidence should I review?" to already-saved runtime,
distribution, database, HTTP, web-quality, data and explicit configuration
contract and localization resource reports. It is not an installed
CoverWhy command, a v0.9 release, or a new capability of the current production
CLI. No changes to the released coverage/test analyzer or its packaging are
needed to try these examples.

Run the bundled offline walkthrough (Python 3.9 or newer):

```sh
python -m coverwhy_expansion_preview demo
python -m coverwhy_expansion_preview --help
python -m coverwhy_expansion_preview package --help
```

The demo invokes the real preview analyzer entrypoints on the included
fixtures. It does not merely print expected canned results. There are no
network calls, package installations, database connections, profiler or
browser invocations, or artifact extraction. It intentionally operates on
these stored examples, not the user's repository or deployment.

## Workflows

| Workflow | First command | Evidence and limits |
|---|---|---|
| Package | `python -m coverwhy_expansion_preview package compare examples/package-artifacts/base.whl examples/package-artifacts/candidate.whl` | [Distribution artifact guide](package-artifacts.md). Saved wheel and npm tar package content, declaration and inventory changes only. |
| Profile | `python -m coverwhy_expansion_preview profile examples/profile-changes/base.folded examples/profile-changes/candidate.folded --metric samples` | [Profile guide](profile-changes.md). Exact weighted stacks, self/inclusive and share, no measured wall time or leak claim. |
| Telemetry | `python -m coverwhy_expansion_preview telemetry metrics examples/telemetry/base.prom examples/telemetry/candidate.prom` | [Telemetry guide](runtime-telemetry-preview.md). Typed metrics and OTLP trace observations; no live monitoring or request matching across runs. |
| Database | `python -m coverwhy_expansion_preview database schema examples/database-changes/schema-base.json examples/database-changes/schema-candidate.json --same-scope` | [Database guide](database-changes.md). Saved schema and query-plan records, not database connections, SQL execution or guaranteed compatibility. |
| HTTP | `python -m coverwhy_expansion_preview http examples/http-changes/synthetic-before.har examples/http-changes/synthetic-after.har` | [Network capture guide](http-network-regressions.md). Saved HAR requests, status, transfer and measured phase evidence; never replayed. |
| Web | `python -m coverwhy_expansion_preview web axe examples/web-quality/axe-native-before.json examples/web-quality/axe-native-after.json` | [Web quality guide](web-quality-regressions.md). Saved accessibility and Lighthouse lab observations, not browser crawling or assurance of conformance. |
| Configuration | `python -m coverwhy_expansion_preview config check examples/config-contract/contract-before.json examples/config-contract/template.env.example` | [Configuration contract guide](config-contract-preview.md). Maintainer-supplied declarations versus curated example, never an active secret-bearing environment. |
| Data | `python -m coverwhy_expansion_preview data examples/data-changes/before.csv examples/data-changes/after.csv --schema examples/data-changes/schema.json` | [Data quality guide](data-quality-regressions.md). Saved CSV quality and keyed/descriptive numeric summaries, no raw cell values or inferred population claims. |
| Localization | `python -m coverwhy_expansion_preview i18n check examples/i18n/en-after.json --source-label en --scope ui --target fr examples/i18n/fr-after.json` | [Localization guide](i18n-changes.md). Explicit locale completeness and supported simple placeholder contracts, not translation quality or CLDR rules. |

Every workflow also supports its own source module entrypoint; the router
does not change the underlying flags, report schema or exit status. Select
`--json` on an analyzer for structured output. Read its guide before
comparing real data. Keep the explicit input files local and load only the
selected files; never upload potentially sensitive originals to a public
service just to compare them.

## Distinct questions this preview answers

These are separately useful developer decisions, not a count of file-format
adapters, output types, CLI flags or edge-case protections. Several belong
to the same workflow family. An initial independent evidence audit counted
23 overlapping-within-family but distinct developer outcomes, not an
arbitrary five per module. Five further distinct questions came from the
independent CSV and configuration-contract modules, and two from the
localization workflow. The total is 30 distinct developer tasks across
nine workflow families. Plural contracts, fallback-reference equality,
additional input shapes and report formats support these workflows and
are not counted again.

| # | Developer question | Workflow / supporting evidence |
|---:|---|---|
| 1 | What regular files or file payloads actually changed in the shipped package? | Package: precise archive inventory and per-file byte identity. |
| 2 | Is a differently encoded rebuild still shipping identical inspected file contents? | Package: container representation versus regular-member equality. |
| 3 | Which recorded consumer compatibility declarations changed? | Package: wheel and npm metadata comparison; no resolver compatibility claim. |
| 4 | Is required packaging metadata or a literal declared target missing? | Package: checklist and observed targets; no interpreter/module resolution. |
| 5 | Does the actual distribution match its recorded or separately trusted file inventory? | Package: wheel RECORD and explicit expected SHA-256 inventory. |
| 6 | Are potentially sensitive-type filenames present in the published distribution? | Package: conservative filename review; no individual suspect payload hash/secret scan. |
| 7 | Did a gauge/counter change, and is a counter rate comparison supported? | Telemetry: exact reported increment with elapsed/epoch/scope assertions; ambiguous resets remain unknown. |
| 8 | Do histogram buckets support a different observed percentile interval? | Telemetry: cumulative bucket evidence, bounds rather than fabricated exact p95. |
| 9 | Did observed operation status or span durations change? | Telemetry: exact operation cohorts, explicit ERROR/OK/UNSET and durations. |
| 10 | Are parent/root relationships or trace timestamps internally anomalous? | Telemetry: graph relationships and observed overlaps, no critical-path claim. |
| 11 | Which profile frame or exact stack became a larger part of recorded CPU/sample weight? | Profile: self/inclusive and normalized share, recursion counted once, exact stack movement. |
| 12 | Did recorded allocation traffic or retained evidence change, and where? | Profile: caller-declared allocation/retained units kept separate; no leak diagnosis. |
| 13 | Did the recorded query execution plan strategy change? | Database: reported scan/index/join/tree evidence. |
| 14 | Did the saved query's reported phases or block I/O observations change? | Database: root/paired-node metrics and distinct units; no sum of overlapping node values. |
| 15 | Are estimated rows and recorded actual/loop-related cardinalities diverging? | Database: approximate producer-reported work and estimate ratios. |
| 16 | Did the observed database column/index/constraint declarations change? | Database: explicit schema inventory compatibility candidates, not proven production behavior. |
| 17 | Did an endpoint become an HTTP error even when net errors stayed fixed? | HTTP: exact matching with duplicates/query variants left ambiguous. |
| 18 | Which recorded request or phase timings changed? | HTTP: elapsed per-request evidence, overlapping requests not added to page-load time. |
| 19 | Did recorded response/body/header/transfer or cache evidence change? | HTTP: each metric kept separate, missing measurements remain unknown. |
| 20 | Were additional recorded requests or origins observed outside explicit origin scope? | HTTP: anonymous exact origins, not inferred ownership or actual traffic not captured. |
| 21 | Did accessibility violations newly appear or persist in a saved browser audit? | Web: exact recorded accessibility findings, dirty baseline distinguished. |
| 22 | Did available Lighthouse laboratory measurements move under comparable declared conditions? | Web: metric changes with environment limits, not field performance. |
| 23 | Did the saved audit outcomes, scoring availability or recorded audit scope change? | Web: audit evidence and context rather than comparing missing/changed scoring as exact performance. |
| 24 | Which saved dataset columns are missing or violate declared completeness, syntax or range constraints? | Data: explicit column schema, missing counts/fractions and type/range evidence. |
| 25 | Which unique composite-key records appeared, disappeared or changed, and which identities are ambiguous? | Data: exact decoded key matching, duplicate/missing/invalid groups excluded from guessed reconciliation. |
| 26 | Did opted-in numeric distributions shift among the observed parseable values? | Data: exact numeric statistics and bin counts, missing/invalid values stated. No population inference. |
| 27 | Does a saved configuration example differ from its explicit required/alias/default/type/value contract? | Configuration: curated template or inventory versus declared contract, sensitive values withheld. |
| 28 | What declared configuration contract changed between revisions, and was a specific change annotated for review? | Configuration: exact declared key evolution; annotation never suppresses a finding. |
| 29 | Which expected localization resources are missing, empty, structurally incompatible or newly unfilled, including declared plural expectations? | Localization: exact source/target scope and completeness; newly added source scope differs from lost existing content. |
| 30 | Did a supported placeholder contract become incompatible with its source string? | Localization: explicit simple named multiplicity or printf positions/types; unsupported interpolation remains inconclusive. |

## Test evidence versus producer evidence

The stored wheel and npm artifacts came from real local packaging tools
using synthetic packages; no lifecycle scripts were executed by the
analyzer. The independent wheel member digest check verifies all seven
candidate members against the supplied expected inventory, not package
authorship. The SQLite input consists of actual PRAGMA rows from synthetic
in-memory schemas; the paired PostgreSQL plan wrappers are synthetic.

Folded profile samples are synthetic. The separate optional controlled
producer in `examples/profile-changes` measures thread CPU time and actual
selected `tracemalloc` live allocation traces into new local JSON files.
That is not native pprof/perf/py-spy trace import. Typed metrics, OTLP trace
envelopes and HAR fixtures are crafted schema-shaped examples; they do not
establish compatibility with every exporter, SDK, browser or real website.
Browser quality examples include actual axe-core 4.13.0 observations
from selected rules on synthetic DOM-only jsdom 26.1.0 pages (not rendered
browser layout), an attributed official older Lighthouse saved-report
projection, and deliberately synthetic modern Lighthouse lab evidence. No
current native browser/Lighthouse run or field metrics are claimed.
Data examples are synthetic files generated with Python's CSV writer.
Configuration examples are synthetic explicit contracts/inventories and a
curated example template. The comparator does not discover application
configuration, read environment variables, evaluate shell expressions,
or determine that a literal example must equal its declared default.
Do not pass an active secret-bearing configuration file.
Localization examples are synthetic nested string resources with illustrative
user-declared plural expectations: no native vendor translation export or
linguistic adequacy validation. Caller-supplied scope and locale labels are
included in localization output; choose non-sensitive labels. Exact reference
text equality is not proof of fallback or untranslated text.

For real use, matching names and equal declared source versions cannot
establish equivalent workload, platform, instrument settings, capture
scope, measurement completeness or real causation. Scope attestation is
an explicit user assertion, not independent validation. These tools
report observations, advisory review candidates and uncertainty. A valid
report can request review or remain inconclusive while exiting successfully;
it is not a release gate or approval.

Original private identifiers and raw strings are minimized by default
according to each workflow's guide. Numeric values, structure, counts,
version evidence, status, explicit caller-supplied labels and any identifier
opt-in may still be sensitive. Review all reports before sharing. This preview neither uploads
nor accesses any external service.
