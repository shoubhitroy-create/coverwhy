# Diagnose a saved CLI behavior regression (experimental)

An offline command-behavior diagnostic for already recorded execution receipts.
It answers whether the *same explicitly identified command input case* changed
its recorded exit status, stdout, stderr or declared expected behavior. This is
not arbitrary JSON diffing, CI log-marker classification, a shell runner, or
a command execution framework. It never executes the command, shell text,
suggested steps or receipt contents, and it never fetches logs or accesses live
processes.

From the source checkout:

```sh
python coverwhy_command_changes.py examples/command-changes/before.json examples/command-changes/after.json
python coverwhy_command_changes.py examples/command-changes/before.json examples/command-changes/after.json --contract examples/command-changes/contract.json --json
python coverwhy_command_changes.py examples/command-changes/before.json examples/command-changes/after.json --normalize-newlines --trim-trailing-space
```

The included examples are illustrative synthetic receipts. They show:

* Four exit-zero records before and four after, yet one paired case moves from
  exit zero to nonzero and another moves back. Opposing changes are exposed
  even when every headline count stays unchanged.
* The first case has unchanged stdout but a new stderr warning-prefix line
  and a changed exit code. A separate case has the same line and byte counts,
  yet a changed complete stdout digest at line 2.
* One output differs only by CRLF/trailing space and is equal under the
  explicitly selected normalization. Another has identical retained text but
  incomplete capture on the baseline, so full equality is inconclusive.
* The declared contract has the same number of satisfied cases in each
  receipt, yet one becomes violated and one becomes satisfied. No gate or
  successful test run is inferred.

## Receipt format (version 1)

Provide two JSON files explicitly selected from your own capture system. Each
receipt uses this strict structure:

```json
{
  "version": 1,
  "command_id": "stable-command-identity",
  "scope_id": "same-invocation-and-environment-label",
  "cases_complete": true,
  "cases": [
    {
      "case_id": "help",
      "input_id": "same-help-input",
      "termination": {"kind": "exited", "code": 0},
      "stdout": {"text": "usage: example\n", "complete": true},
      "stderr": {"text": "", "complete": true}
    }
  ]
}
```

Command, scope, case and input identifiers are nonblank private labels with a
256-byte limit. They must be exact and stable on comparable captures. These
are **not** command lines, arguments to execute, file paths to discover or
generated hashes of external input. Choose a scope label that represents the
same invocation and environment, not the binary version under test. The caller
must record changed input or environment identity; matching labels are not
independent evidence of comparable execution. A case ID must be unique within
each receipt. Case matching is exact, independent of list ordering; different
scope/command or input identity abstains rather than making a false pair.

Termination forms:

* `{"kind":"exited","code":0}`: explicit numeric exit code from
  -2^31 through 2^32-1. A zero exit is a process status, not proof of
  test success. A nonzero code, including 137 or negative codes, is not
  automatically interpreted as a signal.
* `{"kind":"signal","signal":9}`: explicit recorded signal number 1-127.
* `{"kind":"timeout"}`, `{"kind":"cancelled"}`,
  `{"kind":"spawn_error"}`, `{"kind":"not_run"}`,
  `{"kind":"unknown"}`: distinct declared termination evidence, not
  inferred from stdout/stderr. A not-run case cannot claim captured streams.
  Spawn-error output may be recorder/wrapper output, not executed command output.

Each stream is explicitly available text plus a true/false `complete`
declaration, or `null` for unavailable. Missing or partial captures cannot
establish complete equality, output appearance/disappearance or satisfaction
of an expected output contract. Partial text sizes, line counts and digest
equality describe retained evidence only.

Raw line counts use LF delimiters (a final unterminated record counts).
Comparison reports UTF-8 decoded-text byte counts, exact digest/decoded-text
equality and, for changed complete streams, common exact prefix/suffix record
counts and the first differing line position on each side. If the complete
insertion is at the end, the earlier side's position is null. This is a bounded
change window, not edit-distance or semantic alignment. Same line/byte counts
can hide content changes. No raw lines or hashes are emitted.

Standard error is a distinct stream; new content need not be a warning or
failure. A fixed, ASCII case-insensitive line-start `warning:`,
`[warning]` or `warning ` prefix count is merely lexically observed
warning-like text. Other warning formats, informational stderr and hidden
output are not inferred. Warning-prefix changes are counted as complete
stream changes only when both captures are declared complete.

A caller may mark `cases_complete: false`. Regardless of its value,
a receipt omitting a previously seen case does not prove deletion or
execution; missing cases stay unknown. Full comparisons reconcile case
positions and the distinct supplied cases. No raw identifiers appear in
output; use ordinal positions to inspect the original local receipt.

## Optional explicitly declared contract (advisory only)

A third selected JSON file specifies outcome and/or output expectations for
named input cases. It must use the matching exact command and scope IDs.
For example:

```json
{
  "version": 1,
  "command_id": "stable-command-identity",
  "scope_id": "same-invocation-and-environment-label",
  "cases": [
    {
      "case_id": "help",
      "input_id": "same-help-input",
      "termination": {"kind": "exited", "code": 0},
      "stdout": {"text": "usage: example\n", "normalize_newlines": true},
      "stderr": {"text": ""}
    }
  ]
}
```

An output rule contains **exactly one** of `text` (expected text) or
`sha256` (64 lowercase hexadecimal characters for SHA-256 of the expected
UTF-8 text). Literal text is also compared directly after any declared
normalization. Output rule booleans default false:

* `normalize_newlines`: replace CRLF and lone CR with LF.
* `trim_trailing_space`: remove only ASCII spaces/tabs immediately before
  a line ending or end of text.

No regex, expression, code evaluation, arbitrary filters, Unicode
normalization, case folding, leading-space removal or blank-line removal.
For a digest expectation with normalization enabled, the digest must have been
computed on the expected **normalized** UTF-8 text. These are caller
expectations, not an assertion that whitespace is semantically irrelevant.
Global CLI normalization flags affect the comparison only, not independent
contract expectations, and exact complete stream changes remain visible
even when normalized text agrees.

Every explicitly requested check is evaluated separately; a known mismatch
is recorded as violated even if another check is inconclusive. Satisfaction
requires all requested checks to be conclusive and satisfied. Unknown
termination, missing case, different input/scope and unavailable/partial
streams are inconclusive, not passes. A known nonzero outcome can satisfy
a deliberately expected nonzero exit contract; this is not a successful
process exit. A not-run expectation must not require captured output.
A contract-only missing case is listed as inconclusive, never fabricated
as a passed or failed execution. No expectations are inferred for cases
not in the contract.

Aggregate exit-zero counts and contract-satisfied counts are separate.
Opposing observed transitions in paired cases are explicitly flagged when
a headline count is unchanged. They are saved-case observations, not
a statement about the real suite population.

## Limits, privacy and validation

UTF-8 JSON inputs (optionally BOM, using the existing bounded saved Jobs API
JSON reader) at most 8 MiB each; maximum 128 cases per receipt or contract,
256 KiB and 20,000 CR/LF logical records per captured stream, at most
4 MiB decoded UTF-8 stream text or literal expected text per receipt or
contract. Nonfinite numbers, duplicate JSON keys/case identities,
malformed shapes, invalid Unicode scalars, invalid status fields and excess
limits abort. Binary output is not supported; the receipt producer must
preserve the decoded text and declare capture completeness accurately.
One explicitly piped JSON input (`-`) is allowed; other selected inputs
are local regular files. No command runner or receipt generator is shipped.
Tests use a known controlled local Python producer with fixed test commands
and record its actual output and return code; no external producer compatibility
or independent adoption is claimed.

The analyzer never emits raw command/scope/case/input IDs, stdout/stderr
text, expected strings, digest strings or source paths. Output includes
positions, numeric statuses, counts, equality observations and classification
only. These can still reveal confidential activity; review before sharing.
No networking, writes to input paths, runtime command execution or automated
repair. Exit 0 means analysis produced a report, even if an advisory
contract is violated. Invalid input and ordinary output errors return 2.
