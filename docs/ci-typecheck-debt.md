# What happened to the type-checker error baseline?

Static-analysis inventory comparison is useful, but an empty type-check report
is particularly easy to misinterpret. An incomplete run can be empty, a missing
stub can hide types, and moving a function can shift the apparent location of
an existing error. This standalone source-checkout command reuses CoverWhy's
offline quality report matcher with type-checker-specific evidence.

## Use it

Select two saved reports from the same checker, version, rules, configuration
and target files. The supported input formats are:

- **mypy structured JSON lines:** one diagnostic JSON object per physical
  line, as observed with mypy 2.5.0 and its JSON output option. This format has
  no built-in run summary, and successful no-error output may be empty.
- **Pyright JSON:** the object containing a version, generalDiagnostics and
  summary counts/filesAnalyzed. Summary counts must agree with the diagnostic
  inventory. Pyright positions and mypy columns are normalized to one-based
  display coordinates; exact path text is otherwise preserved.

Plain human-readable output, mixed stdout/stderr, TypeScript compiler text and
other checker formats are unsupported. The earlier CI-log location analysis
covers supported TypeScript log markers; this capability does not duplicate
that parser.

For example, if independently recorded baseline and candidate mypy exit
statuses were 0 and 1:

    python -m coverwhy_typechanges base.jsonl candidate.jsonl --format mypy
    python -m coverwhy_typechanges base.jsonl candidate.jsonl --format mypy --base-exit-code 0 --candidate-exit-code 1 --json

Use the actual saved exit statuses, not assumed statuses. Optional base/candidate
version flags may record the actual versions; the Pyright JSON itself supplies
its version. A conflicting separately supplied Pyright version is rejected.

The tool runs no type checker and never opens reported source files.

## What is new relative to generic lint comparisons?

- The debt view counts ERROR-level observations specifically. Warnings,
  information and notes remain visible in the two run summaries, but are not
  counted as type errors.
- The execution observation distinguishes missing recorded completion,
  consistent recorded completion, recorded failure/interruption and an exit
  status that contradicts the error inventory. Pyright also reports files
  analyzed; zero or a changed count affects confidence, but equal counts do
  not prove the same file set.
- Known codes classify type constraints, annotation/unknown-type findings,
  missing type information/imports, name/flow issues, syntax/check blockers,
  and other reported diagnostics. The output does not infer type coverage.
  Missing type information and syntax/uncoded errors can undermine completeness;
  untyped/unknown-type findings remain visible without claiming all types
  were checked.
- The shared quality matcher keeps duplicates and shifted locations ambiguous.
  It additionally reports unique same-location pairs with different error codes
  as possible replacements, showing category transitions without claiming the
  same underlying error changed its meaning.
- Severity/error category, file and rule trends use the exact reported
  inventories. Default aliases conceal path and custom code text. Use
  --show-paths --show-rules for private local triage; never open the reported
  paths automatically. No raw types, diagnostic messages or hints are copied.

## Advisory budget, not a merge gate

An illustrative command (replace exit statuses with recorded ones):

    python -m coverwhy_typechanges base.jsonl candidate.jsonl --format mypy --base-exit-code 1 --candidate-exit-code 1 --confirm-comparable --max-new-errors 0

The optional budget counts only-in-candidate error records, not confirmed new
defects. It is inconclusive without explicit equivalent-scope attestation and
consistent recorded completion for both reports, or when known version,
file-count, incomplete-information, location ambiguity or code replacement
limits are present. No output certifies complete type coverage.

A successfully completed analysis returns 0 regardless of the advisory result.
Invalid or unreadable input returns 2 with no partial report.

## Supported limits and evidence

The feature is additive and depends on the offline quality comparison module
for exact identity matching, evidence caps and privacy-safe trends. Inputs are
local regular UTF-8 files or one piped input. No network, source lookup,
configuration scanning, external execution or file edits occur at runtime.
Limits include 16 MiB per report, 50,000 records, 64 KiB per mypy line,
bounded JSON depth/coordinates/text and 600,000 Pyright structural tokens.
Duplicate JSON members, malformed records, invalid summaries and unsupported
severity/position shapes fail closed. Detail/trend and code-transition rows
are capped; exact aggregate counts remain available.

Verified locally with generated mypy 2.5.0 error and no-error source fixtures,
including actual empty successful output. Pyright format support is based on
synthetic versioned report fixtures; no installed Pyright executable was
available for native testing. This is a strict supported subset, not validation
against every past or future checker release.
