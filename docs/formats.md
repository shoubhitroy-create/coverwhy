# Report formats and how they were checked

CoverWhy 0.7.0 supports Go coverprofiles, coverage.py JSON, LCOV tracefiles and Cobertura XML.
Only line or statement counts are compared, and only between two reports of the same format.

"Ran" means we produced the report with the tool. "Parsed" means we read a report published by someone else, so its
producer is inferred. Expected counts came from separate scripts or hand counts, not from CoverWhy.

| Producer | Format | Evidence |
| --- | --- | --- |
| Go `go test -coverprofile` | Go | Ran |
| coverage.py JSON 5.0, 6.3, 6.5.0, 7.13.0, 7.13.1, 7.18.0 (also through pytest-cov 2.8.1 and 7.1.0) | coverage.py | Ran |
| Vitest 5.1.2, Jest 30.5.2, c8 12.0.0, nyc 18.0.0 | LCOV | Ran |
| Node 22.24.0 `--test` lcov reporter | LCOV | Ran |
| gcovr 8.9 | LCOV | Ran |
| gcc with lcov 2.0 and 2.3.1, clang `llvm-cov`, `cargo-llvm-cov`, coverage.py | LCOV | Ran |
| Dart 2.17.6 with package:coverage 1.6.0 | LCOV | Ran |
| Flutter `flutter test --coverage` | LCOV | **Parsed only** (6 public reports). The Flutter SDK could not be downloaded in our test environment |
| Dart 3.x | LCOV | Source of package:coverage read only |
| coverage.py, gcovr, Jest, nyc, Vitest, PHPUnit | Cobertura | Ran |
| Coverlet 10.1.1 and 6.0.4 | Cobertura | Ran, compiled from the official source tags. The **NuGet packages** and real xunit or MSTest runs are not verified |
| Coverlet on Windows | Cobertura | Parsed only (1 public report) |
| gocover-cobertura, simplecov-cobertura, Java Cobertura, JaCoCo through cover2cover | Cobertura | Ran |

Details and hashes: [0.7.1 additions](../tests/fixtures/v071/README.md), [LCOV](../tests/fixtures/lcov/README.md), [Dart and Flutter](../tests/fixtures/lcov/dart/README.md),
[Cobertura](../tests/fixtures/cobertura/README.md), [Coverlet and others](../tests/fixtures/cobertura/producers/README.md).

## Known limits

- coverage.py before 7.13.1 on Python 3.11+ lists line 0 for empty modules in JSON; before 7.6.2 its LCOV does too. That line is ignored. Older coverage.py LCOV (seen in 6.3 and 6.5.0) also lists docstring and excluded lines, so its totals can be higher than `coverage report`; use JSON or upgrade.
- `lcov -a` can drop checksums. A merged tracefile with `DA:0` and no checksum is still rejected.
- Cobertura from coverage.py with several source roots names files relative to each root. Same-named files are counted separately and shown as one row when the report's totals show they are separate. If the totals do not decide, thresholds fail; use JSON or LCOV, or one source root. coverage.py before 7.18.0 writes only one of the files, which cannot be recovered; when the report totals more lines than it lists under several roots, thresholds fail.
- In such a report, deleting one of two same-named files leaves the file list unchanged, so `--strict-scope` alone does not fail; a warning is printed.
- In a Cobertura comparison, if each report explicitly declares one unambiguous relative
  source root and those roots differ while relative file labels overlap, shared labels
  do not establish shared files. The observed counts and original filenames are retained,
  but the comparison is cautioned as incomplete and scope changed; explicit gates fail.
  For example, coverage.py with `relative_files=True` can label both
  `alpha/calcs.py` and `beta/calcs.py` as `calcs.py` in different XML reports.
  Use matching source roots or JSON/LCOV with project-relative file identities.
  This check does not resolve source paths, infer equivalence for absent or multiple roots,
  detect all scope changes, or treat a different absolute checkout directory as a new scope.
- Cobertura from other producers: classes with the same filename under several source roots are merged, with a note.
- UTF-16 is read only for Cobertura XML. Save other reports as UTF-8.
- Coverlet file names are relative to the common folder of the loaded modules. Adding a project can rename every file, so all of them look removed and added.
- A Cobertura `<class>` placed directly in `<package>` (seen in one Swift sample) is rejected with exit 2.
- A source file compiled into two Coverlet modules is counted once here and twice by Coverlet. A note says the totals differ.
- File names with non-printing or unusual space characters (such as a no-break space or a joined emoji) are rejected with exit 2, as for Go and coverage.py.
- LCOV, Cobertura and JUnit files are limited to 32 MiB each. Go and coverage.py files have no size limit. Two ordinary LCOV reports of about 30 MiB took 7 seconds and 455 MiB of memory; allow about 1 GB for unusual ones. A Cobertura file crafted to be hostile can still use about 2 GB.
- The browser page rejects Go statement counts above 9007199254740991, which the CLI accepts.
- The browser page accepts 10 MiB per file and can freeze for a few seconds near that size.
- See the [v0.7.0 contract](design/v0.7.0-contract.md) for incomplete reports and what cannot be detected.

### Interpreting an incomplete comparison

When report data is known to be incomplete or has contradictory coverage
records, the observed counts and delta remain available for diagnosis, but
the advisory verdict is **Caution**, not an improvement or regression claim.
Regenerate complete reports with matching coverage settings. Explicit
thresholds still use the existing fail-closed policy for incomplete
evidence; an advisory comparison alone is not a gate. Equal aggregate
counts also cannot establish which lines were covered; the ordinary terminal
line comparison now states that limitation even when no net counts change.
