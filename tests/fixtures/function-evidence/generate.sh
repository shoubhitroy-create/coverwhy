#!/bin/sh
# Regenerate the native fixtures. Usage: generate.sh OUTDIR  (a new, empty scratch directory)
# Needs gcc/g++ 13, lcov 2.0, clang 18 + llvm-cov, JDK 21, curl, npm, coverage.py, go.
# Reports are written to OUTDIR/reports with the build directory replaced by /build.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$1"; out=$(cd "$1" && pwd)
mkdir "$out/reports" "$out/clangc" "$out/gcc" "$out/gxx" "$out/clang" "$out/java" "$out/js" "$out/py" "$out/go"
r=$out/reports

cp "$here"/src/c/* "$out/gcc"; cd "$out/gcc"
gcc --coverage -O0 -c a.c b.c && gcc --coverage a.o b.o -o app && ./app
geninfo . -o "$r/gcc.info" --no-external -q
lcov --summary "$r/gcc.info" > "$r/gcc.summary.txt" 2>&1

cp "$here"/src/cpp/main.cpp "$out/gxx"; cd "$out/gxx"
g++ --coverage -O0 -std=c++17 -c main.cpp && g++ --coverage main.o -o app && ./app
geninfo . -o "$r/gxx.info" --no-external -q
lcov --summary "$r/gxx.info" > "$r/gxx.summary.txt" 2>&1

cp "$here"/src/cpp/main.cpp "$out/clang"; cd "$out/clang"
# CLANG_FLAGS can add -resource-dir=... if the profile runtime (libclang-rt-18-dev) is elsewhere.
# shellcheck disable=SC2086
clang++ ${CLANG_FLAGS:-} -std=c++17 -O0 -fprofile-instr-generate -fcoverage-mapping main.cpp -o app
LLVM_PROFILE_FILE=app.profraw ./app
llvm-profdata merge -sparse app.profraw -o app.profdata 2>/dev/null || llvm-profdata-18 merge -sparse app.profraw -o app.profdata
llvm-cov export -format=lcov ./app -instr-profile=app.profdata > "$r/clang-template.llvmcov"
llvm-cov report ./app -instr-profile=app.profdata > "$r/clang.summary.txt"

cp "$here"/src/c/* "$out/clangc"; cd "$out/clangc"
# shellcheck disable=SC2086
clang ${CLANG_FLAGS:-} -O0 -fprofile-instr-generate -fcoverage-mapping a.c b.c -o app
LLVM_PROFILE_FILE=app.profraw ./app
llvm-profdata merge -sparse app.profraw -o app.profdata 2>/dev/null || llvm-profdata-18 merge -sparse app.profraw -o app.profdata
llvm-cov export -format=lcov ./app -instr-profile=app.profdata > "$r/clang-c.info"
llvm-cov report ./app -instr-profile=app.profdata > "$r/clang-c.summary.txt"

# Optional: LCOV 2.2+ FNL/FNA output. LCOV23 is an unpacked lcov 2.3 release
# (https://github.com/linux-test-project/lcov/releases/tag/v2.3).
if [ -n "${LCOV23:-}" ]; then
  for d in gcc gxx; do
    (cd "$out/$d" && "$LCOV23/bin/geninfo" . -o "$r/$d-lcov23.info" --no-external -q)
    "$LCOV23/bin/lcov" --summary "$r/$d-lcov23.info" > "$r/$d-lcov23.summary.txt" 2>&1
  done
fi

mkdir "$out/java/jar" "$out/java/classes"; cd "$out/java/jar"
m=https://repo1.maven.org/maven2/org/jacoco
curl -fsSL -o agent.jar $m/org.jacoco.agent/0.8.12/org.jacoco.agent-0.8.12-runtime.jar 2>/dev/null ||
  curl -fsSL -o agent.jar $m/org.jacoco.agent/0.8.12/org.jacoco.agent-0.8.12-runtime.jar
curl -fsSL -o cli.jar $m/org.jacoco.cli/0.8.12/org.jacoco.cli-0.8.12-nodeps.jar
cd "$out/java"
javac -d classes "$here/src/java/demo/Shapes.java"
java -javaagent:jar/agent.jar=destfile=jacoco.exec -cp classes demo.Shapes > /dev/null
java -jar jar/cli.jar report jacoco.exec --classfiles classes --sourcefiles "$here/src/java" \
  --xml "$r/jacoco.jacocoxml" --csv "$r/jacoco.summary.csv" > /dev/null

# One class without debug information beside one with it.
mkdir "$out/java/nodebug"
javac -g:none -d nodebug "$here/src/java-nodebug/B.java"
javac -d nodebug -cp nodebug "$here/src/java-nodebug/Main.java"
java -javaagent:jar/agent.jar=destfile=nodebug.exec -cp nodebug Main
java -jar jar/cli.jar report nodebug.exec --classfiles nodebug --xml "$r/jacoco-nodebug.jacocoxml" > /dev/null

cp "$here/src/js/app.js" "$out/js"; cd "$out/js"
npm init -y > /dev/null && npm install --silent c8@10.1.3
npx c8 --reporter=lcovonly --reporter=text-summary node app.js > "$r/c8.summary.txt"
cp coverage/lcov.info "$r/c8.info"
cp "$here/src/js/unique.js" .
npx c8 --reporter=lcovonly --reporter=text-summary node unique.js > "$r/c8-unique.summary.txt"
cp coverage/lcov.info "$r/c8-unique.info"

cp "$here/src/py/app.py" "$out/py"; cd "$out/py"
coverage run app.py && coverage json -q -o "$r/coveragepy.json" && coverage lcov -q -o "$r/coveragepy.info"

cp "$here"/src/go/*.go "$out/go"; cd "$out/go"
printf 'module demo\n\ngo 1.21\n' > go.mod
go test -coverprofile=c.out ./... > /dev/null
go tool cover -func=c.out > "$r/go-func.txt"

sed -i "s#$out/[a-z]*/#/build/#g; s#$here/#/build/#g" "$r"/*
