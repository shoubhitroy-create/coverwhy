"""Compare explicitly saved test-operation evidence offline."""
from __future__ import annotations
import json
from pathlib import Path
import sys
from typing import Any
from coverwhy_evidence_io import EvidenceArgumentParser as Parser, emit_stdout
from . import collection, mutation, requirements, retries, orchestration, generation, assertions, impact, testdata, assurance, temporal
from .common import InputError, read

WORKFLOWS = {**collection.WORKFLOWS, **mutation.WORKFLOWS, **requirements.WORKFLOWS, **retries.WORKFLOWS, **orchestration.WORKFLOWS, **generation.WORKFLOWS, **assertions.WORKFLOWS, **impact.WORKFLOWS, **testdata.PROPOSED_WORKFLOWS, **assurance.WORKFLOWS, **temporal.WORKFLOWS}
def render(report: dict[str, Any]) -> str:
    lines = [f"Test-operation evidence: {report['workflow']}", f"Status: {report['status']} (advisory only)"]
    for code, number in report["facts"].items():
        lines.append(f"{code.replace('_', ' ')}: {number}")
    for kind in ("review_reasons", "uncertainty_reasons"):
        for reason in report[kind]:
            # The legacy reason code identifies missing prior identities,
            # not necessarily a lower net count. Keep machine JSON stable.
            display_reason = ("previously listed tests absent from candidate collection"
                              if reason == "collection_decreased" else reason.replace("_", " "))
            lines.append(f"{kind.replace('_', ' ')}: {display_reason}")
    lines.extend(report["limits"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("workflow", choices=tuple(WORKFLOWS))
    parser.add_argument("evidence", type=Path, help="one explicit saved JSON interchange")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        body, _digest = read(args.evidence)
        report = WORKFLOWS[args.workflow](body)
        text = json.dumps(report, indent=2, ensure_ascii=True) if args.json else render(report)
        return emit_stdout(text)
    except (InputError, OSError, ValueError, KeyError, TypeError, OverflowError):
        print("Test-operation evidence rejected: invalid, unsupported or unavailable input.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
