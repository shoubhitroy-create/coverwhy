"""Generate the static PR-health field vocabulary and synthetic CLI preset.

Run from the combined source candidate, or pass the path to the exact
separately verified producer checkout's coverwhy_pr_health.py.
"""
from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def build(source: Path) -> str:
    names = {"FAMILIES", "STATUSES", "METRIC_LABELS"}
    fields = {}
    for node in ast.parse(source.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            name = node.targets[0]
            if isinstance(name, ast.Name) and name.id in names:
                fields[name.id] = ast.literal_eval(node.value)
    if fields.keys() != names:
        raise ValueError("Missing stable producer vocabulary.")
    vocabulary = json.loads((source.parent / "docs/pr-health-vocabulary.json").read_text(encoding="utf-8"))
    if (vocabulary["metrics"] != fields["METRIC_LABELS"]
            or vocabulary["families"] != list(fields["FAMILIES"])
            or vocabulary["statuses"] != list(fields["STATUSES"])):
        raise ValueError("Producer vocabulary differs from its documented contract.")
    fields["REASON_CODES"] = vocabulary["reason_codes"]
    fields["TOP_KEYS"] = vocabulary["top_keys"]
    fields["ROW_KEYS"] = vocabulary["row_keys"]
    result = subprocess.run([sys.executable, "-m", "coverwhy_pr_health",
                             "--report", "coverage", "examples/pr-health/coverage.json",
                             "--expect", "coverage", "--expect", "tests",
                             "--same-pr-scope", "--json"],
                            cwd=source.parent, capture_output=True, text=True, check=True)
    fields["sample"] = json.loads(result.stdout)
    return ("/* Generated from exact PR-health producer vocabulary and synthetic example. */\n"
            "globalThis.CW_WORKBENCH_PR_CATALOG = " +
            json.dumps(fields, ensure_ascii=True, sort_keys=True, indent=2) + ";\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=ROOT / "coverwhy_pr_health.py")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = build(args.source.resolve())
    path = ROOT / "docs" / "product-workbench" / "pr-catalog.js"
    if args.check:
        return 0 if path.read_text(encoding="utf-8") == data else 1
    path.write_text(data, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
