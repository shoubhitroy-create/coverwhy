# Later native and saved-evidence preview

This extends the separate [first-wave local preview](first-wave-local-preview.md).
It leaves all existing coverage/JUnit/baseline commands, gates, public pins,
version metadata, live browser and production publish workflow unchanged.
These independently reviewed modules were developed as source-only experiments;
the six family routes below now also have curated assets and install tests in
this isolated combined candidate **only**, not in the public distribution.

The new families comprise 51 executable diagnostic selectors (9 + 10 + 10 +
6 + 6 + 10). These are implementation units, not 51 verified independent
user problems and not new native OS integrations. Prior first-wave arithmetic
is unchanged. Broader developer-decision grouping and overlapping questions
remain separate from command counts.

| Family | Source command example | Contract |
|---|---|---|
| native-supply | `python -m coverwhy_platform native-supply elf-dynamic examples/supply-evidence-next/elf-before.txt examples/supply-evidence-next/elf-after.txt --same-scope --json` | Recorded ELF dynamic entries; no runtime loader resolution or trust claim |
| test-quality | `python -m coverwhy_platform test-quality screenshot-diff examples/test-quality-later/pixels-base.png examples/test-quality-later/pixels-changed.png --same-scope --json` | Exact raw sample comparison of supported static PNG only, not APNG/browser rendering |
| native-runtime | `python -m coverwhy_platform native-runtime signal-delivery-evidence examples/native-runtime/status.txt` | Saved supported proc/SQLite/strace witness subset; no live process inspection |
| native-runtime-contracts | `python -m coverwhy_platform native-runtime-contracts native-sqlite-structural-integrity examples/native-runtime-contracts/sqlite-integrity.json --method integrity_check --complete-result` | Recorded verifier result, no live DB or trust verification |
| native-interop | `python -m coverwhy_platform native-interop openapi-ids examples/native-interop/openapi-before.json examples/native-interop/openapi-after.json --same-scope --json` | Literal inline OpenAPI operation ID observations, no generated client execution |
| repository-review | `python -m coverwhy_platform repository-review range-series-review examples/repo-review-later/range-series.txt --scope-attested` | Supported saved Git series relation, no command execution or semantic patch equality |

Each family help describes exact routes and required explicit arguments. See
the individual original source-lane docs for precise evidence scope:
[native supply](../examples/supply-evidence-next/README.md),
[test quality](../examples/test-quality-later/README.md),
[native runtime](native-runtime-witness-preview.md),
[runtime contracts](native-runtime-contracts-preview.md),
[native interoperability](../examples/native-interop/README.md),
[repository review](repo-review-later-preview.md). Statements there about their
original source-only status describe the isolated origins; this integration
does not alter their analyzer scope or claim production support.

Curated nonsecret fixture bytes are the only new packaged examples.
All other examples, producer scripts, Python and C source samples and binary
archive fixtures are retained for source checkout tests and deliberate
review, not broadly installed as runtime assets. The same protected anchored
explicit-file reader and fixed stdout/argument boundary are used. No analyzer
runs a native producer, walks another repo, deploys, consumes user credentials,
extracts external archive members to a filesystem or opens a path declared by
a report. Reports are advisory; counts and disclosed optional numeric facts may
be sensitive. No new default gate or implied browser/editor/PR-health adapter.

Native producer verification refers only to controlled local exact shapes
observed in the underlying lane evidence. Some parser examples are synthetic;
native strace was unavailable, so strace syntax fixtures are not verified
against actual execution. Native Windows, macOS, browser and VS Code host
checks of this combined candidate remain separate acceptance gates.
