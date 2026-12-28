"""Batch 10: saved accelerator and workload measurement/accounting evidence."""
from __future__ import annotations
from collections import Counter, defaultdict
from typing import Any
from .core import arr, choice, ident, integer, interval, keyed, need, obj, ratio, register
from .event_math import disjoint, moment, partition_coverage, peak, span, stats, union_length, window

@register("accelerator-activity-overlap", "Did the selected accelerator's recorded compute and copy intervals overlap or leave time uncovered in the capture?",
          "Explicit same-device clock intervals. Union of recorded activities is not hardware utilization or missing activity proof; compute/copy can overlap, different devices are not summed into wall time.")
def accelerator(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","activities"));w=window(data["window"]);groups: dict[str,dict[str,list[tuple[int,int]]]]=defaultdict(lambda:defaultdict(list));seen=set()
    for raw in arr(data["activities"]):
        d=obj(raw,("id","device","kind","start_ms","end_ms"))
        k=ident(d["id"]);need(k not in seen);seen.add(k)
        group=ident(d["device"]);kind=choice(d["kind"],("compute","copy","other","unknown"))
        groups[group][kind].append(span(d["start_ms"],d["end_ms"],w))
    out=[];unknown=False
    for slot,(_,g) in enumerate(sorted(groups.items()),1):
        comp=g["compute"];copy=g["copy"];other=g["other"];u=g["unknown"]
        a=union_length(comp);b=union_length(copy);both=union_length(comp+copy);all_=union_length(comp+copy+other+u)
        unknown=unknown or bool(u)
        out.append({"device_slot":slot,"compute_intervals":len(comp),"copy_intervals":len(copy),
                    "compute_union_ms":a if ok else None,"copy_union_ms":b if ok else None,"compute_copy_overlap_ms":a+b-both if ok else None,
                    "recorded_activity_union_ms":all_ if ok else None,"uncovered_capture_ms":w[1]-w[0]-all_ if ok else None,
                    "max_concurrent_recorded_activities":peak(comp+copy+other+u) if ok else None})
    return {"devices":out,"inconclusive":not ok or not out or unknown}

@register("host-device-transfer-accounting", "How many bytes and measured transfer-duration units were recorded moving host-to-device versus device-to-host?",
          "Byte sums and individual copy durations from explicit saved receipts. Sum-duration-normalized rate is not aggregate link bandwidth if transfers overlap; no device memory read or inferred hardware limit.")
def transfers(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("transfers",));seen=set();groups=defaultdict(list);unknown=0
    for raw in arr(data["transfers"]):
        d=obj(raw,("id","direction","bytes","duration_usec"));k=ident(d["id"]);need(k not in seen);seen.add(k)
        direction=choice(d["direction"],("host_to_device","device_to_host","device_to_device","unknown"))
        n=integer(d["bytes"]);t=None if d["duration_usec"] is None else integer(d["duration_usec"],1)
        unknown+=t is None or direction=="unknown";groups[direction].append((n,t))
    rows=[]
    for k,g in sorted(groups.items()):
        matched=[(n,t) for n,t in g if t is not None];n=sum(n for n,_ in matched);duration=sum(t for _,t in matched)
        rows.append({"direction":k,"listed_transfers":len(g),"listed_bytes":sum(n for n,_ in g),"matched_timed_transfer_bytes":n,
                     "summed_individual_transfer_usec":duration,"bytes_per_summed_transfer_usec":ratio(n,duration) if ok else None})
    return {"directions":rows,"inconclusive":not ok or not rows or bool(unknown)}

@register("execution-device-fallback", "Which explicitly expected accelerated operations recorded execution on a different device class or an unknown fallback?",
          "Saved per-operation expected/actual device categories and reason category; not inferred from hardware name or measured speed. A CPU execution may be intentional; no model or code execution.")
def fallback(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("operations",));seen=set();counts:Counter[tuple[str,str,str]]=Counter();unknown=0
    devices=("cpu","gpu","npu","accelerator_other","unknown")
    reasons=("none","unsupported_operation","capacity","configuration","runtime_failure","other","unknown")
    for raw in arr(data["operations"]):
        d=obj(raw,("id","expected_device","actual_device","reason"));k=ident(d["id"]);need(k not in seen);seen.add(k)
        e=choice(d["expected_device"],devices);a=choice(d["actual_device"],devices);r=choice(d["reason"],reasons)
        unknown+=e=="unknown" or a=="unknown";counts[e,a,r]+=1
    return {"recorded_operations":len(seen),"observed_expected_actual_device_groups":[{"expected":e,"actual":a,"reason":r,"count":n} for (e,a,r),n in sorted(counts.items())],
            "observed_known_device_mismatches":sum(n for (e,a,r),n in counts.items() if e!=a and e!="unknown" and a!="unknown"),
            "unknown_device_records":unknown,"inconclusive":not ok or bool(unknown) or not seen}

@register("accelerator-launch-fence-delay", "Where is observed elapsed time between explicit accelerator submission, kernel start/end and fence observation?",
          "Saved timestamps in a single caller-attested clock and operation association. Pre-start and post-end gaps are not proven driver work or actual exclusive waiting; no synchronization inferred.")
def launch(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","operations"));w=window(data["window"]);seen=set();queue=[];kernels=[];fence=[];unknown=0
    for raw in arr(data["operations"]):
        d=obj(raw,("id","submit_ms","device_start_ms","device_end_ms","fence_observed_ms"))
        k=ident(d["id"]);need(k not in seen);seen.add(k);s=moment(d["submit_ms"],w)
        t=[None if d[v] is None else moment(d[v],w) for v in ("device_start_ms","device_end_ms","fence_observed_ms")]
        present=[s]+[v for v in t if v is not None];need(present==sorted(present))
        a,b,c=t
        if a is not None:queue.append(a-s)
        if a is not None and b is not None:kernels.append(b-a)
        if b is not None and c is not None:fence.append(c-b)
        unknown+=any(v is None for v in t)
    return {"submitted_operations":len(seen),"recorded_submit_to_device_start_ms":stats(queue) if ok else None,
            "recorded_device_interval_ms":stats(kernels) if ok else None,"device_end_to_fence_observation_ms":stats(fence) if ok else None,
            "operations_with_missing_phase":unknown,"inconclusive":not ok or bool(unknown) or not seen}

@register("load-schedule-latency-bias", "Do saved load-generator receipts show schedule-to-completion latency exceeding actual-start latency, or scheduled work missing?",
          "Only explicitly scheduled workload receipts; compare the two intervals without inventing latency for unstarted/unfinished work. This surfaces possible coordinated omission/schedule bias, not a corrected latency distribution.")
def omission(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","requests"));w=window(data["window"]);seen=set();actual=[];scheduled=[];late=[];missing=unknown=0
    for raw in arr(data["requests"]):
        d=obj(raw,("id","scheduled_ms","actual_start_ms","completed_ms","state"))
        k=ident(d["id"]);need(k not in seen);seen.add(k);s=moment(d["scheduled_ms"],w)
        start=None if d["actual_start_ms"] is None else moment(d["actual_start_ms"],w)
        done=None if d["completed_ms"] is None else moment(d["completed_ms"],w)
        state=choice(d["state"],("complete","not_started","unfinished","unknown"))
        need(start is None or start>=s)
        need(done is None or start is not None and done>=start)
        need((state=="complete")== (done is not None))
        need(state!="not_started" or start is None)
        if done is not None and start is not None:
            actual.append(done-start);scheduled.append(done-s);late.append(start-s)
        elif state=="not_started":missing+=1
        else:unknown+=1
    return {"listed_scheduled_requests":len(seen),"complete_matched_receipts":len(actual),
            "actual_start_to_complete_ms":stats(actual) if ok else None,"scheduled_start_to_complete_ms":stats(scheduled) if ok else None,
            "start_schedule_lateness_ms":stats(late) if ok else None,"not_started_receipts":missing,
            "unfinished_or_unknown_receipts":unknown,"inconclusive":not ok or bool(missing or unknown) or not seen}

@register("inflight-time-area-reconciliation", "Does independently saved in-flight occupancy time area reconcile with listed completed request residence durations in a closed observation window?",
          "Exact occupancy segments and per-completion durations with declared zero active boundary counts. Not a steady-state Little's law prediction; partial/gapped windows cannot establish equality or service throughput.")
def inflight(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","active_at_start","active_at_end","occupancy","completion_durations_ms"))
    w=window(data["window"]);s,t=integer(data["active_at_start"]),integer(data["active_at_end"])
    seg=[];area=0
    for raw in arr(data["occupancy"]):
        d=obj(raw,("start_ms","end_ms","active"));a,b=span(d["start_ms"],d["end_ms"],w);n=integer(d["active"])
        seg.append((a,b));area+=n*(b-a)
    need(disjoint(seg));_,gaps=partition_coverage(seg,w)
    durations=[integer(x,0,w[1]-w[0]) for x in arr(data["completion_durations_ms"])]
    completed=sum(durations);valid=ok and s==t==0 and not gaps
    return {"observed_occupancy_time_area_request_ms":area,"listed_completed_residence_sum_ms":completed,
            "listed_completion_count":len(durations),"active_at_start":s,"active_at_end":t,"unobserved_occupancy_ms":gaps,
            "observed_time_weighted_mean_active":ratio(area,w[1]-w[0]) if not gaps and ok else None,
            "completion_sum_over_window":ratio(completed,w[1]-w[0]) if valid else None,
            "unreconciled_request_ms":area-completed if valid else None,
            "inconclusive":not valid or area!=completed}

@register("explicit-cold-start-cost", "How do explicitly marked cold versus warm completed invocation latency and included startup time differ in the saved receipts?",
          "No inference of cold start from first invocation; caller marks regime and included startup duration. Distributions are observed selected requests, not evidence warm/cold cause or statistical significance.")
def cold(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("invocations",));seen=set();groups=defaultdict(list);startup=[];unknown=0
    for raw in arr(data["invocations"]):
        d=obj(raw,("id","regime","elapsed_usec","startup_included_usec"))
        k=ident(d["id"]);need(k not in seen);seen.add(k)
        r=choice(d["regime"],("cold","warm","unknown"))
        e=None if d["elapsed_usec"] is None else integer(d["elapsed_usec"])
        s=None if d["startup_included_usec"] is None else integer(d["startup_included_usec"])
        need(e is not None or s is None);need(s is None or e is not None and s<=e)
        need(r!="warm" or s in (0,None))
        if e is not None:groups[r].append(e)
        if r=="cold" and s is not None:startup.append(s)
        unknown+=e is None or r=="unknown"
    return {"recorded_invocations":len(seen),"elapsed_usec_by_regime":{k:stats(v) for k,v in sorted(groups.items())},
            "cold_included_startup_usec":stats(startup),"cold_with_missing_startup_breakdown":len(groups["cold"])-len(startup),
            "inconclusive":not ok or bool(unknown) or not groups["cold"] or not groups["warm"] or len(groups["cold"])!=len(startup)}

@register("cpu-work-unit-efficiency", "Did measured CPU resource consumption per explicitly completed work unit change despite different total workloads?",
          "Explicit CPU microseconds (not wall time) and business-work unit counts. Same work-unit definition, measurement scope and instrumentation are asserted; scope changes/zero completions cannot establish a regression.")
def efficiency(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data)
    def parse(d:dict[str,Any])->dict[str,Any]:
        obj(d,("unit_identity","cpu_usec","completed_units","failed_units","unfinished_units"))
        return {"id":ident(d["unit_identity"]),"cpu_usec":integer(d["cpu_usec"]),"completed_units":integer(d["completed_units"]),
                "failed_units":integer(d["failed_units"]),"unfinished_units":integer(d["unfinished_units"])}
    x,y=parse(a),parse(b);same=ok and x["id"]==y["id"] and not x["unfinished_units"] and not y["unfinished_units"]
    def view(m:dict[str,Any])->dict[str,Any]:
        return {**{k:v for k,v in m.items() if k!="id"},"cpu_usec_per_completed_unit":ratio(m["cpu_usec"],m["completed_units"])}
    comp=same and bool(x["completed_units"] and y["completed_units"])
    # compute difference without rounding the two ratios first
    n=y["cpu_usec"]*x["completed_units"]-x["cpu_usec"]*y["completed_units"]
    d=x["completed_units"]*y["completed_units"]
    return {"before":view(x),"after":view(y),"same_declared_work_unit":x["id"]==y["id"],
            "observed_cpu_usec_per_completed_unit_change":ratio(n,d) if comp else None,
            "inconclusive":not comp}

@register("worker-barrier-straggler-evidence", "Which explicitly expected worker assignments finished early or late relative to the recorded synchronization barrier?",
          "Caller-supplied workers and barrier release, not a critical path or inferred scheduler cause. Work units and elapsed per worker are observations; missing worker receipts prevent a complete barrier conclusion.")
def barrier(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","barrier_release_ms","expected_workers","receipts"));w=window(data["window"]);release=moment(data["barrier_release_ms"],w)
    expected=[ident(k) for k in arr(data["expected_workers"],5000,nonempty=True)];need(len(expected)==len(set(expected)))
    def parse(raw:Any)->tuple[str,tuple[int,int,int]]:
        d=obj(raw,("worker","start_ms","finish_ms","units"));a,b=span(d["start_ms"],d["finish_ms"],w,empty=True)
        need(b<=release);return ident(d["worker"]),(a,b,integer(d["units"]))
    receipts=keyed(data["receipts"],parse,5000);missing=set(expected)-receipts.keys();extra=receipts.keys()-set(expected)
    rows=[];valid=ok and not missing and not extra
    for slot,k in enumerate(sorted(set(expected)|receipts.keys()),1):
        v=receipts.get(k)
        rows.append({"worker_slot":slot,"expected":k in expected,"receipt_present":v is not None if ok else None,
                     "completed_units":v[2] if v is not None else None,"recorded_duration_ms":v[1]-v[0] if v is not None and ok else None,
                     "completion_to_barrier_ms":release-v[1] if v is not None and valid else None})
    return {"expected_workers":len(expected),"missing_workers":len(missing) if ok else None,"unexpected_workers":len(extra) if ok else None,
            "workers":rows,"first_to_last_finish_ms":max(v[1] for v in receipts.values())-min(v[1] for v in receipts.values()) if valid else None,
            "inconclusive":not valid}

@register("batch-formation-filling", "Are recorded batch dispatches under-filled or waiting for the configured size/timeout trigger?",
          "Explicit batch membership, arrival and dispatch timestamps plus declared trigger and maximum size. This examines observed formation wait, not processing latency, queue capacity or inferred batching policy.")
def batches(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","batches"));w=window(data["window"]);seen=set();items=set();out=[];unknown=False
    for slot,raw in enumerate(arr(data["batches"],5000),1):
        d=obj(raw,("id","capacity","dispatch_ms","trigger","items"))
        i=ident(d["id"]);need(i not in seen);seen.add(i);cap=integer(d["capacity"],1,100000)
        dispatch=moment(d["dispatch_ms"],w);trigger=choice(d["trigger"],("full","timeout","manual","other","unknown"))
        arrival=[]
        for line in arr(d["items"],10000,nonempty=True):
            x=obj(line,("id","arrival_ms"));k=ident(x["id"]);need(k not in items);items.add(k)
            t=moment(x["arrival_ms"],w);need(t<=dispatch);arrival.append(t)
        n=len(arrival);need(n<=cap)
        inconsistent=trigger=="full" and n!=cap
        unknown=unknown or inconsistent or trigger=="unknown"
        out.append({"batch_slot":slot,"capacity":cap,"listed_items":n,"declared_trigger":trigger,
                    "trigger_conflicts_with_count":inconsistent,"fill_percent":ratio(n,cap,100),
                    "formation_wait_ms":stats([dispatch-t for t in arrival]) if ok else None})
    return {"batches":out,"inconclusive":unknown or not ok or not out}
