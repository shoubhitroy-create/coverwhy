# Phase 3 additional native saved checker adapters

Additive API: coverwhy_quality_extra_adapters.parse_more_saved_quality(data, fmt) returns the existing validated immutable Report and delegates existing saved dialects. The phase-3 preview exposes EXTRA_FORMATS as explicit formats in `python -m coverwhy_changed_quality` and the receipt-bound `coverwhy-quality-union` command. Existing saved dialects retain their previous parser; the trusted checker runner remains limited to its existing fixed tools. The additional formats read saved native output only.

## Native evidence captured

| Explicit input | Pinned actual producer | Preserved evidence |
| --- | --- | --- |
| mypy-json | mypy 1.17.1 | Native JSON lines; reuses the existing type-report parser; line and zero-based column normalized |
| mypy-text | mypy 1.17.1 | Plain messages, optional column and error code; optional summary checked against reported errors |
| shellcheck-json | ShellCheck 0.10.0 | Native legacy JSON array, explicit start/end coordinates, numeric SC code and severity |
| shellcheck-json1 | ShellCheck 0.10.0 | Native JSON1 comments object, same validated range semantics, fix payloads never applied |
| shellcheck-gcc | ShellCheck 0.10.0 | Native GCC-compatible diagnostic, start coordinate, SC rule and producer's emitted note/warning/error severity |
| pydocstyle | Pydocstyle 6.3.0 | Native two-line report, file and line, rule code, no invented column/severity |

All six native evidence files are preserved from self-authored fixture sources. Each has one changed-line diagnostic and one outside the patch additions. Each fails a zero-finding budget and passes a one-finding budget only with explicit complete-scope attestation and verified candidate source hunks. No clean file inventory is emitted by these dialects; an explicit analyzed-file manifest is still required. Source scripts were never executed.

Mypy syntax or uncoded errors, locationless evidence, and ShellCheck error severity conservatively prevent complete-scope claims. Mypy text rejects ambiguous position syntax, mismatching terminal summary and unexpected console lines. ShellCheck JSON requires exact documented diagnostic coordinates and known severity; style maps to note (GCC output can emit note where JSON emitted info). Pydocstyle accepts only the observed two-line diagnostic framing. Report messages, subject text, ShellCheck fix instructions and source excerpts are not exposed by default. No code or external links are opened or executed from a report.

Native capture sources: [mypy command line](https://mypy.readthedocs.io/en/stable/command_line.html), [ShellCheck native format documentation](https://github.com/koalaman/shellcheck/blob/master/shellcheck.1.md), [Pydocstyle](https://github.com/PyCQA/pydocstyle). ShellCheck binary is from its official tagged release v0.10.0 (Linux x86_64), archive SHA-256 6c881ab0698e4e6ea235245f22832860544f17ba386442fe7e9d629f8cbedf87. No checker dependency is added.

## Recovered additional native producers

These five explicit formats were regenerated and validated after a workspace restart, on the same pinned producer versions. They extend both the single-report CLI and receipt-bound saved quality union via `parse_java_js_saved_quality`.

| Explicit input | Actual pinned producer | Preserved evidence and limitations |
| --- | --- | --- |
| jshint-text | JSHint 2.13.6 | Native human reporter with validated terminal diagnostic count, file, line and column. Diagnostic-bearing text omits rule/severity; use native XML below for an attested clean gate. |
| jshint-checkstyle-xml | JSHint 2.13.6 | Checkstyle-shaped reporter with explicit `jshint.Wxxx` or `jshint.Exxx` identity and severity. Error-bearing report cannot establish complete syntax analysis; schema version 4.3 is not the tool version. |
| cppcheck-xml | Cppcheck 2.17.1 | Native XML v2, validated single direct location and rule. Multiple locations are retained as unresolved; analysis blockers, unlocated or inconclusive diagnostics prevent a clean gate. |
| pmd-xml | PMD 7.10.0 | Exact PMD 7 namespace and producer version, source line range and rule. Processing/configuration/suppression evidence prevents complete scope. End-column semantics are not guessed. |
| spotbugs-xml | SpotBugs 4.9.3 | Actual plain XML and XML withMessages. Only a unique direct BugInstance SourceLine, or unique explicit primary among direct lines, establishes its source range. Enclosing class and referenced library annotations are not substitutes; missing classes, errors, impossible history/summary or ambiguous locations prevent complete evidence. No old FindBugs compatibility claim. |

All six native reports contain one changed-line diagnostic and one outside the controlled patch. Five structured reports pass a budget of one only with explicit manifest attestation and candidate source verification, and fail a budget of zero. The diagnostic-bearing JSHint text is advisory and fails both clean evidence gates. The two native JSHint malformed-source reports are incomplete. Absence of a native clean-file inventory is not proof that every file was analyzed. PMD and SpotBugs numeric priority are not reinterpreted as generic error severity. SpotBugs does not equate plain XML and message-enriched annotations in a union; identical same-artifact observations can be deduplicated but different annotation details can yield an unresolved conflict.

Reports cannot load source paths, rules, schema URLs or embedded messages. XML is bounded, rejects document type/entity declarations and secondary processing instructions, and permits only inert CDATA for the genuine SpotBugs withMessages dialect. Messages and source excerpts remain private. See [the native capture recipe](../examples/changed-quality-java-js/README.md) for exact commands and archive hashes.

Old FindBugs and additional producer dialects remain unverified. No arbitrary plug-in execution or false format-equivalence claim is made.

Run offline replay with `python -m unittest test_quality_extra_adapters test_quality_java_js_adapters`.
