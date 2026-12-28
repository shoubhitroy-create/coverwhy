# Explain PHPUnit changes with CoverWhy

PHPUnit executes your tests and collects coverage; CoverWhy compares its saved
reports across revisions. Keep PHPUnit's own exit status, assertions and coverage
driver. CoverWhy is an offline advisory companion, not a replacement runner.

## Save both reports per completed run

Use your project's existing trusted PHPUnit invocation. On Windows, use the
installed Composer launcher for your shell. For example on a POSIX shell, from
the project directory, with PHPUnit installed and a configured compatible
coverage driver:

```sh
mkdir -p reports/before
vendor/bin/phpunit --log-junit reports/before/junit.xml --coverage-cobertura reports/before/coverage.cobertura.xml
```

Repeat on the candidate revision, preserving the same options, selection and
source roots, using a separate `reports/after` directory. If changing Git
branches, retain the first report directory outside the worktree or otherwise
ensure it survives the switch. If a test run fails, preserve its own nonzero
status and any reports it actually completed; do not suppress failures just to
collect data. Do not compare stale files or failed partial exports.

For PHPUnit configuration-based exporting, see the official
[CLI options](https://docs.phpunit.de/en/12.5/cli-options.html) and
[XML file reference](https://docs.phpunit.de/en/12.5/xml-configuration-file.html)
for your installed version. Coverage requires a compatible PCOV or Xdebug
configuration; with Xdebug, coverage mode must be enabled. Use Cobertura
rather than Clover or proprietary serialized PHP coverage data.

## Compare locally

Published CoverWhy 0.8.0 supports the following saved-report operations:

```sh
uvx coverwhy@0.8.0 reports/before/coverage.cobertura.xml reports/after/coverage.cobertura.xml --format cobertura --explain
uvx --from coverwhy==0.8.0 coverwhy-tests reports/before/junit.xml reports/after/junit.xml
```

**Historical v0.7.2 safety note:** CoverWhy 0.7.2 can merge distinct files with
the same relative filename in ambiguous multi-root Cobertura reports. Do not
use its coverage-floor verdict for such inputs: retain the native PHPUnit gate
and produce reports with unambiguous file paths (or compare one source root at
a time). v0.8.0 fails affected coverage-floor checks on contradictory or incomplete evidence. Keep the native gate.

From a trusted matching v0.8.0 checkout or installed package, you
can inspect the project configuration and saved snapshots without executing
project code. Replace PROJECT, BASE and HEAD with the actual local paths.

```sh
python -B -m coverwhy_workspace preflight PROJECT --config phpunit.xml --config composer.json
python -B -m coverwhy_workspace scan BASE
python -B -m coverwhy_workspace pair BASE HEAD
```

Use the actual existing config filename, e.g. `phpunit.xml.dist`, not a guessed
file. Composer dependency declarations do not prove reports were configured;
preflight inspects script strings, not dependency metadata. It never resolves
aliases, evaluates scripts, follows discovered output paths, or establishes
whether a report was produced or retained. The planner pairs by structural
facts; identical bytes establish no distinct run. If a report has an unusual
name, use an explicit relative `--only` argument. Keep report filenames
consistent between snapshots.

The same trusted version can summarize two kinds of changes together:

```sh
python -B -m coverwhy_tests_cli changes --tests BASE/junit.xml HEAD/junit.xml --coverage BASE/coverage.cobertura.xml HEAD/coverage.cobertura.xml
```

PHPUnit can record absolute test file paths. If reports were produced in
different checkout directories, supply their actual project roots as recorded
in the XML (not the folders where copied reports now live):

```sh
python -B -m coverwhy_tests_cli changes --tests BASE/junit.xml HEAD/junit.xml --coverage BASE/coverage.cobertura.xml HEAD/coverage.cobertura.xml --base-file-root OLD_PROJECT_ROOT --head-file-root NEW_PROJECT_ROOT
```

These options normalize test identity only; they do not remap coverage paths
or prove the same test selection. If the original roots are unknown, treat
unmatched tests as inconclusive until you investigate.
The browser does not supply these root-mapping options; use the local CLI for
reports with different recorded absolute project roots.

The combined preview is advisory; it does not override PHPUnit's exit code.

## What to look for

- A coverage percentage can rise because fewer executable lines were included,
  not because more were tested.
- A newly skipped, failed or absent test deserves inspection even if the total
  test count stays constant.
- Compare covered and measured line counts, per-file changes, and affected
  tests before drawing conclusions. Unsupported or incomplete evidence should
  not be treated as a pass. No causal link is proved between a particular
  removed test and a line losing coverage without additional evidence.

CoverWhy's Cobertura analysis here compares line coverage, not PHP branch,
path or method coverage. PHPUnit's configuration, filters, suite/group
selection, data provider naming, coverage driver, environment and completed
shards must remain comparable. Retain full native logs for warnings, risky
tests, deprecations, and other outcomes not represented in JUnit. JUnit identity
changes may be ambiguous; do not interpret a renamed test as a proved removal.
Use existing native PHPUnit gates and reports for those details.

Keep reports local, or use your project's approved artifact retention. Reports
may contain source paths, failure messages, and private data. Never share them
unreviewed.
