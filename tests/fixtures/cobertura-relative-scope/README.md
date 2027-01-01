# Native coverage.py relative root scope mismatch

Produced with coverage.py **7.18.0**, Python 3.12 on Linux. No reports edited.
For each separate run, use a `.coveragerc` containing:

```ini
[run]
source = alpha
relative_files = True
```

Create `alpha/calcs.py` and `beta/calcs.py` containing this source:

```python
def call(x):
    if x:
        return 1
    return 0
print(call(True))
```

Use `print(call(True), call(False))` in place of the last line for beta.
Change `source = beta` when collecting beta's report. From the common
project directory run, for each package:

```sh
coverage erase
coverage run alpha/calcs.py
coverage xml -o alpha.xml
coverage json -o alpha.json
```

The XML reports have the *same* class filename `calcs.py`, but different
explicit relative source roots (`alpha` and `beta`). XML totals are
4/5 and 5/5; independent JSON reports preserve the full project-relative
names `alpha/calcs.py` and `beta/calcs.py`. This models accidentally
selecting a different package's report in CI, and is not evidence that
the original package gained coverage.
