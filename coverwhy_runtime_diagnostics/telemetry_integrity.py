"""Batch 6: evidence integrity across metrics, observations and alert capture."""
from __future__ import annotations
from collections import Counter, defaultdict
from typing import Any
from .core import arr, choice, ident, integer, interval, keyed, need, obj, ratio, register, slots
from .event_math import disjoint, moment, span, stats, window

@register("metric-label-cardinality", "Which selected metric families gained unique label combinations or values in one declared label dimension?",
          "Saved metric/label inventories, not a scrape or cost estimate. Missing inventories and differing scopes prevent growth conclusions; no metric or label values emitted.")
def cardinality(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("series",));obj(b,("series",))
    def parse(raw:Any)->dict[str,set[tuple[tuple[str,str],...]]]:
        groups: dict[str,set[tuple[tuple[str,str],...]]]=defaultdict(set)
        for row in arr(raw):
            d=obj(row,("metric","labels"));m=ident(d["metric"]);labels=d["labels"]
            need(isinstance(labels,dict) and len(labels)<=64)
            identity=tuple(sorted((ident(k),ident(v)) for k,v in labels.items()))
            need(identity not in groups[m],"Duplicate metric series identity.")
            groups[m].add(identity)
        return groups
    x,y=parse(a["series"]),parse(b["series"]);rows=[]
    for slot,k,state in slots(x,y):
        aa=x.get(k,set());bb=y.get(k,set())
        def dims(series:set[tuple[tuple[str,str],...]])->dict[str,set[str]]:
            d=defaultdict(set)
            for s in series:
                for key,val in s:d[key].add(val)
            return d
        t,u=dims(aa),dims(bb)
        rows.append({"metric_slot":slot,"presence":state,"before_series":len(aa),"after_series":len(bb),
                     "new_exact_combinations":len(bb-aa) if ok else None,"unobserved_exact_combinations":len(aa-bb) if ok else None,
                     "dimensions":[{"label_slot":s,"presence":p,"before_distinct_values":len(t.get(name,set())),
                                    "after_distinct_values":len(u.get(name,set()))} for s,name,p in slots(t,u)]})
    return {"metrics":rows,"inconclusive":not ok or not rows}

@register("scrape-target-coverage", "Which explicitly expected telemetry scrape targets lack a current successful receipt or report zero samples?",
          "Saved expectations and per-target scrape receipts only. A successful empty scrape is not healthy instrumentation; a missing receipt is not a proven failed scrape.")
def scrapes(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","expected","receipts"));w=window(data["window"])
    def exp(raw:Any)->tuple[str,int]:
        d=obj(raw,("target","maximum_age_ms"));return ident(d["target"]),integer(d["maximum_age_ms"],1,w[1]-w[0])
    expected=keyed(data["expected"],exp)
    receipts=defaultdict(list);seen=set()
    for raw in arr(data["receipts"]):
        d=obj(raw,("target","at_ms","state","samples"));k=ident(d["target"]);t=moment(d["at_ms"],w)
        need((k,t) not in seen,"Duplicate scrape receipt time.");seen.add((k,t))
        state=choice(d["state"],("success","failure","unknown"));n=None if d["samples"] is None else integer(d["samples"])
        need(state!="success" or n is not None)
        receipts[k].append((t,state,n))
    rows=[];unknown=False
    for slot,k in enumerate(sorted(expected),1):
        latest=max(receipts.get(k,[]),default=None)
        state="missing" if latest is None else "stale" if w[1]-latest[0]>expected[k] else "empty_success" if latest[1]=="success" and latest[2]==0 else latest[1]
        unknown=unknown or state in ("missing","stale","unknown")
        rows.append({"target_slot":slot,"latest_recorded_state":state,"latest_age_ms":w[1]-latest[0] if latest is not None and ok else None,
                     "latest_recorded_samples":latest[2] if latest else None})
    return {"expected_targets":len(expected),"listed_receipts":len(seen),"unexpected_target_receipts":len(receipts.keys()-expected.keys()) if ok else None,
            "targets":rows if ok else None,"inconclusive":unknown or not ok or not rows}

@register("sampling-stage-accounting", "Did telemetry capture sample selection versus export-stage drops change across explicitly paired populations?",
          "Counts must describe the same explicitly selected population definition and nonoverlapping pipeline stages. Offered, selected, exported and reported dropped counts are not inferred from sampled traces.")
def sampling(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("strata",));obj(b,("strata",))
    def parse(raw:Any)->tuple[str,dict[str,int]]:
        d=obj(raw,("id","offered","selected","exported","dropped_after_selection"))
        v={k:integer(d[k]) for k in ("offered","selected","exported","dropped_after_selection")}
        need(v["selected"]<=v["offered"] and v["exported"]+v["dropped_after_selection"]<=v["selected"])
        return ident(d["id"]),v
    x,y=keyed(a["strata"],parse),keyed(b["strata"],parse);rows=[];unknown=False
    def view(v:dict[str,int])->dict[str,Any]:
        return {**v,"selected_of_offered_percent":ratio(v["selected"],v["offered"],100),
                "exported_of_selected_percent":ratio(v["exported"],v["selected"],100),
                "unaccounted_selected":v["selected"]-v["exported"]-v["dropped_after_selection"]}
    for slot,k,state in slots(x,y):
        u=view(x[k]) if k in x else None;v=view(y[k]) if k in y else None
        unknown=unknown or state!="both" or bool(u and u["unaccounted_selected"] or v and v["unaccounted_selected"])
        rows.append({"stratum_slot":slot,"presence":state,"before":u,"after":v,
                     "dropped_count_change":y[k]["dropped_after_selection"]-x[k]["dropped_after_selection"] if ok and state=="both" else None})
    return {"strata":rows,"inconclusive":unknown or not ok or not rows}

@register("clock-offset-bound-review", "Can saved clock-offset uncertainty bounds establish that two recorded hosts differ beyond a caller-specified tolerance?",
          "Offsets and error bounds are supplied measurements, not inferred or probed. Pairwise intervals are conservative arithmetic; measurement assumptions and real synchronization cannot be certified.")
def clock_bounds(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("hosts","pairs","tolerance_usec"))
    tolerance=integer(data["tolerance_usec"])
    def parse(raw:Any)->tuple[str,tuple[int,int]]:
        d=obj(raw,("id","offset_usec","uncertainty_usec"));v=integer(d["offset_usec"],-10**12,10**12);u=integer(d["uncertainty_usec"],0,10**12)
        return ident(d["id"]),(v-u,v+u)
    hosts=keyed(data["hosts"],parse);rows=[];seen=set();unknown=False
    for slot,raw in enumerate(arr(data["pairs"]),1):
        d=obj(raw,("first","second"));a,b=ident(d["first"]),ident(d["second"])
        pair=tuple(sorted((a,b)));need(a!=b and pair not in seen);seen.add(pair)
        valid=ok and a in hosts and b in hosts
        if valid:
            lo=hosts[b][0]-hosts[a][1];hi=hosts[b][1]-hosts[a][0]
            state="beyond_tolerance" if lo>tolerance or hi < -tolerance else "within_bound" if -tolerance<=lo<=hi<=tolerance else "overlaps_tolerance"
        else:lo=hi=None;state="unavailable"
        unknown=unknown or state in ("unavailable","overlaps_tolerance")
        rows.append({"pair_slot":slot,"second_minus_first_min_usec":lo,"second_minus_first_max_usec":hi,"bound_assessment":state})
    return {"tolerance_usec":tolerance,"pairs":rows,"inconclusive":unknown or not rows}

@register("sample-cadence-gaps", "Which planned telemetry sample slots lack a saved observation, and which arrivals are off-grid or repeated within a slot?",
          "An explicitly declared periodic schedule, bounded jitter less than half period. Expected slots are arithmetic; missed observations are not proven exporter failures.")
def cadence(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","period_ms","jitter_ms","samples"));w=window(data["window"])
    period=integer(data["period_ms"],1,w[1]-w[0]);jitter=integer(data["jitter_ms"],0,(period-1)//2)
    expected=(w[1]-w[0]-1)//period+1
    observed: Counter[int]=Counter();off=0
    for raw in arr(data["samples"]):
        t=moment(raw,w);distance=t-w[0]
        q,r=divmod(distance,period);n=q if r*2<period else q+1
        if n>=expected or abs(distance-n*period)>jitter:off+=1
        else:observed[n]+=1
    gaps=[];i=0
    for n in sorted(observed):
        if n>i:gaps.append({"first_slot":i+1,"last_slot":n,"count":n-i})
        i=n+1
    if i<expected:gaps.append({"first_slot":i+1,"last_slot":expected,"count":expected-i})
    return {"expected_slots":expected,"slots_with_observation":len(observed),"off_grid_observations":off,
            "additional_observations_in_already_observed_slot":sum(n-1 for n in observed.values()),
            "unobserved_slot_count":expected-len(observed) if ok else None,
            "unobserved_slot_ranges":gaps if ok else None,"inconclusive":not ok}

@register("alert-pending-timer-evidence", "Did recorded alert firing events occur before, during, or after an explicitly known sustained breach and pending interval?",
          "Explicit condition-breach and evaluator firing records on a shared clock. Continuous [start,end) breach and configured pending delay only; no sampling inference, alert rules or live notifications.")
def alert_timer(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","pending_ms","breaches","firing_times"));w=window(data["window"]);pending=integer(data["pending_ms"],0,w[1]-w[0])
    seg=[]
    for raw in arr(data["breaches"]):
        d=obj(raw,("start_ms","end_ms"));seg.append(span(d["start_ms"],d["end_ms"],w))
    need(disjoint(seg));seg.sort();times=sorted(moment(t,w) for t in arr(data["firing_times"]))
    need(len(times)==len(set(times)),"Duplicate firing event.")
    idx=0;eligible=set();early=outside=0;latencies=[]
    for t in times:
        while idx<len(seg) and t>=seg[idx][1]:idx+=1
        if idx>=len(seg) or t<seg[idx][0]:outside+=1
        elif t<seg[idx][0]+pending:early+=1
        elif idx not in eligible:
            eligible.add(idx);latencies.append(t-(seg[idx][0]+pending))
    expected=sum(b-a>pending for a,b in seg)
    return {"declared_eligible_breaches":expected,"listed_firing_events":len(times),"first_eligible_firing_breaches":len(eligible) if ok else None,
            "firing_without_declared_breach":outside if ok else None,"firing_before_pending_elapsed":early if ok else None,
            "eligible_breaches_without_firing_receipt":expected-len(eligible) if ok else None,
            "observed_first_firing_after_pending_ms":stats(latencies) if ok else None,"inconclusive":not ok}


@register("metric-exemplar-linkage", "Do saved metric exemplars point to listed trace-span identities, and does their timestamp lie within the linked span evidence?",
          "Only exact explicit exemplar/trace/span records in one attested clock. Missing sampled traces are not broken instrumentation, and links are not causal proof.")
def exemplars(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("spans","exemplars"));spans={}
    for raw in arr(data["spans"]):
        d=obj(raw,("trace","span","start_ms","end_ms"));key=(ident(d["trace"]),ident(d["span"]))
        a,b=integer(d["start_ms"]),integer(d["end_ms"]);need(a<=b and key not in spans);spans[key]=(a,b)
    seen=set();missing=outside=linked=0
    for raw in arr(data["exemplars"]):
        d=obj(raw,("id","trace","span","at_ms"));i=ident(d["id"]);need(i not in seen);seen.add(i)
        key=(ident(d["trace"]),ident(d["span"]));at=integer(d["at_ms"])
        interval_=spans.get(key)
        if interval_ is None:missing+=1
        else:
            linked+=1
            outside+=not(interval_[0]<=at<=interval_[1])
    return {"listed_exemplars":len(seen),"exact_span_identity_links":linked if ok else None,"exemplars_missing_listed_span":missing if ok else None,
            "linked_time_outside_span":outside if ok else None,"inconclusive":bool(missing or outside or not ok or not seen)}

@register("trace-context-hop-continuity", "Did explicitly correlated send and receive receipts preserve the transmitted trace context across service hops?",
          "Connections are matched only by explicitly shared caller correlation ID. Expected direct-parent trace/span propagation is an asserted policy; missing or mismatched contexts are not reconstructed from timestamps.")
def propagation(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("hops",));seen=set();counts: Counter[str]=Counter()
    for raw in arr(data["hops"]):
        d=obj(raw,("id","sent_trace","sent_span","received_trace","received_parent"))
        k=ident(d["id"]);need(k not in seen);seen.add(k)
        vals=[None if d[key] is None else ident(d[key]) for key in ("sent_trace","sent_span","received_trace","received_parent")]
        if any(x is None for x in vals):counts["missing_context_evidence"]+=1
        elif vals[0]!=vals[2]:counts["trace_identity_changed"]+=1
        elif vals[1]!=vals[3]:counts["parent_identity_changed"]+=1
        else:counts["exact_declared_context_match"]+=1
    return {"observed_hops":len(seen),"context_observations":dict(sorted(counts.items())) if ok else None,"missing_context_field_records":counts["missing_context_evidence"],
            "inconclusive":not ok or bool(counts["missing_context_evidence"]) or not seen}

@register("telemetry-resource-identity-collision", "Do distinct explicitly known telemetry resources collapse into the same declared exported identity-key tuple?",
          "Caller chooses the identity keys and supplies known distinct resources; this detects exact projected-label collisions/missing identity, not actual exporter aggregation or label semantics.")
def resource_collision(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("identity_keys","resources"))
    keys=[ident(k) for k in arr(data["identity_keys"],64,nonempty=True)];need(len(keys)==len(set(keys)))
    seen=set();groups: dict[tuple[Any,...],int]=defaultdict(int);missing=0
    for raw in arr(data["resources"]):
        d=obj(raw,("id","attributes"));k=ident(d["id"]);need(k not in seen);seen.add(k)
        a=d["attributes"];need(isinstance(a,dict) and len(a)<=128)
        vals=tuple(None if key not in a or a[key] is None else ident(a[key]) for key in keys)
        if any(v is None for v in vals):missing+=1
        else:groups[vals]+=1
    collisions=sorted((n for n in groups.values() if n>1),reverse=True)
    return {"listed_distinct_resources":len(seen),"complete_projected_identities":len(groups) if ok else None,
            "resources_missing_identity_key":missing,"collision_group_sizes":collisions if ok else None,
            "resources_in_collision_groups":sum(collisions) if ok else None,"inconclusive":not ok or bool(missing)}
