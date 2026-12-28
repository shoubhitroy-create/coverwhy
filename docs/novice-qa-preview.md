# Start here: five useful QA diagnostics in the local preview

You do **not** need to learn the entire CoverWhy catalog. Start with the report you already have and the question you're trying to answer. These commands describe a separately reviewed **local experimental preview**, not a published release, production feature count, or independent user adoption claim. All outputs are advisory. No accounts or uploads are needed for these local examples.

## Step 1: understand a first result

From a trusted source checkout, run:

```text
python -m coverwhy_platform demo
```

If you already have the separately supplied reviewed local preview wheel installed in an isolated environment, the same command works there; `coverwhy-platform demo` is equivalent. This runs the bundled reviewed demonstration with fresh local temporary storage. No project commands or external services run. The first Go example shows a percentage rising from **40% to 80% while covered statements stay at 8**, because measured statements fall from 20 to 10. That is a reason to investigate scope, not proof of improved testing.

Already have your own saved report? Choose the ordinary route instead of constructing a more specialized receipt:

```text
python -m coverwhy_platform doctor --file current-coverage.json
python -m coverwhy_platform coverage baseline.out candidate.out --explain
python -m coverwhy_platform tests compare baseline.xml candidate.xml
```

Replace the example filenames with the explicit files you actually saved. Coverage accepts supported Go, coverage.py JSON, LCOV and Cobertura reports; the native JUnit compare route accepts supported JUnit XML. `doctor` with one report cannot infer historical change. Keep your existing CI checks unchanged while investigating.

## Step 2: choose one of five practical tasks

The commands in this table refer to **reviewed source-checkout fixtures** in `examples/`. The separate local wheel contains the bundled demo and a curated subset of example data, including the acceptance criterion receipt and static PNG pair; not every source fixture is installed. For an installed-only trial, use your own explicitly selected ordinary local files or the separately supplied reviewed example files. Do not try to guess a package's hidden asset directory or use symlinked/hardlinked/private files. The shared reader deliberately refuses unsuitable evidence paths.

| My question | Try this on the reviewed source example | What the example says |
|---|---|---|
| Did some tests disappear even though the total is unchanged? | `python -m coverwhy_platform test-ops collection-diff examples/test-operations/collection-diff.json` | Both inventories list two tests. Only one identity appears in both, one is only in baseline, and one only in candidate. This is not a net decrease. |
| Did a test command exit 0 despite a reported failure? | `python -m coverwhy_platform test-ops runner-exit-contract examples/test-operations/runner-exit-contract.json` | The selected process exit is 0 and the selected outcome evidence includes one failure; the explicitly declared exit policy conflicts. |
| Did a passing retry hide an earlier observed failed attempt? | `python -m coverwhy_platform test-ops retry-recovered examples/test-operations/retry-recovered.json` | One complete attempt sequence first failed and ultimately passed. That's an observed recovery, not a general flaky-test proof. |
| Did two saved screenshots really differ? | `python -m coverwhy_platform test-quality screenshot-diff examples/test-quality-later/pixels-base.png examples/test-quality-later/pixels-changed.png --same-scope` | Two of 48 decoded pixel samples differ at equal dimensions. Exact static RGB/RGBA PNG samples, not perceptual, compositing, color-management or APNG animation comparison. |
| What kind of memory error is in this existing sanitizer report? | `python -m coverwhy_platform test-quality invalid-memory-access-evidence examples/test-quality-later/asan-native-redacted.txt --complete` | The actual controlled, redacted GCC ASan report contains a heap-use-after-free category, read size four, matching summary and free/allocation sections. A detector observation, not independent proof of fault location or cause. |

If you already have a race detector capture, try the related TSan route with your saved report: `python -m coverwhy_platform test-quality data-race-evidence report.txt`. The controlled native TSan source example is `examples/test-quality-later/tsan-native-redacted.txt`. A report with no recognized race/sanitizer record stays `needs_evidence`; it does not certify a clean run.

### What do I need to provide for my own project?

- **Test-operation receipts are normalized JSON**, not raw JUnit/coverage outputs and not automatic test runners. Use the exact schemas in [the test-operation examples](../examples/test-operations/README.md). The collection inventory is explicit stable test IDs from each selected completed collection (use matching selection/configuration). Exit-policy receipt needs the actual recorded runner exit code, selected complete outcome counts and your explicit exit contract. Retry receipt needs each observed attempt/terminal outcome. A caller may build a receipt from their own saved evidence; don't mark completeness true or invent IDs/attempts they didn't observe.
- **Static PNG:** select two exact local supported recordings using matching viewport, browser/config and intended state. `--same-scope` is your attestation, not something the tool checks from the pixels. If you aren't sure, omit it: pixel-comparison metrics are withheld. Dimensions must match, and animated PNGs are explicitly rejected. The supplied tiny images are synthetic pixel test samples, not real browser screenshots.
- **Sanitizer:** feed a saved supported native ASan/TSan text capture from an existing trusted test run; the tool does not execute a compiler/project, collect logs, inspect memory or reproduce the defect. `--complete` attests selected report capture, not that the entire run was complete. The fixtures are controlled GCC output, redacted; Go race/LeakSanitizer examples elsewhere are syntax-shaped only, not verified native producers here.
- **Privacy:** raw property names, test identities, addresses and source text are omitted from these previews by default. Anonymous slot numbers point back to the supplied report; open your own report locally for details. Review aggregate counts and opt-in identifiers before sharing.

## Step 3: read the advisory status before acting

- `review_observed` or `review_observations`: there is something in the selected evidence worth reviewing. It is not automatically a defect or unsafe release decision.
- `observations_only`: supported selected observations were produced. Zero findings is not a passing test, complete verification or approval.
- `needs_evidence` / `inconclusive`: missing, unsupported, mismatched or unverified scope prevents the requested interpretation. Supply the right input type or confirm genuinely comparable evidence; don't simply add attestation flags to get a result.
- Exit `2`: malformed, unsupported, or unavailable selected evidence. Check route `--help`, the input file shape and that it is an ordinary local file. Raw JUnit XML belongs to `tests compare`, not a normalized test-ops command. Exit `0` means an advisory was successfully emitted, not a CI-gate pass. Use `--json` only when you want the full structured details.

The most useful next action is one actual local comparison on your own project, rather than browsing hundreds of selectors. Native Windows/macOS, hosted integration, producer availability and real developer trials remain separate verification requirements.
