# Sourced by each reproduce.sh. Needs git, network access to GitHub and the package
# registries, and a throw-away machine or container: it runs third-party test suites.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
DEMOS=$(dirname "$HERE")
WORK=${1:?usage: reproduce.sh NEW_EMPTY_WORK_DIR [OUTPUT_DIR]}
OUT=${2:-$HERE}
mkdir -p "$WORK" "$OUT/reports"
WORK=$(cd "$WORK" && pwd)
OUT=$(cd "$OUT" && pwd)
export PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
export LC_ALL=C.UTF-8 TZ=UTC
TOOLS="$OUT/existing-tools.txt"
printf 'Recorded output of tools you may already use, on the same inputs. Work paths shortened.\n' > "$TOOLS"

checkout() {  # url commit dir
  git clone -q "$1" "$3"
  git -C "$3" checkout -q --detach "$2"
  test "$(git -C "$3" rev-parse HEAD)" = "$2"
}
record() {  # label command... ; appends the command's real output and exit code
  local label=$1 code=0; shift
  printf '\n$ %s\n' "$label" >> "$TOOLS"
  "$@" > "$WORK/tool.out" 2>&1 || code=$?
  sed -e "s#$WORK/##g" -e "s#$OUT/##g" -e 's/[[:space:]]*$//' "$WORK/tool.out" >> "$TOOLS"
  printf '[exit %s]\n' "$code" >> "$TOOLS"
}
diff_tools() {  # isolated install of the comparison tools
  python3 -m venv "$WORK/tools"
  "$WORK/tools/bin/pip" install -q pycobertura==4.1.0 diff-cover==12.0.0 coverage==7.18.0
}
