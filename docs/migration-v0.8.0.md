# From 0.7.1 to 0.8.0 (candidate)

You do not have to change anything. Existing commands, flags, JSON keys, exit codes, the Python API and Action inputs keep their meaning.

## What is new

| New | Where |
| --- | --- |
| `coverwhy-tests diagnose`, `compare`, `history`, `changes`, `demo` | [Guide](test-reports.md) |
| Test reports in the browser page | The page now opens with one test report. Coverage is one click away, or use `#coverage` in the address |
| Action inputs `tests-head`, `tests-base`; outputs `tests-failing`, `tests-missing` | [Guide](test-reports.md#in-github-actions) |

## What could surprise you

1. **`coverwhy-tests diagnose x.xml` used to mean two files.** If your baseline file is really called `diagnose`, `compare`, `history`, `changes` or `demo`, without an extension, it still works while that file exists. If it is missing, you now get the command instead of a missing-file error. Exit codes for a missing file stay 2, except that `diagnose x.xml`, `history x.xml y.xml` and `demo` can succeed. To be safe, write `./diagnose`.
2. **The new commands exit 0 when tests fail.** They explain; they are not a gate. Do not put one in place of `--comparable --fail-on-regression` or of your test runner.
3. **They are more tolerant than the strict comparison.** A report that `coverwhy-tests OLD NEW` rejects (exit 2) may be accepted by `compare`, with a note. The strict comparison did not change.
4. **They print failure messages.** The strict comparison never did. Check for private data before you share output.
5. **The Action input `head` is no longer marked as required**, so that you can use `tests-head` alone. Without `head`, the Action still fails if `base`, `min-coverage`, `max-drop-pp` or `strict-scope` is set, or if there is no `tests-head`. With `head`, a missing test report gives a warning and the coverage result stands.
6. **`coverwhy-tests` with one file** still exits 2; the message now names `diagnose`.

7. **One exit code changed.** The strict comparison of a report in a multi-byte encoding (for example Shift_JIS) crashed with exit 1. It now says that it cannot read the file and exits 2.

## Going back

Install 0.7.1 and remove the new Action inputs. No data or settings are stored anywhere.


## Optional integrated product preview (unpublished)

The isolated integrated source/local-wheel preview also introduces the
optional `coverwhy-platform` launcher documented in the
[local platform guide](product-platform-preview.md). Existing direct
entrypoints are retained, with existing strict gate behavior distinct
from new advisory modes. The preview does not require changing a published
v0.7.1 invocation or pin and is not a replacement for the official release.
See the [support boundaries and release verification](product-support-and-release.md)
for the explicit experimental input/UI contracts and required native
verification before a future version or release is announced.
