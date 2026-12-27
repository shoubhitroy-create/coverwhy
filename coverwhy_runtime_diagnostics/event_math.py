"""Exact bounded interval and identity helpers for saved event evidence."""
from __future__ import annotations
from typing import Any, Optional
from .core import MAX_ELAPSED_MS, integer, need, obj

def window(value: Any) -> tuple[int,int]:
    d=obj(value,("start_ms","end_ms"))
    a,b=integer(d["start_ms"]),integer(d["end_ms"])
    need(0<b-a<=MAX_ELAPSED_MS,"Invalid explicit observation window.")
    return a,b

def moment(value:Any,w:tuple[int,int])->int:
    return integer(value,w[0],w[1])

def span(a:Any,b:Any,w:tuple[int,int],*,empty:bool=False)->tuple[int,int]:
    x,y=moment(a,w),moment(b,w)
    need(x<=y if empty else x<y,"Invalid event interval.")
    return x,y

def union_length(intervals:list[tuple[int,int]])->int:
    if not intervals:return 0
    sorted_int=sorted(intervals)
    start,end=sorted_int[0]
    n=0
    for a,b in sorted_int[1:]:
        if a>end:
            n+=end-start;start,end=a,b
        elif b>end:end=b
    return n+end-start

def peak(intervals:list[tuple[int,int]])->int:
    # Half-open [start,end) intervals; simultaneous finish/start is not overlap.
    events=sorted((p,k) for a,b in intervals if a<b for p,k in ((a,1),(b,-1)))
    best=n=0
    for _,k in events:
        n+=k;best=max(best,n)
    return best

def disjoint(intervals:list[tuple[int,int]])->bool:
    return all(b<=c for (_,b),(c,_) in zip(sorted(intervals),sorted(intervals)[1:]))

def percentile(vals:list[int],q:int)->Optional[int]:
    if not vals:return None
    need(1<=q<=100)
    return sorted(vals)[(q*len(vals)+99)//100-1]

def stats(vals:list[int])->dict[str,Any]:
    return {"count":len(vals),"max":max(vals,default=None),"p50":percentile(vals,50),"p95":percentile(vals,95),
            "sum":sum(vals)}

def partition_coverage(segments:list[tuple[int,int]],w:tuple[int,int])->tuple[int,int]:
    covered=union_length(segments)
    return covered,w[1]-w[0]-covered
