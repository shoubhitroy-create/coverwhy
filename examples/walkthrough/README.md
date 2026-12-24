# 60-Second Walkthrough Examples (Real `coverage.py` & `go test` Reports)

Every report in this directory was generated from real `coverage.py` (`7.18.0`) and `go test -coverprofile` (`go1.24.3`) runs via [`generate.py`](generate.py). Zero synthetic JSON hand-editing is involved.

To regenerate locally (requires `coverage` in your Python environment, plus `go` on `PATH` for the Go example):

```bash
python3 examples/walkthrough/generate.py
```

## 1. Python: headline jump caused by `# pragma: no cover` (no new tests)

In [`python-excluded-jump/`](python-excluded-jump/), `test_app.py` is identical across base and head. Head adds `# pragma: no cover` to an uncovered guard and helper function (`def debug_banner` and `if value <= 0` were previously hit at import/check time, so covered lines actually dropped from `8` to `6`):

```bash
coverwhy examples/walkthrough/python-excluded-jump/base.json examples/walkthrough/python-excluded-jump/head.json
```

Exact output:

```text
8/11 (72.73%) -> 6/6 (100.00%) executable lines  +27.273 pp
Net covered executable lines: 8 -> 6 (-2); total measured executable lines: 11 -> 6 (-5). Excluded lines changed 0 -> 5 (+5). Line identity is unknown without source/diff data.
Excluded lines: 0 -> 5
  +27.273 pp  both      8/11 -> 6/6  app.py  [excl 0->5]
```

## 2. Python: flat `0.000 pp` total hiding swapped covered lines

In [`python-swapped-lines/`](python-swapped-lines/), both revisions report `6/7 (85.71%)`. Count-only mode cannot tell which lines moved (it does not claim the same lines stayed covered):

```bash
coverwhy examples/walkthrough/python-swapped-lines/base.json examples/walkthrough/python-swapped-lines/head.json
```

Exact output (count-only):

```text
6/7 (85.71%) -> 6/7 (85.71%) executable lines  +0.000 pp
```

Adding `--diff` and `--source-root` reveals the line-level swap:

```bash
coverwhy --diff examples/walkthrough/python-swapped-lines/diff.patch \
  --source-root examples/walkthrough/python-swapped-lines/head \
  examples/walkthrough/python-swapped-lines/base.json \
  examples/walkthrough/python-swapped-lines/head.json
```

Exact output (source-aware):

```text
6/7 (85.71%) -> 6/7 (85.71%) executable lines  +0.000 pp
Changed lines: 2 covered, 0 missed, 0 excluded, 0 unmapped (100.00%)
Existing mapped lines: 1 newly covered, 1 lost coverage, 0 newly excluded, 0 no longer excluded
Deleted lines: 2 covered, 0 missed, 0 excluded

By file:
  [modified] app.py  (6/7 -> 6/7)
    changed covered: 8, 9
    existing newly covered: 4
    existing lost coverage: 3
    deleted: 2 covered, 0 missed, 0 excluded
```

## 3. Go: headline jump from deleting an untested file

In [`go-shrink-jump/`](go-shrink-jump/), `calc.go` and `calc_test.go` are unchanged. Head deletes the untested `legacy.go`:

```bash
coverwhy examples/walkthrough/go-shrink-jump/base.out examples/walkthrough/go-shrink-jump/head.out
```

Exact output:

```text
1/9 (11.11%) -> 1/4 (25.00%) statements  +13.889 pp
Net covered statements unchanged (1 -> 1); total measured statements dropped by 5 (9 -> 4). Statement identity is unknown without source/diff data.
File lists differ. Check build tags, package filters, renames and deletions.
  +13.889 pp  base-only 0/5 -> 0/0  example.com/walkthrough/legacy.go
```

## Try without installing

Open the [offline browser demo](https://shoubhitroy-create.github.io/coverwhy/) and drag any pair (`base.json`/`head.json` or `base.out`/`head.out`) into the drop zones. Processing stays entirely inside your browser tab.
