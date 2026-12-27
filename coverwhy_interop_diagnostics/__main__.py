"""Explicit offline saved-evidence workflow dispatcher."""
from __future__ import annotations

import json
import sys
from typing import Optional, Sequence

from coverwhy_evidence_io import EvidenceArgumentParser as Parser, emit_stdout
from . import batch1, batch2, batch3, batch4, batch5, batch6, batch7, batch8, batch9, batch10
from .core import InputError, read, run

WORKFLOWS = {**batch1.WORKFLOWS, **batch2.WORKFLOWS, **batch3.WORKFLOWS, **batch4.WORKFLOWS, **batch5.WORKFLOWS, **batch6.WORKFLOWS, **batch7.WORKFLOWS, **batch8.WORKFLOWS, **batch9.WORKFLOWS, **batch10.WORKFLOWS}


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = Parser(description=__doc__)
    p.add_argument("workflow", choices=sorted(WORKFLOWS))
    p.add_argument("evidence", help="explicit local saved versioned JSON; no discovery")
    args = p.parse_args(argv)
    try:
        result = run(args.workflow, read(args.evidence), WORKFLOWS[args.workflow])
    except InputError as error:
        print("CoverWhy interoperability: " + str(error), file=sys.stderr)
        return 2
    return emit_stdout(json.dumps(result, ensure_ascii=True, allow_nan=False, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
