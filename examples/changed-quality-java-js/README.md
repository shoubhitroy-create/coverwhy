# Regenerated native Java/JavaScript/C++ saved checker inputs

These are actual unedited producer report bytes generated from the included self-authored sources. The fixtures are test evidence, not evidence that a third-party project uses CoverWhy. Candidate patches deliberately replace one diagnostic-bearing source line; the other diagnostic lies outside its changed lines. No fixture source was executed; SpotBugs input was compiled bytecode and analyzed only. All tool downloads used the pinned upstream distribution or Debian package; the capture hashes below are the locally obtained bytes. No new runtime dependency is introduced.

The shell commands below assume the current directory is this fixture directory, and separately installed tools are already on PATH:

```sh
jshint -c jshint-config.json sources/sample.js >jshint.txt
jshint -c jshint-config.json --reporter=checkstyle sources/sample.js >jshint-checkstyle.xml
jshint -c jshint-config.json sources/syntax.js >jshint-syntax.txt
jshint -c jshint-config.json --reporter=checkstyle sources/syntax.js >jshint-syntax.xml
cppcheck --enable=style --xml --xml-version=2 sources/sample.cpp >cppcheck.stdout 2>cppcheck.xml
pmd check -d sources/PmdSample.java -R category/java/bestpractices.xml/UnusedLocalVariable -f xml --no-cache >pmd.xml
mkdir -p classes
java -m jdk.compiler/com.sun.tools.javac.Main -g -d classes SpotSample.java
spotbugs -textui -low -xml -output spotbugs.xml classes
spotbugs -textui -low -xml:withMessages -output spotbugs-messages.xml classes
```

Pinned native producers and locally recorded SHA-256 distribution hashes:

- [JSHint 2.13.6](https://www.npmjs.com/package/jshint/v/2.13.6), installed with `npm install --ignore-scripts --save-exact jshint@2.13.6`; native checker exit 2 (diagnostics).
- [Cppcheck 2.17.1-2 Debian amd64](https://deb.debian.org/debian/pool/main/c/cppcheck/cppcheck_2.17.1-2_amd64.deb), SHA-256 `b040d87c1b73c51437e3365d3dbb60d1b08be8a90d4a19dfe026ead0e5a478db`. Binary run adjacent to the extracted cfg directory, native exit 0 with style diagnostics because no explicit error exit code was set.
- [PMD v7.10.0 release](https://github.com/pmd/pmd/releases/tag/pmd_releases%2F7.10.0), `pmd-dist-7.10.0-bin.zip` SHA-256 `cd676b19dbe87e86f7eed5940a484be2d3ab6a2d1d552e605860ab12fbf05cbb` (native exit 4 for violations).
- [SpotBugs 4.9.3 release](https://github.com/spotbugs/spotbugs/releases/tag/4.9.3), `spotbugs-4.9.3.tgz` SHA-256 `d464d56050cf1dbda032e9482e1188f7cd7b7646eaff79c2e6cbe4d6822f4d9f` (both modes native exit 0; default does not fail on bug findings). Compiled on OpenJDK 21.0.13.1 with debug line data. The native sourcepath is class-root-relative `SpotSample.java` in both reports.

Actual changed/outside line coordinates respectively: JSHint 2/3; Cppcheck 2/6; PMD 3/7; SpotBugs 3/6. JSHint text does not preserve W/E severity, so nonempty text is advisory only; JSHint Checkstyle XML supplies explicit severity and rule. This is an intentionally conservative gate difference, not a support claim for historical FindBugs.
