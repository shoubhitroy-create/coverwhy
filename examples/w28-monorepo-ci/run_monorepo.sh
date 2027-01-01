#!/usr/bin/env bash
# Thin POSIX wrapper around run_monorepo.py.
# Validates with bash -n; preserves Python runner exit code verbatim.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
PYTHON_BIN="${PYTHON_BIN:-python3}"

exec "${PYTHON_BIN}" "${SCRIPT_DIR}/run_monorepo.py" "$@"
