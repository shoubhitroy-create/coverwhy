"""Saved normalized actual warnings.WarningMessage receipt comparison."""
from __future__ import annotations

from collections import Counter, defaultdict
import re
from typing import Any

from .core import bounded_text, need, obj, parse, positive, report, seq

SCHEMA="coverwhy-python-warning-capture-v1"
CATEGORY=re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
FIXED={"Warning","UserWarning","DeprecationWarning","PendingDeprecationWarning","SyntaxWarning","RuntimeWarning","FutureWarning","ImportWarning","UnicodeWarning","BytesWarning","ResourceWarning","EncodingWarning"}
Key=tuple[str,str,str,int]
Family=tuple[str,str,str]


def _kind(name:str)->str:
    short=name.split(".")[-1]
    return short if name=="builtins."+short and short in FIXED else "other_warning_category"


def parse_capture(raw:bytes)->tuple[bool,str,list[Key]]:
    root=obj(parse(raw),"schema","capture_policy_alias","complete","records")
    need(root["schema"]==SCHEMA and type(root["complete"]) is bool)
    policy=bounded_text(root["capture_policy_alias"],128)
    rows=[]
    for entry in seq(root["records"]):
        item=obj(entry,"category","source_alias","line","message")
        name=bounded_text(item["category"],256);need(CATEGORY.fullmatch(name) is not None)
        source=bounded_text(item["source_alias"],512);message=bounded_text(item["message"],2048,True,True)
        rows.append((name,source,message,positive(item["line"],2**31-1)))
    return root["complete"],policy,rows


def _summarize(rows:list[Key])->dict[str,Any]:
    return {"listed_warning_records":len(rows),"distinct_exact_literal_warning_keys":len(set(rows)),
            "counts_by_fixed_warning_category":dict(sorted(Counter(_kind(k[0]) for k in rows).items()))}


def warning_drift(first:bytes,other:bytes|None,same_scope:bool)->dict[str,Any]:
    x_complete,x_policy,x=parse_capture(first)
    if other is not None:y_complete,y_policy,y=parse_capture(other)
    else:y_complete=False;y_policy="";y=[]
    comparable=bool(other is not None and same_scope and x_complete and y_complete and x_policy==y_policy)
    metric:dict[str,Any]={"first_capture_complete_asserted":x_complete,"second_capture_complete_asserted":y_complete if other is not None else None,
                         "caller_attests_same_warning_source_scope":same_scope,"matching_declared_capture_policy":x_policy==y_policy if other is not None else None,
                         "before_or_single":_summarize(x),"after":_summarize(y) if other is not None else None,"paired_warning_comparison_supported":comparable,
                         "warning_families_first_observed_in_second":None,"warning_families_only_in_first":None,
                         "common_families_with_different_literal_line_sets":None,"matched_literal_line_keys_with_recorded_count_changes":None,
                         "changed_family_rows":None,"omitted_changed_family_rows":None}
    status="review_observations" if x and other is None else "observations_only" if x_complete and other is None else "needs_evidence"
    if comparable:
        groups=[]
        for rows in (x,y):
            group:dict[Family,Counter[int]]=defaultdict(Counter)
            for category,source,msg,line in rows:group[(category,source,msg)][line]+=1
            groups.append(group)
        before,after=groups
        before_example:dict[Family,int]={};after_example:dict[Family,int]={}
        for records,index in ((x,before_example),(y,after_example)):
            for i,(cat,source,msg,_) in enumerate(records,1):index.setdefault((cat,source,msg),i)
        left=right=shift=count_changes=0;details: list[dict[str,Any]]=[];changed_count=0
        for k in sorted(before.keys()|after.keys()):
            a,b=before.get(k),after.get(k)
            if a is None:classification="family_first_observed_in_second";right+=1
            elif b is None:classification="family_only_in_first";left+=1
            elif a.keys()!=b.keys():
                # Exact same category/source/message but line set changed;
                # don't claim fixed/new warning merely due code movement.
                classification="literal_line_set_changed_identity_alignment_unverified";shift+=1
            elif a!=b:
                classification="recorded_occurrence_counts_changed_on_matched_literal_lines";count_changes+=sum(a[p]!=b[p] for p in a)
            else:continue
            changed_count+=1
            if len(details)<200:
                details.append({"fixed_warning_category":_kind(k[0]),"first_record_example_slot":before_example.get(k),"second_record_example_slot":after_example.get(k),
                                "classification":classification,"first_listed_occurrences":sum(a.values()) if a else 0,"second_listed_occurrences":sum(b.values()) if b else 0})
        metric.update(warning_families_first_observed_in_second=right,warning_families_only_in_first=left,
                      common_families_with_different_literal_line_sets=shift,matched_literal_line_keys_with_recorded_count_changes=count_changes,
                      changed_family_rows=details,omitted_changed_family_rows=changed_count-len(details))
        status="review_observations" if changed_count else "observations_only"
    return report("emitted-warning-drift",status,metric,
                  "Explicit caller-collected actual Python WarningMessage records, not an auto-captured native report format. Exact literal category/source alias/message/line and occurrence counts; source-line movement remains uncertain. Capture policies, warning filters, suppression, module scope and runtime environment need caller attestation. Observed absence is not proof of no warnings or a fixed defect. Raw category aliases, source, messages and policy IDs never emitted.")
