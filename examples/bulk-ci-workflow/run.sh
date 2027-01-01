#!/bin/sh
# Minimal POSIX runner for the bulk-ci-workflow monorepo fixture.
# Copies the fixture into a fresh working directory, executes Python, Go, Node,
# and GCC/gcov offline, records honest offline unavailability for Java/JaCoCo and
# .NET/coverlet if local caches are absent, and invokes scripts/coverwhy_ci_workflow.py.
set -eu

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname "$0")" && pwd)"
REPO_ROOT="$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)"
WORK_DIR="${1:?usage: run.sh <new-work-dir> <new-out-dir> [cache-dir]}"
OUT_DIR="${2:?usage: run.sh <new-work-dir> <new-out-dir> [cache-dir]}"
CACHE_DIR="${3:-}"

# Interpret paths relative to the caller before any per-language subshell cd.
# Keep cache optional and preserve absolute paths unchanged.
CALLER_DIR="$(pwd -P)"
case "$WORK_DIR" in /*) ;; *) WORK_DIR="$CALLER_DIR/$WORK_DIR" ;; esac
case "$OUT_DIR" in /*) ;; *) OUT_DIR="$CALLER_DIR/$OUT_DIR" ;; esac
case "$CACHE_DIR" in ""|/*) ;; *) CACHE_DIR="$CALLER_DIR/$CACHE_DIR" ;; esac

if [ -e "$WORK_DIR" ]; then
  echo "error: work-dir already exists: $WORK_DIR" >&2
  exit 2
fi
if [ -e "$OUT_DIR" ]; then
  echo "error: out-dir already exists: $OUT_DIR" >&2
  exit 2
fi

mkdir -p "$WORK_DIR/artifacts/py-pricing" \
         "$WORK_DIR/artifacts/go-ledger" \
         "$WORK_DIR/artifacts/node-billing" \
         "$WORK_DIR/artifacts/native-calc" \
         "$WORK_DIR/artifacts/java-tax" \
         "$WORK_DIR/artifacts/dotnet-vat"

cp -R "$SCRIPT_DIR/monorepo" "$WORK_DIR/monorepo"
cp "$SCRIPT_DIR/workflow-config.json" "$WORK_DIR/workflow-config.json"
cp "$SCRIPT_DIR/coverwhy.json" "$WORK_DIR/coverwhy.json"

# 1. Python (stdlib trace -> LCOV)
PY_EXIT=0
python3 -B "$WORK_DIR/monorepo/py-pricing/emit_lcov.py" "$WORK_DIR/artifacts/py-pricing/coverage.info" || PY_EXIT=$?
PY_STATUS="succeeded"
[ "$PY_EXIT" -eq 0 ] || PY_STATUS="failed"

# 2. Go (strictly offline)
GO_EXIT=0
(cd "$WORK_DIR/monorepo/go-ledger" && GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off go test -coverprofile="$WORK_DIR/artifacts/go-ledger/coverage.out" . >&2) || GO_EXIT=$?
GO_STATUS="succeeded"
[ "$GO_EXIT" -eq 0 ] || GO_STATUS="failed"

# 3. Node.js (built-in node:test + LCOV reporter)
NODE_EXIT=0
(cd "$WORK_DIR/monorepo/node-billing" && node --test --experimental-test-coverage --test-reporter=lcov billing.test.js > "$WORK_DIR/artifacts/node-billing/coverage.info") || NODE_EXIT=$?
NODE_STATUS="succeeded"
[ "$NODE_EXIT" -eq 0 ] || NODE_STATUS="failed"
# Normalize Node SF: paths to match monorepo/node-billing/billing.js relative to WORK_DIR
python3 -B - "$WORK_DIR/artifacts/node-billing/coverage.info" <<'PYEOF'
from pathlib import Path
import sys
p = Path(sys.argv[1])
if p.is_file():
    lines = []
    skip_test = False
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.startswith("SF:"):
            if line.endswith("billing.test.js"):
                skip_test = True
                continue
            skip_test = False
            lines.append("SF:monorepo/node-billing/billing.js")
            continue
        if skip_test:
            if line == "end_of_record":
                skip_test = False
            continue
        lines.append(line)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
PYEOF

# 4. C/C++ (GCC --coverage + gcov plain text)
CC_EXIT=0
(cd "$WORK_DIR/monorepo/native-calc" && gcc --coverage -O0 -Wall -Wextra -c calc.c -o "$WORK_DIR/artifacts/native-calc/calc.o" \
  && gcc --coverage -O0 -Wall -Wextra -c test_calc.c -o "$WORK_DIR/artifacts/native-calc/test_calc.o" \
  && gcc --coverage "$WORK_DIR/artifacts/native-calc/calc.o" "$WORK_DIR/artifacts/native-calc/test_calc.o" -o "$WORK_DIR/artifacts/native-calc/test_calc" \
  && "$WORK_DIR/artifacts/native-calc/test_calc" \
  && gcov "$WORK_DIR/artifacts/native-calc/calc.o" >&2 \
  && mv calc.c.gcov "$WORK_DIR/artifacts/native-calc/calc.c.gcov") || CC_EXIT=$?
CC_STATUS="succeeded"
[ "$CC_EXIT" -eq 0 ] || CC_STATUS="failed"

# 5. Java JaCoCo (honest offline check: never downloads jars)
JAVA_STATUS="unavailable"
if [ -d "${HOME}/.m2/repository/org/jacoco" ]; then
  JAVA_STATUS="skipped"
fi

# 6. .NET coverlet (honest offline check: never downloads NuGet packages)
DOTNET_STATUS="unavailable"
if [ -d "${HOME}/.nuget/packages/coverlet.collector" ]; then
  DOTNET_STATUS="skipped"
fi

cat > "$WORK_DIR/jobs-manifest.json" <<JSONEOF
{
  "jobs": {
    "py-pricing": {"status": "$PY_STATUS", "native_exit": $PY_EXIT, "report": "artifacts/py-pricing/coverage.info"},
    "go-ledger": {"status": "$GO_STATUS", "native_exit": $GO_EXIT, "report": "artifacts/go-ledger/coverage.out"},
    "node-billing": {"status": "$NODE_STATUS", "native_exit": $NODE_EXIT, "report": "artifacts/node-billing/coverage.info"},
    "native-calc": {"status": "$CC_STATUS", "native_exit": $CC_EXIT, "report": "artifacts/native-calc/calc.c.gcov"},
    "java-tax": {"status": "$JAVA_STATUS", "native_exit": null, "report": "artifacts/java-tax/jacoco.xml"},
    "dotnet-vat": {"status": "$DOTNET_STATUS", "native_exit": null, "report": "artifacts/dotnet-vat/cobertura.xml"}
  }
}
JSONEOF

if [ -n "$CACHE_DIR" ]; then
  python3 -B "$REPO_ROOT/scripts/coverwhy_ci_workflow.py" run \
    --root "$WORK_DIR" \
    --config "workflow-config.json" \
    --jobs-manifest "$WORK_DIR/jobs-manifest.json" \
    --cache-dir "$CACHE_DIR" \
    --out-dir "$OUT_DIR" \
    --json
else
  python3 -B "$REPO_ROOT/scripts/coverwhy_ci_workflow.py" run \
    --root "$WORK_DIR" \
    --config "workflow-config.json" \
    --jobs-manifest "$WORK_DIR/jobs-manifest.json" \
    --out-dir "$OUT_DIR" \
    --json
fi
