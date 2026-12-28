# First-run doctor (source preview)

**Find out what can be learned from your saved test reports before selecting a diagnostic.** From a trusted CoverWhy source checkout (not an untrusted project or its Python import path), give the doctor a local project/report directory or one saved report:

```sh
python -B -m coverwhy_doctor examples/workspace-kits/go/head
```

The included producer kit reports `3 of 3 measured statements covered`. It has no baseline assertion and this is not a pass/fail result. With a directory containing several usable reports, the doctor does not guess the report or which run is newer. Use `--local-view` to see relative paths, then `--only RELATIVE_PATH` to narrow the search, or select an explicit file with `--file FILE`.

```sh
python -B -m coverwhy_doctor examples/workspace-kits/python/head --local-view
python -B -m coverwhy_doctor examples/workspace-kits/python/head --only reports/junit.xml
python -B -m coverwhy_doctor --file examples/workspace-kits/jest/head/coverage/lcov.info
```

The current-report read validates report content, not just the filename. It shows measured and covered counts (lines or statements), the number of reported files, or the count of listed passed/failing/errored/skipped/unknown JUnit test records. A successful parse is **not** evidence that all tests or CI shards ran. No historical change is asserted. A coverage count from a known incomplete report is explicitly partial; a JUnit report with zero records or inconsistent declared totals is also partial. Malformed or unknown files remain unusable, rather than receiving a fabricated diagnostic.

## If no report is available

A NuGet package manifest or .NET project is not a saved test or coverage
report. If explicitly selected with a conventional filename and matching
syntax, the doctor explains that the input remains unsupported, points to
native package inspection, and suggests saved Cobertura or compatible JUnit
results for test analysis. It does not parse NuGet package data or execute
the suggested native tools.

The doctor uses [workspace discovery](workspace-discovery.md) rather than another scanner. It reports observed omission reasons and partial scans. When no usable report is found, fixed producer-format suggestions and the existing static preflight hints explain what to export. Preflight may inspect the known CI config names and exact conventional project configuration names at the chosen root (using the existing allowlist), not arbitrary source or configuration. `--config SOME_KNOWN_CONFIG` explicitly selects a known file instead. These hints do not establish a command ran or a report was retained. **Nothing executes a project script, expands its configuration, invokes a test/build tool, makes a network request, or downloads data.** Generate reports with your own trusted test invocation, outside the doctor. Save the resulting files separately for the baseline and current run.

## Compare after reviewing exact evidence

First, ask for a structural pair plan with the existing workspace planner:

```sh
python -B -m coverwhy_doctor --pair examples/workspace-kits/python/base examples/workspace-kits/python/head --local-view --json
```

The Python kit has two different exact pairs: coverage.py JSON and JUnit XML. Each has an integer `id`, relative paths, full SHA-256 fingerprints and a `selectable` boolean. None of them has been compared yet. Different directories, ambiguous names, duplicate bytes, partial scans, identical files, or inconsistent supplied inventories may block pair selection. Optional `--base-manifest` and `--head-manifest` use the existing workspace inventory/provenance checks; no extra manifest reader is implemented here.

Review the chosen pair, check that both reports come from the intended revisions and comparable completed runs: same scope, test selection, runner/tools, source roots, coverage settings, and complete CI shards. Then explicitly confirm and insert **the two actual full lowercase hashes from that plan**, in baseline/current order:

```sh
python -B -m coverwhy_doctor --pair BASE_DIR HEAD_DIR --select ID --confirm-scope --verify BASE_SHA256 HEAD_SHA256
```

This repeats discovery, rechecks the selected pair and reads the original files through the workspace's safe-open interface. The hashes must still match both the live scan and those you reviewed. It then passes the exact captured bytes to trusted local report engines, not to a command returned by the planner. No discovered `argv`, command string, report path, test identity, repository code or shell instruction is executed. Newer/different files require a new reviewed plan. The exact-content check is not a signature, a proof of origin, or an assurance of atomic directory snapshots.

If a report moved or discovery was ambiguous, select the two known files explicitly, not a guessed pairing:

```sh
python -B -m coverwhy_doctor --compare BASE_FILE HEAD_FILE --local-view --json
python -B -m coverwhy_doctor --compare BASE_FILE HEAD_FILE --confirm-scope --verify BASE_SHA256 HEAD_SHA256
```

The first explicit comparison command validates each file independently and prints their current observations. It does not compare them until the separate scope/fingerprint confirmation. Matching bytes alone do not establish distinct runs. A confirmed comparison exposes the core coverage diagnosis and counts or exact JUnit transition counts; it does not set a coverage/test outcome gate. In the real Go kit the exact counts are `[2, 3] -> [3, 3]` (covered/measured statements), and in the Python coverage pair `[3, 4] -> [4, 4]` (covered/measured lines). JUnit comparisons count matching identities, recorded outcomes, skipped/new/missing cases and report uncertainty, without interpreting missing cases as deleted tests. These are existing analysis engines, not new causal claims.

## Private, bounded output and stable schema

`--json` emits a single object with schema `coverwhy-doctor-v1`, `mode`, `status`, `headline`, `advisory_only: true`, `scope_confirmed_by_user`, summary `metrics`, `review_reasons`, `next_steps`, and `limitations`. Current evidence adds `signature`; a verified comparison adds `signatures` and `exact_bytes_revalidated`. Plans add `pairs`, `scan_partial`, and omission/selection counts. Workspace observations add `reports` and `recognized_reports`. Static producer suggestions are `producer_hints`. Do not branch on prose. Statuses:

| Status | Meaning |
|---|---|
| `current` | Valid single-report facts, no comparison. |
| `selection-required` | Several/ambiguous reports, or no exact pair selectable. |
| `missing` | No usable discovered reports or explicit file empty/missing. |
| `comparison-ready` | Readable structural candidate(s); still not a comparison. |
| `compared` | Two exact verified-byte snapshots compared after explicit user scope assertion. |
| `partial` | Scan/parser limit or known incomplete report. Facts may be only about readable records. |
| `blocked` | Unsafe/unavailable paths, partial/contradictory pair plan or incomplete explicit selection. |
| `changed` | Reviewed bytes or signature no longer agree. |
| `unusable` | Unsupported, invalid or incomplete report with no safe comparable interpretation. |
| `incompatible` | Different format, measurement unit or Go profile mode. |
| `identical` | Same bytes; no distinct run established. |

Exit 0 means an advisory result was produced; **never** use it as test, coverage, deployment, or merge success. Exit 2 means unavailable, invalid, incompatible, partial, or changed input/plan, including missing explicit files (a successful empty workspace search exits 0). Argument errors use generic argparse output. Unknown schema versions must be rejected by downstream consumers. A report marked `compared` still has uncertainty, and is not a merge-safety decision.

Default JSON/text contains no report payloads, member/source paths, test identities, commands or credential values. `--local-view` includes selected local path names and full file hashes for inspection/replay; treat it as private and do not post it automatically. Even default aggregate metrics may reveal project facts; review them before sharing. Text display limits report/pair rows to eight and gives omitted-row counts; JSON retains the bounded discovered list. Default inputs have the existing workspace scan limits (8 MiB/report, 64 candidates, 10,000 entries, depth 8, 15 s per scan), at most 32 MiB per report by explicit option. Preflight and parser calls have separate bounded budgets. A trusted isolated interpreter handles the exact bytes (`shell=False`, untrusted input paths never on its command line or import path), with the existing discovery-style 384 MiB Linux memory ceiling and wall timeout. The OS may still block on I/O. Windows and macOS have no equivalent hard process-memory ceiling here. Do not point at hostile mounted filesystems or permit concurrent external edits; workspace's regular-file, link/reparse, private-path and held-directory checks mitigate, but cannot rule out all races. See [workspace limits](workspace-discovery.md).

Only saved Go coverprofiles, coverage.py JSON, LCOV, Cobertura and JUnit XML are autodetected here. Other specialized saved-evidence workflows have separate explicit interfaces; their formats are not guessed. No report is extracted, rewritten, stored, uploaded or published. The doctor relies on the workspace adapter's bounded parser semantics and the strict core comparison engines. A relaxed bounded read of recognizable partial Cobertura/LCOV or JUnit XML is allowed only for single-report facts, never comparisons. This is a source-preview interface, not an installed/published product promise or a new test runner.
