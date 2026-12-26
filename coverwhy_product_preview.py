"""One local source preview for independent saved-evidence workflows."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import NoReturn, Optional, Sequence

from coverwhy_diagnostics_preview import TOOLS as FIRST_TOOLS

# Do not register package scripts, discover reports or change specialist CLIs.
SECOND_TOOLS = {
    "terraform": "Inspect or compare saved Terraform/OpenTofu plan evidence",
    "footprint": "Explain saved bundler and file-manifest footprint changes",
    "migrations": "Inspect saved database migration inventory and lint drift",
    "snapshots": "Compare saved JSON snapshot shape and dotenv key inventories",
    "sbom": "Compare saved CycloneDX/SPDX package, license and relationship observations",
    "binary": "Compare saved GNU section/symbol and OCI manifest sizes",
    "kubernetes": "Compare saved rendered Kubernetes manifests",
}
THIRD_TOOLS = {
    "typecheck": "Compare saved mypy/Pyright type-checker error debt and scope evidence",
    "statbench": "Inspect repeated-run benchmark evidence and environment drift",
    "contracts": "Inspect and compare saved oasdiff or Buf contract findings",
    "lock-integrity": "Inspect saved npm, uv and Cargo lock/manifest/graph evidence",
    "security-policy": "Review saved scanner findings with explicit selection and expiring exceptions",
}
COMMANDS = {k: v for k, v in FIRST_TOOLS.items() if k != "demo"}
COMMANDS.update(SECOND_TOOLS)
COMMANDS.update(THIRD_TOOLS)
COMMANDS.update({"demo": "Try saved binary measurements from an actual synthetic C rebuild",
                 "report-demo": "Try a real synthetic Ruff comparison with supporting Git patch context"})


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        super().error("unknown or invalid preview command; use --help")


def _demo() -> int:
    from coverwhy_binary_sizes import main as invoke
    root = Path(__file__).resolve().parent / "examples" / "binary-sizes"
    print("Synthetic C build evidence: section bytes before and after.")
    code = invoke(["sections", str(root / "before.size.txt"), str(root / "after.size.txt")])
    if code:
        return code
    print("\nSupporting evidence: saved symbol measurements from the same two compiled artifacts.")
    code = invoke(["symbols", str(root / "before.nm.txt"), str(root / "after.nm.txt")])
    if code:
        return code
    print("\nThe larger reported BSS and one larger listed symbol warrant inspection; they do not establish "
          "a unique on-disk size or prove a full causal explanation. No executable was run.")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    parser = _Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                     epilog="Run any specialized command with --help. All inputs are selected explicitly.")
    parser.add_argument("command", nargs="?", choices=COMMANDS,
                        help="\n".join(f"{name}: {desc}" for name, desc in COMMANDS.items()))
    if not args or args[0] in ("-h", "--help"):
        parser.print_help()
        return 0
    command, rest = args[0], args[1:]
    if command not in COMMANDS:
        parser.error("unknown command")
    if command in ("demo", "report-demo"):
        if rest in (["-h"], ["--help"]):
            print(COMMANDS[command])
            return 0
        if rest:
            parser.error("demo takes no arguments")
        if command == "demo":
            return _demo()
        from coverwhy_diagnostics_preview import main as original
        return original(["demo"])
    if command in FIRST_TOOLS:
        from coverwhy_diagnostics_preview import main as original
        return original(args)
    if command == "terraform":
        from coverwhy_tfplan import main as terraform
        return terraform(rest)
    if command == "footprint":
        from coverwhy_footprint import main as footprint
        return footprint(rest)
    if command == "migrations":
        from coverwhy_migrations import main as migrations
        return migrations(rest)
    if command == "snapshots":
        from coverwhy_snapshots import main as snapshots
        return snapshots(rest)
    if command == "sbom":
        from coverwhy_sbom import main as sbom
        return sbom(rest)
    if command == "binary":
        from coverwhy_binary_sizes import main as binary
        return binary(rest)
    if command == "typecheck":
        from coverwhy_typechanges import main as typecheck
        return typecheck(rest)
    if command == "statbench":
        from coverwhy_statbench import main as statbench
        return statbench(rest)
    if command == "contracts":
        from coverwhy_contract_reports import main as contracts
        return contracts(rest)
    if command == "lock-integrity":
        from coverwhy_lock_integrity import main as locks
        return locks(rest)
    if command == "security-policy":
        from coverwhy_security_policy import main as security_policy
        return security_policy(rest)
    from coverwhy_kube_changes import main as kube
    return kube(rest)


if __name__ == "__main__":
    raise SystemExit(main())
