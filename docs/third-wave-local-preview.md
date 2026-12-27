# Additional native reports and easier first use

This extends the separate [second-wave local preview](second-wave-local-preview.md).
It is an isolated candidate, not an assertion of published production support.
The existing public pins, coverage/JUnit/baseline strict gates, browser and
publisher remain unchanged. There are **27 additional executable selectors**
in this candidate (five supply, four interoperability, six artifact quality,
seven source/compiler, three runtime-event, two Python QA). Four new family
routes and two expanded existing families provide these selectors. Cumulative
late-preview implementation inventory is 588 active selectors, not 588
distinct developer problems. The guide and clearer text do not add any
diagnostic selector. No inferred user adoption or native-platform guarantee.

Start with the [problem-first beginner walkthrough](beginner-first-five-minutes.md).
For a much shorter curated orientation, try
`coverwhy-platform guide list` or
`coverwhy-platform guide show test-quality screenshot-diff --sample-paths`.
See [what evidence to prepare](first-use-route-guide.md),
[testing walkthrough](novice-qa-preview.md), [runtime first trials](runtime-first-trial.md),
and the [API/data capture cookbook](../examples/native-interop-cookbook/README.md).
The guide does not run producers or analyzers. Explicit opt-in sample
paths are local and private; sample availability is checked against reviewed
bytes. Source examples outside the exact installed asset list need a trusted
source checkout, not a guessed install path. Do not disable protected reads.

| Family and example | Explicit contract |
|---|---|
| native-supply: `python -m coverwhy_platform native-supply pkg-config examples/supply-evidence-next/pkg-config-before.json examples/supply-evidence-next/pkg-config-after.json --same-scope` | Saved normal/static flags and declaration evidence, not linker execution or actual resolution. Readable text is only a renderer; existing JSON is preserved. |
| native-interop: `python -m coverwhy_platform native-interop openapi-auth examples/native-interop-next/api-policy-before.json examples/native-interop-next/api-policy-after.json --same-scope --json` | Literal inline model auth-policy observations, no live access or auth guarantee. |
| artifact-quality: `python -m coverwhy_platform artifact-quality pcm-signal-evidence examples/artifact-quality/signal-rails.wav --json` | Supported exact PCM digital observations, not perceived sound quality or clipping diagnosis. |
| native-source: `python -m coverwhy_platform native-source effective-macro-drift examples/native-source-later/macros-before.txt examples/native-source-later/macros-after.txt --scope-attested` | Saved compiler macro declaration drift, no expansion or compiler invocation. |
| native-runtime-events: `python -m coverwhy_platform native-runtime-events native-inotify-event-stream examples/native-runtime-events/inotify-le.bin --byte-order little --complete-stream` | Selected binary event receipt, overflow remains inconclusive. No live monitoring or inferred complete state. |
| python-qa: `python -m coverwhy_platform python-qa emitted-warning-drift examples/python-qa-evidence/warnings-before-native-receipts.json examples/python-qa-evidence/warnings-after-native-receipts.json --same-scope --json` | Exact normalized warning observations from two caller-prepared captures; no imports, test execution or causal proof. |

For exact supported domains and provenance, read [supply](../examples/supply-evidence-next/README.md),
[native data/API](../examples/native-interop-next/README.md),
[artifact QA](../examples/artifact-quality/README.md),
[source/compiler](native-source-later-preview.md),
[runtime events](native-runtime-events-preview.md) and
[Python QA](../examples/python-qa-evidence/README.md).
Lane documents describe their original isolated source-only status; this
separate local integration registers the reviewed subset and selected static
nonexecuting fixture bytes only. Producer/capture scripts, source examples,
unselected archives and other report fixtures remain source-only.

All new reports are advisory, no automatic gate/repair/approval or producer
execution. Existing anchored selected-file, private output and bounded parser
policy stays in effect. Native producer validation refers only to actual
controlled saved inputs for explicitly stated shapes; some are synthetic,
and no native Windows, macOS, browser or VS Code host pass of this exact
combined candidate is established here. No new editor/workbench/PR adapter is
implied for these schemas. Review derived metrics before sharing.
