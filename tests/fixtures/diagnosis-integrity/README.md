# Native coverage.py 7.10.7 diagnosis integrity controls

The self-authored files `a/rating.py` and `b/rating.py` each contain four executable lines:

```python
def rate():
    x = 1
    if x < 0:
        return 1
```

Use this coverage configuration:

```ini
[run]
source =
    a
    b
relative_files = true
```

A driver executes `runpy.run_path(sys.argv[1])['rate']()`. Run it under coverage.py exactly 7.10.7 once with a/rating.py and once with b/rating.py, each in a separate coverage data file. Export JSON, LCOV and Cobertura XML using the same configuration. The authentic exports are retained here. Full native JSON/LCOV and both XML headers show 3/8 before and after. The older native XML writer emits only one rating.py class, so the observed XML line records show 0/4 then 3/4. CoverWhy already detects incomplete data; it must not label this an improvement.

The swap files are native JSON exports of controlled CoverageData snapshots on a separate seven-line source (seven single-line function definitions). The exact hit sets [1,2,3] and [1,2,4] are deliberately added via CoverageData.add_lines; these are not claims of real test execution. Both have 3/7. The ordinary non-diff terminal must explain that equal counts do not establish line identity.
