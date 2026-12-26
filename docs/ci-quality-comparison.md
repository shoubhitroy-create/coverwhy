# What changed in my lint and code-quality results?

A lint count can stay the same even when a previous issue disappears and another
one appears. This source-checkout feature compares two already saved lint reports
without running the linter again. It works on three supported JSON formats:

- **Ruff native JSON:** file, rule, location, message identity and provided severity.
  Older output without severity is labeled unspecified, not error.
- **ESLint native JSON:** reported file inventory (including clean file entries),
  numeric error/warning levels, rules, locations, message identity.
- **SARIF 2.1.0:** a single run, one driver and single primary physical source
  location per result. Driver rule IDs/indexes, artifact indexes, explicit/default
  severity and line/column regions are recognized. Relative URIs and URI base IDs
  remain lexical identifiers; CoverWhy does not resolve them.

## Try it

From this source checkout, use two UTF-8 reports exported by the same tool,
version, rule set, configuration and scope. For example:

    python -m coverwhy_quality before.json after.json

Formats are auto-detected; use --format ruff, --format eslint or
--format sarif to be explicit. An empty native JSON array cannot identify
its producer; give the format explicitly if either such input is empty.
One input can be - for piped JSON. --base-format and --candidate-format
can identify each input separately; a known producer mismatch does not imply
a regression, so the tool withholds identity comparisons and comparable trends.

Use --json for retained change details and counts. Path and rule text are
withheld by default; you see report-pair-local aliases instead. For private
local triage, --show-paths --show-rules includes the exact untrusted reported
identifiers. A reported file can be a URI, a path from another machine, or
arbitrary report text. The tool never opens it. Neither view copies diagnostic
message bodies or source excerpts. Review all exported reports before sharing.

## Understand the result

same_at_location and changed_at_location refer to one unambiguous pair with
identical reported path, rule and start line/column. Changes include severity,
range and exact message equality; they do not assert the underlying bug stayed
the same. only_in_base and only_in_candidate are observations of the two
inventories, not proof that an issue was fixed or introduced. Multiple findings
at the same exact location, unlocated findings, or unmatched locations for the
same file/rule become **ambiguous groups**. A moved line could be a new issue,
a refactored issue, or both. No fuzzy match is silently treated as fact.

The comparison includes severity totals and file/rule trend rows. JSON evidence
contains finding ordinals and reported positions. ESLint can expose a different
reported file list, but Ruff and SARIF inventories do not establish complete
scanned-file scope. These reports cannot prove that two complete analysis runs
used equivalent settings. Different explicit producer identity/version or
SARIF column-unit mismatch withholds identity matching. Distinct SARIF URI base
definitions and differing ESLint file inventories make budget status inconclusive.

An optional, **advisory only** budget checks the number of only_in_candidate
findings when the user explicitly attests equivalent complete runs:

    python -m coverwhy_quality before.json after.json --format ruff --confirm-comparable --max-new 0

The budget is inconclusive if the attestation is absent, known scope mismatch
or reported run failure/suppression exists, or finding identity is ambiguous.
Severity changes remain visible but are not counted as only-in-candidate findings.
The command returns 0 after a successful analysis, even if the advisory budget
is exceeded. Invalid, unsupported or unreadable input returns 2. Do not wire
this advisory command directly into an automated merge gate.

## Intentional limits

- Explicit local regular files only (or redirected stdin). No repository scans,
  URLs as input files, external SARIF property resources, archives, links,
  network requests, tool execution, or automatic file edits.
- UTF-8 JSON only, 16 MiB per input, 64 levels of nesting, 50,000 findings or
  inventory records, bounded coordinates and fields. Duplicate JSON members
  and invalid/contradictory consumed schema fields are rejected. Detail and
  trend rows each retain at most 1,000 entries, eight finding references per
  group; omissions are counted while aggregate counts remain exact.
- Strict supported subset, not a full SARIF schema validator. Multi-run reports,
  extension rules, external properties, baseline-state annotations, suppressed
  SARIF results, non-fail result kinds, multiple primary locations and
  offset-based regions are explicitly unsupported. SARIF fixes, related
  locations and other metadata are not evaluated. ESLint separate suppressed
  messages are not counted and preclude a budget. Ruff notebook cells are
  unsupported because rows can identify different cells in the same file.
- No source hashing, semantic matching, Git path normalization or line
  mapping, no inference of true new/fixed defects, and no replacement for
  your linter or quality gate.

## Verification of this candidate

Dedicated synthetic fixtures cover the bounded parser contract, ambiguity,
budgets, privacy and supported imports. Real Ruff native JSON and SARIF
fixtures were reproduced locally using an installed Ruff. ESLint shape tests
are synthetic; no installed ESLint executable was available for native tests.
