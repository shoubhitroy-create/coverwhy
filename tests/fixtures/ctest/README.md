`failures.junit`: written by `ctest --output-junit` (CTest 3.28.3, GoogleTest) on a small sample project made for
these tests. Only the build folder's path was replaced with `/src/demo`. CTest writes
`<failure message="Failed"/>` and puts what the test printed in `<system-out>`.

`ctest-disabled.junit` (CTest 3.28.3) and `gtest-disabled.junit` (GoogleTest) each have a disabled test, from
sample projects. Both count it in `disabled=` and leave it out of `skipped=`.
