# Workspace integration contract · schema 1

[User guide](workspace-discovery.md) · [Producer examples](../examples/workspace-kits/README.md)

This is an optional discovery step for a future CLI. No change to packaging,
commands, CI, browser or diagnostic engines is required. From a trusted checkout
call the module with an argument array, capture stdout and stderr separately,
and set `shell=False`. Use the same trusted working directory for relative
arguments. The candidate is absent from the published wheel.

```sh
python -B -m coverwhy_workspace scan examples/workspace-kits/go/head --json
python -B -m coverwhy_workspace pair examples/workspace-kits/go/base examples/workspace-kits/go/head --json
python -B -m coverwhy_workspace preflight . --config pyproject.toml --json
```

## Responses

Successful stdout with `--json` is one object. Every response has integer
`schema: 1`, string `kind`, boolean `partial` and `omitted`. The latter is a
map of reason to count, or two such maps in base, head order for a pair.
CLI output includes a plain `guidance` string. Do not branch on prose.
Unknown response fields can be ignored. Reject unknown schema versions.

| Kind | Additional fields |
|---|---|
| scan | `reports` sorted by relative path |
| inventory | Same report list plus `run`. The saved file omits CLI guidance. |
| pair | `matches`, `warnings` (strings), `runs` (base and head metadata) |
| preflight | `configs` sorted by path. Each contains path, commands, outputs, retention and guidance. Commands are detected runner labels. Outputs are format IDs. Guidance is a list of hints. Retention is unknown, artifact-hint or report-upload-hint. |

A report has a slash-separated relative `path`, integer byte `size`,
lowercase hexadecimal `sha256` of the exact file, `format`, `unit` and
`mode`. Go uses `go`, `statements` and set, count or atomic. The formats
`coverage-py`, `lcov` and `cobertura` use lines. JUnit uses `junit` and tests.
All non-Go modes are null. Units are discovery labels, never conversion rules.

Run metadata has four nullable strings, `label`, `commit`, `tool` and
`config_id`. The revision has 40 or 64 hex digits. Other values allow
1–80 ASCII letters, digits, spaces and `_.@+-`. These facts are user claims.
An empty saved inventory is valid and has this shape.

```json
{
  "schema": 1, "kind": "inventory", "partial": false,
  "omitted": {}, "reports": [],
  "run": {"label": "before", "commit": null, "tool": null, "config_id": null}
}
```

The reader only uses inventory entries to cross-check a new live scan.
It never opens a file named by inventory data. Report list order and
fields must agree exactly. A mismatch, partial scan or contradictory
supplied tool/configuration blocks commands. Different revision IDs are
expected and do not establish compatible scope.

## Consumer decision

A match has nullable relative paths `base` and `head`, a string `reason`,
a `status` and nullable string array `argv`. Here is one POSIX example.

```json
{
  "base": "coverage.out", "head": "coverage.out",
  "status": "exact", "reason": "same relative path, format, unit and mode",
  "argv": ["coverwhy", "--", "before/coverage.out", "after/coverage.out"]
}
```

- **exact** means identical path, format, unit and mode. Identical bytes
  across snapshots leave argv null. Confirm the snapshots are comparable.
- **plausible** requires a unique basename match within the same format,
  unit and mode, with only one report of that signature on each side.
  A changed location still needs human verification.
- **ambiguous** includes duplicates within a snapshot or insufficient
  path evidence. **incompatible** identifies a same-path format, unit or
  mode change. **unmatched** identifies an unpaired report.
- **blocked** suppresses an otherwise exact suggestion after a warning.
  Only exact matches can contain commands. No diagnostic verdict is returned.

Use paths to display choices. Never automatically execute a plan. Revalidate
the two files and let the user confirm run provenance before dispatching to
a trusted engine. `argv` uses the caller's root arguments and can include
absolute paths. It is local UI data. Only the manifest is intended for export.
Text command rendering targets POSIX shells and Windows PowerShell, not cmd.exe.
The PowerShell renderer suppresses smart-quote paths. Do not interpret any
report-derived strings as markup or workflow instructions.

| Exit | Meaning |
|---|---|
| 0 | Completed. May include zero reports, skipped unsupported files, or matches that need review. |
| 1 | Scan limit, read problem or inventory warning. Inspect partial and warnings. |
| 2 | Argument, path, metadata, destination or input error. Runtime JSON errors have schema and error on stderr. Argument syntax errors use argparse text. |

## Proposed handoff

Let the future onboarding owner offer discovery when no explicit files are
provided. Keep manual input available. Validate the private testhealth reader
adapter against any engine refactor before enabling integration. A packaging
change, dispatcher and any browser equivalent are separate decisions.
