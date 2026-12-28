# From 0.7.2 to 0.8.0

Most unchanged, comparable inputs need no migration. Existing commands and published coverage/JUnit gates remain available. Safety and correctness changes deliberately warn, fail closed, or withhold conclusions on incomplete, mismatched or unsupported evidence; the preview is not a reason to relax an existing gate. Review the changed-line preview separately.

## What is new

| New | Where |
| --- | --- |
| `coverwhy-tests diagnose`, `compare`, `history`, `changes`, `demo` | [Guide](test-reports.md) |
| Test reports in the browser page | The page now opens with one test report. Coverage is one click away, or use `#coverage` in the address |
| Action inputs `tests-head`, `tests-base`; outputs `tests-failing`, `tests-missing` | [Guide](test-reports.md#in-github-actions) |

## What could surprise you

1. **`coverwhy-tests diagnose x.xml` used to mean two files.** If your baseline file is really called `diagnose`, `compare`, `history`, `changes` or `demo`, without an extension, it still works while that file exists. If it is missing, you now get the command instead of a missing-file error. Exit codes for a missing file stay 2, except that `diagnose x.xml`, `history x.xml y.xml` and `demo` can succeed. To be safe, write `./diagnose`.
2. **The new commands exit 0 when tests fail.** They explain; they are not a gate. Do not put one in place of `--comparable --fail-on-regression` or of your test runner.
3. **They are more tolerant than the strict comparison.** A report that `coverwhy-tests OLD NEW` rejects (exit 2) may be accepted by `compare`, with a note.
4. **They print failure messages.** The strict comparison never did. Check for private data before you share output.
5. **The Action input `head` is no longer marked as required**, so that you can use `tests-head` alone. Without `head`, the Action still fails if `base`, `min-coverage`, `max-drop-pp` or `strict-scope` is set, or if there is no `tests-head`. With `head`, a missing test report gives a warning and the coverage result stands.
6. **`coverwhy-tests` with one file** still exits 2; the message now names `diagnose`.

7. **Unsupported encoding.** The strict comparison of a report in a multi-byte encoding (for example Shift_JIS) crashed with exit 1. It now says that it cannot read the file and exits 2.

8. **Check slowdown gates before upgrading CI.** With `--comparable --comparable-timing --fail-on-slowdown`, a pair with no eligible matched passing baseline now exits 2 for insufficient evidence. For example, a single passing test timed at zero seconds and then two seconds could exit 0 on 0.7.2. A baseline must be positive and meet the configured minimum (0.1 seconds by default). Check timer precision before changing policy. The JSON timing object adds `eligible_matched_passing` (also under `test_health.timing` in a combined report). Update consumers that reject additional fields.

## Going back

To reproduce the historical v0.7.2 behavior, use an isolated environment and the matching historical Action pin. Do not reinstate known-vulnerable coverage gates: v0.7.2 can mask ambiguous multi-root Cobertura evidence. Retain native coverage gates or use unambiguous reports. Explicitly saved reports are yours to retain or remove.


## Optional experimental local product workflows

The published v0.8.0 package also introduces the
optional `coverwhy-platform` launcher documented in the
[local platform guide](product-platform-preview.md). Existing direct
entrypoints are retained, with existing strict gate behavior distinct
from new advisory modes. The experimental routes are optional. They do not replace the existing strict commands.
See the [support boundaries and release verification](product-support-and-release.md)
for the explicit experimental input/UI contracts and required native
verification before a future version or release is announced.
