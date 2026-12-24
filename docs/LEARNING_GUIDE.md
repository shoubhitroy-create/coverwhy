# CoverWhy Maintainer Learning Guide

A practical, repo-grounded programme to understand, debug, review, and explain every part of CoverWhy without relying on an AI assistant. All line citations are anchored to commit `668b376e` (`main`).

> **Note:** This guide is a curriculum, not proof of completion. Check off an item in the diagnostic checklist only after you can do it independently from the terminal.

---

## Part 1 — Two-Hour Accelerated Technical Overview

| Block | Time | Read / Run | Goal |
| --- | ---: | --- | --- |
| 1. The core problem & math | 20 min | [`docs/case-studies/spf13-cast.md`](case-studies/spf13-cast.md), `coverwhy.py:465-533` | Explain why `87.90% -> 90.07%` happened while covered statements fell by `42`, and derive `impact_pp = 100 * ((c - a) - (x/n) * (d - b)) / m`. |
| 2. Parsers & metrics | 25 min | `coverwhy.py:73-117` (Go), `coverwhy.py:147-262` (Python) | Explain packed Go block keys/values, why Go statements != Python lines, and why `coverage.py < 7.13.1` needed version-gated compat. |
| 3. Exact thresholds & exit codes | 15 min | `coverwhy.py:677-762`, `coverwhy.py:1200-1232` | Explain `parse_threshold`, `_distinct_values`, `head_only_totals`, and `0`/`1`/`2` exit codes. |
| 4. Source-aware diff (`pydiff.py`) | 25 min | `pydiff.py:250-594`, `pydiff.py:630-753`, `pydiff.py:1006-1120` | Explain rename tracking, patch-to-head source verification, AST multiline mapping, and why unmapped lines withhold `%`. |
| 5. Security & cached baselines | 25 min | `baseline.py:472-741`, `baseline.py:758-1002`, `summary.py:20-53`, `action.yml` | Explain zip-bomb spoofed-header protection, cross-origin auth stripping, `env:` passing, `python3 -I`, and CSP. |
| 6. Browser parity & tests | 10 min | `docs/index.html:324-405`, `tests/browser.py`, `test_python_coverage.py` | Run `python3 -m unittest` and `tests/browser.py` and trace one value end-to-end. |

---

## Part 2 — Hands-On Repo Exercises

1. **Trace a misleading jump:** Run `python3 coverwhy.py examples/base.out examples/head.out --json` and verify by hand that `impact_pp` sums to `delta_pp`.
2. **Trigger exact-threshold failure:** Construct a tiny Go profile with `19999/25000` (`79.996%`) and run `--min-coverage 80`; trace `_distinct_values()` (`coverwhy.py:698-705`).
3. **Break `coverage.py` version gating:** Copy `examples/python-base.json`, insert an overlap between `executed_lines` and `excluded_lines`, and test with `meta.version = "7.12.0"` vs `"7.13.1"` vs omitted.
4. **Trace a multiline short-circuit case:** Run `test_pydiff_semantics_review.py` with `coverage.py` installed and explain why CoverWhy refuses to mark an unreached continuation line as covered.
5. **Inspect a zip-bomb test:** Read `_LyingZipInfo` in `test_baseline.py` and verify which lines in `baseline.py:726-734` stop it.
6. **Verify browser/CLI parity:** Open `docs/index.html` offline with browser DevTools Network tab open, load `examples/python-base.json` and `examples/python-head.json`, confirm **0** network requests, and compare JSON download against CLI `--json`.

---

## Part 3 — 30 Technical Interview Questions & Model Answers

### Core Accounting & Formats (1–8)
1. **Why can headline coverage go up when fewer statements are covered?**
   Because `y/m > x/n` whenever the denominator `m` shrinks faster proportionally than covered count `y` (e.g., `spf13/cast`: `523/595 = 87.90% -> 481/534 = 90.07%`).
2. **What is the exact `impact_pp` formula and why does it sum to `delta_pp`?**
   `100 * ((c - a) - (x/n) * (d - b)) / m` (`coverwhy.py:475`). Summing over all files yields `sum(c-a) = y-x` and `sum(d-b) = m-n`, so numerator becomes `(y-x) - (x/n)*(m-n) = y - x*m/n`, which divided by `m` equals `y/m - x/n`!
3. **Why does CoverWhy convert `Fraction` to `float` only at output (`coverwhy.py:481`)?**
   To prevent cumulative binary floating-point rounding drift during summation and threshold comparisons.
4. **Why does CoverWhy reject comparing a Go coverprofile to a Python `coverage.py` JSON?**
   Go tracks syntactic **statement blocks**; Python tracks **executable lines**. Different denominators/units are incomparable (`exit 2`).
5. **How does `parse()` (`coverwhy.py:73-117`) deduplicate Go cover blocks cheaply?**
   Per-file dicts pack `(start_line, start_col, end_line, end_col)` into one 64-bit integer `(a<<48)|(b<<32)|(c<<16)|d` (tuple fallback when `>= 65536`, lines `92-95`), and `(size << 1) | seen` (`lines 96-97`). Duplicate ranges must agree on `size` (`102-103`) and OR their `seen` bit (`104-105`).
6. **Why did that cut 1M-block CLI peak RSS by 82.7% (`531.62 MB -> 92.18 MB`)?**
   Streaming lines via `read_profile()` (`coverwhy.py:339-349`) avoids holding the whole file + line list in RAM, and packing integers avoids allocating millions of 5-element tuples and duplicate path strings.
7. **What happens in directory mode when an unrelated JSON like `package.json` is present?**
   Valid non-coverage JSON files are skipped with a stderr warning so they don't break scans or pollute scope, while malformed coverage reports still fail (`exit 2`).
8. **Why do zero-measurable files like `__init__.py` show `N/A` instead of `0%` or `100%`?**
   `0/0` has no defined percentage; printing `0%` penalizes empty package markers and `100%` invents coverage.

### Python `coverage.py` & Thresholds (9–14)
9. **What caused the `cj81499/advent-of-code` `executed_lines` / `excluded_lines` overlap?**
   In `coverage.py < 7.13.1` (`results.py:32`, fixed in `coveragepy/coveragepy#2105`), `executed` was not intersected with `statements` before JSON export, so executed excluded lines (`if __name__ == "__main__":`, `abstractmethod`) and non-statement lines (PEP 649 annotations, line-1 docstrings) appeared in `executed_lines` while omitted from `summary.covered_lines`.
10. **Why didn't we simply allow `executed_lines & excluded_lines` globally?**
    Because `coverage.py >= 7.13.1` guarantees disjoint sets; weakening validation globally would hide corrupted or forged reports. Gating on `_is_legacy_coverage_py_version(meta)` (`coverwhy.py:152-162`) keeps strict mode intact.
11. **Why wasn't stripping `excluded_lines` alone enough for `aoc.json`?**
    67 files / 202 lines remained in `(executed - excluded) - statements` (186 PEP 649 annotations + 16 module docstrings), so `summary.covered_lines` still had to be accepted within `0..len(eff_exec)` (`coverwhy.py:201-207`).
12. **What does CoverWhy do when `meta.branch_coverage` is `true`?**
    Sets `branch_data_present=True`, compares **executable lines only**, and prints an explicit notice rather than mixing `coverage.py`'s blended line+branch `percent_covered`.
13. **Why does `parse_threshold()` (`coverwhy.py:677-689`) reject `80_0`?**
   Python's `Fraction("80_0")` accepts underscore digit separators (since PEP 515), which is confusing/unexpected in CLI threshold inputs.
14. **How does `evaluate_thresholds()` prevent a new 0%-covered module from sneaking past `--min-coverage` in directory mode?**
   Checks `head_only_totals` (`coverwhy.py:750-758`) so newly added reports are evaluated against `--min-coverage` too.

### Source-Aware Diff (`pydiff.py`) (15–20)
15. **Why can equal counts (`2/4 -> 2/4`) still hide a regression?**
    Base could cover lines `{1,2}` and head `{3,4}` — a complete coverage swap with net delta `0`. Count-only mode warns *"Line identity is unknown without source/diff data."*
16. **How does `pydiff.py` avoid marking a comment or unmapped added line as `100%` covered?**
    `_summarize_rows()` (`pydiff.py:936-954`) sets `changed_line_coverage_pct = None` whenever `changed_unmapped > 0` or no changed executable lines map to coverage data.
17. **What does `--source-root` verify before using AST multiline mapping?**
    `_safe_source_file()` (`pydiff.py:630-649`) blocks path traversal/symlinks; `_candidate_source()` (`pydiff.py:797-834`) rejects candidate files whose content disagrees with patch additions/context lines (catching stale checkouts).
18. **Why do short-circuit multiline expressions stay unmapped?**
    Python's `coverage.py` line trace records only that the enclosing statement started, not whether every continuation operand executed.
19. **How are Git renames handled in `_scope_changed()` (`pydiff.py:957-971`)?**
    Renamed files are paired when both sides are measured, preventing a pure rename from looking like a simultaneous deletion + addition.
20. **Why is `--diff` rejected on Go coverprofiles?**
    Go profiles measure AST statement blocks (`line.col,line.col`), not line-level Python executable statements.

### Security, `baseline.py` & GitHub Actions (21–27)
21. **Why must `action.yml` pass inputs via `env:` instead of `${{ inputs.head }}` inside `run:`?**
    Direct `${{ ... }}` interpolation enables shell command injection on untrusted PR titles/paths/inputs. `env:` keeps values as literal strings.
22. **Why does `action.yml` run `python3 -I "$GITHUB_ACTION_PATH/summary.py"`?**
    Isolated mode (`-I`) prevents an untrusted PR workspace containing `coverwhy.py` or `json.py` from shadowing stdlib or action modules on `sys.path`.
23. **How does `baseline.py` prevent spoofed-header zip bombs?**
    `_safe_extract_bundle_zip()` (`baseline.py:684-741`) enforces `MAX_ARCHIVE_ENTRIES = 8`, rejects symlinks/special Unix modes/duplicates/zip-slip, checks declared `info.file_size`, **and** tracks real streamed decompressed bytes (`total_copied`, `lines 726-734`).
24. **Why does `baseline.py` strip `Authorization` on cross-origin redirects?**
    `_SafeCrossOriginRedirectHandler` (`baseline.py:663-681`) prevents leaking the GitHub token to third-party storage hosts (e.g. Azure Blob/S3 signed artifact URLs).
25. **Why does `baseline.py` refuse `restore-keys:` prefix matching and `"latest"` artifacts?**
    A PR diffed against a stale commit silently hides real regressions or invents fake gains. Exact 40-char commit-SHA keys + manifest binding guarantee provenance.
26. **How does CoverWhy prevent XSS in HTML reports and `GITHUB_STEP_SUMMARY`?**
    Every profile-derived string passes through `html.escape(str(value), quote=True)` (`coverwhy.py:900-901`) / `_cell()` (`summary.py:39-41`, stripping `\r`/`\n` and escaping `|`), `docs/index.html` uses `textContent` DOM builders (`lines 187-193`), and HTML exports enforce CSP `default-src 'none'`.
27. **How are exit codes standardized across `coverwhy.py`, `baseline.py`, and `summary.py`?**
    All three CLIs reserve exit `0` for pass (or verified/fallback), exit `1` for policy/threshold/`--strict-scope` failures, and exit `2` for invalid input, incompatible formats, or `OSError` (`coverwhy.py:1217`, `baseline.py:1224`, and `summary.py`'s `_fail()`).

### Testing, Tradeoffs & Engineering Judgement (28–30)
28. **Why is mutation testing stronger than line coverage alone?**
    A test suite can hit 100% of lines while asserting nothing. Killing mutants (like flipping `legacy = True` or dropping `covered_counts`) proves the tests actually catch the bug.
29. **Name three situations where another tool is objectively better than CoverWhy.**
    (a) Single-profile Go `100%` gate (`awk` or `covblocks` is simpler); (b) org-wide PR comment threads, badges, and historical trends (Codecov/Coveralls); (c) Cobertura XML/LCOV/JS/branch-level diff coverage (`diff-cover` / `octocov`).
30. **Why is `publish-pypi.yml` restricted to non-draft, non-prerelease `refs/tags/v*` tags + OIDC?**
    Prevents accidental or unreviewed branch pushes from publishing production packages and eliminates long-lived PyPI API secrets.

---

## Part 4 — Self-Verification Diagnostic Checklist

Check a box only after demonstrating it unaided:
- [ ] Explain the `spf13/cast` result without notes (`+2.176 pp`, `-42` covered statements).
- [ ] Diagnose an `executed_lines & excluded_lines` error by checking `meta.version` first.
- [ ] Run `python3 -m unittest`, `ruff`, `mypy`, `tests/browser.py`, and `twine check --strict` from scratch.
- [ ] Write a minimal anonymized regression fixture + verify it fails before the fix and passes after.
- [ ] Audit a GitHub Actions workflow for `${{ ... }}` injection, missing `persist-credentials: false`, and mutable tags.
- [ ] Explain clearly when to tell a developer *not* to use CoverWhy.
