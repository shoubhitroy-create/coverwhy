# W16 Pre-flight Setup Doctor and Error Guidance

`scripts/setup_doctor.py` is a standalone, stdlib-only, Python 3.9+ integration-layer
pre-flight diagnostic adapter. It inspects **only** explicitly passed inputs,
installed toolchains on `PATH`, read-only Git metadata, saved report
format/freshness/path-mapping checks, and CoverWhy CLI syntax.

It does **not** replace `coverwhy_doctor.py`, `coverwhy_ci_doctor.py`, or
`coverwhy_workspace`. Where those modules already exist, `scripts/setup_doctor.py`
reuses them read-only (`coverwhy_workspace.formats.identify`,
`coverwhy_workspace.preflight.analyze`, `coverwhy._unsupported_coverage_json_hint`,
`coverwhy._nuget_input_kind`, `coverwhy._nuget_package_guidance`, and
`coverwhy.parse_profile` / `cobertura.parse_cobertura` for path-key extraction).

---

## Gap Analysis vs Existing Doctors

| Capability | `coverwhy_doctor.py` (`coverwhy-doctor-v1`) | `coverwhy_ci_doctor.py` | `coverwhy_workspace/preflight.py` | `scripts/setup_doctor.py` (`coverwhy-preflight-doctor-v1`) |
| --- | --- | --- | --- | --- |
| Saved-report byte parsing & pair planning | Yes (isolated worker) | No (CI logs/Jobs API) | No | Reuses `coverwhy_workspace.formats.identify` read-only |
| Installed toolchain & version detection (`python`, `pip`, `uv`, `pytest`, `coverage`, `node`, `go`, `javac`, `dotnet`, `gcc`, `git`, `coverwhy_cli`) | Explicitly excluded | No | No | Yes (graceful when missing / empty `PATH`) |
| Git root vs `--project`/`cwd`, branch, `HEAD` SHA, dirty/clean, shallow clone | No | No | No | Yes (read-only `git`, safe env, no credential prompts) |
| Stale report detection (mtime vs `HEAD` commit & source files) | No | No | No | Yes, explicitly labeled `heuristic_inference` |
| Path-mapping diagnostics (Windows backslashes, case mismatches, nested prefix, bad `--base-report-root`/`--head-report-root`) | No | No | No | Yes (`observed_fact` + `heuristic_inference` separated) |
| Wrong checkout / report outside project root / symlink escape | Safe-open boundary | Manifest relative paths | No | Explicit check vs `--project` root |
| Unsupported producer guidance: V8 raw JSON, Istanbul summary-only, binary `.coverage` SQLite, JaCoCo/Clover without `--diff`, HTML, binary garbage | Coverlet/LLVM/OpenCover/NuGet hints | No | Static config hints only | Reuses existing hints + adds V8, Istanbul summary, `.coverage` SQLite, JaCoCo/Clover `--diff`, HTML, binary, misnamed extension |
| Missing baseline & optional JUnit distinction | Single-report & pair flow | N/A | No | Explicit `missing_baseline` warning vs `missing_base_file` error vs `junit_optional_omitted` info |
| CLI flag syntax validation & real `--validate-commands` subprocess | Explicitly never runs commands | Never runs commands | Never runs commands | Yes (`--help` flag check + safe read-only subprocess; skips mutating flags like `--html`) |
| Nonzero native test exit preservation (`--native-exit-code`) | No | No | No | Yes (always blocking exit `1`, never masked) |
| Home-path and token redaction (`--redact`) | Withholds paths by default; `--local-view` reveals | `--support` withholds identifiers | Fixed hints only | Explicit `--redact` for home dirs and common token patterns |

---

## Usage

```sh
python3 -B scripts/setup_doctor.py \
  --project /path/to/repo \
  --config /path/to/repo/pyproject.toml \
  --base /path/to/base/coverage.json \
  --head /path/to/head/coverage.json \
  --junit /path/to/head/junit.xml \
  --cli /path/to/coverwhy.py \
  --validate-commands \
  --json \
  --redact
```

Check a proposed CoverWhy CLI invocation for unknown flags or invalid flag combinations:

```sh
python3 -B scripts/setup_doctor.py \
  --cli coverwhy.py \
  --check-command "coverwhy.py --format jacoco base.xml head.xml" \
  --validate-commands
```

Preserve a failing native test exit code:

```sh
python3 -B scripts/setup_doctor.py \
  --base base.json \
  --head head.json \
  --native-exit-code 1
```

### Arguments

| Flag | Purpose |
| --- | --- |
| `--project DIR` | Explicit project directory to inspect (Git root check, emptiness, bounded source mtime scan, symlink escape check). |
| `--config PATH` | Explicit config file to inspect statically (reuses `coverwhy_workspace.preflight` for known config filenames). |
| `--base PATH` | Explicit baseline report file. |
| `--head PATH` | Explicit candidate report file. |
| `--junit PATH` | Optional JUnit XML test report file. Omitting emits `info`; passing a missing file emits blocking `error`. |
| `--cli PATH` | Explicit `coverwhy` executable or `coverwhy.py` script path (falls back to `PATH`, then repo-local `coverwhy.py`). |
| `--check-command CMD` | Repeatable CoverWhy command string parsed with `shlex.split` (never executed via a shell). |
| `--validate-commands` | Executes read-only subprocess checks against the selected CoverWhy CLI (`--help`, safe `--check-command` args, or `--json --explain base head`). Skips mutating flags such as `--html`. |
| `--native-exit-code INT` | Exit code from the native test runner. Any nonzero value produces a blocking `native_test_failed` error. |
| `--base-report-root PREFIX` | Checks whether the given prefix matches paths in `--base`. |
| `--head-report-root PREFIX` | Checks whether the given prefix matches paths in `--head`. |
| `--json` | Deterministic JSON output (`coverwhy-preflight-doctor-v1`, sorted keys, ASCII-safe, no wall-clock run timestamp). |
| `--redact` | Redacts `$HOME` / generic user home paths and common token/secret patterns. |

---

## Exit Codes

| Exit Code | Meaning |
| --- | --- |
| `0` | No blocking setup error (`status` is `ok` or `warning`). Advisory warnings may still exist; **never** treat exit `0` as proof that tests passed or that reports are semantically complete. |
| `1` | One or more blocking pre-flight errors (`status` is `blocked`): malformed/unsafe path, symlink escaping `--project`, missing explicit file/dir/CLI, unsupported/invalid/empty/binary report, incompatible base/head signatures, bad `--base-report-root`/`--head-report-root`, unknown CLI flag or invalid combo, failed `--validate-commands` subprocess, or nonzero `--native-exit-code`. |
| `2` | Invalid doctor CLI arguments or usage error (`argparse`). |

---

## JSON Schema (`coverwhy-preflight-doctor-v1`)

Every emitted JSON object contains:

- `schema`: `"coverwhy-preflight-doctor-v1"`
- `advisory_only`: `true`
- `completeness_guaranteed`: `false`
- `blocking`: boolean (`summary.errors > 0`)
- `exit_code`: `0` or `1`
- `status`: `"ok"` | `"warning"` | `"blocked"`
- `redacted`: boolean
- `inputs`: echo of explicitly provided arguments
- `project`: `{exists, is_empty, path}`
- `toolchains`: map of `python`, `pip`, `uv`, `pytest`, `coverage`, `node`, `go`, `javac`, `dotnet`, `gcc`, `git`, `coverwhy_cli`
- `git`: `{available, in_repo, git_root, cwd_matches_git_root, project_matches_git_root, branch, head_sha, head_commit_timestamp, dirty, dirty_count, shallow}`
- `config`: static config inspection summary or `null`
- `reports`: `{base, head, junit}`
- `path_mapping`: `{backslashes_count, backslashes_sample, base_count, base_prefix_matches, case_mismatches_count, case_mismatches_sample, head_count, head_prefix_matches, overlap_count, prefix_hint}`
- `command_validations`: list of `{command, executed, exit_code, mode, status}`
- `findings`: deterministically sorted list of `{id, severity, basis, subject, message, remediation}`
- `summary`: `{errors, warnings, info, observed_facts, heuristic_inferences}`
- `native_exit_code`: integer or `null`
- `limitations`: explicit honesty statements

Every finding strictly separates `basis`:
- **`observed_fact`**: directly measured condition (missing file, exit code, binary header, incompatible signature, backslash path, case mismatch, invalid flag, Git state).
- **`heuristic_inference`**: timestamp- or prefix-based inference that can have false positives (report mtime older than `HEAD` commit or newest source file, suggested common directory prefix stripping).

Notice that `stale_report_vs_head_*` and `stale_report_vs_source_*` intentionally inspect `head` and `junit` (not `base`), because a baseline report is expected to come from an earlier revision.

---

## Safety and Non-Mutation Guarantees

- Zero network calls.
- Zero credential reads or Git remote URL exposure.
- Zero scanning of private home directories or unrequested directories.
- Zero writes to `--project` or anywhere else (all subprocess calls use `PYTHONDONTWRITEBYTECODE=1` / `-B` and `shell=False`).
- Mutating CoverWhy flags (`--html`) are never executed during `--validate-commands`.
- Path validation rejects NUL bytes, control characters, `..` traversal, Windows device/UNC namespaces, alternate data streams, reserved Windows device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1..9`, `LPT1..9`), and symlinks escaping `--project`.
- Bounded reads: 32 MiB max per report, 128 KiB max per config, 2,000 max entries / depth 6 for source mtime scan.

---

## Limitations

1. A syntactically valid report does **not** prove all tests executed or that all CI shards were collected.
2. File modification times (`mtime`) are heuristic signals only and can shift due to `git checkout`, archive extraction, CI caching, or clock skew.
3. `--validate-commands` only invokes the selected CoverWhy CLI (read-only); it never executes project test suites or arbitrary commands from config files.
4. Saved-report analysis and policy gates remain owned by `coverwhy.py`, `coverwhy_doctor.py`, and `coverwhy_ci_doctor.py`.
