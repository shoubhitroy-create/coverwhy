#!/usr/bin/env bash
set -euo pipefail

# POSIX wrapper for the W28 local CI journey (Linux / macOS).
# Verified on Linux; macOS has not been runtime-tested in this environment.
# Safe to invoke from any working directory outside the checkout.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"

if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
  echo "error: ${PYTHON_BIN} not found on PATH (install Python 3.9+)." >&2
  exit 2
fi

SCENARIO="full_pass"
OUT_DIR=""
EXTRA_ARGS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --scenario)
      if [[ $# -lt 2 ]]; then
        echo "error: --scenario requires a value." >&2
        exit 2
      fi
      SCENARIO="$2"
      shift 2
      ;;
    --out-dir)
      if [[ $# -lt 2 ]]; then
        echo "error: --out-dir requires a value." >&2
        exit 2
      fi
      OUT_DIR="$2"
      shift 2
      ;;
    -h|--help)
      cat <<'EOF'
Usage: run_journey.sh --out-dir <fresh-dir> [--scenario <name>] [extra args...]

Scenarios:
  full_pass         All steps succeed; mixed Go+Python baseline remains null
  partial_group     Omits expected shard py-shard-b (exit 1, no partial aggregate)
  duplicate_shard   Reuses run_01 bytes for run_02 py-shard-b (exit 1)
  native_failure    Real pytest failure with passing coverage (exit 1, retained)
  wrong_workspace   Pre-flight rejects mismatched workspace (exit 2)
  missing_tool      Pre-flight rejects absent native tool (exit 2)
EOF
      exit 0
      ;;
    *)
      EXTRA_ARGS+=("$1")
      shift
      ;;
  esac
done

if [[ -z "${OUT_DIR}" ]]; then
  echo "error: --out-dir <fresh-dir> is required (single-use, never overwrites)." >&2
  exit 2
fi

export PYTHONDONTWRITEBYTECODE=1
export GOPROXY=off
export GOSUMDB=off
export GOTOOLCHAIN=local

exec "${PYTHON_BIN}" -B "${REPO_ROOT}/scripts/w28_local_ci_journey.py" \
  --scenario "${SCENARIO}" \
  --out-dir "${OUT_DIR}" \
  --repo-root "${REPO_ROOT}" \
  --inventory "${SCRIPT_DIR}/expected_inventory.json" \
  --fixture-dir "${SCRIPT_DIR}/fixture" \
  "${EXTRA_ARGS[@]}"
