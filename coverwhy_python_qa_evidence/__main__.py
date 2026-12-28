"""Read explicit local saved CPython import timing or warning evidence."""
from __future__ import annotations

import json
import sys
from typing import Sequence

from coverwhy_evidence_io import EvidenceArgumentParser,EvidenceIOError,emit_stdout,read_selected_bytes,read_selected_pair
from .core import LIMIT,Invalid,lossless,need
from .importtime import import_costs
from .warning_capture import warning_drift


def main(argv:Sequence[str]|None=None)->int:
    p=EvidenceArgumentParser(prog="python -m coverwhy_python_qa_evidence",description=__doc__)
    sub=p.add_subparsers(dest="workflow",required=True)
    for name in ("import-startup-cost-evidence","emitted-warning-drift"):
        cmd=sub.add_parser(name);cmd.add_argument("evidence");cmd.add_argument("candidate",nargs="?");cmd.add_argument("--same-scope",action="store_true");cmd.add_argument("--json",action="store_true")
        if name=="import-startup-cost-evidence":
            cmd.add_argument("--complete-single-threaded-capture",action="store_true");cmd.add_argument("--show-module-names",action="store_true",help="explicit local reveal of validated module identifiers")
    try:
        a=p.parse_args(argv);need(not a.same_scope or a.candidate is not None)
        raw,second=read_selected_pair(a.evidence,a.candidate,LIMIT) if a.candidate is not None else (read_selected_bytes(a.evidence,LIMIT),None)
        if a.workflow=="import-startup-cost-evidence":o=import_costs(raw,second,a.complete_single_threaded_capture,a.same_scope,a.show_module_names)
        else:o=warning_drift(raw,second,a.same_scope)
    except (EvidenceIOError,Invalid,ValueError,OverflowError,RecursionError,OSError):
        print("CoverWhy: invalid, inaccessible or unsupported selected Python QA evidence.",file=sys.stderr);return 2
    if a.json:return emit_stdout(json.dumps(lossless(o),ensure_ascii=True,sort_keys=True,indent=2),limit_bytes=2*1024*1024)
    m=o["metrics"];lines=[a.workflow+": "+o["status"]]
    if a.workflow=="import-startup-cost-evidence":
        for label,key in (("First","before_or_single"),("Second","after")):
            snap=m[key]
            if snap is not None:
                lines.append(f"{label}: {snap['listed_import_records']} import records, sum of listed self time {snap['listed_self_time_sum_us']} us")
        for field,title in (("matched_unique_tree_path_records","Matched exact import-tree paths"),("ambiguous_repeated_tree_paths","Ambiguous repeated paths")):
            if m[field] is not None:lines.append(title+": "+str(m[field]))
    else:
        for label,key in (("First","before_or_single"),("Second","after")):
            snap=m[key]
            if snap is not None:
                lines.append(f"{label}: {snap['listed_warning_records']} warning records")
                lines.extend("  "+k+": "+str(v) for k,v in snap["counts_by_fixed_warning_category"].items())
        for field,title in (("warning_families_first_observed_in_second","Warning families first observed in second"),("warning_families_only_in_first","Warning families only in first"),("common_families_with_different_literal_line_sets","Line sets changed (identity unverified)"),("matched_literal_line_keys_with_recorded_count_changes","Matched lines with changed occurrence counts")):
            if m[field] is not None:lines.append(title+": "+str(m[field]))
    lines+=[o["limits"][-1],"Use --json for privacy-minimized recorded details; advisory only."]
    return emit_stdout("\n".join(lines))

if __name__=="__main__":raise SystemExit(main())
