#!/usr/bin/env bash
# Reproducible offline baseline/head report pair runner (POSIX).
# Never downloads packages, never writes into the kit source tree,
# and refuses to overwrite an existing output directory.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Support running cleanly from a non-interactive environment with standard Python.
if command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN="python"
else
  echo "error: python3 (or python) is required on PATH" >&2
  exit 2
fi

if [[ $# -eq 0 ]]; then
  echo "usage: $0 --out-dir <new-dir> [--language all|python|node|go|java|dotnet] [--scenario all|...] [--json]" >&2
  echo "   or: $0 --verify <existing-dir> [--json]" >&2
  exit 2
fi

# Enforce offline settings for subprocesses invoked by produce.py.
export PYTHONDONTWRITEBYTECODE=1
export PIP_NO_INDEX=1
export GOPROXY=off
export GOSUMDB=off
export GOTELEMETRY=off

exec "${PYTHON_BIN}" "${SCRIPT_DIR}/produce.py" "$@"
