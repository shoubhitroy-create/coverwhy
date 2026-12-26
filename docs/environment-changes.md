# Diagnose environment drift between saved runs (source preview)

A developer sees "works on my machine" behaviour, but a teammate's or CI's environment differs. This deterministic offline source-preview workflow records a small runtime descriptor on each machine, compares only the recorded facts, checks explicit version/platform constraints, and identifies changed or absent reproducibility evidence. It does not discover all installed software, reproduce the failure, or infer its cause.

## Record the local environment, explicitly

From a **trusted CoverWhy source checkout**, on each relevant machine, using the Python invocation you intend to compare:

```sh
python -B -m coverwhy_environment_changes snapshot > before.env.json
# On the other environment or after a change:
python -B -m coverwhy_environment_changes snapshot > after.env.json
python -B -m coverwhy_environment_changes compare before.env.json after.env.json --json
```

The source-preview command emits a private local JSON descriptor to stdout. Use a new output filename in an appropriate location; your shell's redirection, not the tool, controls whether an existing file is overwritten. Do not include paths or credentials in filenames. Matching descriptors **never** prove identical builds or compatible runs. `snapshot` explicitly captures known OS family, interpreter build/ABI architecture when a known tag is available, pointer width, byte order, Python implementation/version, Python path style, filesystem/preferred/stdout encoding, three current locale categories, and a short allowlist of runtime flags (optimization, isolation, ignore environment, no site, bytecode writing, development, hash randomization enabled, UTF-8 mode). An unrecognized category is `null`. ABI architecture is not a machine-architecture probe (e.g., translated or emulated runtimes); no filesystem case-sensitivity inference is made. The `preferred_encoding` field is Python's effective `locale.getpreferredencoding(False)`, including UTF-8 mode. Locale queries do not change the active locale. Python's stdout encoding and flags may depend on how the interpreter is invoked; compare equivalent invocations.

The allowlist does **not** read or print a hostname, account name, home, current directory, arbitrary paths, IP/MAC address, machine IDs, process lists, environment variables, credentials, dependency inventory or version commands. It does not call a shell, external program, platform.uname, platform.machine or gethostname. Interpreter startup itself is outside this module's control; use a trusted installation. Compare/check consume only explicitly named saved JSON files; neither captures the current host.

### Optional explicit tool and provenance facts

If you already have reliable version facts, lock or artifact digests, and a pre-existing configuration label, write a private declaration file in the exact schema below. Supply actual SHA-256 values from your trusted existing build/lock process, not paths, URLs or credentials. These example values are fictional placeholders for illustration only:

```json
{
  "schema": "coverwhy-environment-declared-v1",
  "tools": {"node": "22.1.0", "npm": null},
  "artifacts": {"built-wheel": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
  "locks": {"project-lock": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"},
  "configs": {"test-scope": "linux-unit"}
}
```

```sh
python -B -m coverwhy_environment_changes snapshot --declared declared.json > before.env.json
```

All four maps are optional, with at most 64 aliases per category. Alias and configuration labels use short lowercase ASCII identifiers (`a-z`, digits, `.`, `_`, `-`, at most 40 characters, start with a letter); common credential-like names are rejected. `null` means unknown. Artifact and lock evidence accepts full lowercase SHA-256 strings or `null`. Tools accept bounded numeric-leading version labels or `null`. The tool does not hash referenced artifact files, read package managers, inspect lockfiles, resolve dependencies, validate credentials or verify the supplied claims. A label is only an equality hint, not an immutable configuration hash. The resulting descriptor contains your explicit declared aliases/values; keep it private. Filtering labels is not a secret detector; never put a secret into a version, alias, label or digest field.

## Compare and interpret

```sh
python -B -m coverwhy_environment_changes compare before.env.json after.env.json
```

Look at differences in platform/encoding/locale/flags, runtime version and declared tool versions, then check changed artifact/lock/config evidence. Distinguish `saved-runtime-record` from `user-declared`: all saved descriptors are unverified, and the latter values are assertions, never executable tool detection. A `missing-baseline` or `missing-candidate` entry is not proof that a tool, lock or artifact was removed, only that its evidence is not supplied in that descriptor. Unknown categories are not treated as equal.

The JSON comparison includes `schema: coverwhy-environment-review-v1`, `kind: compare`, `status`, `advisory_only: true`, counts, runtime rows, declared rows, `provenance_status`, missing provenance categories, `comparison_scope_proven: false`, review suggestions and limitations. A provenance status of `matching-declared-facts` means only that supplied digest/label entries matched. `recorded-mismatch-or-missing` means a recorded value differs or an entry is absent on one side; `inconclusive` means missing categories/unknown values. No provenance state proves compatible scope. Review suggestions address the actual recorded changes; they are not a root cause diagnosis.

Default text or JSON comparison never includes raw artifact/lock digests, raw config labels, opaque tool version labels, private declared aliases, raw paths or host identifiers. `--local-view` includes the aliases only (still no digests/config labels). Numeric versions and allowlisted runtime facts are visible. Review even these private aggregate facts before sharing. In a text report, at most 20 nonmatching rows are displayed, with an omitted count; `--json` gives all retained bounded rows.

## Check an explicit compatibility contract

A separate requirements file can encode known project/toolchain requirements from your own documentation, without executing anything or trying to resolve packages. Example:

```json
{
  "schema": "coverwhy-environment-requirements-v1",
  "requirements": [
    {"target": "python", "op": ">=", "value": "3.9"},
    {"target": "python", "op": "<", "value": "3.14"},
    {"target": "tool", "alias": "node", "op": ">=", "value": "20"},
    {"target": "os_family", "op": "==", "value": "linux"}
  ]
}
```

```sh
python -B -m coverwhy_environment_changes check after.env.json requirements.json --json
```

`python` operates on the saved interpreter version, and `tool` on the supplied alias's asserted version (missing/unknown is inconclusive). Category targets `os_family`, `interpreter_architecture`, `python_implementation`, `path_style`, `filesystem_encoding`, `preferred_encoding` allow only `==` and `!=` against documented category values. The version operators `==`, `!=`, `<`, `<=`, `>`, `>=` compare a **defined numeric subset**, not PEP 440, npm semver, range syntax, markers, or a dependency solver. Up to four release components, each 0 through 999999 without leading zeros, are padded to four components for ordering. An optional leading `v`, and simple `devN`, `aN`, `bN`, `rcN` or `-dev.N`, `-alpha.N`, `-beta.N`, `-rc.N` suffixes fit the order dev < alpha < beta < rc < final for the same release. `3.10` and `3.10.0` share numeric order; `3.13.0rc1` sorts before `3.13.0`, but that does not implement a package manager's prerelease eligibility policy. Unknown versions/build-metadata or post-release labels have no numeric ordering. `exact` instead compares the spelling of a supported bounded version label, including an opaque label, and does not imply resolver equivalence. Opaque values remain hidden in output. Unsupported numeric predicates are rejected, not silently ignored. All predicates are evaluated independently, and there are at most 256.

Statuses: comparisons are `recorded-drift`, `inconclusive` (no recorded drift but insufficient evidence), or `no-recorded-drift`. Checks are `recorded-requirement-mismatch`, `inconclusive`, or `recorded-requirements-met`; individual rows `met`, `not-met`, or `unknown`. Invalid input is `invalid-input`. Exit 0 indicates an advisory result, **including a mismatch**; exit 2 indicates invalid/unavailable input or output error. There is no build/install/upgrade/default policy gate. A met numeric predicate or an identical environment descriptor cannot certify software compatibility or compliance.

## Input limits and safety

The saved inputs are explicitly selected regular UTF-8 JSON files, at most 256 KiB each. Duplicate keys, floating/non-finite or oversized numeric tokens, unknown schemas and invalid types are rejected. The existing workspace safe-open boundary rejects linked/special/private-named paths, network/stream paths and many concurrent-change cases; use stable local files. It cannot detect every mapped or hostile filesystem or race. This tool performs no directory scan, package execution, network access, automatic fix, file overwrite, or environment changes. The doctor/platform integrator may expose this as an optional source-preview interface; publication is a separate decision. See [the synthetic example](../examples/environment-changes/README.md) for a reproducible command demonstration.
