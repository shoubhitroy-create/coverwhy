#!/usr/bin/env bash
# A real upstream commit that removes one test, and the commit before it.
. "$(dirname "$0")/../common.sh"
BASE=f5f5cd867ee98f15def2b6a19bfba203de29b961
HEAD=dfd632467c06089a19427e14010e83f57502c9bc
checkout https://github.com/mahmoud/boltons.git "$BASE" "$WORK/base"
checkout https://github.com/mahmoud/boltons.git "$HEAD" "$WORK/head"
python3 -m venv "$WORK/venv"
"$WORK/venv/bin/pip" install -q pytest==9.0.2 coverage==7.18.0
diff_tools
git -C "$WORK/head" diff "$BASE" "$HEAD" > "$WORK/change.diff"
record "git diff --stat BASE HEAD" git -C "$WORK/head" diff --stat "$BASE" "$HEAD"
for side in base head; do
  cd "$WORK/$side"
  export COVERAGE_FILE="$WORK/$side.data" COVERAGE_RCFILE=/dev/null
  record "coverage run --source=boltons -m pytest -q tests   # $side" sh -c "'$WORK/venv/bin/python' -m coverage run --source=boltons -m pytest -q -p no:cacheprovider --junitxml='$WORK/$side.junit.xml' tests | tail -1 | sed 's/ in .*//'"
  record "coverage report | tail -1   # $side, whole package" sh -c "'$WORK/venv/bin/python' -m coverage report --precision=3 | tail -1"
  record "coverage report -m --include=boltons/iterutils.py   # $side" "$WORK/venv/bin/python" -m coverage report -m --precision=3 --include=boltons/iterutils.py
  "$WORK/venv/bin/python" -m coverage lcov -q --include=boltons/iterutils.py -o "$OUT/reports/$side.lcov.info"
  "$WORK/venv/bin/python" -m coverage xml -q --include=boltons/iterutils.py -o "$WORK/$side.xml"
  python3 "$DEMOS/sanitise.py" cobertura "$WORK/$side.xml" "$WORK/$side.clean.xml"
  python3 "$DEMOS/sanitise.py" junit "$WORK/$side.junit.xml" "$OUT/reports/$side.junit.xml"
done
cd "$WORK/head"
record "genhtml --baseline-file base.lcov.info --diff-file change.diff head.lcov.info -o html" genhtml --baseline-file "$OUT/reports/base.lcov.info" --diff-file "$WORK/change.diff" "$OUT/reports/head.lcov.info" -o "$WORK/html"
record "diff-cover head.lcov.info --diff-file change.diff" "$WORK/tools/bin/diff-cover" "$OUT/reports/head.lcov.info" --diff-file "$WORK/change.diff"
record "pycobertura diff --no-color base.xml head.xml --source1 base --source2 head" "$WORK/tools/bin/pycobertura" diff --no-color "$WORK/base.clean.xml" "$WORK/head.clean.xml" --source1 "$WORK/base" --source2 "$WORK/head"
record "diff base.lcov.info head.lcov.info" diff "$OUT/reports/base.lcov.info" "$OUT/reports/head.lcov.info"
