"""Read saved evidence; emit bounded redacted advisory findings only."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from coverwhy_evidence_io import EvidenceArgumentParser as Parser, emit_stdout

from . import (
    build_access,
    common,
    compile_db,
    constraints,
    index_mirror,
    linkage,
    notices,
    ownership,
    provenance,
    release_bundle,
    wheelhouse,
)

FAMILIES = {
    "constraints": constraints.analyze,
    "ownership": ownership.analyze,
    "compile-db": compile_db.analyze,
    "linkage": linkage.analyze,
    "release-bundle": release_bundle.analyze,
    "provenance": provenance.analyze,
    "wheelhouse": wheelhouse.analyze,
    "notices": notices.analyze,
    "build-access": build_access.analyze,
    "index-mirror": index_mirror.analyze,
}


def main(argv: list[str] | None = None) -> int:
    parser = Parser(
        prog="python -m coverwhy_supply_diagnostics",
        description=__doc__,
        allow_abbrev=False,
    )
    parser.add_argument("family", choices=tuple(FAMILIES))
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = FAMILIES[args.family](common.load(args.evidence))
        if args.json:
            output = json.dumps(report, ensure_ascii=True, sort_keys=True)
        else:
            lines = [
                "Advisory recorded evidence only; no safety or resolution guarantee."
            ]
            lines.extend(
                f"{key}: {value}" for key, value in sorted(report["counts"].items())
            )
            lines.append(f"Inconclusive records: {report['inconclusive_records']}")
            lines.append(
                "No findings is not a pass; supplied scope is not independently proven."
            )
            output = "\n".join(lines)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        print(
            "Invalid, unsupported, unavailable or over-limit saved evidence.",
            file=sys.stderr,
        )
        return 2
    return emit_stdout(output)


if __name__ == "__main__":
    raise SystemExit(main())
