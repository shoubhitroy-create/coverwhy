#!/bin/sh
# Regenerate the branch-evidence fixtures from real producers.
#
# Usage: generate.sh OUT_DIR JACOCO_AGENT_JAR JACOCO_CLI_JAR NODE_PREFIX
#   OUT_DIR      empty or new directory for the reports
#   NODE_PREFIX  directory holding node_modules with c8 and nyc
# Needs: coverage (set COVERAGE to its path), gcc/g++, lcov (geninfo), JDK, node.
# The build happens in a new temporary directory, whose path is rewritten to /work.
set -eu
[ $# -eq 4 ] || { echo "usage: $0 OUT AGENT_JAR CLI_JAR NODE_PREFIX" >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$1"
out=$(cd "$1" && pwd)
agent=$(readlink -f "$2")
cli=$(readlink -f "$3")
node_prefix=$(readlink -f "$4")
coverage=${COVERAGE:-coverage}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp -R "$here/src/." "$work/"

cd "$work/python"
for run in run run2; do
    "$coverage" run --branch --include=calc.py,plain.py,excl.py,nb.py "$run.py"
    suffix=""
    [ "$run" = run2 ] && suffix="-shard2"
    "$coverage" json -q -o "$out/coveragepy$suffix.json"
    "$coverage" lcov -q -o "$out/coveragepy$suffix.info"
    "$coverage" xml -q -o "$out/coveragepy$suffix.xml"
done
"$coverage" run --include=calc.py,plain.py,excl.py,nb.py run.py
"$coverage" json -q -o "$out/coveragepy-nobranch.json"
"$coverage" lcov -q -o "$out/coveragepy-nobranch.info"
"$coverage" xml -q -o "$out/coveragepy-nobranch.xml"

gcc_run() { # directory main-file report
    mkdir "$work/$1"
    cp "$work/c/calc.c" "$work/c/plain.c" "$work/$1/"
    cp "$work/c/$2" "$work/$1/main.c"
    cd "$work/$1"
    gcc --coverage -O0 calc.c plain.c main.c -o m
    ./m
    geninfo . --rc branch_coverage=1 -q -o "$out/$3.info"
}
gcc_run gcc1 main.c gcc
gcc_run gcc2 main2.c gcc-shard2
cd "$work/gcc1"
geninfo . -q -o "$out/gcc-nobranch.info"
# lcov's own union of the two shards, used as an independent cross-check.
# Both builds must name the same source paths for lcov to merge them.
sed "s#$work/gcc2/#$work/gcc1/#" "$out/gcc-shard2.info" > "$work/shard2.info"
lcov --rc branch_coverage=1 -q -a "$out/gcc.info" -a "$work/shard2.info" -o "$out/gcc-lcov-merged.info"
mv "$work/shard2.info" "$out/gcc-shard2.info"

cd "$work/cpp"
g++ --coverage -O0 ex.cpp -o ex
./ex
geninfo . --rc branch_coverage=1 --no-external -q -o "$out/gxx.info"

cd "$work/java"
javac -d classes Calc.java Plain.java Main.java
java "-javaagent:$agent=destfile=jacoco.exec" -cp classes Main
java -jar "$cli" report jacoco.exec --classfiles classes --sourcefiles . --xml "$out/jacoco.jacocoxml" --quiet

cd "$work/js"
NODE_PATH="$node_prefix/node_modules" "$node_prefix/node_modules/.bin/c8" --reports-dir=c8 --reporter=lcovonly --reporter=cobertura node run.js
cp c8/lcov.info "$out/c8.info"
cp c8/cobertura-coverage.xml "$out/c8.xml"
"$node_prefix/node_modules/.bin/nyc" --reporter=lcovonly --reporter=cobertura --report-dir=nyc node run.js
cp nyc/lcov.info "$out/nyc.info"
cp nyc/cobertura-coverage.xml "$out/nyc.xml"

# Cross-check totals from the producers' own summary tools.
for f in gcc gcc-shard2 gcc-lcov-merged gxx coveragepy c8 nyc; do
    echo "== $f"
    lcov --rc branch_coverage=1 --summary "$out/$f.info" 2>&1 | grep -E 'lines|branches'
done > "$out/producer-summaries.txt"

sed -i "s#$work#/work#g" "$out"/*.info "$out"/*.json "$out"/*.xml
