"""One offline source-preview entrypoint for saved developer evidence."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import NoReturn, Optional, Sequence

TOOLS = {
    "dependencies": "Compare saved npm lockfiles or pinned Python environments",
    "benchmark": "Inspect and compare saved performance reports",
    "api": "Review compatibility observations from saved OpenAPI JSON contracts",
    "quality": "Explain changes in reported static-analysis findings",
    "security": "Compare findings already reported by vulnerability scanners",
    "changes": "Review explicit saved Git patch context for surprising report changes",
    "demo": "Try a small synthetic linter comparison and its corresponding Git patch",
}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("unknown or invalid preview command; use --help")


def _demo() -> int:
    from coverwhy_quality import main as quality_main
    from coverwhy_changes import main as changes_main
    root = Path(__file__).resolve().parent / "examples" / "diagnostic-context"
    print("Synthetic example: same linter finding count, different findings.")
    print("The two files are saved Ruff reports from two synthetic source snapshots.")
    quality_status = quality_main([str(root / "ruff-before.json"), str(root / "ruff-after.json"), "--format", "ruff"])
    if quality_status:
        return quality_status
    print("\nSupporting evidence: the Git patch between the same synthetic snapshots.")
    patch_status = changes_main(["summarize", str(root / "change.patch")])
    if patch_status:
        return patch_status
    print("\nThese reports describe observations, not a verified cause or test adequacy. "
          "Anonymous identifiers are local to each report and are not joined across reports.")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    parser = _Parser(description=__doc__,
                     epilog="Run any command with --help for its exact saved-input formats and options.",
                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=TOOLS, nargs="?", help="\n".join(f"{k}: {v}" for k, v in TOOLS.items()))
    if not args or args[0] in ("-h", "--help"):
        parser.print_help()
        return 0
    command = args[0]
    rest = args[1:]
    if command not in TOOLS:
        parser.error("unknown command")
    if command == "demo":
        if rest:
            if rest in (["--help"], ["-h"]):
                print(TOOLS["demo"])
                return 0
            parser.error("demo does not take arguments")
        return _demo()
    if command == "dependencies":
        from coverwhy_dependencies import main as invoke_dependencies
        return invoke_dependencies(rest)
    if command == "benchmark":
        from coverwhy_benchmarks import main as invoke_benchmark
        return invoke_benchmark(rest)
    if command == "api":
        from coverwhy_api import main as invoke_api
        return invoke_api(rest)
    if command == "quality":
        from coverwhy_quality import main as invoke_quality
        return invoke_quality(rest)
    if command == "security":
        from coverwhy_security_changes import main as invoke_security
        return invoke_security(rest)
    from coverwhy_changes import main as invoke_changes
    return invoke_changes(rest)


if __name__ == "__main__":
    raise SystemExit(main())
