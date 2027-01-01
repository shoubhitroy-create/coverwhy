#!/usr/bin/env bash
set -euo pipefail

CW_VERSION="0.8.0"
CW_WHEEL_SHA256="e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b"
PROVIDER="${CW_PROVIDER:-bitbucket-pipelines}"
PYTHON_BIN="${COVERWHY_PYTHON:-python3}"

REPORT_KIND="${CW_REPORT_KIND:-coverage}"
BASE_REPORT="${CW_BASE_REPORT:-}"
HEAD_REPORT="${CW_HEAD_REPORT:-}"
JUNIT_BASE="${CW_JUNIT_BASE:-}"
JUNIT_HEAD="${CW_JUNIT_HEAD:-}"
FORMAT="${CW_FORMAT:-auto}"
MODE="${CW_MODE:-advisory}"
STRICT_SCOPE="${CW_STRICT_SCOPE:-false}"
MIN_COVERAGE="${CW_MIN_COVERAGE:-}"
MAX_DROP_PP="${CW_MAX_DROP_PP:-}"
FAIL_ON_TEST_REGRESSION="${CW_FAIL_ON_TEST_REGRESSION:-false}"
OUT_DIR="${CW_OUT_DIR:-coverwhy-artifacts}"
NATIVE_EXIT_FILE="${CW_NATIVE_EXIT_FILE:-}"
BASELINE_REF="${CW_BASELINE_REF:-${BITBUCKET_PR_DESTINATION_BRANCH:-}}"

ERRORS=""
add_error() {
  if [ -n "$ERRORS" ]; then
    ERRORS="${ERRORS}"$'\n'"$1"
  else
    ERRORS="$1"
  fi
  printf 'ERROR: %s\n' "$1" >&2
}

parse_exit_code() {
  local raw="$1"
  if [ -z "$raw" ]; then
    printf '0\n'
    return 0
  fi
  case "$raw" in
    *[!0-9]*) return 1 ;;
  esac
  local stripped="${raw#"${raw%%[!0]*}"}"
  if [ -z "$stripped" ]; then
    printf '0\n'
    return 0
  fi
  if [ "${#stripped}" -gt 3 ] || [ "$stripped" -gt 255 ]; then
    printf '1\n'
    return 0
  fi
  printf '%s\n' "$stripped"
}

has_bad_chars() {
  local val="$1"
  case "$val" in
    *$'\n'*|*$'\r'*|*\\*) return 0 ;;
  esac
  return 1
}

validate_rel_or_abs_path() {
  local label="$1"
  local val="$2"
  if has_bad_chars "$val"; then
    add_error "invalid characters in ${label}"
    return 1
  fi
  case "$val" in
    [A-Za-z]:*)
      add_error "Windows drive path rejected for ${label}"
      return 1
      ;;
    ..|../*|*/..|*/../*)
      add_error "path traversal rejected for ${label}"
      return 1
      ;;
  esac
  return 0
}

NATIVE_RAW=""
NATIVE_EXIT_CODE_PARSED=0
NATIVE_INVALID=0
if [ -n "${NATIVE_EXIT_CODE:-}" ]; then
  NATIVE_RAW="$NATIVE_EXIT_CODE"
elif [ -n "${BITBUCKET_EXIT_CODE:-}" ]; then
  NATIVE_RAW="$BITBUCKET_EXIT_CODE"
elif [ -n "${NATIVE_EXIT_FILE:-}" ]; then
  if ! validate_rel_or_abs_path "native_exit_file" "$NATIVE_EXIT_FILE"; then
    NATIVE_INVALID=1
  elif [ -L "$NATIVE_EXIT_FILE" ]; then
    add_error "symlink rejected for native_exit_file"
    NATIVE_INVALID=1
  elif [ -e "$NATIVE_EXIT_FILE" ]; then
    if [ ! -f "$NATIVE_EXIT_FILE" ] || [ ! -r "$NATIVE_EXIT_FILE" ]; then
      add_error "unreadable or non-regular native_exit_file"
      NATIVE_INVALID=1
    else
      NATIVE_RAW="$(<"$NATIVE_EXIT_FILE")"
      NATIVE_RAW="${NATIVE_RAW#"${NATIVE_RAW%%[![:space:]]*}"}"
      NATIVE_RAW="${NATIVE_RAW%"${NATIVE_RAW##*[![:space:]]}"}"
    fi
  fi
fi

if [ "$NATIVE_INVALID" -eq 0 ]; then
  if ! NATIVE_EXIT_CODE_PARSED="$(parse_exit_code "$NATIVE_RAW")"; then
    add_error "invalid native exit code value"
    NATIVE_EXIT_CODE_PARSED=0
    NATIVE_INVALID=1
  fi
fi
NATIVE_EXIT_CODE="$NATIVE_EXIT_CODE_PARSED"

resolve_abspath() {
  TARGET_PATH="$1" "$PYTHON_BIN" -c 'import os; print(os.path.abspath(os.environ["TARGET_PATH"]))'
}

RESOLVED_PATH=""
check_artifact() {
  RESOLVED_PATH=""
  local label="$1"
  local val="$2"
  if [ -z "$val" ]; then
    add_error "missing ${label} (empty path)"
    return 1
  fi
  if ! validate_rel_or_abs_path "$label" "$val"; then
    return 2
  fi
  local abs_path
  abs_path="$(resolve_abspath "$val")"
  if [ -L "$val" ] || [ -L "$abs_path" ]; then
    add_error "symlink rejected for ${label}: ${val}"
    return 2
  fi
  if [ -f "$abs_path" ]; then
    if [ ! -r "$abs_path" ] || [ ! -s "$abs_path" ]; then
      add_error "unreadable or empty ${label}: ${val}"
      return 1
    fi
    RESOLVED_PATH="$abs_path"
    return 0
  fi
  if [ -d "$abs_path" ]; then
    if [ ! -r "$abs_path" ]; then
      add_error "unreadable directory for ${label}: ${val}"
      return 1
    fi
    if [ -z "$(find "$abs_path" -mindepth 1 -type f -print -quit 2>/dev/null)" ]; then
      add_error "empty directory for ${label}: ${val}"
      return 1
    fi
    RESOLVED_PATH="$abs_path"
    return 0
  fi
  add_error "missing ${label}: ${val}"
  return 1
}

validate_decimal() {
  local label="$1"
  local val="$2"
  [ -z "$val" ] && return 0
  if ! printf '%s' "$val" | grep -Eq '^[0-9]+([.][0-9]+)?$'; then
    add_error "invalid numeric value for ${label}: ${val}"
    return 1
  fi
  return 0
}

validate_bool() {
  local label="$1"
  local val="$2"
  case "$val" in
    true|false) return 0 ;;
    *)
      add_error "invalid boolean for ${label}: ${val} (expected true or false)"
      return 1
      ;;
  esac
}

write_status() {
  local status_name="$1"
  local cov_rc="$2"
  local junit_rc="$3"
  local eff_rc="$4"
  if ! mkdir -p -- "$OUT_DIR" 2>/dev/null; then
    return 0
  fi
  CW_S_PROVIDER="$PROVIDER" \
  CW_S_VERSION="$CW_VERSION" \
  CW_S_SHA="$CW_WHEEL_SHA256" \
  CW_S_KIND="$REPORT_KIND" \
  CW_S_MODE="$MODE" \
  CW_S_FORMAT="$FORMAT" \
  CW_S_NATIVE="$NATIVE_EXIT_CODE" \
  CW_S_COV="$cov_rc" \
  CW_S_JUNIT="$junit_rc" \
  CW_S_STATUS="$status_name" \
  CW_S_EFF="$eff_rc" \
  CW_S_BASE_REF="$BASELINE_REF" \
  CW_S_ERRORS="$ERRORS" \
  CW_S_OUT="$OUT_DIR" \
  "$PYTHON_BIN" -c '
import json, os, pathlib
def opt_int(k):
    v = os.environ.get(k, "")
    return None if v == "" else int(v)
errs = [e for e in os.environ.get("CW_S_ERRORS", "").splitlines() if e]
data = {
    "schema": "coverwhy-provider-status-v1",
    "provider": os.environ["CW_S_PROVIDER"],
    "coverwhy_version": os.environ["CW_S_VERSION"],
    "wheel_sha256": os.environ["CW_S_SHA"],
    "report_kind": os.environ["CW_S_KIND"],
    "mode": os.environ["CW_S_MODE"],
    "format": os.environ["CW_S_FORMAT"],
    "native_exit_code": int(os.environ["CW_S_NATIVE"]),
    "coverage_exit_code": opt_int("CW_S_COV"),
    "junit_exit_code": opt_int("CW_S_JUNIT"),
    "diagnostic_status": os.environ["CW_S_STATUS"],
    "effective_exit_code": int(os.environ["CW_S_EFF"]),
    "baseline_ref": os.environ["CW_S_BASE_REF"],
    "errors": errs,
}
out = pathlib.Path(os.environ["CW_S_OUT"])
(out / "status.json").write_text(
    json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
    encoding="utf-8",
)
'
}

compute_effective_exit() {
  local diag_status="$1"
  local cov_rc="$2"
  local junit_rc="$3"
  if [ "$NATIVE_EXIT_CODE" -ne 0 ]; then
    printf '%s\n' "$NATIVE_EXIT_CODE"
    return 0
  fi
  case "$diag_status" in
    invalid_input|missing_artifact|coverage_error|junit_error)
      printf '2\n'
      return 0
      ;;
  esac
  if [ "$MODE" = "strict" ]; then
    if { [ -n "$cov_rc" ] && [ "$cov_rc" -ne 0 ]; } || { [ -n "$junit_rc" ] && [ "$junit_rc" -ne 0 ]; }; then
      printf '1\n'
      return 0
    fi
  fi
  printf '0\n'
}

# Output directories are single-use for known diagnostic artifacts. Refuse
# instead of deleting or overwriting a previous status, report, log or link.
# The fixed stderr receipt is new-run evidence; any existing status.json is
# deliberately left untouched and must not be uploaded as this run's status.
refuse_output() {
  local reason="$1"
  local eff
  eff="$(compute_effective_exit "invalid_input" "" "")"
  printf 'CoverWhy output refused: %s; use a fresh output directory. Existing artifacts were retained.\n' "$reason" >&2 || :
  printf '{"schema":"coverwhy-provider-output-refusal-v1","diagnostic_status":"output_refused","reason":"%s","native_exit_code":%s,"effective_exit_code":%s,"status_json_written":false}\n' "$reason" "$NATIVE_EXIT_CODE" "$eff" >&2 || :
  exit "$eff"
}

reserve_output_dir() {
  local artifact
  if [ -L "$OUT_DIR" ] || { [ -e "$OUT_DIR" ] && [ ! -d "$OUT_DIR" ]; }; then
    refuse_output "unsafe_output_path"
  fi
  if ! mkdir -p -- "$OUT_DIR" 2>/dev/null; then
    refuse_output "cannot_create_output_directory"
  fi
  for artifact in status.json coverage.json coverage.stderr.txt junit.md junit.json junit.stderr.txt junit-gate.txt; do
    if [ -e "$OUT_DIR/$artifact" ] || [ -L "$OUT_DIR/$artifact" ]; then
      refuse_output "existing_diagnostic_artifact"
    fi
  done
  # Atomic claim among cooperating wrappers, even in a pre-created empty
  # directory. Intentionally keep the empty marker; never remove an arbitrary
  # user directory/file or recycle partial output from an interrupted run.
  if ! mkdir -- "$OUT_DIR/.coverwhy-output-claimed" 2>/dev/null; then
    refuse_output "output_already_claimed"
  fi
}

if ! validate_rel_or_abs_path "out_dir" "$OUT_DIR"; then
  refuse_output "invalid_output_path"
fi
case "$OUT_DIR" in
  -*)
    add_error "option-like out_dir rejected: ${OUT_DIR}"
    refuse_output "invalid_output_path"
    ;;
esac
reserve_output_dir
if [ "$NATIVE_INVALID" -ne 0 ]; then
  eff="$(compute_effective_exit "invalid_input" "" "")"
  write_status "invalid_input" "" "" "$eff"
  exit "$eff"
fi

INVALID_CONFIG=0
MISSING_ARTIFACT=0

case "$REPORT_KIND" in
  coverage|junit|both) ;;
  *)
    add_error "invalid report_kind: ${REPORT_KIND} (expected coverage, junit, or both)"
    INVALID_CONFIG=1
    ;;
esac
case "$FORMAT" in
  auto|go|coverage-py|lcov|cobertura|jacoco|clover) ;;
  *)
    add_error "invalid format: ${FORMAT}"
    INVALID_CONFIG=1
    ;;
esac
case "$MODE" in
  advisory|strict) ;;
  *)
    add_error "invalid mode: ${MODE} (expected advisory or strict)"
    INVALID_CONFIG=1
    ;;
esac
validate_bool "strict_scope" "$STRICT_SCOPE" || INVALID_CONFIG=1
validate_bool "fail_on_test_regression" "$FAIL_ON_TEST_REGRESSION" || INVALID_CONFIG=1
validate_decimal "min_coverage" "$MIN_COVERAGE" || INVALID_CONFIG=1
validate_decimal "max_drop_pp" "$MAX_DROP_PP" || INVALID_CONFIG=1

if [ "$REPORT_KIND" = "coverage" ] && { [ -n "$JUNIT_BASE" ] || [ -n "$JUNIT_HEAD" ]; }; then
  add_error "junit_base/junit_head supplied with report_kind=coverage; use report_kind=both or junit"
  INVALID_CONFIG=1
fi
if [ "$REPORT_KIND" = "junit" ] && { [ -n "$BASE_REPORT" ] || [ -n "$HEAD_REPORT" ]; }; then
  add_error "base_report/head_report supplied with report_kind=junit; use report_kind=both or coverage"
  INVALID_CONFIG=1
fi

if [ "$INVALID_CONFIG" -ne 0 ]; then
  eff="$(compute_effective_exit "invalid_input" "" "")"
  write_status "invalid_input" "" "" "$eff"
  exit "$eff"
fi

ABS_BASE=""
ABS_HEAD=""
ABS_JUNIT_BASE=""
ABS_JUNIT_HEAD=""

if [ "$REPORT_KIND" = "coverage" ] || [ "$REPORT_KIND" = "both" ]; then
  if check_artifact "base_report" "$BASE_REPORT"; then
    ABS_BASE="$RESOLVED_PATH"
  else
    rc=$?
    [ "$rc" -eq 2 ] && INVALID_CONFIG=1 || MISSING_ARTIFACT=1
  fi
  if check_artifact "head_report" "$HEAD_REPORT"; then
    ABS_HEAD="$RESOLVED_PATH"
  else
    rc=$?
    [ "$rc" -eq 2 ] && INVALID_CONFIG=1 || MISSING_ARTIFACT=1
  fi
fi

if [ "$REPORT_KIND" = "junit" ] || [ "$REPORT_KIND" = "both" ]; then
  if check_artifact "junit_base" "$JUNIT_BASE"; then
    ABS_JUNIT_BASE="$RESOLVED_PATH"
  else
    rc=$?
    [ "$rc" -eq 2 ] && INVALID_CONFIG=1 || MISSING_ARTIFACT=1
  fi
  if check_artifact "junit_head" "$JUNIT_HEAD"; then
    ABS_JUNIT_HEAD="$RESOLVED_PATH"
  else
    rc=$?
    [ "$rc" -eq 2 ] && INVALID_CONFIG=1 || MISSING_ARTIFACT=1
  fi
fi

if [ "$INVALID_CONFIG" -ne 0 ]; then
  eff="$(compute_effective_exit "invalid_input" "" "")"
  write_status "invalid_input" "" "" "$eff"
  exit "$eff"
fi
if [ "$MISSING_ARTIFACT" -ne 0 ]; then
  eff="$(compute_effective_exit "missing_artifact" "" "")"
  write_status "missing_artifact" "" "" "$eff"
  exit "$eff"
fi

TMP_VENV=""
cleanup() {
  if [ -n "$TMP_VENV" ] && [ -d "$TMP_VENV" ]; then
    rm -rf -- "$TMP_VENV"
  fi
}
trap cleanup EXIT

CW_BIN="${COVERWHY_BIN:-}"
CW_TESTS_BIN="${COVERWHY_TESTS_BIN:-}"

if [ -n "$CW_BIN" ]; then
  if [ ! -x "$CW_BIN" ]; then
    add_error "COVERWHY_BIN is not executable: ${CW_BIN}"
    eff="$(compute_effective_exit "invalid_input" "" "")"
    write_status "invalid_input" "" "" "$eff"
    exit "$eff"
  fi
  if [ -z "$CW_TESTS_BIN" ]; then
    sibling="$(dirname -- "$CW_BIN")/coverwhy-tests"
    if [ -x "$sibling" ]; then
      CW_TESTS_BIN="$sibling"
    elif command -v coverwhy-tests >/dev/null 2>&1; then
      CW_TESTS_BIN="$(command -v coverwhy-tests)"
    fi
  fi
else
  TMP_VENV="$(mktemp -d)"
  REQ_FILE="${TMP_VENV}/requirements.txt"
  printf 'coverwhy==%s --hash=sha256:%s\n' "$CW_VERSION" "$CW_WHEEL_SHA256" > "$REQ_FILE"
  "$PYTHON_BIN" -m venv "${TMP_VENV}/venv"
  "${TMP_VENV}/venv/bin/python" -m pip install \
    --disable-pip-version-check \
    --only-binary=:all: \
    --require-hashes \
    --no-deps \
    -r "$REQ_FILE"
  CW_BIN="${TMP_VENV}/venv/bin/coverwhy"
  CW_TESTS_BIN="${TMP_VENV}/venv/bin/coverwhy-tests"
fi

COV_RC=""
JUNIT_RC=""

if [ "$REPORT_KIND" = "coverage" ] || [ "$REPORT_KIND" = "both" ]; then
  cov_args=(--json)
  [ "$FORMAT" != "auto" ] && cov_args+=(--format "$FORMAT")
  [ "$STRICT_SCOPE" = "true" ] && cov_args+=(--strict-scope)
  [ -n "$MIN_COVERAGE" ] && cov_args+=(--min-coverage "$MIN_COVERAGE")
  [ -n "$MAX_DROP_PP" ] && cov_args+=(--max-drop-pp "$MAX_DROP_PP")

  if "$CW_BIN" "${cov_args[@]}" -- "$ABS_BASE" "$ABS_HEAD" >"${OUT_DIR}/coverage.json" 2>"${OUT_DIR}/coverage.stderr.txt"; then
    COV_RC=0
  else
    COV_RC=$?
  fi
fi

if [ "$REPORT_KIND" = "junit" ] || [ "$REPORT_KIND" = "both" ]; then
  if [ -z "$CW_TESTS_BIN" ] || [ ! -x "$CW_TESTS_BIN" ]; then
    add_error "coverwhy-tests binary not executable or not found"
    eff="$(compute_effective_exit "junit_error" "$COV_RC" "2")"
    write_status "junit_error" "$COV_RC" "2" "$eff"
    exit "$eff"
  fi
  junit_md_rc=0
  junit_json_rc=0
  junit_gate_rc=0
  if "$CW_TESTS_BIN" compare --markdown -- "$ABS_JUNIT_BASE" "$ABS_JUNIT_HEAD" >"${OUT_DIR}/junit.md" 2>"${OUT_DIR}/junit.stderr.txt"; then
    junit_md_rc=0
  else
    junit_md_rc=$?
  fi
  if "$CW_TESTS_BIN" compare --json -- "$ABS_JUNIT_BASE" "$ABS_JUNIT_HEAD" >"${OUT_DIR}/junit.json" 2>>"${OUT_DIR}/junit.stderr.txt"; then
    junit_json_rc=0
  else
    junit_json_rc=$?
  fi
  if [ "$FAIL_ON_TEST_REGRESSION" = "true" ] && [ "$junit_md_rc" -eq 0 ] && [ "$junit_json_rc" -eq 0 ]; then
    if "$CW_TESTS_BIN" --comparable --fail-on-regression -- "$ABS_JUNIT_BASE" "$ABS_JUNIT_HEAD" >"${OUT_DIR}/junit-gate.txt" 2>>"${OUT_DIR}/junit.stderr.txt"; then
      junit_gate_rc=0
    else
      junit_gate_rc=$?
    fi
  fi
  if [ "$junit_md_rc" -ge 2 ] || [ "$junit_json_rc" -ge 2 ] || [ "$junit_gate_rc" -ge 2 ]; then
    JUNIT_RC=2
  elif [ "$junit_gate_rc" -ne 0 ]; then
    JUNIT_RC="$junit_gate_rc"
  elif [ "$junit_md_rc" -ne 0 ]; then
    JUNIT_RC="$junit_md_rc"
  else
    JUNIT_RC="$junit_json_rc"
  fi
fi

DIAG_STATUS="ok"
if [ -n "$COV_RC" ] && [ "$COV_RC" -ge 2 ]; then
  DIAG_STATUS="coverage_error"
elif [ -n "$JUNIT_RC" ] && [ "$JUNIT_RC" -ge 2 ]; then
  DIAG_STATUS="junit_error"
elif [ -n "$COV_RC" ] && [ "$COV_RC" -ne 0 ]; then
  DIAG_STATUS="coverage_failed"
elif [ -n "$JUNIT_RC" ] && [ "$JUNIT_RC" -ne 0 ]; then
  DIAG_STATUS="junit_failed"
fi

EFF_RC="$(compute_effective_exit "$DIAG_STATUS" "$COV_RC" "$JUNIT_RC")"
write_status "$DIAG_STATUS" "$COV_RC" "$JUNIT_RC" "$EFF_RC"
exit "$EFF_RC"
