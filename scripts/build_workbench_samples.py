"""Build deterministic local synthetic workbench presets using actual CLIs."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def run(*args: str) -> dict:
    proc = subprocess.run([sys.executable, "-m", *args], cwd=ROOT, capture_output=True,
                          text=True, check=True)
    return json.loads(proc.stdout)


def content() -> str:
    with tempfile.TemporaryDirectory() as directory:
        a = Path(directory) / "a.log"
        b = Path(directory) / "b.log"
        a.write_text("Set up test job\nModuleNotFoundError: No module named example\n"
                     "Process completed with exit code 1.\n", encoding="utf-8")
        b.write_text("Set up test job\nnpm ERR! code ETIMEDOUT\n"
                     "Process completed with exit code 1.\n", encoding="utf-8")
        first = run("coverwhy_logs", "diagnose", str(a), "--json")
        second = run("coverwhy_logs", "diagnose", str(b), "--json")
        compare = run("coverwhy_logs", "compare", str(a), str(b), "--json")
    contract = run("coverwhy_config_contract", "check",
                   "examples/config-contract/contract-before.json",
                   "examples/config-contract/template.env.example", "--json")
    # The PR-health producer is developed independently. Its preset, when
    # available, is generated through the same source CLI, never fabricated.
    # Keep presets independent of the future producer's packaging status.
    return ("/* Generated deterministic synthetic examples; not live project data. */\n"
            "globalThis.CW_WORKBENCH_SAMPLES = " + json.dumps(
                {"first": first, "second": second, "compare": compare, "config": contract},
                ensure_ascii=True, sort_keys=True, indent=2) + ";\n")


def main() -> int:
    path = ROOT / "docs" / "product-workbench" / "samples.js"
    if sys.argv[1:] == ["--check"]:
        return 0 if path.read_text(encoding="utf-8") == content() else 1
    if sys.argv[1:]:
        return 2
    path.write_text(content(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
