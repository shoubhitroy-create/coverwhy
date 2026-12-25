# Case study: when Python coverage rises while fewer lines are covered

A local comparison of two unchanged historical releases of [more-itertools](https://github.com/more-itertools/more-itertools), using CPython 3.12.16 and coverage.py 7.14.2 with the same test command and measurement configuration.

| Native coverage.py measurement | v10.6.0 | v10.7.0 |
| --- | ---: | ---: |
| Covered executable lines | 1,959 | 1,945 |
| Measured executable lines | 1,968 | 1,953 |
| Missed executable lines | 9 | 8 |
| Excluded lines | 8 | 30 |
| Line coverage | 99.54268% | 99.59037% |
| Tests run | 826 | 828 |

Coverage increased by **0.047691 percentage points** despite 14 fewer covered lines and 15 fewer measured lines.

## What changed?

The [actual revision comparison](https://github.com/more-itertools/more-itertools/compare/1681cea3cd8fd1bfce41ac5db3987ae919d51b84...28ab73678adc39eacc2610bd67c1c4a37def6c28) shows one concrete change. In recipes.py, a version-dependent branch previously contained one covered and three missed executable lines. The newer version added a coverage exclusion to the condition and all four became excluded.

- [Original block](https://github.com/more-itertools/more-itertools/blob/1681cea3cd8fd1bfce41ac5db3987ae919d51b84/more_itertools/recipes.py#L964-L968)
- [Newly excluded block](https://github.com/more-itertools/more-itertools/blob/28ab73678adc39eacc2610bd67c1c4a37def6c28/more_itertools/recipes.py#L1001-L1005)

The newer [more.py fallback implementation](https://github.com/more-itertools/more-itertools/blob/28ab73678adc39eacc2610bd67c1c4a37def6c28/more_itertools/more.py#L165-L189) also accounts for 18 additional reported excluded lines.

These examples explain the increase in recorded exclusions, not the entire coverage change. Source and tests changed between releases, so the overall percentage alone cannot establish whether testing improved or deteriorated. The file list remains identical, so CoverWhy's `scope_changed` flag is false; excluded-line counts are reported separately.

## Reproduce locally

Use CPython 3.12.16 in a disposable environment:

```bash
work=$(mktemp -d)
python3.12 -m venv "$work/venv"
source "$work/venv/bin/activate"
pip install coverage==7.14.2 coverwhy==0.6.1

git clone https://github.com/more-itertools/more-itertools.git "$work/repo"
git -C "$work/repo" worktree add --detach "$work/base" \
  1681cea3cd8fd1bfce41ac5db3987ae919d51b84
git -C "$work/repo" worktree add --detach "$work/head" \
  28ab73678adc39eacc2610bd67c1c4a37def6c28

cat > "$work/coverage.ini" <<'EOF'
[run]
source = .
relative_files = True
branch = False
[report]
precision = 2
include = more_itertools/*
EOF

export COVERAGE_RCFILE="$work/coverage.ini"
export PYTHONHASHSEED=0
export PYTHONDONTWRITEBYTECODE=1
for side in base head; do
  (
    cd "$work/$side"
    export PYTHONPATH="$PWD"
    export COVERAGE_FILE="$work/$side.data"
    python -m coverage run -m unittest discover -s tests
    python -m coverage report
    python -m coverage json -o "$work/$side.json"
    python -m coverage xml -o "$work/$side.xml"
  )
done

coverwhy "$work/base.json" "$work/head.json"
```

## Evidence and limitations

Both original test runs succeeded with one skip each. The native JSON totals were independently recomputed from individual line arrays and matched the XML totals. The archived native JSON SHA-256 values are:

- Base: `51febe7b2aac0d12669723e351116b91fc0124c4517a1a5492dd4512b8ab8992`
- Head: `025aeba8256d1d79848fea126fd2fc137f3bb2fb341ef3b409407f8be95c0a7e`

Regenerated reports may differ in byte hashes due to timestamps.

The original report comparison used CoverWhy 0.6.0. A subsequent independent comparison of the archived reports with the immutable tagged v0.6.1 parsing, comparison and rendering functions produced exactly equal JSON and byte-for-byte identical rendered output. That was a fresh artifact comparison, not a fresh test-suite rerun or installed-wheel CLI check.

These are local historical comparisons, not the project's historical CI results, maintainer endorsement or independent CoverWhy adoption.

If you have compatible native coverage.py reports from your own project, try the local comparator to inspect measured counts and exclusions alongside code review. Feedback is welcome in the [trial discussion](https://github.com/shoubhitroy-create/coverwhy/discussions/30).
