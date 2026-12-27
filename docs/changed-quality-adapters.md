# Saved additional checker report adapters (preview)

The additive Python API `coverwhy_quality_adapters.parse_saved_quality(data, format)` returns the same immutable `coverwhy_quality.Report` used by `compare_changed_quality`. The standalone changed-quality command accepts these additional explicit `--format` choices. It never runs checkers. The two-report quality comparison command is unchanged.

| Explicit format | Native evidence captured | Location and severity |
| --- | --- | --- |
| `pycodestyle` | 2.12.1 default text | 1-based line/column, actual E/W code, no explicit severity |
| `pyflakes` | 3.2.0 standard single-line output | 1-based line/column, no stable rule ID or severity emitted |
| `flake8` | 7.1.1 default text | 1-based line/column, actual diagnostic code, no explicit severity |
| `pylint-json` | 3.3.4 legacy `--output-format=json` | 1-based lines, zero-based columns converted to 1-based; message ID and category-derived severity |
| `checkstyle-xml` | 10.21.4 `-f xml` | exact saved file/line/column when present, rule source and severity; native file inventory |
| `checkstyle-text` | 10.21.4 `-f plain` | audit start/end framing, genuine ERROR/WARN with and without column; short rule name |
| `pylint-json2` | 3.3.4 `--output-format=json2` | validates message type counts and absolute/relative spelling, same coordinates as legacy JSON |
| `pylint-text` | 3.3.4 diff-cover documented message template, reports and score disabled | line and message ID, no column present, strict module banner framing |
| `clang-format` | LLVM formatter binary 19.1.7 dry run, packaged by third-party PyPI clang-format distribution | exact diagnostic line/column, formatting warning ID, severity; three-line source/caret record, excerpts withheld |

Only the saved-report lane is supported. Custom text format strings, color, console headers, multiline syntax-error excerpts, nonstandard coordinate spellings, other Pylint text templates/version dialects, clang-tidy or compiler diagnostics, arbitrary ClangFormat output modes, third-party Flake8 plugins and arbitrary checker execution are not verified here. Do not describe this as equivalent to the whole diff-quality executable or its checker's coverage metric.

The text readers fail closed on unexpected lines and ambiguous path/coordinate separators; only a Windows drive colon is accepted. Pylint fatal/locationless messages and pycodestyle/Flake8 E9xx mark evidence incomplete. XML accepts bounded native Checkstyle file/error structure and rejects DTDs, custom entities, nested unexpected elements, duplicates in the file inventory and malformed ledgers. Same path/rule/location collisions remain unresolved in the mapping rather than silently deduplicated. No native checker message text is printed in mapped results. File/rule identifiers remain opt-in, and are sensitive.

For clean-line gates, the prior mapping contract is unchanged: explicit caller scope attestation, matching candidate hunk evidence, no incomplete or ambiguous report evidence, and native inventory or explicit analyzed-file manifest are required. The Python checker formats, clang-format, and Checkstyle text do not list clean files, so a manifest is necessary. Checkstyle XML lists files even if clean; an explicit manifest cannot override its inventory. Capture complete checker output and separately verify the checker invocation completed successfully (diagnostic exit status is not necessarily a crash); an empty output file alone cannot establish clean analysis. Native scope needs to match selected rule sets and candidate tree. A current finding outside the changed textual lines is not historical proof it existed earlier.

## Offline replay

The sibling directory `examples/changed-quality-adapters` contains exact native diagnostic output from self-authored fixture sources. Run:

```bash
python -m unittest test_quality_adapters test_changed_quality test_coverwhy_quality
```

The test reads the saved reports, checks changed textual source hunks and uses an explicitly attested fixture scope. It confirms changed findings / outside-changed-line findings: pycodestyle 1/2, Pyflakes 1/1, Flake8 2/3, Pylint 1/2, Checkstyle 1/2. Each fails a zero-finding budget and passes the corresponding observed count budget only with complete attestation; no source fixture is executed by the adapter.

Producer sources: [pycodestyle default formatter](https://pycodestyle.pycqa.org/en/stable/_modules/pycodestyle.html), [Pyflakes](https://github.com/PyCQA/pyflakes), [Flake8 option documentation](https://flake8.pycqa.org/en/latest/user/options.html), [Pylint output](https://pylint.pycqa.org/en/3.3.4/user_guide/usage/output.html), [Checkstyle CLI](https://checkstyle.org/cmdline.html). See fixture README for exact capture commands.

For example, from the checkout root, the saved Flake8 artifact yields two changed-line findings (exit 1 for a zero budget):

```bash
python -m coverwhy_changed_quality examples/changed-quality-adapters/flake8.txt \
  examples/changed-quality-adapters/python.patch --format flake8 \
  --source-root examples/changed-quality-adapters --max-changed-findings 0
```

This invocation is inconclusive about clean scope because it does not attest a complete analyzed-file manifest. The unit replay exercises both attested pass and fail cases. The preview packaging inventory includes `coverwhy_changed_quality` and `coverwhy_quality_adapters`; this is not a released-product claim.


The upstream diff-quality driver named `clang` is a [ClangFormatDriver](https://github.com/Bachmann1234/diff_cover/blob/main/diff_cover/diff_quality_tool.py), not clang-tidy. This adapter covers its formatter-diagnostic use case, not compiler diagnostics. [LLVM's native dry-run documentation](https://clang.llvm.org/docs/ClangFormat.html) describes the supported capture options. Enable unlimited errors and capture stderr; a partial or differently framed diagnostic log is rejected. JSON2 statistics are checked against actual message categories, and the Pylint template is the exact one shown in [diff-cover's README](https://github.com/Bachmann1234/diff_cover/blob/main/README.rst), with score/reports disabled for a strictly framed saved report. These are native saved-report alternatives; still no arbitrary checker-command execution or automatic invocation.
### Presentation

The standalone quality command defaults to JSON. Add `--output-format markdown` or `--output-format html` to print an advisory human-readable projection to stdout. The HTML is an inert offline document with restrictive CSP and escaped identifiers. Both preserve the analyzer's gate exit status, do not write any files themselves, and show a bounded number of rows. Never infer scope completeness from zero findings.
