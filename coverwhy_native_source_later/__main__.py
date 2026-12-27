"""Explicit offline native repository/compiler receipts; never run targets."""
from __future__ import annotations

import json
from typing import Optional, Sequence
from coverwhy_evidence_io import EvidenceArgumentParser, EvidenceIOError, emit_stdout, read_selected_bytes
from .core import InputError, MAX_NATIVE, Report
from . import compiler, git_evidence, imports

LIMITS={
 "stash-layer-inventory":"Saved stash commit/parents and separate base→index, index→stash and untracked tree name receipts; no stash operation, file-content proof or actual recovery guarantee.",
 "remerge-resolution-review":"Saved exact two-parent merge metadata and native git show --remerge-diff --numstat; reconstructed merge difference observations only, not which changes were manual or correct.",
 "local-import-contracts":"Explicit selected Python modules/packages and local roots, exact written import sites and direct lexical binding inventory only; not a Python import resolver, runtime missing-name proof or actual import execution.",
 "effective-macro-drift":"Saved GCC-style -dM -E macro inventory, exact macro declarations/parameter/replacement text privately compared only with scope attestation; no macro expansion, compiler invocation or source interpretation.",
 "compiler-record-layout":"Saved GNU readelf --debug-dump=info --wide simple named C struct byte size, direct member byte offsets and explicit alignment only; explicit DIE closure required, scope attestation for pairing, bitfields/complex/nested/ambiguous records inconclusive, not type identity or ABI proof.",
 "compiler-stack-usage":"Saved GCC .su source-location/function estimate and static/dynamic kinds; scope-attested comparison of reported per-function estimates, not actual runtime maximum, stack call-chain, recursion or execution.",
 "compiler-vectorization-outcomes":"Saved GCC -fopt-info-vec-all selected optimized/missed vectorization record categories, exact caller-attested location mapping only; not unique loop count, execution or performance causation.",
}
def main(argv:Optional[Sequence[str]]=None)->int:
    parser=EvidenceArgumentParser(prog="python -m coverwhy_native_source_later",description=__doc__)
    sub=parser.add_subparsers(dest="workflow",required=True)
    for key,limit in LIMITS.items():
        item=sub.add_parser(key,description=limit)
        item.add_argument("--scope-attested",action="store_true",help="caller selected comparable intended scope; never independently verified")
        if key=="local-import-contracts":
            item.add_argument("--module",nargs=2,action="append",default=[],metavar=("NAME","FILE"))
            item.add_argument("--package",nargs=2,action="append",default=[],metavar=("NAME","FILE"))
            item.add_argument("--local-root",action="append",required=True,help="explicit selected local module root")
            item.add_argument("--complete-local-inventory",action="store_true")
        elif key=="stash-layer-inventory":
            for name in ("metadata","staged","unstaged","untracked"):item.add_argument(name)
        elif key=="remerge-resolution-review":
            item.add_argument("metadata");item.add_argument("remerge")
        else:
            item.add_argument("before");item.add_argument("after")
    args=parser.parse_args(argv)
    key=args.workflow;r=Report(key,args.scope_attested,LIMITS[key])
    try:
        def read(path:str)->bytes:return read_selected_bytes(path,MAX_NATIVE)
        if key=="local-import-contracts":
            imports.imports_contract(args.module,args.package,args.local_root,args.complete_local_inventory,r)
        elif key=="stash-layer-inventory":
            git_evidence.stash_layers(read(args.metadata),read(args.staged),read(args.unstaged),read(args.untracked),r)
        elif key=="remerge-resolution-review":
            git_evidence.remerge(read(args.metadata),read(args.remerge),r)
        else:
            a,b=read(args.before),read(args.after)
            if key=="effective-macro-drift":compiler.macro_drift(a,b,r)
            elif key=="compiler-record-layout":compiler.layout_drift(a,b,r)
            elif key=="compiler-stack-usage":compiler.stack_drift(a,b,r)
            elif key=="compiler-vectorization-outcomes":compiler.vectorization_drift(a,b,r)
        return emit_stdout(json.dumps(r.finish(),ensure_ascii=True,allow_nan=False,indent=2))
    except (InputError,EvidenceIOError,UnicodeError,ValueError,MemoryError,RecursionError,OverflowError):
        parser.exit(2,"Selected native source evidence is invalid, inaccessible or unsupported.\n")
if __name__=="__main__":raise SystemExit(main())
