"""Native single-thread CPython -X importtime text and bounded postorder tree."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import re
from typing import Any

from .core import LIMIT, MAX_ROWS, need, report

HEADER = "import time: self [us] | cumulative | imported package"
MODULE = r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*"
LINE = re.compile(r"import time:\s*([0-9]{1,12})\s*\|\s*([0-9]{1,12})\s*\| ( {0,128})("+MODULE+r")")


@dataclass
class Record:
    slot: int
    name: str
    depth: int
    own: int
    cumulative: int
    chain: tuple[str,...] | None = None
    parent_slot: int | None = None


def parse_imports(raw: bytes)->tuple[list[Record],bool,int,int]:
    need(0<len(raw)<=LIMIT)
    text=raw.decode("utf-8","strict").replace("\r\n","\n")
    need(not any(ord(x)<32 and x not in "\n\t" for x in text))
    lines=text.splitlines();need(len(lines)<=MAX_ROWS+1000 and all(len(s)<=8192 for s in lines))
    items: list[Record]=[];headers=0;unsupported=0
    for row in lines:
        if row==HEADER:
            headers+=1
            # Concatenated/parallel process traces need a separately selected
            # capture. Don't merge two headers into one tree.
            if headers>1 or items:unsupported+=1
            continue
        m=LINE.fullmatch(row)
        if m is None:
            if row.strip():unsupported+=1
            continue
        self_us,total=int(m[1]),int(m[2]);depth=len(m[3]);name=m[4]
        need(depth%2==0 and len(name)<=256 and total>=self_us)
        need(len(items)<MAX_ROWS)
        items.append(Record(len(items)+1,name,depth//2,self_us,total))
    # Native output is postorder: children finish earlier, then their parent
    # is printed. Reverse traversal reconstructs nearest enclosing record at
    # one shallower indentation, without requiring rounded timing sums equal.
    chain: list[Record]=[];consistent=bool(items and headers==1 and not unsupported)
    children: dict[int,tuple[int,int]]={}
    for item in reversed(items):
        if item.depth>len(chain):
            consistent=False;chain=[];continue
        chain=chain[:item.depth]
        item.parent_slot=chain[-1].slot if chain else None
        # Nested inclusive duration cannot dwarf the parent interval in an
        # actual single-thread import. Allow one microsecond rounding slack.
        if chain:
            parent=chain[-1]
            child_sum,child_count=children.get(parent.slot,(0,0))
            children[parent.slot]=(child_sum+item.cumulative,child_count+1)
            if item.cumulative>parent.cumulative+1:
                consistent=False
        item.chain=tuple(x.name for x in chain)+(item.name,)
        chain.append(item)
    # Each displayed direct child and the parent's self interval occupy the
    # same enclosing single-thread interval. Independently rounded native
    # microseconds can accumulate small errors per child (observed fixtures
    # include 4us residual on six children), so never demand exact equality.
    # Only excessive positive accounting is contradictory; we do not infer
    # missing children from a large negative residual or unverified threads.
    over_accounted=0
    for item in items:
        child_sum,child_count=children.get(item.slot,(0,0))
        if item.own+child_sum>item.cumulative+child_count+2:
            over_accounted+=1
    consistent=consistent and not over_accounted
    return items,consistent,unsupported+int(headers==0),over_accounted


def _snapshot(rows:list[Record],tree:bool,unsupported:int,over_accounted:int,reveal:bool)->dict[str,Any]:
    details=[]
    for r in sorted(rows,key=lambda v:(-v.own,v.slot))[:100]:
        d:dict[str,Any]={"record_slot":r.slot,"recorded_self_us":r.own,"recorded_cumulative_us":r.cumulative,
                         "recorded_depth":r.depth,"linked_parent_slot":r.parent_slot if tree else None}
        if reveal:d["module_name"]=r.name
        details.append(d)
    return {"listed_import_records":len(rows),"unsupported_or_missing_header_rows":unsupported,
            "listed_self_time_sum_us":sum(r.own for r in rows),"listed_top_level_cumulative_sum_us":sum(r.cumulative for r in rows if r.depth==0) if tree else None,
            "supported_complete_tree":tree,"excessive_parent_inclusive_accounting_rows":over_accounted,"largest_self_time_rows":details,"omitted_self_time_rows":max(0,len(rows)-100)}


def import_costs(first:bytes,other:bytes|None,complete_single_threaded:bool,same_scope:bool,reveal:bool)->dict[str,Any]:
    x,xt,xu,xc=parse_imports(first);xt=xt and complete_single_threaded
    if other is not None:
        y,yt,yu,yc=parse_imports(other);yt=yt and complete_single_threaded
    else:y=[];yt=False;yu=0;yc=0
    comparable=bool(other is not None and xt and yt and same_scope)
    metrics:dict[str,Any]={"caller_attests_complete_single_threaded_capture":complete_single_threaded,
                           "caller_attests_same_import_scope":same_scope,"before_or_single":_snapshot(x,xt,xu,xc,reveal),
                           "after":_snapshot(y,yt,yu,yc,reveal) if other is not None else None,
                           "paired_tree_paths_comparable":comparable,"matched_unique_tree_path_records":None,
                           "tree_paths_only_in_first":None,"tree_paths_only_in_second":None,
                           "ambiguous_repeated_tree_paths":None,"paired_cost_rows":None,"omitted_paired_cost_rows":None}
    status="observations_only" if xt and other is None else "needs_evidence"
    if comparable:
        before:dict[tuple[str,...],list[Record]]=defaultdict(list)
        after:dict[tuple[str,...],list[Record]]=defaultdict(list)
        for rows,group in ((x,before),(y,after)):
            for r in rows:
                assert r.chain is not None
                group[r.chain].append(r)
        common=before.keys()&after.keys();left=before.keys()-after.keys();right=after.keys()-before.keys()
        ambiguous=sum(len(before.get(k,[]))>1 or len(after.get(k,[]))>1 for k in before.keys()|after.keys())
        matched=[]
        for k in sorted(common):
            if len(before[k])!=1 or len(after[k])!=1:continue
            a,b=before[k][0],after[k][0]
            z:dict[str,Any]={"first_record_slot":a.slot,"second_record_slot":b.slot,"observed_self_time_delta_us":b.own-a.own,
                            "observed_cumulative_time_delta_us":b.cumulative-a.cumulative}
            if reveal:z["module_name"]=a.name
            matched.append(z)
        matched.sort(key=lambda z:(-abs(z["observed_self_time_delta_us"]),z["first_record_slot"]))
        metrics.update(matched_unique_tree_path_records=len(matched),tree_paths_only_in_first=len(left),tree_paths_only_in_second=len(right),
                       ambiguous_repeated_tree_paths=ambiguous,paired_cost_rows=matched[:200],omitted_paired_cost_rows=max(0,len(matched)-200))
        changed=bool(left or right or any(z["observed_self_time_delta_us"] or z["observed_cumulative_time_delta_us"] for z in matched))
        status="review_observations" if changed else "needs_evidence" if ambiguous else "observations_only"
    return report("import-startup-cost-evidence",status,metrics,
                  "Supported CPython ordinary numeric -X importtime records only, not cached importtime=2 records or threaded causal trace. Native indentation is a recorded import tree, not static dependencies. Cumulative costs overlap nested imports; never sum them as wall time. Excessive positive sum of self and direct-child inclusive costs beyond a conservative rounding allowance makes the tree incomplete; negative residual is not automatically proof of missing records. Timing noise, instrumentation and environment changes cannot establish a performance regression from one trace pair. Unverified or ambiguous scope is not a passing check.")
