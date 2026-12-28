#!/usr/bin/env bash
# Run on a physical Mac or genuine native macOS runner only. No publication.
set -euo pipefail
kit="$(cd -- "$(dirname -- "$0")" && pwd -P)"
if [[ "$(uname -s)" != Darwin ]]; then
  echo "This test requires native macOS; Linux and Windows cannot provide this receipt." >&2
  exit 2
fi
py="${1:-python3.12}"
if ! command -v "$py" >/dev/null; then
  echo "Install native Python 3.12 (or 3.13 for Intel) before running." >&2; exit 2
fi
if ! command -v go >/dev/null || ! command -v git >/dev/null; then
  echo "Install Git and native Go first, as used in the CI suite." >&2; exit 2
fi
arch="$("$py" -c 'import platform; print(platform.machine())')"
ver="$("$py" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
case "$arch:$ver" in
  arm64:3.12) cell=mac-arm-py12 ;;
  x86_64:3.12) cell=mac-intel-py12 ;;
  x86_64:3.13) cell=mac-intel-py13 ;;
  *) echo "Unsupported acceptance cell: $arch $ver"; exit 2 ;;
esac
translated="$(/usr/sbin/sysctl -in sysctl.proc_translated || true)"
if [[ "$translated" != '' && "$translated" != 0 ]]; then echo "Rosetta is not native verification."; exit 2; fi
if [[ "$(uname -m)" != "$arch" ]]; then echo "Architecture mismatch."; exit 2; fi
expected="0a2fe8cf28f4649cc5530b50a1da050b25ad2072de04bdd39eebf7a3718b27bc"
actual="$(shasum -a 256 "$kit/candidate.bundle" | awk '{print $1}')"
[[ "$expected" == "$actual" ]] || { echo "Bundle checksum mismatch"; exit 2; }
work="$(mktemp -d "${TMPDIR:-/tmp}/coverwhy-native.XXXXXXXX")"
work="$(cd "$work" && pwd -P)"
results="$work/receipt"
mkdir "$results" "$work/tmp"
export TMPDIR="$work/tmp" PYTHONDONTWRITEBYTECODE=1 GIT_TERMINAL_PROMPT=0
unset GITHUB_SHA
archive="$kit/CoverWhy-${cell}-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
finish() {
  rc=$?
  trap - EXIT
  printf '%s\n' "$rc" > "$results/exit-code.txt"
  tar -czf "$archive" -C "$work" receipt
  echo "Receipt archive: $archive (exit $rc). Review logs before sharing."
  exit "$rc"
}
trap finish EXIT
{
  sw_vers
  uname -smr
  "$py" -c 'import platform,sys; print(platform.system(), platform.machine(), sys.version)'
  go version
  git --version
  echo "sysctl.proc_translated=${translated:-0}"
  echo "cell=$cell"
} > "$results/host.txt"
# Public source + an exact locally reviewed staging bundle. No credential or write access required.
git -c core.autocrlf=false clone --no-checkout https://github.com/shoubhitroy-create/coverwhy.git "$work/repo"
cd "$work/repo"
git -c core.autocrlf=false fetch "$kit/candidate.bundle" release/v080-with-verified-docs:refs/heads/native-test-only
git -c core.autocrlf=false checkout --detach d540bf4b070428c825baba94b9c01e29366d749d
"$py" -m venv "$work/venv"
python="$work/venv/bin/python"
"$python" -m pip install coverage 'setuptools>=77' wheel build twine > "$results/dependencies.txt" 2>&1
"$python" -m pip freeze >> "$results/dependencies.txt"
args=(--commit d540bf4b070428c825baba94b9c01e29366d749d --tree 5aa819d1bad1e329ecdd91676dad2a5e10c78f1d --version 0.8.0 --production-commit 72a64174f54247a3010110ca83d4dd5bfcc5cd9a --production-version 0.7.2 --cell "$cell")
"$python" release_preflight.py candidate "${args[@]}" | tee "$results/candidate.json"
"$python" -m unittest -v 2>&1 | tee "$results/full-source-suite.log"
"$python" release_preflight.py artifacts "${args[@]}" | tee "$results/artifacts.json"
"$python" release_preflight.py candidate "${args[@]}" | tee "$results/recheck.json"
