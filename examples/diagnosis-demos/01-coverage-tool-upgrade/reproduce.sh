#!/usr/bin/env bash
# Same source, same tests, two versions of Vitest + @vitest/coverage-v8.
. "$(dirname "$0")/../common.sh"
checkout https://github.com/unjs/ufo.git f06c800d0c59f2a4a1b9ba65eb6cb61a84419be6 "$WORK/ufo"

measure() {  # version side [extra vitest args]
  local dir="$WORK/$2"; mkdir "$dir"
  cp -r "$WORK/ufo/src" "$WORK/ufo/test" "$WORK/ufo/tsconfig.json" "$dir/"
  printf '{"private":true,"type":"module","devDependencies":{"vitest":"%s","@vitest/coverage-v8":"%s","typescript":"5.9.3"}}\n' "$1" "$1" > "$dir/package.json"
  (cd "$dir" && npm install --legacy-peer-deps --ignore-scripts --no-audit --no-fund >/dev/null &&
    npx vitest run --coverage.enabled --coverage.provider=v8 --coverage.include='src/**' \
      --coverage.reporter=lcovonly --coverage.reporter=text --coverage.reporter=json-summary "${@:3}" > run.txt 2>&1)
}
measure 3.2.4 base
measure 4.1.5 head
# Control: old version, only the new line-mapping method switched on.
measure 3.2.4 control --coverage.experimentalAstAwareRemapping
cp "$WORK/base/coverage/lcov.info" "$OUT/reports/base.lcov.info"
cp "$WORK/head/coverage/lcov.info" "$OUT/reports/head.lcov.info"

record "vitest 3.2.4 (tests and coverage table)" sh -c "grep -E '^ +Tests ' '$WORK/base/run.txt'; sed -n '/^File /,\$p' '$WORK/base/run.txt'"
record "vitest 4.1.5 (tests and coverage table)" sh -c "grep -E '^ +Tests ' '$WORK/head/run.txt'; sed -n '/^File /,/^---.*|\$/p;/^All files/,\$p' '$WORK/head/run.txt' | awk '!seen[\$0]++'"
record "vitest 3.2.4 with experimentalAstAwareRemapping (control, line totals)" \
  python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['total']['lines'])" "$WORK/control/coverage/coverage-summary.json"
record "lcov --version" lcov --version
record "lcov --summary reports/base.lcov.info" lcov --summary "$OUT/reports/base.lcov.info"
record "lcov --summary reports/head.lcov.info" lcov --summary "$OUT/reports/head.lcov.info"
cd "$WORK/ufo"; : > "$WORK/empty.diff"
record "genhtml --ignore-errors empty --baseline-file base.lcov.info --diff-file empty.diff head.lcov.info -o html" \
  genhtml --ignore-errors empty --baseline-file "$OUT/reports/base.lcov.info" --diff-file "$WORK/empty.diff" "$OUT/reports/head.lcov.info" -o "$WORK/html"
diff_tools
record "diff-cover reports/head.lcov.info --diff-file empty.diff" "$WORK/tools/bin/diff-cover" "$OUT/reports/head.lcov.info" --diff-file "$WORK/empty.diff"
