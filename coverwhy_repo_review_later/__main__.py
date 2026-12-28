"""Explicit offline repository evidence diagnostics (experimental source preview)."""
from __future__ import annotations

import json
from typing import Optional, Sequence

from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout, read_selected_bytes, read_selected_pair
from .common import InputError, MAX_BYTES, MAX_SOURCE_BYTES, Report, need
from . import history, repository, source

WORKFLOWS = {
    "range-series-review": (1, "Saved git range-diff --no-color --no-patch old-range new-range; producer pairing and changed patch observations, not semantic equivalence."),
    "bisect-history-review": (1, "Saved git bisect log of one default good/bad session started without options; not commands to execute or root-cause proof."),
    "blame-attribution-drift": (2, "Two saved git blame --line-porcelain --no-abbrev selections. Only unique equal line text is paired; exact recorded unquoted origin filename, object and original line observations only. Quoted/ambiguous/uncommitted/ignored and differing scope limit attribution."),
    "history-cochange": (2, "Saved git log -z --format=%H --numstat --no-renames and explicit selected changed paths from git diff --name-only -z. Observed co-change frequency, not causality or architectural dependency."),
    "object-store-footprint": (2, "Saved git count-objects -v (not -vH) from caller-attested same scope. KiB counters are reported rounded storage evidence, not precise reclaimable bytes."),
    "object-integrity-receipts": (1, "Saved git fsck --full --no-progress combined stdout/stderr and optional caller-recorded exit. Dangling/unreachable objects do not themselves establish corruption."),
    "commit-attestation-review": (1, "Saved git log -z --format=%H%x00%G?%x00%(trailers:key=Signed-off-by,valueonly,separator=%x1f). Recorded Git signature status and trailer presence only; no cryptographic verification, identity or DCO certification."),
    "codeowners-coverage": (2, "Explicit saved CODEOWNERS-like file and changed paths as git diff --name-only -z. Only root-anchored literal file/directory, global * and simple *.ext supported. Unsupported rules may override; no repository permission or actual review assignment verified."),
    "ref-shorthand-ambiguity": (1, "Saved git show-ref without --abbrev or -d. Exact shorthand collisions in heads/tags/remotes only; no ref resolution, fetching or checkout."),
    "python-grammar-targets": (2, "Two explicit UTF-8 Python sources, selected features versions 3.7 through local interpreter. Best-effort ast.parse feature_version plus selected known post-target syntax markers, not exhaustive grammar or native runtime/API compatibility or source execution."),
}

def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = EvidenceArgumentParser(prog="python -m coverwhy_repo_review_later", description=__doc__)
    parser.add_argument("workflow", choices=tuple(WORKFLOWS))
    parser.add_argument("evidence", nargs="+", help="one or two explicit ordinary local evidence files")
    parser.add_argument("--scope-attested", action="store_true", help="caller confirms intended scope; never independently verified")
    parser.add_argument("--observed-exit", type=int, help="caller-recorded fsck exit; object-integrity-receipts only")
    parser.add_argument("--require-signoff-trailer", action="store_true", help="advisory trailer presence policy; commit-attestation-review only")
    parser.add_argument("--require-recorded-good-signature", action="store_true", help="advisory recorded G status policy; commit-attestation-review only")
    parser.add_argument("--target", action="append", help="grammar targets e.g. 3.9; python-grammar-targets only")
    args=parser.parse_args(argv)
    workflow=args.workflow; required, limit=WORKFLOWS[workflow]
    try:
        need(len(args.evidence)==required)
        need(args.observed_exit is None or (workflow=="object-integrity-receipts" and 0<=args.observed_exit<=255))
        need(workflow=="commit-attestation-review" or not (args.require_signoff_trailer or args.require_recorded_good_signature))
        need(workflow=="python-grammar-targets" or not args.target)
        size=MAX_SOURCE_BYTES if workflow=="python-grammar-targets" else MAX_BYTES
        if required==2:
            a,b=read_selected_pair(args.evidence[0],args.evidence[1],size)
        else:
            a=read_selected_bytes(args.evidence[0],size);b=b""
        r=Report(workflow,args.scope_attested,limit)
        if workflow=="range-series-review":history.range_series(a,r)
        elif workflow=="bisect-history-review":history.bisect_history(a,r)
        elif workflow=="blame-attribution-drift":history.blame_drift(a,b,r)
        elif workflow=="history-cochange":history.cochange(a,b,r)
        elif workflow=="object-store-footprint":repository.storage_drift(a,b,r)
        elif workflow=="object-integrity-receipts":repository.object_integrity(a,r,args.observed_exit)
        elif workflow=="commit-attestation-review":repository.commit_attestation(a,r,args.require_signoff_trailer,args.require_recorded_good_signature)
        elif workflow=="codeowners-coverage":source.owners_coverage(a,b,r)
        elif workflow=="ref-shorthand-ambiguity":repository.ref_shorthand(a,r)
        elif workflow=="python-grammar-targets":source.grammar_targets(a,b,r,args.target or ["3.9"])
        return emit_stdout(json.dumps(r.finish(), indent=2, ensure_ascii=True))
    except (InputError, EvidenceIOError, RecursionError, MemoryError, UnicodeError, ValueError, OverflowError):
        parser.exit(2, "Selected repository evidence is invalid, unsupported, inaccessible or exceeds bounds.\n")

if __name__ == "__main__":
    raise SystemExit(main())
