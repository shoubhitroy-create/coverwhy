"""Batch 8: saved advanced thermal, energy, resource hierarchy and OS mechanisms."""
from __future__ import annotations
from collections import Counter
import re
from typing import Any
from .core import arr, counter, ident, integer, interval, keyed, nat, need, obj, ratio, rawtext, register, slots
from .linux_resources import native_kv,limit

@register("thermal-frequency-events", "Did saved CPU thermal-throttling event counters increase alongside a changed observed frequency/temperature gauge?",
          "Explicit same sensor/CPU identities and cumulative throttle counters. Frequency and temperature are point gauges; co-occurrence is not proof of the frequency decision or physical cooling behavior.")
def thermal(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data);obj(a,("cpus",));obj(b,("cpus",))
    def parse(raw:Any)->tuple[str,dict[str,int]]:
        d=obj(raw,("id","frequency_khz","temperature_millicelsius","throttle_count"))
        return ident(d["id"]),{"frequency_khz":integer(d["frequency_khz"]),"temperature_millicelsius":integer(d["temperature_millicelsius"],-100000,300000),"throttle_count":integer(d["throttle_count"])}
    x,y=keyed(a["cpus"],parse,4096),keyed(b["cpus"],parse,4096);rows=[];unknown=False
    for slot,k,state in slots(x,y):
        d=counter(x[k]["throttle_count"],y[k]["throttle_count"],ok) if state=="both" else None
        unknown=unknown or d is None
        rows.append({"cpu_slot":slot,"presence":state,"before":x.get(k),"after":y.get(k),"throttle_event_delta":d,
                     "throttle_events_per_second":ratio(d,ms,1000)})
    return {"cpus":rows,"inconclusive":unknown or not rows}

@register("energy-counter-wrap", "What observed energy and mean power follow from one same-domain saved energy counter with explicit wrap allowance?",
          "RAPL-like microjoule counter range is exclusive modulus. A decrease is unknown unless same-domain continuity and an increment strictly smaller than the modulus are explicitly attested; no wall-meter or energy attribution.")
def energy(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data,extra=("counter_modulus_uj","increment_less_than_modulus"))
    obj(a,("energy_uj",));obj(b,("energy_uj",))
    modulus=integer(data["counter_modulus_uj"],1);need(type(data["increment_less_than_modulus"]) is bool)
    x,y=integer(a["energy_uj"],0,modulus-1),integer(b["energy_uj"],0,modulus-1)
    valid=ok and data["increment_less_than_modulus"]
    n=(y-x if y>=x else modulus-x+y) if valid else None
    return {"recorded_start_uj":x,"recorded_end_uj":y,"counter_modulus_uj":modulus,"observed_decrease":y<x,
            "inferred_single_wrap_under_attestation":y<x if valid else None,"observed_energy_delta_uj":n,
            "mean_power_watts":ratio(n,ms*1000),"inconclusive":not valid}

@register("cgroup-ancestor-memory-headroom", "Is a cgroup's effective memory headroom bounded by an ancestor's recorded finite limit rather than its own?",
          "Explicit ordered root-to-leaf hierarchy, current gauge and finite/unbounded limits. Parent accounting already includes descendants; never sum hierarchy gauges or guarantee allocation.")
def hierarchy(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("root_to_leaf",));seen=set();rows=[];headrooms=[]
    for slot,raw in enumerate(arr(data["root_to_leaf"],512,nonempty=True),1):
        d=obj(raw,("id","current_bytes","max_bytes"));k=ident(d["id"]);need(k not in seen);seen.add(k)
        c=integer(d["current_bytes"]);maximum=limit(d["max_bytes"]);h=max(0,maximum-c) if maximum is not None else None
        if h is not None:headrooms.append((h,slot))
        rows.append({"ancestor_slot":slot,"current_bytes":c,"max_bytes":maximum,"remaining_to_limit_bytes":h,
                     "current_above_recorded_limit":c>maximum if maximum is not None else None})
    minimum=min((h for h,_ in headrooms),default=None)
    tied=[slot for h,slot in headrooms if h==minimum] if minimum is not None else []
    leaf=rows[-1]["remaining_to_limit_bytes"]
    ancestors=[h for h,slot in headrooms if slot<len(rows)]
    tighter=(bool(ancestors) and (leaf is None or min(ancestors)<leaf)) if ok else None
    return {"levels":rows,"tightest_recorded_slots":tied if ok else None,
            "tightest_recorded_ancestor_slot":tied[0] if ok and len(tied)==1 else None,
            "smallest_remaining_finite_limit_bytes":minimum if ok else None,
            "ancestor_more_restrictive_than_leaf":tighter,
            "inconclusive":not ok or not headrooms}

def cpulist(value:Any)->set[int]:
    s=rawtext(value).strip();need(bool(s))
    result: set[int]=set()
    for part in s.split(","):
        m=re.fullmatch(r"([0-9]+)(?:-([0-9]+))?",part);need(m is not None);assert m is not None
        a=integer(nat(m[1]),0,65535);b=integer(nat(m[2]),a,65535) if m[2] is not None else a
        need(b-a<=4095 and len(result)+b-a+1<=4096)
        new=set(range(a,b+1));need(not result&new,"Duplicate CPU in explicit CPU list.");result.update(new)
    return result

@register("cpu-placement-entitlement", "Which explicitly saved requested CPU affinity entries are outside the recorded effective online placement, and is finite cgroup quota narrower still?",
          "Explicit CPU lists and cpu.max entitlement; intersection arithmetic does not measure scheduler policy, CPU speed, latency or actual entitlement guarantees.")
def placement(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("requested","effective","online","cpu_max"));request=cpulist(data["requested"]);effective=cpulist(data["effective"]);online=cpulist(data["online"])
    raw=rawtext(data["cpu_max"]).split();need(len(raw)==2)
    quota=None if raw[0]=="max" else integer(nat(raw[0]),1);period=integer(nat(raw[1]),1)
    usable=effective&online
    return {"requested_count":len(request),"effective_count":len(effective),"online_count":len(online),"usable_effective_online_count":len(usable),
            "requested_not_usable_count":len(request-usable) if ok else None,"effective_but_offline_count":len(effective-online) if ok else None,
            "quota_cores":ratio(quota,period),"quota_less_than_usable_cpu_count":quota<len(usable)*period if quota is not None and ok else None,
            "inconclusive":not ok or not usable}

@register("dirty-writeback-accounting", "Are saved dirty/writeback gauges accumulating while the kernel's dirtied/written-page counters show different observed volumes?",
          "Gauge values and page counters measure different concepts; no assuming every dirty page was flushed, filesystem durability or causal relation. Page size explicit.")
def dirty(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data,extra=("page_size_bytes",));page=integer(data["page_size_bytes"],512,1<<20);need(page&(page-1)==0)
    def parse(d:dict[str,Any])->tuple[int,int,dict[str,int]]:
        obj(d,("dirty_bytes","writeback_bytes","vmstat"))
        return integer(d["dirty_bytes"]),integer(d["writeback_bytes"]),native_kv(d["vmstat"],("nr_dirtied","nr_written"))
    ad,aw,x=parse(a);bd,bw,y=parse(b)
    d=counter(x["nr_dirtied"],y["nr_dirtied"],ok);n=counter(x["nr_written"],y["nr_written"],ok)
    return {"dirty_before_bytes":ad,"dirty_after_bytes":bd,"writeback_before_bytes":aw,"writeback_after_bytes":bw,
            "dirty_gauge_change_bytes":bd-ad if ok else None,"dirtied_counter_bytes":d*page if d is not None else None,
            "written_counter_bytes":n*page if n is not None else None,"elapsed_ms":ms,"inconclusive":d is None or n is None}

@register("zram-compression-backing", "How does saved zram's compressed payload compare with actual allocator backing and original data size?",
          "Linux zram mm_stat first seven required fields, optional huge-page fields. Payload compression and actual backing memory differ; no swap performance, device access or reclaim guarantee.")
def zram(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("mm_stat",));obj(b,("mm_stat",))
    def parse(raw:Any)->dict[str,Any]:
        fields=[nat(v) for v in rawtext(raw).split()];need(len(fields) in (7,8,9))
        orig,comp,used,limit_,peak_,same,compact=fields[:7]
        need(comp<=used)
        return {"original_bytes":orig,"compressed_payload_bytes":comp,"actual_memory_used_bytes":used,
                "allocator_overhead_bytes":used-comp,"memory_limit_bytes":limit_ or None,"observed_above_limit":used>limit_ if limit_ else None,"saved_peak_memory_bytes":peak_,
                "same_filled_pages":same,"compacted_pages_counter":compact,
                "original_to_actual_memory_multiple":ratio(orig,used),"original_to_compressed_payload_multiple":ratio(orig,comp)}
    x,y=parse(a["mm_stat"]),parse(b["mm_stat"])
    return {"before":x,"after":y,"actual_memory_byte_change":y["actual_memory_used_bytes"]-x["actual_memory_used_bytes"] if ok else None,
            "inconclusive":not ok or not y["actual_memory_used_bytes"]}

@register("hugetlb-pool-availability", "Does the explicitly saved hugetlb page pool have enough unreserved free hugepages for a stated number of pages?",
          "Explicit pool size/free/reserved/surplus/page size gauges for a single hugepage size. Reserved pages are not freely available to new requests; arithmetic is not an allocation or NUMA/permission guarantee.")
def huge(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("total_pages","free_pages","reserved_pages","surplus_pages","page_size_bytes","requested_pages"))
    t,f,r,s,p,q=(integer(data[k]) for k in ("total_pages","free_pages","reserved_pages","surplus_pages","page_size_bytes","requested_pages"))
    need(r<=f<=t and s<=t and p>0 and p&(p-1)==0)
    available=f-r
    return {"unreserved_free_pages":available,"unreserved_free_bytes":available*p,"requested_pages":q,
            "unreserved_page_shortfall":max(0,q-available) if ok else None,"surplus_pages":s,
            "reserved_free_pages":r,"inconclusive":not ok}

@register("transparent-hugepage-fallbacks", "Did saved Linux THP counters record more fault fallback or collapse-allocation failure events than successful attempts?",
          "Explicit vmstat THP counter subset. Fault/collapse/split groups have independent event denominators; no claim about memory latency, configuration or allocation cause.")
def thp(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("vmstat",));obj(b,("vmstat",))
    names=("thp_fault_alloc","thp_fault_fallback","thp_collapse_alloc","thp_collapse_alloc_failed","thp_split_page")
    x=native_kv(a["vmstat"],names);y=native_kv(b["vmstat"],names);d={k:counter(x[k],y[k],ok) for k in names}
    fa,ff,ca,cf=(d[k] for k in names[:4])
    return {"counter_deltas":d,"fault_fallback_share_percent":ratio(ff,fa+ff,100) if fa is not None and ff is not None else None,
            "collapse_failure_share_percent":ratio(cf,ca+cf,100) if ca is not None and cf is not None else None,
            "inconclusive":any(v is None for v in d.values())}

@register("process-runqueue-wait-accounting", "Did a same-task saved schedstat receipt accumulate time waiting to run rather than time actually running?",
          "Linux /proc/PID/schedstat running ns, runqueue waiting ns and timeslice count; stable task identity asserted. Per-task sums may not exhaust observed wall intervals; not I/O wait or application latency.")
def schedstat(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data)
    def parse(d:dict[str,Any])->tuple[str,list[int]]:
        obj(d,("task_identity","schedstat"));v=[nat(x) for x in rawtext(d["schedstat"]).split()];need(len(v)==3)
        return ident(d["task_identity"]),v
    i,x=parse(a);j,y=parse(b);same=ok and i==j;running,wait,slices=(counter(v,n,same) for v,n in zip(x,y))
    return {"same_task_identity":i==j,"elapsed_ms":ms,"running_ns_delta":running,"runqueue_wait_ns_delta":wait,"timeslices_delta":slices,
            "wait_share_of_run_and_queue_time_percent":ratio(wait,running+wait,100) if running is not None and wait is not None else None,
            "wait_ns_per_recorded_timeslice":ratio(wait,slices),"inconclusive":any(v is None for v in (running,wait,slices))}

@register("zombie-process-parent-observations", "Which explicitly saved parent process identities have zombie child records, and did the observed zombie inventory change?",
          "Exact caller-provided process lifetime identity (PID plus start identity or equivalent). Zombie state is reported by the selected snapshot; absence is not reaping proof and no process is signaled.")
def zombies(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("processes",));obj(b,("processes",))
    def parse(raw:Any)->tuple[str,tuple[Any,str]]:
        d=obj(raw,("id","parent","state"));k=ident(d["id"]);p=None if d["parent"] is None else ident(d["parent"])
        need(p!=k);state=d["state"];need(state in ("R","S","D","Z","T","t","I","X","unknown"))
        return k,(p,state)
    x,y=keyed(a["processes"],parse),keyed(b["processes"],parse)
    zx={k for k,v in x.items() if v[1]=="Z"};zy={k for k,v in y.items() if v[1]=="Z"}
    counts:Counter[str]=Counter();missing=0
    for k in zy:
        parent=y[k][0]
        if parent is None or parent not in y:missing+=1
        else:counts[parent]+=1
    return {"recorded_zombie_before":len(zx),"recorded_zombie_after":len(zy),"still_listed_zombies":len(zx&zy) if ok else None,
            "newly_zombie_observed":len(zy-zx) if ok else None,"no_longer_zombie_observed":len(zx-zy) if ok else None,
            "parent_zombie_counts":[{"parent_slot":i,"zombie_records":n} for i,(_,n) in enumerate(sorted(counts.items()),1)] if ok else None,
            "zombies_with_unobserved_parent":missing if ok else None,"inconclusive":not ok or bool(missing or any(v[1]=="unknown" for v in list(x.values())+list(y.values())))}
