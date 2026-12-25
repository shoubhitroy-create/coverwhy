#!/usr/bin/env bash
# Two pairs: an optional dependency disappears; the Python version changes.
. "$(dirname "$0")/../common.sh"
PY312=${PY312:-python3.12} PY313=${PY313:-python3.13}
diff_tools
export COVERAGE_RCFILE=/dev/null

run() {  # name venv checkout package tests include
  local name=$1 py="$WORK/$2/bin/python"
  cd "$WORK/$3"
  export COVERAGE_FILE="$WORK/$name.data"
  record "coverage run --source=$4 -m pytest -q $5   # $name" sh -c "'$py' -m coverage run --source=$4 -m pytest -q -p no:cacheprovider -W ignore --junitxml='$WORK/$name.junit.xml' $5 2>&1 | grep -E '^FAILED|passed|failed' | sed 's/ in [0-9.]*s//'"
  record "coverage report | tail -1   # $name, whole package" sh -c "'$py' -m coverage report --precision=3 | tail -1"
  "$py" -m coverage xml -q --include="$6" -o "$WORK/$name.xml"
  python3 "$DEMOS/sanitise.py" cobertura "$WORK/$name.xml" "$OUT/reports/$name.cobertura.xml"
  python3 "$DEMOS/sanitise.py" junit "$WORK/$name.junit.xml" "$OUT/reports/$name.junit.xml"
}
compare() {  # name base head checkout
  record "pycobertura diff --no-color $2 $3" "$WORK/tools/bin/pycobertura" diff --no-color "$OUT/reports/$2.cobertura.xml" "$OUT/reports/$3.cobertura.xml" --source1 "$WORK/$4" --source2 "$WORK/$4"
}
# 5a: same commit and Python; wcwidth is installed for base and absent for head.
checkout https://github.com/astanin/python-tabulate.git 268615a5c27dc40e5c22454c07b44d5c50410da0 "$WORK/tabulate"
for side in with without; do "$PY313" -m venv "$WORK/tab-$side"; "$WORK/tab-$side/bin/pip" install -q pytest==9.0.2 coverage==7.18.0 numpy==2.4.4 pandas==3.0.2; done
"$WORK/tab-with/bin/pip" install -q wcwidth==0.6.0
run skipped-base tab-with tabulate tabulate test 'tabulate/*'
run skipped-head tab-without tabulate tabulate test 'tabulate/*'
compare 5a skipped-base skipped-head tabulate
# 5b: boltons 23.1.1, older than Python 3.13, on Python 3.12 and then 3.13.
checkout https://github.com/mahmoud/boltons.git 9005642440e1479dd26c2c5d64c27f596445aaac "$WORK/boltons"
for v in 312 313; do py="PY$v"; "${!py}" -m venv "$WORK/py$v"; "$WORK/py$v/bin/pip" install -q pytest==8.4.2 coverage==7.18.0; done
run failing-base py312 boltons boltons tests 'boltons/funcutils.py,boltons/tbutils.py'
run failing-head py313 boltons boltons tests 'boltons/funcutils.py,boltons/tbutils.py'
compare 5b failing-base failing-head boltons
# Control: leave the failing test out; does the coverage difference remain?
for v in 312 313; do
  COVERAGE_FILE="$WORK/control$v.data" "$WORK/py$v/bin/python" -m coverage run --source=boltons -m pytest -q -p no:cacheprovider -W ignore tests --deselect tests/test_tbutils.py::test_exception_info > "$WORK/control$v.txt" 2>&1
  record "control without the failing test, Python $v: coverage report --include=boltons/funcutils.py" env COVERAGE_FILE="$WORK/control$v.data" "$WORK/py$v/bin/python" -m coverage report --include=boltons/funcutils.py
done
