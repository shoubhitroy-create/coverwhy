# Technical Case Study: Fixing `coverage.py < 7.13.1` `executed_lines` Compatibility (Found on `cj81499/advent-of-code`)

> **Honesty notice:** This defect was discovered during local read-only compatibility testing against a pinned public commit in [`cj81499/advent-of-code`](https://github.com/cj81499/advent-of-code). It is **not** an external integration, endorsement, or user count.

## What Broke
Running CoverWhy `v0.5.0` against the full `cj81499/advent-of-code` test suite (`f4487b853a0e59746a7411e56b79c4628cf321e8`, `2,055 passed, 4 skipped`, Python `3.15.2`, `coverage.py 7.12.0`, `branch_coverage: true`) exited **`2`**:

```text
'src/aoc_cj/__init__.py': line 23 appears in both executed_lines and excluded_lines
```

Instead of weakening validation globally, we inspected the installed `coverage.py 7.12.0` and `7.18.0` source code directly.

## Root Cause (Verified in Upstream `coverage.py` Source)
- In **`coverage.py 7.12.0`** (`results.py:32`), `executed = file_reporter.translate_lines(data.lines(filename) or [])` was **not** intersected with `statements`.
- `Analysis.__post_init__` computed `missing = statements - executed` and `summary.covered_lines = n_statements - n_missing` (`== len(statements & executed)`), while `JsonReporter.report_one_file()` wrote unfiltered `sorted(analysis.executed)`.
- Fixed upstream in **`coveragepy/coveragepy#2105`** (commit `02990a24f560e99ab6ced6125ea3e88f8fb34206`), released in **`coverage.py 7.13.1`** (`results.py:35` now intersects with `& statements`). `coverage.py 7.18.0` also skips PEP 649 `__annotate__` code objects in `sysmon.py:344` and `bytecode.py:41`.

### Exact Breakdown on `aoc.json` (`509` files)

| Category | Count | Details |
| --- | ---: | --- |
| `executed & missing` | `0` | Still rejected in all modes |
| `missing & excluded` | `0` | Still rejected in all modes |
| `statements & excluded` | `0` | Never overlaps |
| `executed & excluded` | `256` files / `295` lines | `244` `if __name__ == "__main__":`, `19` multiline string starts matching ellipsis regex, `16` `@abc.abstractmethod` + `def`, `11` `# pragma: no cover`, `4` `@overload`, `1` `@override` |
| `(executed - excluded) - statements` | `67` files / `202` lines | `186` lines (52 files) PEP 649 class-body bare type annotations (`ast.AnnAssign`, `value=None`); `16` lines (16 files) line-1 module docstrings (`aoc2022/day10.py` has both) |
| `totals.covered_lines` | `11,249` | Exact match vs `sum(len(executed_lines)) = 11,746` (`+497 = 295 + 202`) |

Re-running `executed & statements` directly on `/tmp/cw-demos/aoc/.coverage` dropped overlaps `256 -> 0` and summary mismatches `67 -> 0`.

## The Focused Fix (Strict Validation Preserved)
Implemented consistently across **`coverwhy.py`**, **`pydiff.py`**, and **`docs/index.html`**:

1. Parse `meta.version` (PEP 440-safe regex) and enable legacy handling **only** when `meta.version < 7.13.1` (including `7.13.1` pre-releases such as `7.13.1a1`). Reports from `>= 7.13.1` or with omitted/unparseable `meta.version` retain full strict rejection.
2. **Always reject** `executed & missing` and `missing & excluded` — even in legacy mode.
3. In legacy mode:
   - Strip `excluded_lines` from `executed_lines` (`eff_exec = exec_lines - excl_lines`).
   - When `summary.covered_lines` is present, validate `type(raw_cov) is int and 0 <= raw_cov <= len(eff_exec)` and use `cov = raw_cov`.
   - Keep enforcing exact `summary.num_statements == cov + miss`, `summary.missing_lines == miss`, `summary.excluded_lines == excl_count`, and top-level `totals`.
4. In `pydiff.py`:
   - Reuse `_is_legacy_coverage_py_version()` and `_resolve_coverage_py_entry()` from `coverwhy.py`.
   - Preserve exact per-file totals via optional `PythonLineProfile.covered_counts` and emit an explicit `source_warnings` entry whenever non-statement lines cannot be separated from `executed_lines` without upgrading to `coverage.py >= 7.13.1`.

## Verified Result
- Re-running CoverWhy CLI, `pydiff.parse_coverage_py_lines().to_profile()`, and the browser parser on the full 509-file `aoc.json` report returns **`11,249 / 11,819 (95.18%)`**, `excluded = 1,155` — **exact match** with `coverage.py`'s `totals`.
- Regression tests in `test_python_coverage.py` cover `6.5.0`, `7.12.0`, `7.13.0`, `7.13.1a1` (accepted), `7.13.1`, `7.13.1.post1`, `7.18.0`, `"not-a-version"` (strictly rejected), invalid legacy bounds/overlaps (rejected), and `pydiff` warning/total parity.

*AI assistance disclosure: Investigated, patched, and documented with Antigravity / Codex; root cause and counts were verified directly against the installed `coverage.py 7.12.0` / `7.18.0` source and real `aoc.json` output.*
