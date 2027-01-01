#!/usr/bin/env bash
set -euo pipefail

# Shared POSIX/Bash CoverWhy wrapper for non-GitHub CI systems
# (Woodpecker CI, Drone CI, Concourse CI, Tekton Pipelines).
#
# Published package pin (when no offline override is set):
#   coverwhy==0.8.0
#   wheel SHA-256: e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b
#
# Private W16 / offline source override:
#   COVERWHY_REPO_ROOT=/path/to/coverwhy  (runs coverwhy.py, coverwhy_ci.py, testhealth.py)
#   OR COVERWHY_BIN=/path/to/coverwhy (+ optional COVERWHY_CI_BIN, COVERWHY_TESTS_BIN)
#
# Validation status labels:
#   - No hosted CI upload tokens or cloud APIs are used.
#   - All baselines must be provided explicitly as local files/directories.

CW_VERSION="0.8.0"
CW_WHEEL_SHA256="e9fa8fd8c50bc62f0ee829223977741e0d1ae0476a1bc7d386c21da51388c40b"
PROVIDER="${CW_PROVIDER:-local}"
PYTHON_BIN="${COVERWHY_PYTHON:-python3}"
ENGINE="${CW_ENGINE:-ci}"

WORKDIR="${CW_WORKDIR:-}"
REPORT_KIND="${CW_REPORT_KIND:-coverage}"
BASE_REPORT="${CW_BASE_REPORT:-}"
HEAD_REPORT="${CW_HEAD_REPORT:-}"
JUNIT_BASE="${CW_JUNIT_BASE:-}"
JUNIT_HEAD="${CW_JUNIT_HEAD:-}"
BASE_MANIFEST="${CW_BASE_MANIFEST:-}"
HEAD_MANIFEST="${CW_HEAD_MANIFEST:-}"
BASE_DIR="${CW_BASE_DIR:-}"
HEAD_DIR="${CW_HEAD_DIR:-}"
EXPECT_REPORTS="${CW_EXPECT:-}"
EXPECT_JUNIT="${CW_EXPECT_JUNIT:-}"

FORMAT="${CW_FORMAT:-auto}"
MODE="${CW_MODE:-advisory}"
STRICT_SCOPE="${CW_STRICT_SCOPE:-false}"
NORMALIZE_SEPARATORS="${CW_NORMALIZE_SEPARATORS:-false}"
MIN_COVERAGE="${CW_MIN_COVERAGE:-}"
MAX_DROP_PP="${CW_MAX_DROP_PP:-}"
FAIL_ON_TEST_REGRESSION="${CW_FAIL_ON_TEST_REGRESSION:-false}"
OUT_DIR="${CW_OUT_DIR:-coverwhy-artifacts}"

BASELINE_KIND="${CW_BASELINE_KIND:-explicit-user}"
BASELINE_REF="${CW_BASELINE_REF:-}"
BRANCH="${CW_BRANCH:-}"
EXPECTED_BRANCH="${CW_EXPECTED_BRANCH:-}"
EXPECTED_BASE_BRANCH="${CW_EXPECTED_BASE_BRANCH:-}"
COMMIT_SHA="${CW_COMMIT_SHA:-}"
EXPECTED_COMMIT="${CW_EXPECTED_COMMIT:-}"
NATIVE_TEST_STATUS="${CW_NATIVE_TEST_STATUS:-}"
NATIVE_EXIT_FILE="${CW_NATIVE_EXIT_FILE:-}"
PROVIDER_JOB_SKIPPED="${CW_JOB_SKIPPED:-false}"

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
    add_error "invalid characters or Windows backslash in ${label}"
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

validate_relative_name() {
  local label="$1"
  local val="$2"
  if [ -z "$val" ]; then
    add_error "empty value in ${label}"
    return 1
  fi
  if ! validate_rel_or_abs_path "$label" "$val"; then
    return 1
  fi
  case "$val" in
    /*|*/)
      add_error "leading or trailing slash rejected in ${label}"
      return 1
      ;;
  esac
  return 0
}

trim_ascii_ws() {
  local s="$1"
  local prev=""
  while [ "$s" != "$prev" ]; do
    prev="$s"
    s="${s#[ $'\t'$'\r'$'\n']}"
    s="${s%[ $'\t'$'\r'$'\n']}"
  done
  printf '%s' "$s"
}

resolve_abspath() {
  local base_dir="$1"
  local target="$2"
  CW_BASE_DIR_RES="$base_dir" TARGET_PATH="$target" "$PYTHON_BIN" -c '
import os, sys
base = os.environ["CW_BASE_DIR_RES"]
target = os.environ["TARGET_PATH"]
if os.path.isabs(target):
    print(os.path.abspath(target))
else:
    print(os.path.abspath(os.path.join(base, target)))
'
}

BASE_CWD="$(pwd)"
if [ -n "$WORKDIR" ]; then
  if ! validate_rel_or_abs_path "workdir" "$WORKDIR"; then
    WORKDIR_BAD=1
  else
    WORKDIR_BAD=0
  fi
else
  WORKDIR_BAD=0
fi

if [ "$WORKDIR_BAD" -eq 0 ] && [ -n "$WORKDIR" ]; then
  if [ -L "$WORKDIR" ]; then
    add_error "symlink rejected for workdir: ${WORKDIR}"
    WORKDIR_BAD=1
  elif [ ! -d "$WORKDIR" ] || [ ! -r "$WORKDIR" ]; then
    add_error "missing or unreadable workdir: ${WORKDIR}"
    WORKDIR_BAD=1
  else
    BASE_CWD="$(resolve_abspath "$BASE_CWD" "$WORKDIR")"
  fi
fi

# Resolve native exit code first without masking NATIVE_EXIT_FILE when empty.
NATIVE_RAW=""
NATIVE_EXIT_CODE_PARSED=0
NATIVE_INVALID=0
if [ -n "${NATIVE_EXIT_CODE:-}" ]; then
  NATIVE_RAW="$NATIVE_EXIT_CODE"
elif [ -n "${NATIVE_EXIT_FILE:-}" ]; then
  if ! validate_rel_or_abs_path "native_exit_file" "$NATIVE_EXIT_FILE"; then
    NATIVE_INVALID=1
  else
    NEF_ABS="$(resolve_abspath "$BASE_CWD" "$NATIVE_EXIT_FILE")"
    if [ -L "$NATIVE_EXIT_FILE" ] || [ -L "$NEF_ABS" ]; then
      add_error "symlink rejected for native_exit_file"
      NATIVE_INVALID=1
    elif [ -e "$NEF_ABS" ]; then
      if [ ! -f "$NEF_ABS" ] || [ ! -r "$NEF_ABS" ]; then
        add_error "unreadable or non-regular native_exit_file"
        NATIVE_INVALID=1
      else
        NATIVE_RAW="$(<"$NEF_ABS")"
        NATIVE_RAW="$(trim_ascii_ws "$NATIVE_RAW")"
      fi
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

# Resolve OUT_DIR relative to BASE_CWD once validated.
RESOLVED_OUT_DIR=""

compute_effective_exit() {
  local diag_status="$1"
  local cov_rc="$2"
  local junit_rc="$3"
  local ci_rc="$4"
  if [ "$NATIVE_EXIT_CODE" -ne 0 ]; then
    printf '%s\n' "$NATIVE_EXIT_CODE"
    return 0
  fi
  case "$diag_status" in
    invalid_input|missing_artifact|coverage_error|junit_error|ci_error|skipped_required_job)
      printf '2\n'
      return 0
      ;;
  esac
  if [ "$MODE" = "strict" ]; then
    if { [ -n "$cov_rc" ] && [ "$cov_rc" -ne 0 ]; } \
      || { [ -n "$junit_rc" ] && [ "$junit_rc" -ne 0 ]; } \
      || { [ -n "$ci_rc" ] && [ "$ci_rc" -ne 0 ]; }; then
      printf '1\n'
      return 0
    fi
  fi
  printf '0\n'
}

refuse_output() {
  local reason="$1"
  local eff
  eff="$(compute_effective_exit "invalid_input" "" "" "")"
  printf 'CoverWhy output refused: %s; use a fresh output directory. Existing artifacts were retained.\n' "$reason" >&2 || :
  printf '{"schema":"coverwhy-provider-output-refusal-v1","diagnostic_status":"output_refused","reason":"%s","native_exit_code":%s,"effective_exit_code":%s,"status_json_written":false}\n' "$reason" "$NATIVE_EXIT_CODE" "$eff" >&2 || :
  exit "$eff"
}

if [ -z "$OUT_DIR" ]; then
  add_error "empty out_dir rejected"
  refuse_output "invalid_output_path"
fi
if ! validate_rel_or_abs_path "out_dir" "$OUT_DIR"; then
  refuse_output "invalid_output_path"
fi
case "$OUT_DIR" in
  -*)
    add_error "option-like out_dir rejected: ${OUT_DIR}"
    refuse_output "invalid_output_path"
    ;;
esac

if [ "$WORKDIR_BAD" -ne 0 ]; then
  RESOLVED_OUT_DIR="$(resolve_abspath "$(pwd)" "$OUT_DIR")"
else
  RESOLVED_OUT_DIR="$(resolve_abspath "$BASE_CWD" "$OUT_DIR")"
fi

reserve_output_dir() {
  local artifact
  if [ -L "$OUT_DIR" ] || [ -L "$RESOLVED_OUT_DIR" ] || { [ -e "$RESOLVED_OUT_DIR" ] && [ ! -d "$RESOLVED_OUT_DIR" ]; }; then
    refuse_output "unsafe_output_path"
  fi
  if ! mkdir -p -- "$RESOLVED_OUT_DIR" 2>/dev/null; then
    refuse_output "cannot_create_output_directory"
  fi
  for artifact in status.json ci-report.json ci-summary.md ci.stderr.txt coverage.json coverage.stderr.txt junit.md junit.json junit.stderr.txt junit-gate.txt; do
    if [ -e "$RESOLVED_OUT_DIR/$artifact" ] || [ -L "$RESOLVED_OUT_DIR/$artifact" ]; then
      refuse_output "existing_diagnostic_artifact"
    fi
  done
  # Atomic single-use claim marker; never removed or overwritten.
  if ! mkdir -- "$RESOLVED_OUT_DIR/.coverwhy-output-claimed" 2>/dev/null; then
    refuse_output "output_already_claimed"
  fi
}

reserve_output_dir

write_status() {
  local status_name="$1"
  local cov_rc="$2"
  local junit_rc="$3"
  local ci_rc="$4"
  local eff_rc="$5"
  CW_S_PROVIDER="$PROVIDER" \
  CW_S_ENGINE="$ENGINE" \
  CW_S_VERSION="$CW_VERSION" \
  CW_S_SHA="$CW_WHEEL_SHA256" \
  CW_S_KIND="$REPORT_KIND" \
  CW_S_MODE="$MODE" \
  CW_S_FORMAT="$FORMAT" \
  CW_S_NATIVE="$NATIVE_EXIT_CODE" \
  CW_S_COV="$cov_rc" \
  CW_S_JUNIT="$junit_rc" \
  CW_S_CI="$ci_rc" \
  CW_S_STATUS="$status_name" \
  CW_S_EFF="$eff_rc" \
  CW_S_BASE_KIND="$BASELINE_KIND" \
  CW_S_BASE_REF="$BASELINE_REF" \
  CW_S_BRANCH="$BRANCH" \
  CW_S_ERRORS="$ERRORS" \
  CW_S_OUT="$RESOLVED_OUT_DIR" \
  "$PYTHON_BIN" -c '
import json, os, pathlib
def opt_int(k):
    v = os.environ.get(k, "")
    return None if v == "" else int(v)
errs = [e for e in os.environ.get("CW_S_ERRORS", "").splitlines() if e]
data = {
    "schema": "coverwhy-provider-status-v1",
    "provider": os.environ["CW_S_PROVIDER"],
    "engine": os.environ["CW_S_ENGINE"],
    "coverwhy_version": os.environ["CW_S_VERSION"],
    "wheel_sha256": os.environ["CW_S_SHA"],
    "report_kind": os.environ["CW_S_KIND"],
    "mode": os.environ["CW_S_MODE"],
    "format": os.environ["CW_S_FORMAT"],
    "native_exit_code": int(os.environ["CW_S_NATIVE"]),
    "coverage_exit_code": opt_int("CW_S_COV"),
    "junit_exit_code": opt_int("CW_S_JUNIT"),
    "ci_exit_code": opt_int("CW_S_CI"),
    "diagnostic_status": os.environ["CW_S_STATUS"],
    "effective_exit_code": int(os.environ["CW_S_EFF"]),
    "baseline_kind": os.environ["CW_S_BASE_KIND"],
    "baseline_ref": os.environ["CW_S_BASE_REF"],
    "branch": os.environ["CW_S_BRANCH"],
    "validation_mode": "local_wrapper",
    "hosted_status": "hosted_unverified",
    "errors": errs,
}
out = pathlib.Path(os.environ["CW_S_OUT"])
(out / "status.json").write_text(
    json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
    encoding="utf-8",
)
'
}

if [ "$WORKDIR_BAD" -ne 0 ] || [ "$NATIVE_INVALID" -ne 0 ]; then
  eff="$(compute_effective_exit "invalid_input" "" "" "")"
  write_status "invalid_input" "" "" "" "$eff"
  exit "$eff"
fi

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
  abs_path="$(resolve_abspath "$BASE_CWD" "$val")"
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

INVALID_CONFIG=0
MISSING_ARTIFACT=0

case "$PROVIDER" in
  auto|github-actions|circleci|buildkite|gitlab-ci|jenkins|azure-devops|bitbucket-pipelines|local) ;;
  woodpecker|drone|concourse|tekton)
    add_error "unsupported CW_PROVIDER '${PROVIDER}': coverwhy-ci only accepts auto|github-actions|circleci|buildkite|gitlab-ci|jenkins|azure-devops|bitbucket-pipelines|local; use CW_PROVIDER=local for ${PROVIDER}"
    INVALID_CONFIG=1
    ;;
  *)
    add_error "invalid CW_PROVIDER '${PROVIDER}': expected one of auto|github-actions|circleci|buildkite|gitlab-ci|jenkins|azure-devops|bitbucket-pipelines|local (use CW_PROVIDER=local for Woodpecker, Drone, Concourse, or Tekton)"
    INVALID_CONFIG=1
    ;;
esac

case "$ENGINE" in
  ci|direct) ;;
  *)
    add_error "invalid engine: ${ENGINE} (expected ci or direct)"
    INVALID_CONFIG=1
    ;;
esac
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
case "$BASELINE_KIND" in
  base-tip|merge-base|previous-successful-run|last-comparable|explicit-user|none) ;;
  *)
    add_error "invalid baseline_kind: ${BASELINE_KIND}"
    INVALID_CONFIG=1
    ;;
esac
if [ -n "$NATIVE_TEST_STATUS" ]; then
  case "$NATIVE_TEST_STATUS" in
    passed|failed|cancelled|timed_out|skipped|unknown) ;;
    *)
      add_error "invalid native_test_status: ${NATIVE_TEST_STATUS}"
      INVALID_CONFIG=1
      ;;
  esac
fi

validate_bool "strict_scope" "$STRICT_SCOPE" || INVALID_CONFIG=1
validate_bool "normalize_separators" "$NORMALIZE_SEPARATORS" || INVALID_CONFIG=1
validate_bool "fail_on_test_regression" "$FAIL_ON_TEST_REGRESSION" || INVALID_CONFIG=1
validate_bool "job_skipped" "$PROVIDER_JOB_SKIPPED" || INVALID_CONFIG=1
validate_decimal "min_coverage" "$MIN_COVERAGE" || INVALID_CONFIG=1
validate_decimal "max_drop_pp" "$MAX_DROP_PP" || INVALID_CONFIG=1

if [ "$ENGINE" = "direct" ]; then
  if [ "$REPORT_KIND" = "coverage" ] && { [ -n "$JUNIT_BASE" ] || [ -n "$JUNIT_HEAD" ]; }; then
    add_error "junit_base/junit_head supplied with report_kind=coverage; use report_kind=both or junit"
    INVALID_CONFIG=1
  fi
  if [ "$REPORT_KIND" = "junit" ] && { [ -n "$BASE_REPORT" ] || [ -n "$HEAD_REPORT" ]; }; then
    add_error "base_report/head_report supplied with report_kind=junit; use report_kind=both or coverage"
    INVALID_CONFIG=1
  fi
fi

if [ "$INVALID_CONFIG" -ne 0 ]; then
  eff="$(compute_effective_exit "invalid_input" "" "" "")"
  write_status "invalid_input" "" "" "" "$eff"
  exit "$eff"
fi

if [ "$PROVIDER_JOB_SKIPPED" = "true" ]; then
  add_error "upstream required test job was skipped; refusing to treat skipped job as passing coverage"
  eff="$(compute_effective_exit "skipped_required_job" "" "" "")"
  write_status "skipped_required_job" "" "" "" "$eff"
  exit "$eff"
fi

ABS_BASE=""
ABS_HEAD=""
ABS_JUNIT_BASE=""
ABS_JUNIT_HEAD=""
ABS_BASE_MANIFEST=""
ABS_HEAD_MANIFEST=""
ABS_BASE_DIR=""
ABS_HEAD_DIR=""

if [ "$ENGINE" = "ci" ]; then
  if [ -n "$BASE_MANIFEST" ]; then
    if check_artifact "base_manifest" "$BASE_MANIFEST"; then ABS_BASE_MANIFEST="$RESOLVED_PATH"; else rc=$?; [ "$rc" -eq 2 ] && INVALID_CONFIG=1 || MISSING_ARTIFACT=1; fi
  fi
  if [ -n "$HEAD_MANIFEST" ]; then
    if check_artifact "head_manifest" "$HEAD_MANIFEST"; then ABS_HEAD_MANIFEST="$RESOLVED_PATH"; else rc=$?; [ "$rc" -eq 2 ] && INVALID_CONFIG=1 || MISSING_ARTIFACT=1; fi
  fi
  if [ -n "$BASE_DIR" ]; then
    if check_artifact "base_dir" "$BASE_DIR"; then ABS_BASE_DIR="$RESOLVED_PATH"; else rc=$?; [ "$rc" -eq 2 ] && INVALID_CONFIG=1 || MISSING_ARTIFACT=1; fi
  fi
  if [ -n "$HEAD_DIR" ]; then
    if check_artifact "head_dir" "$HEAD_DIR"; then ABS_HEAD_DIR="$RESOLVED_PATH"; else rc=$?; [ "$rc" -eq 2 ] && INVALID_CONFIG=1 || MISSING_ARTIFACT=1; fi
  fi
fi

if [ "$REPORT_KIND" = "coverage" ] || [ "$REPORT_KIND" = "both" ]; then
  if [ -n "$BASE_REPORT" ] || { [ -z "$ABS_BASE_MANIFEST" ] && [ -z "$ABS_BASE_DIR" ]; }; then
    if check_artifact "base_report" "$BASE_REPORT"; then ABS_BASE="$RESOLVED_PATH"; else rc=$?; [ "$rc" -eq 2 ] && INVALID_CONFIG=1 || MISSING_ARTIFACT=1; fi
  fi
  if [ -n "$HEAD_REPORT" ] || { [ -z "$ABS_HEAD_MANIFEST" ] && [ -z "$ABS_HEAD_DIR" ]; }; then
    if check_artifact "head_report" "$HEAD_REPORT"; then ABS_HEAD="$RESOLVED_PATH"; else rc=$?; [ "$rc" -eq 2 ] && INVALID_CONFIG=1 || MISSING_ARTIFACT=1; fi
  fi
fi

if [ "$REPORT_KIND" = "junit" ] || [ "$REPORT_KIND" = "both" ]; then
  if [ -n "$JUNIT_BASE" ] || { [ -z "$ABS_BASE_MANIFEST" ] && [ -z "$ABS_BASE_DIR" ]; }; then
    if check_artifact "junit_base" "$JUNIT_BASE"; then ABS_JUNIT_BASE="$RESOLVED_PATH"; else rc=$?; [ "$rc" -eq 2 ] && INVALID_CONFIG=1 || MISSING_ARTIFACT=1; fi
  fi
  if [ -n "$JUNIT_HEAD" ] || { [ -z "$ABS_HEAD_MANIFEST" ] && [ -z "$ABS_HEAD_DIR" ]; }; then
    if check_artifact "junit_head" "$JUNIT_HEAD"; then ABS_JUNIT_HEAD="$RESOLVED_PATH"; else rc=$?; [ "$rc" -eq 2 ] && INVALID_CONFIG=1 || MISSING_ARTIFACT=1; fi
  fi
fi

EXPECT_ARR=()
if [ -n "$EXPECT_REPORTS" ]; then
  IFS=',' read -r -a raw_exp <<< "$EXPECT_REPORTS"
  for item in "${raw_exp[@]}"; do
    item="$(trim_ascii_ws "$item")"
    if ! validate_relative_name "expect" "$item"; then
      INVALID_CONFIG=1
    else
      EXPECT_ARR+=("$item")
    fi
  done
fi

EXPECT_JUNIT_ARR=()
if [ -n "$EXPECT_JUNIT" ]; then
  IFS=',' read -r -a raw_expj <<< "$EXPECT_JUNIT"
  for item in "${raw_expj[@]}"; do
    item="$(trim_ascii_ws "$item")"
    if ! validate_relative_name "expect_junit" "$item"; then
      INVALID_CONFIG=1
    else
      EXPECT_JUNIT_ARR+=("$item")
    fi
  done
fi

if [ "$INVALID_CONFIG" -ne 0 ]; then
  eff="$(compute_effective_exit "invalid_input" "" "" "")"
  write_status "invalid_input" "" "" "" "$eff"
  exit "$eff"
fi
if [ "$MISSING_ARTIFACT" -ne 0 ]; then
  eff="$(compute_effective_exit "missing_artifact" "" "" "")"
  write_status "missing_artifact" "" "" "" "$eff"
  exit "$eff"
fi

TMP_VENV=""
cleanup() {
  if [ -n "$TMP_VENV" ] && [ -d "$TMP_VENV" ]; then
    rm -rf -- "$TMP_VENV"
  fi
}
trap cleanup EXIT

CW_CMD=()
CW_CI_CMD=()
CW_TESTS_CMD=()

if [ -n "${COVERWHY_REPO_ROOT:-}" ]; then
  REPO_ROOT="$COVERWHY_REPO_ROOT"
  if [ ! -f "${REPO_ROOT}/coverwhy.py" ] || [ ! -f "${REPO_ROOT}/coverwhy_ci.py" ]; then
    add_error "COVERWHY_REPO_ROOT missing coverwhy.py or coverwhy_ci.py: ${REPO_ROOT}"
    eff="$(compute_effective_exit "invalid_input" "" "" "")"
    write_status "invalid_input" "" "" "" "$eff"
    exit "$eff"
  fi
  CW_CMD=("$PYTHON_BIN" "${REPO_ROOT}/coverwhy.py")
  CW_CI_CMD=("$PYTHON_BIN" "${REPO_ROOT}/coverwhy_ci.py")
  CW_TESTS_CMD=("$PYTHON_BIN" "${REPO_ROOT}/testhealth.py")
elif [ -n "${COVERWHY_BIN:-}" ] || [ -n "${COVERWHY_CI_BIN:-}" ]; then
  if [ -n "${COVERWHY_BIN:-}" ]; then
    if [ ! -x "$COVERWHY_BIN" ]; then
      add_error "COVERWHY_BIN is not executable: ${COVERWHY_BIN}"
      eff="$(compute_effective_exit "invalid_input" "" "" "")"
      write_status "invalid_input" "" "" "" "$eff"
      exit "$eff"
    fi
    CW_CMD=("$COVERWHY_BIN")
    sibling_ci="$(dirname -- "$COVERWHY_BIN")/coverwhy-ci"
    sibling_tests="$(dirname -- "$COVERWHY_BIN")/coverwhy-tests"
    [ -z "${COVERWHY_CI_BIN:-}" ] && [ -x "$sibling_ci" ] && CW_CI_CMD=("$sibling_ci")
    [ -z "${COVERWHY_TESTS_BIN:-}" ] && [ -x "$sibling_tests" ] && CW_TESTS_CMD=("$sibling_tests")
  fi
  if [ -n "${COVERWHY_CI_BIN:-}" ]; then
    if [ ! -x "$COVERWHY_CI_BIN" ]; then
      add_error "COVERWHY_CI_BIN is not executable: ${COVERWHY_CI_BIN}"
      eff="$(compute_effective_exit "invalid_input" "" "" "")"
      write_status "invalid_input" "" "" "" "$eff"
      exit "$eff"
    fi
    CW_CI_CMD=("$COVERWHY_CI_BIN")
  fi
  if [ -n "${COVERWHY_TESTS_BIN:-}" ]; then
    CW_TESTS_CMD=("$COVERWHY_TESTS_BIN")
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
  CW_CMD=("${TMP_VENV}/venv/bin/coverwhy")
  CW_CI_CMD=("${TMP_VENV}/venv/bin/coverwhy-ci")
  CW_TESTS_CMD=("${TMP_VENV}/venv/bin/coverwhy-tests")
fi

COV_RC=""
JUNIT_RC=""
CI_RC=""

if [ "$ENGINE" = "ci" ]; then
  if [ "${#CW_CI_CMD[@]}" -eq 0 ]; then
    add_error "coverwhy-ci executable not found"
    eff="$(compute_effective_exit "ci_error" "" "" "2")"
    write_status "ci_error" "" "" "2" "$eff"
    exit "$eff"
  fi
  ci_args=(
    --provider "$PROVIDER"
    --mode "$MODE"
    --native-exit-code "$NATIVE_EXIT_CODE"
    --baseline-kind "$BASELINE_KIND"
    --json-out "${RESOLVED_OUT_DIR}/ci-report.json"
    --summary-out "${RESOLVED_OUT_DIR}/ci-summary.md"
  )
  [ -n "$NATIVE_TEST_STATUS" ] && ci_args+=(--native-test-status "$NATIVE_TEST_STATUS")
  [ -n "$ABS_BASE" ] && ci_args+=(--coverage-base "$ABS_BASE")
  [ -n "$ABS_HEAD" ] && ci_args+=(--coverage-head "$ABS_HEAD")
  [ -n "$ABS_JUNIT_BASE" ] && ci_args+=(--junit-base "$ABS_JUNIT_BASE")
  [ -n "$ABS_JUNIT_HEAD" ] && ci_args+=(--junit-head "$ABS_JUNIT_HEAD")
  [ -n "$ABS_BASE_MANIFEST" ] && ci_args+=(--base-manifest "$ABS_BASE_MANIFEST")
  [ -n "$ABS_HEAD_MANIFEST" ] && ci_args+=(--manifest "$ABS_HEAD_MANIFEST")
  [ -n "$ABS_BASE_DIR" ] && ci_args+=(--base "$ABS_BASE_DIR")
  [ -n "$ABS_HEAD_DIR" ] && ci_args+=(--head "$ABS_HEAD_DIR")
  [ "$STRICT_SCOPE" = "true" ] && ci_args+=(--strict-scope)
  [ "$NORMALIZE_SEPARATORS" = "true" ] && ci_args+=(--normalize-separators)
  [ -n "$MIN_COVERAGE" ] && ci_args+=(--min-coverage "$MIN_COVERAGE")
  [ -n "$MAX_DROP_PP" ] && ci_args+=(--max-drop-pp "$MAX_DROP_PP")
  [ -n "$BRANCH" ] && ci_args+=(--branch "$BRANCH")
  [ -n "$EXPECTED_BRANCH" ] && ci_args+=(--expected-branch "$EXPECTED_BRANCH")
  [ -n "$EXPECTED_BASE_BRANCH" ] && ci_args+=(--expected-base-branch "$EXPECTED_BASE_BRANCH")
  [ -n "$COMMIT_SHA" ] && ci_args+=(--commit-sha "$COMMIT_SHA")
  [ -n "$EXPECTED_COMMIT" ] && ci_args+=(--expected-commit "$EXPECTED_COMMIT")
  for exp in "${EXPECT_ARR[@]+"${EXPECT_ARR[@]}"}"; do
    ci_args+=(--expect "$exp")
  done
  for expj in "${EXPECT_JUNIT_ARR[@]+"${EXPECT_JUNIT_ARR[@]}"}"; do
    ci_args+=(--expect-junit "$expj")
  done

  if "${CW_CI_CMD[@]}" "${ci_args[@]}" >"${RESOLVED_OUT_DIR}/ci.stdout.txt" 2>"${RESOLVED_OUT_DIR}/ci.stderr.txt"; then
    CI_RC=0
  else
    CI_RC=$?
  fi
else
  if [ "$REPORT_KIND" = "coverage" ] || [ "$REPORT_KIND" = "both" ]; then
    cov_args=(--json)
    [ "$FORMAT" != "auto" ] && cov_args+=(--format "$FORMAT")
    [ "$STRICT_SCOPE" = "true" ] && cov_args+=(--strict-scope)
    [ "$NORMALIZE_SEPARATORS" = "true" ] && cov_args+=(--normalize-separators)
    [ -n "$MIN_COVERAGE" ] && cov_args+=(--min-coverage "$MIN_COVERAGE")
    [ -n "$MAX_DROP_PP" ] && cov_args+=(--max-drop-pp "$MAX_DROP_PP")
    if "${CW_CMD[@]}" "${cov_args[@]}" -- "$ABS_BASE" "$ABS_HEAD" >"${RESOLVED_OUT_DIR}/coverage.json" 2>"${RESOLVED_OUT_DIR}/coverage.stderr.txt"; then
      COV_RC=0
    else
      COV_RC=$?
    fi
  fi
  if [ "$REPORT_KIND" = "junit" ] || [ "$REPORT_KIND" = "both" ]; then
    if [ "${#CW_TESTS_CMD[@]}" -eq 0 ]; then
      add_error "coverwhy-tests executable not found"
      eff="$(compute_effective_exit "junit_error" "$COV_RC" "2" "")"
      write_status "junit_error" "$COV_RC" "2" "" "$eff"
      exit "$eff"
    fi
    junit_json_rc=0
    junit_gate_rc=0
    if "${CW_TESTS_CMD[@]}" --json -- "$ABS_JUNIT_BASE" "$ABS_JUNIT_HEAD" >"${RESOLVED_OUT_DIR}/junit.json" 2>"${RESOLVED_OUT_DIR}/junit.stderr.txt"; then
      junit_json_rc=0
    else
      junit_json_rc=$?
    fi
    if [ "$FAIL_ON_TEST_REGRESSION" = "true" ] && [ "$junit_json_rc" -eq 0 ]; then
      if "${CW_TESTS_CMD[@]}" --comparable --fail-on-regression -- "$ABS_JUNIT_BASE" "$ABS_JUNIT_HEAD" >"${RESOLVED_OUT_DIR}/junit-gate.txt" 2>>"${RESOLVED_OUT_DIR}/junit.stderr.txt"; then
        junit_gate_rc=0
      else
        junit_gate_rc=$?
      fi
    fi
    if [ "$junit_json_rc" -ge 2 ] || [ "$junit_gate_rc" -ge 2 ]; then
      JUNIT_RC=2
    elif [ "$junit_gate_rc" -ne 0 ]; then
      JUNIT_RC="$junit_gate_rc"
    else
      JUNIT_RC="$junit_json_rc"
    fi
  fi
fi

DIAG_STATUS="ok"
if [ -n "$CI_RC" ]; then
  if [ "$CI_RC" -ge 2 ]; then
    DIAG_STATUS="ci_error"
    last_ci_err=""
    if [ -f "${RESOLVED_OUT_DIR}/ci.stderr.txt" ]; then
      last_ci_err="$(awk 'NF { line=$0 } END { print line }' "${RESOLVED_OUT_DIR}/ci.stderr.txt")"
    fi
    if [ -n "$last_ci_err" ]; then
      add_error "coverwhy-ci exited ${CI_RC} (see ci.stderr.txt): ${last_ci_err}"
    else
      add_error "coverwhy-ci exited ${CI_RC} (see ci.stderr.txt)"
    fi
  elif [ "$CI_RC" -ne 0 ]; then
    DIAG_STATUS="ci_failed"
  fi
elif [ -n "$COV_RC" ] && [ "$COV_RC" -ge 2 ]; then
  DIAG_STATUS="coverage_error"
elif [ -n "$JUNIT_RC" ] && [ "$JUNIT_RC" -ge 2 ]; then
  DIAG_STATUS="junit_error"
elif [ -n "$COV_RC" ] && [ "$COV_RC" -ne 0 ]; then
  DIAG_STATUS="coverage_failed"
elif [ -n "$JUNIT_RC" ] && [ "$JUNIT_RC" -ne 0 ]; then
  DIAG_STATUS="junit_failed"
fi

EFF_RC="$(compute_effective_exit "$DIAG_STATUS" "$COV_RC" "$JUNIT_RC" "$CI_RC")"
write_status "$DIAG_STATUS" "$COV_RC" "$JUNIT_RC" "$CI_RC" "$EFF_RC"
exit "$EFF_RC"
