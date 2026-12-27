"""Batch 2: saved reliability events, SLO evidence, internal queues and deadlines."""
from __future__ import annotations
from collections import Counter, defaultdict
from typing import Any
from .core import arr, choice, ident, integer, keyed, need, obj, ratio, register
from .event_math import disjoint, moment, partition_coverage, peak, span, stats, union_length, window

@register("availability-intervals", "How much of a declared incident window has recorded up, down or unknown availability?",
          "Only explicitly observed statuses in nonoverlapping segments count. Gaps are unknown, not uptime. Objective comparison is not an SLA or externally verified availability.")
def availability(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","segments"))
    w=window(data["window"])
    segs=[];duration: Counter[str]=Counter()
    for raw in arr(data["segments"]):
        d=obj(raw,("start_ms","end_ms","status"))
        status=choice(d["status"],("up","down","unknown"))
        a,b=span(d["start_ms"],d["end_ms"],w)
        segs.append((a,b));duration[status]+=b-a
    need(disjoint(segs),"Availability time segments overlap.")
    covered,gaps=partition_coverage(segs,w)
    known=duration["up"]+duration["down"]
    return {"window_ms":w[1]-w[0],"up_ms":duration["up"],"down_ms":duration["down"],
            "explicit_unknown_ms":duration["unknown"],"unobserved_ms":gaps,
            "known_observed_up_percent":ratio(duration["up"],known,100),
            "full_window_up_percent":ratio(duration["up"],covered,100) if ok and not gaps and not duration["unknown"] else None,
            "inconclusive":bool(gaps or duration["unknown"] or not known)}

@register("request-error-budget", "How much declared request-based SLO error budget did the observed attempts consume, including unknown outcomes?",
          "Objective in millionths, exact disjoint windows, known successful/failed request observations only. No inferred SLI, forecast, rolling-window independence or SLA claim.")
def error_budget(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","objective_ppm","segments"))
    w=window(data["window"]);objective=integer(data["objective_ppm"],0,1_000_000)
    segments=[];good=bad=unknown=0
    for raw in arr(data["segments"]):
        d=obj(raw,("start_ms","end_ms","good","bad","unknown"))
        segments.append(span(d["start_ms"],d["end_ms"],w))
        good+=integer(d["good"]);bad+=integer(d["bad"]);unknown+=integer(d["unknown"])
    need(disjoint(segments),"SLO observation segments overlap.")
    _,gaps=partition_coverage(segments,w)
    known=good+bad;allow=1_000_000-objective
    complete=ok and not gaps and not unknown and bool(known)
    return {"good_requests":good,"bad_requests":bad,"unknown_requests":unknown,"unobserved_ms":gaps,
            "objective_ppm":objective,"observed_known_good_percent":ratio(good,known,100),
            "observed_known_error_rate_ppm":ratio(bad,known,1_000_000),
            "observed_budget_consumption_percent":ratio(bad*1_000_000,known*allow,100) if complete else None,
            "observed_burn_multiple":ratio(bad*1_000_000,known*allow) if complete else None,
            "over_observed_budget":bad*1_000_000>known*allow if complete else None,
            "inconclusive":not complete}

@register("request-retry-amplification", "How many logical operations produced repeated attempts, and which eventually reported a success versus an unresolved outcome?",
          "Attempt ordinals and terminal state are explicitly supplied. Retries are observations, not duplicate traffic inferred from URLs or total duration; identities and error text are withheld.")
def retries(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("operations",))
    def operation(raw:Any)->tuple[str,dict[str,Any]]:
        d=obj(raw,("id","attempts","terminal"))
        id_=ident(d["id"]);terminal=choice(d["terminal"],("completed","open","unknown"))
        attempts={}
        for raw_attempt in arr(d["attempts"],512,nonempty=True):
            a=obj(raw_attempt,("ordinal","outcome"));n=integer(a["ordinal"],1,512)
            need(n not in attempts,"Duplicate attempt ordinal.")
            attempts[n]=choice(a["outcome"],("success","failure","timeout","cancelled","unknown"))
        contiguous=set(attempts)==set(range(1,len(attempts)+1))
        prior_success=any(v=="success" for k,v in attempts.items() if k!=max(attempts))
        return id_,{"count":len(attempts),"terminal":terminal,"contiguous":contiguous,"contradictory":prior_success,
                     "outcomes":Counter(attempts.values()),"final":attempts[max(attempts)]}
    records=keyed(data["operations"],operation,10000)
    rows=[];total_attempts=extra=eventual=exhausted=uncertain=0
    for slot,(_,v) in enumerate(sorted(records.items()),1):
        n=v["count"];total_attempts+=n
        comparable=ok and v["terminal"]=="completed" and v["contiguous"] and not v["contradictory"] and not v["outcomes"]["unknown"]
        classification="inconclusive"
        if comparable:
            extra+=n-1
            if v["final"]=="success":
                classification="eventual_success";eventual+=n>1
            elif v["final"] in ("failure","timeout"):
                classification="terminal_failure_observed";exhausted+=n>1
            elif v["final"]=="cancelled":classification="cancelled"
        if classification=="inconclusive":uncertain+=1
        if n>1 or classification=="inconclusive":
            rows.append({"operation_slot":slot,"listed_attempts":n,"classification":classification,
                         "ordinal_gap":not v["contiguous"],"success_before_final":v["contradictory"]})
    return {"logical_operations":len(records),"listed_attempts":total_attempts,"observed_extra_attempts_on_complete_operations":extra if ok else None,
            "operations_with_multiple_attempts":sum(v["count"]>1 for v in records.values()),
            "eventual_success_after_multiple_attempts":eventual if ok else None,"terminal_failure_after_multiple_attempts":exhausted if ok else None,
            "unresolved_operations":uncertain,"details":rows,"inconclusive":bool(uncertain or not records)}



@register("circuit-breaker-dwell", "How long was the observed circuit breaker open, half-open or closed, and how often did it transition?",
          "Explicit ordered state transitions within one clock and one breaker identity. An initial unknown state stays unknown. Reopenings are state observations, not proof of service outage or flapping cause.")
def breaker(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","initial","transitions"))
    w=window(data["window"]);state=choice(data["initial"],("closed","open","half_open","unknown"))
    from_state=state;at=w[0];dwell: Counter[str]=Counter();counts: Counter[str]=Counter();previous=None
    for raw in arr(data["transitions"]):
        d=obj(raw,("at_ms","to"));t=moment(d["at_ms"],w)
        need(previous is None or t>previous,"Circuit-breaker event timestamps must be strictly ordered.")
        nxt=choice(d["to"],("closed","open","half_open","unknown"))
        need(nxt!=state,"Duplicate unchanged state transition.")
        dwell[state]+=t-at;counts[state+"->"+nxt]+=1;state=nxt;at=t;previous=t
    dwell[state]+=w[1]-at
    return {"initial_state":from_state,"final_state":state,"state_duration_ms":{k:dwell[k] for k in ("closed","open","half_open","unknown")} if ok else None,
            "observed_transitions":sum(counts.values()),"open_entries":sum(v for k,v in counts.items() if k.endswith("->open")),
            "half_open_to_open":counts["half_open->open"],"half_open_to_closed":counts["half_open->closed"],
            "inconclusive":bool(dwell["unknown"] or not ok)}

@register("cache-miss-overlap", "Were multiple recorded backend fetch intervals for the same opaque cache key overlapping, an observed stampede candidate?",
          "Only explicit cache miss fetches with matching opaque identities. Half-open interval overlap is not causal proof of duplicate upstream work or a cache implementation defect.")
def cache_overlap(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","fetches"));w=window(data["window"]);groups=defaultdict(list);ids=set()
    for raw in arr(data["fetches"]):
        d=obj(raw,("key","fetch_id","start_ms","end_ms","outcome"))
        k=ident(d["key"]);i=ident(d["fetch_id"]);need(i not in ids,"Duplicate saved fetch identity.");ids.add(i)
        a,b=span(d["start_ms"],d["end_ms"],w);status=choice(d["outcome"],("success","failure","unknown"))
        groups[k].append((a,b,status))
    rows=[];overlapping=0;unknown=0
    for slot,(_,g) in enumerate(sorted(groups.items()),1):
        spans=[(a,b) for a,b,_ in g]
        p=peak(spans) if ok else None
        if p is not None and p>1:overlapping+=1
        unknown+=any(x=="unknown" for _,_,x in g)
        if len(g)>1:rows.append({"key_slot":slot,"fetches":len(g),"max_observed_concurrent_fetches":p,
                                 "summed_fetch_ms":sum(b-a for a,b in spans),"union_fetch_ms":union_length(spans) if ok else None})
    return {"keys":len(groups),"listed_fetches":len(ids),"keys_with_overlapping_fetches":overlapping if ok else None,
            "keys_with_unknown_fetch_outcome":unknown,"repeated_fetch_keys":rows,"inconclusive":bool(unknown or not ok or not ids)}

@register("connection-pool-acquire", "Did saved connection-pool requests wait, time out or overlap at the configured pool capacity?",
          "Explicit request/checkout/release times and configured pool size. Borrowed intervals are only observed occupancy, not measured complete resource usage; a timeout does not prove capacity was its cause.")
def pool(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","capacity","requests"));w=window(data["window"]);capacity=integer(data["capacity"],1,100000)
    waits=[];timeouts=[];held=[];seen=set();unknown=0
    for raw in arr(data["requests"]):
        d=obj(raw,("id","requested_ms","acquired_ms","finished_ms","outcome"))
        k=ident(d["id"]);need(k not in seen,"Duplicate pool request.");seen.add(k)
        started,finished=span(d["requested_ms"],d["finished_ms"],w,empty=True)
        status=choice(d["outcome"],("released","timeout","cancelled","unknown"))
        acquired=d["acquired_ms"]
        if status=="released":
            a=moment(acquired,w);need(started<=a<=finished)
            waits.append(a-started);held.append((a,finished))
        elif status=="timeout":
            need(acquired is None);timeouts.append(finished-started)
        else:
            if acquired is not None:
                a=moment(acquired,w);need(started<=a<=finished)
                unknown+=1
            elif status=="unknown":unknown+=1
    p=peak(held) if ok else None
    return {"recorded_requests":len(seen),"configured_capacity":capacity,"completed_acquire_wait_ms":stats(waits) if ok else None,
            "timed_out_wait_ms":stats(timeouts) if ok else None,"observed_timeout_count":len(timeouts),
            "peak_recorded_borrowed":p,"observed_capacity_reached":p==capacity if p is not None else None,
            "recorded_peak_exceeds_declared_capacity":p>capacity if p is not None else None,
            "unknown_completion_count":unknown,"inconclusive":bool(unknown or not ok or (p is not None and p>capacity) or not seen)}

@register("rate-limit-window-accounting", "Did recorded allow/limit decisions exceed or approach the declared per-window admission budget?",
          "Only explicit nonoverlapping fixed windows and per-window admissions; token-bucket/sliding/distributed algorithms are not inferred. Over-budget observation requires comparable declared fixed-window semantics.")
def rate_limit(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","windows"));w=window(data["window"]);segments=[];rows=[];over=unknown=0
    for i,raw in enumerate(arr(data["windows"]),1):
        d=obj(raw,("start_ms","end_ms","limit","admitted","limited","other_rejected","unknown"))
        a,b=span(d["start_ms"],d["end_ms"],w);segments.append((a,b));limit=integer(d["limit"])
        allow,limited,other,u=(integer(d[k]) for k in ("admitted","limited","other_rejected","unknown"))
        unknown+=u;v=allow>limit if ok and (not u or allow>limit) else None;over+=bool(v)
        rows.append({"window_slot":i,"window_ms":b-a,"declared_limit":limit,"admitted":allow,"rate_limited":limited,
                     "other_rejected":other,"unknown":u,"admissions_exceed_limit":v})
    need(disjoint(segments),"Admission windows overlap.")
    _,gaps=partition_coverage(segments,w)
    return {"windows":rows,"listed_over_budget_windows":over if ok else None,"unobserved_ms":gaps,
            "inconclusive":bool(unknown or gaps or not rows or not ok)}

@register("deadline-propagation", "Did a saved child operation carry a later deadline than its parent or finish after its own explicit deadline?",
          "Only exact explicitly linked operation IDs sharing a declared clock. Deadline ordering and finish overrun are observations; unknown deadlines/finishes, missing parents and cycles are inconclusive, not a causal latency trace.")
def deadlines(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","operations"));w=window(data["window"])
    def parse(raw:Any)->tuple[str,dict[str,Any]]:
        d=obj(raw,("id","parent","started_ms","finished_ms","deadline_ms"))
        key=ident(d["id"]);parent=None if d["parent"] is None else ident(d["parent"])
        start=moment(d["started_ms"],w);end=None if d["finished_ms"] is None else moment(d["finished_ms"],w)
        need(end is None or end>=start)
        # A deadline may precede observation or be later than capture.
        deadline=None if d["deadline_ms"] is None else integer(d["deadline_ms"])
        return key,{"parent":parent,"start":start,"end":end,"deadline":deadline}
    rows=keyed(data["operations"],parse,10000)
    # Walk each chain once. Parent references never resolve outside this evidence.
    state={};cycle=set()
    for key in rows:
        chain: list[str]=[];positions={};k=key
        while k is not None and k in rows and k not in state and k not in positions:
            positions[k]=len(chain);chain.append(k);k=rows[k]["parent"]
        if k in positions:cycle.update(chain[positions[k]:])
        for c in chain:state[c]=1
    observations=[];missing=unknown=late=longer=0
    for slot,(k,v) in enumerate(sorted(rows.items()),1):
        parent=v["parent"];end=v["end"];deadline=v["deadline"]
        absent=parent is not None and parent not in rows;missing+=absent
        unresolved=deadline is None or end is None or absent or k in cycle or parent is not None and parent in rows and rows[parent]["deadline"] is None
        unknown+=unresolved
        over=end-deadline if ok and end is not None and deadline is not None and end>deadline else None
        pd=rows[parent]["deadline"] if parent in rows else None
        extends=deadline>pd if ok and k not in cycle and pd is not None and deadline is not None else None
        late+=over is not None;longer+=bool(extends)
        if over is not None or extends or unresolved:
            observations.append({"operation_slot":slot,"completion_after_deadline_ms":over,
                                 "child_deadline_later_than_parent":extends,"missing_parent":absent,"cycle_member":k in cycle,
                                 "partial":bool(unresolved)})
    return {"listed_operations":len(rows),"missing_parents":missing,"cycle_members":len(cycle),
            "operations_with_incomplete_deadline_evidence":unknown,"observed_finished_after_deadline":late if ok else None,
            "child_deadlines_later_than_parent":longer if ok else None,"details":observations,"inconclusive":bool(unknown or not rows or not ok)}
