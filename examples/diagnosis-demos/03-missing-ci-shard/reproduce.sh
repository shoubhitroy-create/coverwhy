#!/usr/bin/env bash
# Two test shards of boltons, combined with coverage.py; then shard B goes missing.
. "$(dirname "$0")/../common.sh"
checkout https://github.com/mahmoud/boltons.git d31d821d56c8f7756af9c30a864077f2e5855321 "$WORK/boltons"
python3 -m venv "$WORK/venv"
"$WORK/venv/bin/pip" install -q pytest==9.0.2 coverage==7.18.0
diff_tools
cov() { "$WORK/venv/bin/python" -m coverage "$@"; }
cd "$WORK/boltons"
printf '[run]\nrelative_files = True\n' > "$WORK/rc"
export COVERAGE_RCFILE="$WORK/rc"
A="tests/test_timeutils.py tests/test_formatutils.py tests/test_jsonutils.py"
B="tests/test_namedutils.py tests/test_mathutils.py tests/test_statsutils.py"
SIX="boltons/namedutils.py,boltons/mathutils.py,boltons/statsutils.py,boltons/timeutils.py,boltons/formatutils.py,boltons/jsonutils.py"

shard() {  # name scope-option tests...
  local name=$1 scope=$2; shift 2
  COVERAGE_FILE="$WORK/$name.data" cov run "$scope" -m pytest -q -p no:cacheprovider --junitxml="$WORK/$name.junit.xml" "$@" > "$WORK/$name.txt" 2>&1
}
report() {  # name shard...
  local name=$1 parts=(); shift
  for part in "$@"; do parts+=("$WORK/$part.data"); done
  COVERAGE_FILE="$WORK/$name.combined" cov combine -q --keep "${parts[@]}"
  COVERAGE_FILE="$WORK/$name.combined" cov xml -q --include="$SIX" -o "$WORK/$name.raw.xml"
  python3 "$DEMOS/sanitise.py" cobertura "$WORK/$name.raw.xml" "$OUT/reports/$name.cobertura.xml"
  record "coverage report   # $name" env COVERAGE_FILE="$WORK/$name.combined" "$WORK/venv/bin/python" -m coverage report --precision=2 --include="$SIX"
}
# "imported": only files a shard imports are measured. "source": every package file is.
shard imported-a --include='boltons/*' $A
shard imported-b --include='boltons/*' $B
shard source-a --source=boltons $A
shard source-b --source=boltons $B
report imported-both imported-a imported-b
report imported-only-a imported-a
report source-both source-a source-b
report source-only-a source-a
python3 "$DEMOS/sanitise.py" merge-junit "$OUT/reports/both.junit.xml" "$WORK/source-a.junit.xml" "$WORK/source-b.junit.xml"
python3 "$DEMOS/sanitise.py" junit "$WORK/source-a.junit.xml" "$OUT/reports/only-a.junit.xml"

# SYNTHETIC: shard B reports, but our edit skips each of its test files before any import.
for file in $B; do
  { printf 'import pytest\npytest.skip("SYNTHETIC skip added by the CoverWhy demo", allow_module_level=True)\n'; cat "$file"; } > "$WORK/edited"
  cp "$WORK/edited" "$file"
done
code=0; shard source-b-skipped --source=boltons $B || code=$?
test "$code" = 5   # pytest: no tests collected
git checkout -q -- tests
report source-b-skipped-SYNTHETIC source-a source-b-skipped
python3 "$DEMOS/sanitise.py" merge-junit "$OUT/reports/b-skipped-SYNTHETIC.junit.xml" "$WORK/source-a.junit.xml" "$WORK/source-b-skipped.junit.xml"

record "pycobertura diff --no-color --no-source imported-both imported-only-a" "$WORK/tools/bin/pycobertura" diff --no-color --no-source "$OUT/reports/imported-both.cobertura.xml" "$OUT/reports/imported-only-a.cobertura.xml"
record "pycobertura diff --no-color --no-source source-both source-only-a" "$WORK/tools/bin/pycobertura" diff --no-color --no-source "$OUT/reports/source-both.cobertura.xml" "$OUT/reports/source-only-a.cobertura.xml"
record "cmp source-only-a.cobertura.xml source-b-skipped-SYNTHETIC.cobertura.xml" cmp "$OUT/reports/source-only-a.cobertura.xml" "$OUT/reports/source-b-skipped-SYNTHETIC.cobertura.xml"
