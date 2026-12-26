# Find reports before comparing them

This standalone candidate works from a **trusted CoverWhy source checkout**
with Python 3.9+ and the standard library. Use local files. No network, build,
project script or Git command is needed. Run these from the checkout, not
from an unfamiliar project where Python could import local code. Use the
project directory as the argument. The optional `-B` suppresses bytecode
cache writes by Python itself.

## First minute

```sh
python -B -m coverwhy_workspace scan examples/workspace-kits/python/head
python -B -m coverwhy_workspace pair examples/workspace-kits/python/base examples/workspace-kits/python/head
```

Expect two reports and two separate comparisons. The coverage command compares
executable lines. The test command compares JUnit records. The [five kits](../examples/workspace-kits/README.md)
include exact transcripts, producer versions and the reason one .NET pair
needs extra care. The printed commands require a trusted CoverWhy 0.7.1
installation on PATH. The planner never runs them.

For a real project, replace PROJECT with a local path.

```sh
python -B -m coverwhy_workspace scan PROJECT
python -B -m coverwhy_workspace preflight PROJECT
python -B -m coverwhy_workspace preflight PROJECT --config pyproject.toml
python -B -m coverwhy_workspace scan PROJECT --only build/custom.xml
```

1. If nothing was found, inspect the hints. For example, with pytest-cov
   installed, use your usual trusted test invocation with
   `--cov-report=xml:coverage.xml` alongside your coverage options.
   Python's binary .coverage file needs an export such as `coverage json`.
2. Save the completed run's reports separately under BASE. Keep the relative
   module and suite paths. Retain the raw reports even if you create an index.
3. After the change, repeat the same test selection with equivalent settings
   and save the new reports under HEAD. Use separate, stable directories.
4. Run `python -B -m coverwhy_workspace pair BASE HEAD`. Check the run
   revisions, operating system, compiler, filters, source roots, dependencies,
   shard list and completion before choosing a command. Paths and timestamps
   cannot prove which tests ran. No time-based pairing or implicit merging.

## Optional provenance

Use an existing directory OUTSIDE both snapshots. Paths below assume that
BASE, HEAD and NOTES already exist. Choose a new output name each time.

```sh
python -B -m coverwhy_workspace manifest BASE --output NOTES/base.cw.json --label before --tool pytest --config-id linux-unit
python -B -m coverwhy_workspace manifest HEAD --output NOTES/head.cw.json --label after --tool pytest --config-id linux-unit
python -B -m coverwhy_workspace pair BASE HEAD --base-manifest NOTES/base.cw.json --head-manifest NOTES/head.cw.json --json
```

Run facts are optional public assertions. Use `--commit` for a 40- or
64-digit hexadecimal revision. Unknown fields stay null. No Git directory,
environment credentials or repository history is queried. The manifest
contains relative filenames and hashes, so review it before sharing.
It does not contain the reports, absolute roots, authors or timestamps.
Do not put private data in labels or paths. An index is not signed or a
proof of authenticity. A mismatched inventory, conflicting tool or config
identifiers, or an incomplete scan blocks all proposed commands.
Use the same selection when replaying a manifest made with `--only`.

## What is inspected

- Discovery looks for Go coverprofiles, coverage.py JSON, LCOV, Cobertura
  and JUnit. Conventional examples include `coverage.out`, `coverage.json`,
  `coverage/lcov.info`, `coverage.cobertura.xml`, `junit.xml` and
  `target/surefire-reports/TEST-*.xml`. Also look under Gradle
  `build/test-results` and .NET `TestResults`. Generic XML, JSON, info,
  out and text names are considered under report directories or with report
  markers. Native .lcov, .cov, .coverprofile, .junit and .cobertura suffixes
  are also candidates. A name alone never qualifies a file. Repeated
  `--only` selects specific relative files, including atypical names and
  files under ignored dependency or cache trees. Do not pass a folder or a
  parent traversal. In pair mode each selection applies to both sides.
- The parser uses the 0.7.1 validators, including the internal strict JUnit
  reader for in-memory data. It rejects empty JUnit suites, inconsistent
  totals, unsupported encodings and incomplete line records. JaCoCo, TRX,
  Istanbul JSON, native .coverage and OpenCover are outside this interface.
  See [formats](formats.md) for producer caveats.
- Preflight defaults to .github/workflows YAML, .gitlab-ci.yml,
  azure-pipelines.yml and .circleci/config.yml (also .yaml). Repeated
  `--config` replaces this set. Select known files, e.g. package.json,
  pytest.ini, pyproject.toml, pom.xml, build.gradle or a .csproj. Static
  lexical hints do not expand variables or interpret scripts, templates
  or YAML. An artifact step does not establish baseline retention. Confirm
  the path, revision and expiry independently. Only fixed hints are shown.
  Report generation and storage remain under the developer's control.

## Limits and safety boundary

| Per tree | Default | Allowed |
|---|---:|---:|
| `--max-depth` below root | 8 | 0–32 |
| `--max-entries` including directories | 10000 | 1–100000 |
| `--max-mib` per report | 8 | 1–32 |
| `--max-probes` candidate reads | 64 | 1–256 |
| `--max-seconds` elapsed budget | 15 | 1–120 |

Hard caps include 64 MiB of input per tree, 1 MiB per inventory and 256 KiB
per config (4096 lines up to 4096 characters each). A report parser runs
in a fresh isolated Python process with a timeout of the lesser of remaining
time and max(5 seconds, one third of the tree budget). Linux also caps its
address space at 384 MiB. XML and numeric token limits and a 500000-token
approximation for coverage JSON may reject large legitimate reports. The
wall budget is checked between operations. It cannot interrupt blocked OS
I/O or guarantee process startup time. Omission counts describe observed
entries or limit events, never an estimate of unseen descendants. A directory
that cannot be enumerated within budget is skipped rather than sampled.
Sorted results are stable for unchanged inputs within budget.

Use a stable local filesystem. No UNC roots, device names, streams, linked
ancestors, directory links, hard-linked report files or special inputs.
POSIX uses directory descriptors and no-follow opens. Windows uses held
directory handles and reparse checks. Neither mapped network volumes nor
bind mounts are detected automatically. Do not use hostile mounts, or allow
other writers to rearrange the workspace or destination during a scan.
Identity, size and modification checks catch many races without providing an
atomic snapshot. Recheck inputs before using a command.

Known credential paths, VCS data and control characters are excluded, even
with explicit selection. A secret disguised as a report cannot be identified
by filename alone. Limit scope to dedicated report directories. No raw report
text, exception messages or config values are printed. Only manifest mode
creates an output, exclusively creating a new .cw.json file in a selected
existing directory outside the input tree. A failed write may leave a partial
new file. No file is overwritten. See the [integration contract](workspace-contract.md).
