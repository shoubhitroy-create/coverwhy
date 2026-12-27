"""Standalone local source review entrypoint."""
from __future__ import annotations
import json
import sys
from typing import Any, Callable, Optional, Sequence
from coverwhy_evidence_io import EvidenceArgumentParser as Parser, emit_stdout
from . import api, maintain, refactor, gitmeta, test_source, runtime_markers, models, gitdetails, patch_review, history
from .core import Evidence, InputError, compare, parse_source, read_selected

SOURCE_WORKFLOWS: dict[str, tuple[str, Callable[[Any], Evidence], str]] = {**api.WORKFLOWS, **maintain.WORKFLOWS, **refactor.WORKFLOWS, **test_source.WORKFLOWS, **runtime_markers.WORKFLOWS, **models.WORKFLOWS}
WORKFLOWS: dict[str, tuple[str, Callable[[Any], Evidence], str]] = {**SOURCE_WORKFLOWS, **gitmeta.WORKFLOWS, **gitdetails.WORKFLOWS, **patch_review.WORKFLOWS, **history.WORKFLOWS}
def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = Parser(description="Compare explicitly selected saved source evidence, locally and advisory only.")
    parser.add_argument("workflow", choices=sorted(set(WORKFLOWS)|set(patch_review.PAIR_WORKFLOWS)|set(history.PAIR_WORKFLOWS)))
    parser.add_argument("before")
    parser.add_argument("after")
    parser.add_argument("--same-scope", action="store_true", help="Caller asserts comparable selected scope; never independently verified")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.workflow in patch_review.PAIR_WORKFLOWS:
            title, caveat, overlap = patch_review.PAIR_WORKFLOWS[args.workflow]
            result = patch_review.pair_report(args.workflow,title,caveat,read_selected(args.before),read_selected(args.after),args.same_scope,overlap)
        elif args.workflow in history.PAIR_WORKFLOWS:
            title,caveat=history.PAIR_WORKFLOWS[args.workflow]
            result=history.consistency_pair(args.workflow,title,caveat,read_selected(args.before),read_selected(args.after),args.same_scope)
        else:
            title, collector, caveat = WORKFLOWS[args.workflow]
            loader = parse_source if args.workflow in SOURCE_WORKFLOWS else lambda data: data
            first = collector(loader(read_selected(args.before)))
            second = collector(loader(read_selected(args.after)))
            result = compare(args.workflow, title, caveat, first, second, args.same_scope)
    except (InputError, RecursionError, MemoryError):
        print("Input or evidence exceeds supported local source-review limits.", file=sys.stderr)
        return 2
    out = json.dumps(result, ensure_ascii=True, indent=2)
    if not args.json:
        out = "\n".join((title, "Advisory evidence: " + result["status"], str(result["counts"]),
             "Unresolved evidence: " + str(result["unresolved_before"]) + " -> " + str(result["unresolved_after"]),
             *(str(row) for row in result["rows"]), *result["limits"]))
    return emit_stdout(out)

if __name__ == "__main__":
    raise SystemExit(main())
