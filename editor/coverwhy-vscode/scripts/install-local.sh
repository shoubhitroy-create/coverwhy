#!/usr/bin/env sh
set -eu

EXTENSIONS_DIR="${COVERWHY_VSCODE_EXTENSIONS_DIR:-$HOME/.vscode/extensions}"
SOURCE_DIR="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
TARGET_DIR="$EXTENSIONS_DIR/coverwhy-local-preview.coverwhy-local-diagnostics-preview-0.0.1"

if [ "${1:-}" = "--uninstall" ]; then
  if [ -d "$TARGET_DIR" ]; then
    rm -rf "$TARGET_DIR"
    printf 'Uninstalled local CoverWhy VS Code preview from: %s\n' "$TARGET_DIR"
  else
    printf 'Not installed at: %s\n' "$TARGET_DIR"
  fi
  exit 0
fi

mkdir -p "$EXTENSIONS_DIR"
rm -rf "$TARGET_DIR"
mkdir -p "$TARGET_DIR"
for item in package.json LICENSE README.md src examples; do
  if [ -e "$SOURCE_DIR/$item" ]; then
    cp -R "$SOURCE_DIR/$item" "$TARGET_DIR/$item"
  fi
done
printf 'Installed local CoverWhy VS Code preview to: %s\n' "$TARGET_DIR"
printf 'Reload VS Code to activate commands. Offline fallback: run coverwhy or coverwhy-tests directly in your terminal.\n'
