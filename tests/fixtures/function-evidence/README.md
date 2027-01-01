# Function evidence fixtures

Genuine producer output for `test_function_evidence.py`. The tests need no toolchain.

Regenerate with `generate.sh OUTDIR` (a new, empty directory), then copy `OUTDIR/reports/*` here.
Set `LCOV23` to an unpacked lcov 2.3 release to write the `*-lcov23.*` files, and `CLANG_FLAGS`
if clang's profile runtime is not in its default resource directory. The script replaces the
build directory in the reports with `/build`. It downloads JaCoCo from Maven Central and c8 from npm.

| Reports | Producer | Source | Producer's own summary |
| --- | --- | --- | --- |
| `gcc.info`, `gxx.info` | gcc/g++ 13 and geninfo 2.0 (FN/FNDA with end lines) | `src/c`, `src/cpp` | `*.summary.txt` (`lcov --summary`) |
| `gcc-lcov23.info`, `gxx-lcov23.info` | the same builds, geninfo 2.3 (FNL/FNA) | `src/c`, `src/cpp` | `*.summary.txt` |
| `clang-c.info`, `clang-template.llvmcov` | clang 18, `llvm-cov export -format=lcov` | `src/c`, `src/cpp` | `*.summary.txt` (`llvm-cov report`) |
| `jacoco.jacocoxml` | JaCoCo 0.8.12, JDK 21 | `src/java` | `jacoco.summary.csv` |
| `jacoco-nodebug.jacocoxml` | the same, one class compiled with `-g:none` | `src/java-nodebug` | none |
| `c8.info`, `c8-unique.info` | c8 10.1.3 `lcovonly` | `src/js` | `*.summary.txt` (c8) |
| `coveragepy.info`, `coveragepy.json` | coverage.py 7.18.1 | `src/py` | none |
| `go-func.txt` | `go tool cover -func` | `src/go` | itself |

`coveragepy.json` and `go-func.txt` are not parsed. They record why those formats are unsupported:

* coverage.py JSON `functions` regions hold executed statements, not an "entered" record, and include
  a `""` region for module code. Use `coverage lcov`, which writes FN/FNDA from the same data.
* `go tool cover -func` gives the percentage of statements per function. `Empty` in `src/go` is
  called by the test and still shows 0.0%, so entry cannot be derived from it.
