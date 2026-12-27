"""Batch 4: explicit saved stream, replication and distributed coordination evidence."""
from __future__ import annotations
from collections import defaultdict
from typing import Any
from .core import arr, choice, ident, integer, interval, keyed, need, obj, register, slots
from .event_math import stats

@register("consumer-offset-lag", "Which saved consumer partitions are behind the exclusive log end, between paired snapshots?",
          "Offsets are producer-supplied exclusive next positions, not message counts or time lag. Exact partition and epoch matching; compaction/gaps and consumer completion are not inferred.")
def offset_lag(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("partitions",));obj(b,("partitions",))
    def parse(raw:Any)->tuple[str,dict[str,Any]]:
        d=obj(raw,("id","epoch","end_exclusive","committed_next"))
        end=integer(d["end_exclusive"])
        c=None if d["committed_next"] is None else integer(d["committed_next"])
        need(c is None or c<=end)
        return ident(d["id"]),{"epoch":ident(d["epoch"]),"end":end,"commit":c}
    x,y=keyed(a["partitions"],parse),keyed(b["partitions"],parse)
    def view(d:dict[str,Any])->dict[str,Any]:
        c=d["commit"];end=d["end"]
        return {"exclusive_end":end,"committed_next":c,
                "offset_distance_to_end":end-c if c is not None else None}
    rows=[];unknown=False
    for slot,k,state in slots(x,y):
        old=x.get(k);new=y.get(k)
        comp=ok and old is not None and new is not None and old["epoch"]==new["epoch"] and old["commit"] is not None and new["commit"] is not None
        unknown=unknown or not comp
        rows.append({"partition_slot":slot,"presence":state,"before":view(old) if old else None,"after":view(new) if new else None,
                     "same_recorded_epoch":old["epoch"]==new["epoch"] if old and new else None,
                     "observed_offset_distance_change":(new["end"]-new["commit"])-(old["end"]-old["commit"]) if comp and old and new else None})
    return {"partitions":rows,"inconclusive":unknown or not rows}



@register("replication-stage-distance", "Where is a matching follower behind the recorded leader log position: receive, durable flush or applied stage?",
          "Explicit nonnegative positions in a single caller-attested timeline/epoch. Position differences are bytes or logical units as declared, not time; other epochs or unknown stages cannot be matched.")
def replication(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("unit","leader_epoch","leader_position","followers"))
    unit=choice(data["unit"],("bytes","logical_positions"));epoch=ident(data["leader_epoch"]);leader=integer(data["leader_position"])
    def parse(raw:Any)->tuple[str,Any]:
        d=obj(raw,("id","epoch","received","durable","applied"))
        vals=[None if d[k] is None else integer(d[k]) for k in ("received","durable","applied")]
        return ident(d["id"]),(ident(d["epoch"]),vals)
    followers=keyed(data["followers"],parse)
    rows=[];unknown=0
    for slot,(_,v) in enumerate(sorted(followers.items()),1):
        e,vals=v;r,d,a=vals
        comparable=ok and e==epoch
        valid=comparable and all(n is not None for n in vals) and leader>=r>=d>=a
        inconsistent=comparable and all(n is not None for n in vals) and not valid
        unknown+=not valid
        rows.append({"follower_slot":slot,"same_epoch":e==epoch,"received":r,"durable":d,"applied":a,
                     "leader_to_receive_distance":leader-r if valid else None,
                     "receive_to_durable_distance":r-d if valid else None,
                     "durable_to_apply_distance":d-a if valid else None,
                     "total_leader_to_apply_distance":leader-a if valid else None,"stage_order_conflict":bool(inconsistent)})
    return {"unit":unit,"leader_position":leader,"followers":rows,"incomplete_or_incompatible_followers":unknown,
            "inconclusive":bool(unknown or not rows or not ok)}

@register("quorum-observation", "Do explicitly configured voter sets have enough observed eligible members for a majority in each required configuration?",
          "This checks arithmetic only, including both sides of explicitly supplied joint membership. Reachability/eligibility observations do not establish agreement, liveness, consensus or a safe reconfiguration.")
def quorum(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("required_configurations","observations"))
    configs=[]
    for raw in arr(data["required_configurations"],2,nonempty=True):
        ids=[ident(v) for v in arr(raw,1000,nonempty=True)];need(len(ids)==len(set(ids)),"Duplicate voter identity.")
        configs.append(set(ids))
    def parse(raw:Any)->tuple[str,str]:
        d=obj(raw,("id","state"));return ident(d["id"]),choice(d["state"],("eligible","ineligible","unknown"))
    observations=keyed(data["observations"],parse,2000)
    rows=[];unknown=False
    for slot,members in enumerate(configs,1):
        k=sum(observations.get(m)=="eligible" for m in members)
        i=sum(observations.get(m)=="ineligible" for m in members)
        u=len(members)-k-i;need_count=len(members)//2+1
        # Bounds expose what could and could not be established from these records.
        state="inconclusive" if not ok or k<need_count<=k+u else "observed_eligible_majority" if k>=need_count else "observed_majority_unavailable"
        unknown=unknown or state=="inconclusive"
        rows.append({"configuration_slot":slot,"voters":len(members),"majority_required":need_count,"observed_eligible":k if ok else None,
                     "observed_ineligible":i if ok else None,"unknown_voters":u if ok else None,"observed_majority_arithmetic":state})
    return {"configurations":rows,"unmapped_observations":len(observations.keys()-set.union(*configs)) if ok else None,
            "all_required_observed_eligible_majorities":all(r["observed_majority_arithmetic"]=="observed_eligible_majority" for r in rows) if ok and not unknown else None,
            "inconclusive":unknown}





@register("event-watermark-lateness", "Which observed events arrived after their explicitly recorded event-time watermark or with clock-inconsistent timestamps?",
          "Event, ingest and watermark times must be supplied in shared units/clock semantics. A late observation does not imply it was dropped; no watermark computation, clock synchronization or inferred source lag.")
def watermark(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("events",));groups=defaultdict(list);seen=set()
    for raw in arr(data["events"]):
        d=obj(raw,("id","partition","event_ms","ingest_ms","watermark_ms"))
        k=ident(d["id"]);need(k not in seen);seen.add(k)
        e=integer(d["event_ms"]);i=integer(d["ingest_ms"]);w=None if d["watermark_ms"] is None else integer(d["watermark_ms"])
        groups[ident(d["partition"])].append((e,i,w))
    rows=[];unknown=0
    for slot,(_,g) in enumerate(sorted(groups.items()),1):
        invalid=sum(i<e for e,i,_ in g);missing=sum(w is None for _,_,w in g);unknown+=invalid+missing
        delays=[i-e for e,i,_ in g if i>=e]
        late=[w-e for e,i,w in g if w is not None and i>=e and e<w]
        rows.append({"partition_slot":slot,"events":len(g),"observed_ingest_delay_ms":stats(delays) if ok else None,
                     "events_before_watermark":len(late) if ok else None,"watermark_distance_ms":stats(late) if ok else None,
                     "negative_ingest_delay_count":invalid,"missing_watermark_count":missing})
    return {"partitions":rows,"inconclusive":bool(unknown or not ok or not rows)}
