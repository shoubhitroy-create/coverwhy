# W16 Multi-CI Configuration Migration Adapter (`scripts/migrate_ci_config.py`)

Offline, preview-only migration adapter and portability planner for moving
existing CI coverage configurations toward CoverWhy. Reuses
[`coverwhy_codecov_migrate.py`](../coverwhy_codecov_migrate.py) directly for
`codecov.yml` instead of duplicating its translation rules.

## Concrete gaps identified in `coverwhy_codecov_migrate`

Reading `coverwhy_codecov_migrate.py` and `docs/codecov-migration.md` showed
that the existing `coverwhy-migrate` tool already provides strict,
conservative translation for a single `codecov.yml` / JSON file, including
refusal of ambiguous patterns, partial-line checks, and secret redaction. The
adapter fills these missing input structures without altering existing files:

- **GitLab CI** (`.gitlab-ci.yml`, `.gitlab-ci.yaml`): `coverage:` regex,
  `artifacts.reports.coverage_report`, `artifacts.reports.junit`,
  `allow_failure`, `rules`/`only`/`except`, block scalars (`|`, `>`), and
  bounded YAML anchors/aliases/merge keys.
- **Jest** (`jest.config.json`, `package.json` `"jest"` key, conservative
  static parse of `jest.config.{js,cjs,mjs,ts,cts,mts}`).
- **Vitest** (conservative static parse of `vitest.config.*` and
  `vite.config.*` with a `test` block, both v1+ `thresholds` and legacy flat
  keys).
- **Python `coverage.py`** (`pyproject.toml` `[tool.coverage.*]`,
  `.coveragerc`, `setup.cfg` `[coverage:*]`), with a strict Python 3.9/3.10
  TOML fallback parser when stdlib `tomllib` is unavailable.
- **Monorepo discovery** strictly under an explicitly passed `--root DIR`,
  with deterministic grouping and ambiguous duplicate-config warnings.
- **Already-migrated detection** (`coverwhy.json`, `.coverwhy.json`, and
  `coverwhy`/`coverwhy-check`/`coverwhy-ci` commands in CI files).
- **Opt-in `--write-dir DIR`** preview output using exclusive creation
  (`O_EXCL | O_NOFOLLOW`) and symlink-directory refusal.

## Usage

```bash
# Single file (dry-run preview, default)
python3 scripts/migrate_ci_config.py codecov.yml --flag-report unit=lcov:lcov.info --json
python3 scripts/migrate_ci_config.py .gitlab-ci.yml --json
python3 scripts/migrate_ci_config.py jest.config.json --json
python3 scripts/migrate_ci_config.py vitest.config.ts --json
python3 scripts/migrate_ci_config.py pyproject.toml --json

# Monorepo discovery under an explicit root directory
python3 scripts/migrate_ci_config.py --root path/to/repo --json

# Opt-in preview export (writes ONLY new files; refuses overwrite or symlinks)
python3 scripts/migrate_ci_config.py --root path/to/repo --write-dir path/to/preview-out --json
```

### Exit codes

| Exit | Meaning |
| --- | --- |
| `0` | Clean preview (all discovered configs migrated cleanly, or already migrated with no conflicts) |
| `1` | Completed preview with warnings, unsupported/partial items, ambiguous duplicate configs, or nothing runnable |
| `2` | Unusable CLI invocation, missing/malformed single-file input, symlink escape, or unsafe/existing `--write-dir` target |

## Adapter mapping rules

| Source | Translated | Classified unsupported / partial |
| --- | --- | --- |
| `codecov.yml` / `.codecov.yml` / `codecov.json` | Delegated verbatim to `coverwhy_codecov_migrate` (exact config, diagnostics, exit code) | All Codecov diagnostics classified into `flags`, `team_policy`, `hosted_only`, `ci_filter`, `path_pattern`, `metric_semantics`, `yaml_feature` |
| `.gitlab-ci.yml` | `artifacts.reports.coverage_report` (`cobertura`) -> proposed `coverwhy.json` evidence check + `coverwhy --format cobertura`; `junit` -> advisory `--tests` note; safe bounded anchor/alias/merge expansion with warnings | `coverage:` regex (`percentage_only_regex` — never invents a threshold), `allow_failure`, `rules`/`only`/`except`, `include`/`extends`, YAML tags (`!reference`), recursive/undefined/excessive aliases, env vars |
| Jest / Vitest | `lines` -> `project.min` + `coverwhy --min-coverage <PCT>`; `branches` -> opt-in `branches.project.min` (with format/counter caveat); literal/glob per-path entries -> `components` | `statements` (unsupported: CoverWhy scores statements only for Go), `functions` (partial: NOT auto-translated because Istanbul/V8 JS function counters may differ from CoverWhy opt-in `lcov`/`jacoco` evidence), negative uncovered-count thresholds, `autoUpdate`, `perFile`, `100`, `provider: 'v8'` warning, dynamic JS expressions (`process.env`, spreads, `mergeConfig`, template interpolation, functional exports) |
| `pyproject.toml` / `.coveragerc` / `setup.cfg` | `fail_under` -> `project.min` + `coverwhy --format coverage-py --min-coverage <PCT>` | `branch=true` blending caveat, `omit` and `exclude_lines` kept in coverage.py (CoverWhy reads saved `coverage.json`), env vars, non-portable/escaping `source` paths |

## Safety invariants

1. **Dry-run by default**: never modifies, renames, or deletes any existing CI
   configuration file.
2. **Exclusive preview writes**: `--write-dir DIR` writes only
   `migration-report.json`, `MIGRATION_SUMMARY.md`, and
   `coverwhy*.migration-preview.json` using `O_CREAT | O_EXCL | O_NOFOLLOW`
   after rejecting symlink target directories and checking all planned targets
   before writing the first file.
3. **Zero network, zero credentials, zero code execution**: never reads
   `os.environ`, never fetches remote GitLab includes or docs, redacts
   secret-like keys/values, and never uses `eval`/`exec` on JS/TS/Python files.
4. **Bounded parsing**: enforces 1 MiB file cap, depth 32, scan cap of 2,000
   files, and YAML alias expansion limits (`64` expansions, `1024` copied
   nodes) to block billion-laughs inputs.
5. **Deterministic and escaped output**: sorted JSON keys/lists, no timestamps
   or random IDs, ANSI/control/workflow-command (`##[`) escaping.
6. **Rollback**: keeping legacy files untouched makes discarding any preview
   a simple deletion of the `--write-dir` directory.

## Verification

```bash
python3 -m unittest test_w16_config_migrate -v
ruff check --select=F,B,W scripts/migrate_ci_config.py test_w16_config_migrate.py
mypy --ignore-missing-imports scripts/migrate_ci_config.py
python3 -c "import ast; ast.parse(open('scripts/migrate_ci_config.py').read(), feature_version=(3, 9))"
git diff --check
git diff --name-status 719a6a5e77f61c19ea8d5892d9757d2e0258dd0a
```
