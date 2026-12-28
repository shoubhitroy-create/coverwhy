"""Batch 7: saved language-runtime accounting and performance mechanism evidence."""
from __future__ import annotations
from collections import Counter, defaultdict
from typing import Any
from .core import arr, choice, counter, ident, integer, interval, keyed, need, obj, ratio, register, slots
from .event_math import stats

@register("event-loop-utilization", "How much of the saved event-loop active/idle accounting interval was observed active?",
          "Explicit cumulative active and idle microseconds (e.g. normalized Node ELU values without invented precision). Active loop time is not CPU time or latency; resets and measurement gaps remain unknown.")
def elu(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data)
    def parse(d:dict[str,Any])->tuple[int,int]:
        obj(d,("active_usec","idle_usec"));return integer(d["active_usec"]),integer(d["idle_usec"])
    x,y=parse(a),parse(b);active=counter(x[0],y[0],ok);idle=counter(x[1],y[1],ok)
    total=active+idle if active is not None and idle is not None else None
    return {"active_usec_delta":active,"idle_usec_delta":idle,"recorded_accounted_usec":total,
            "explicit_elapsed_usec":ms*1000,"active_of_recorded_loop_percent":ratio(active,total,100),
            "accounted_to_elapsed_percent":ratio(total,ms*1000,100),"inconclusive":total is None or total==0}

@register("managed-gc-fragmentation", "Do saved managed-heap measurements show unused fragmented space and pinned-object observations despite stable heap size?",
          "Explicit GCMemoryInfo-like bytes at matching collection points, not allocation trace or process RSS. Fragmented bytes and pinned count do not identify the pin's cause, reclaimability or future OOM.")
def gc_frag(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data)
    def parse(d:dict[str,Any])->dict[str,Any]:
        obj(d,("heap_size_bytes","fragmented_bytes","committed_bytes","pinned_objects"))
        h,f,c,p=(integer(d[k]) for k in ("heap_size_bytes","fragmented_bytes","committed_bytes","pinned_objects"))
        need(f<=h<=c)
        return {"heap_size_bytes":h,"fragmented_bytes":f,"committed_bytes":c,"pinned_objects":p,
                "fragmented_of_heap_percent":ratio(f,h,100),"not_heap_committed_bytes":c-h}
    x,y=parse(a),parse(b)
    return {"before":x,"after":y,"fragmented_byte_change":y["fragmented_bytes"]-x["fragmented_bytes"] if ok else None,
            "pinned_object_count_change":y["pinned_objects"]-x["pinned_objects"] if ok else None,"inconclusive":not ok or not y["heap_size_bytes"]}

@register("python-gc-collection-yield", "Did selected Python garbage-collector generations record collections with uncollectable objects or changed collected-object yield?",
          "Saved gc.get_stats-like cumulative generations with explicit generation IDs. Counts do not establish bytes, pauses, retained object identity or reference-cycle cause; interpreter/collector versions must match.")
def python_gc(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("generations",));obj(b,("generations",))
    names=("collections","collected","uncollectable")
    def parse(raw:Any)->tuple[str,Any]:
        d=obj(raw,("generation",)+names);return str(integer(d["generation"],0,20)),{k:integer(d[k]) for k in names}
    x,y=keyed(a["generations"],parse,21),keyed(b["generations"],parse,21);rows=[];unknown=False
    for k in sorted(x.keys()|y.keys(),key=int):
        d={n:counter(x[k][n],y[k][n],ok) for n in names} if k in x and k in y else {}
        unknown=unknown or not d or any(v is None for v in d.values())
        rows.append({"generation":int(k),"counter_deltas":d,"collected_per_collection":ratio(d.get("collected"),d.get("collections"))})
    return {"generations":rows,"generation_scope_changed":x.keys()!=y.keys(),"inconclusive":unknown or not rows}

@register("go-heap-release-accounting", "Is saved Go runtime heap reservation mostly in-use, idle retained by the runtime, or released to the operating system?",
          "Explicit runtime.MemStats HeapSys/HeapIdle/HeapInuse/HeapReleased/HeapAlloc at matching interpretation. Idle minus released is runtime-retained idle, not process RSS or guaranteed reusable physical pages.")
def go_heap(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);names=("heap_sys","heap_idle","heap_inuse","heap_released","heap_alloc")
    def parse(d:dict[str,Any])->dict[str,int]:
        obj(d,names);m={k:integer(d[k]) for k in names}
        need(m["heap_sys"]==m["heap_idle"]+m["heap_inuse"] and m["heap_released"]<=m["heap_idle"] and m["heap_alloc"]<=m["heap_inuse"])
        return {**m,"idle_not_released":m["heap_idle"]-m["heap_released"],"inuse_minus_live_alloc":m["heap_inuse"]-m["heap_alloc"]}
    x,y=parse(a),parse(b)
    return {"before":x,"after":y,"observed_byte_changes":{k:y[k]-x[k] for k in x} if ok else None,"inconclusive":not ok}

@register("jvm-safepoint-phase-cost", "How did saved JVM safepoint synchronization time compare with the VM-operation phase within explicitly measured safepoints?",
          "Normalized externally recorded safepoint phase durations, not GC pause union or exact JVM native parser. Durations within one event must reconcile; no inferred thread-specific synchronization cause.")
def safe_point(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("events",));seen=set();sync=[];operation=[];other=[];total=[]
    for raw in arr(data["events"]):
        d=obj(raw,("id","sync_ns","operation_ns","total_ns"));k=ident(d["id"]);need(k not in seen);seen.add(k)
        s,o,t=(integer(d[x]) for x in ("sync_ns","operation_ns","total_ns"));need(s+o<=t)
        sync.append(s);operation.append(o);other.append(t-s-o);total.append(t)
    return {"events":len(seen),"sync_phase_ns":stats(sync),"operation_phase_ns":stats(operation),"other_observed_ns":stats(other),
            "total_recorded_ns":stats(total),"sync_share_of_summed_recorded_ns_percent":ratio(sum(sync),sum(total),100) if ok else None,
            "operation_share_of_summed_recorded_ns_percent":ratio(sum(operation),sum(total),100) if ok else None,
            "inconclusive":not ok or not total or not sum(total)}

@register("jit-deoptimization-observations", "Which explicitly observed compiled method identities were deoptimized repeatedly, and which recorded reason categories changed?",
          "Saved normalized compilation/deoptimization event identities, not native JIT log parser. Deoptimization may be expected optimization behavior; counts do not establish latency or correctness.")
def deopt(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("events",));obj(b,("events",))
    reasons=("guard","type_assumption","class_redefinition","dependency_invalidated","uncommon_trap","other","unknown")
    def parse(raw:Any)->dict[str,Counter[str]]:
        groups: dict[str,Counter[str]]=defaultdict(Counter);seen=set()
        for row in arr(raw):
            d=obj(row,("event_id","method_id","compilation_id","reason"))
            i=ident(d["event_id"]);need(i not in seen);seen.add(i);ident(d["compilation_id"])
            groups[ident(d["method_id"])][choice(d["reason"],reasons)]+=1
        return groups
    x,y=parse(a["events"]),parse(b["events"]);rows=[]
    for slot,k,state in slots(x,y):
        u=x.get(k,Counter());v=y.get(k,Counter())
        rows.append({"method_slot":slot,"presence":state,"before_reasons":dict(sorted(u.items())),
                     "after_reasons":dict(sorted(v.items())),"observed_count_change":sum(v.values())-sum(u.values()) if ok else None})
    return {"methods":rows,"methods_with_multiple_deoptimizations_after":sum(sum(v.values())>1 for v in y.values()),
            "inconclusive":not ok or not rows or any(c["unknown"] for c in list(x.values())+list(y.values()))}

@register("jit-code-cache-pressure", "Did saved JIT code-cache segments approach their reserved limit while compiler-disable/exhaustion events increased?",
          "Explicit code-cache used/committed/reserved gauges and cumulative compiler-disable events. No inference about compilation cause or future capacity, not process heap metrics.")
def code_cache(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("segments","compiler_disabled_events"));obj(b,("segments","compiler_disabled_events"))
    def parse(raw:Any)->tuple[str,dict[str,Any]]:
        d=obj(raw,("id","used","committed","reserved"));u,c,r=(integer(d[k]) for k in ("used","committed","reserved"));need(u<=c<=r)
        return ident(d["id"]),{"used":u,"committed":c,"reserved":r,"reserved_headroom":r-u,"reserved_use_percent":ratio(u,r,100)}
    x,y=keyed(a["segments"],parse),keyed(b["segments"],parse);rows=[]
    for slot,k,state in slots(x,y):
        rows.append({"segment_slot":slot,"presence":state,"before":x.get(k),"after":y.get(k),
                     "used_byte_change":y[k]["used"]-x[k]["used"] if ok and state=="both" else None})
    n=counter(integer(a["compiler_disabled_events"]),integer(b["compiler_disabled_events"]),ok)
    return {"segments":rows,"compiler_disabled_event_delta":n,"inconclusive":n is None or x.keys()!=y.keys() or not rows}

@register("classloader-runtime-retention", "Did saved distinct runtime class-loader identities continue to retain class definitions or disappear between captures?",
          "Class-loader identity and loaded-class count explicitly supplied from same runtime epoch; disappeared records are unobserved loaders, not proof of unloading or leak.")
def loaders(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("epoch","loaders","unloaded_classes"));obj(b,("epoch","loaders","unloaded_classes"))
    same=ok and ident(a["epoch"])==ident(b["epoch"])
    def parse(raw:Any)->tuple[str,int]:
        d=obj(raw,("loader_id","defined_classes"));return ident(d["loader_id"]),integer(d["defined_classes"])
    x,y=keyed(a["loaders"],parse),keyed(b["loaders"],parse)
    rows=[{"loader_slot":slot,"presence":state if same else "identity_spelling_unverified","defined_classes_before":x.get(k),"defined_classes_after":y.get(k),
           "observed_defined_count_change":y[k]-x[k] if same and state=="both" else None} for slot,k,state in slots(x,y)]
    n=counter(integer(a["unloaded_classes"]),integer(b["unloaded_classes"]),same)
    return {"same_declared_epoch":same,"loaders":rows,"recorded_unloaded_class_delta":n,"inconclusive":not same or n is None or not rows}

@register("event-loop-referenced-handles", "Which saved active handle categories remain referenced after the caller says logical work completed?",
          "Explicit caller-provided normalized handle inventory with reference state. Referenced handles may keep an event loop alive but observation is not a browser/Node process exit or guaranteed cause.")
def handles(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("logical_work_completed","handles"));need(type(data["logical_work_completed"]) is bool)
    seen=set();counts: dict[str,Counter[str]]=defaultdict(Counter);unknown=0
    for raw in arr(data["handles"]):
        d=obj(raw,("id","kind","reference"))
        k=ident(d["id"]);need(k not in seen);seen.add(k)
        category=choice(d["kind"],("timer","socket","filesystem","signal","child_process","async","other","unknown"))
        ref=choice(d["reference"],("referenced","unreferenced","unknown"));counts[category][ref]+=1
        unknown+=ref=="unknown" or category=="unknown"
    return {"declared_logical_work_completed":data["logical_work_completed"],
            "handle_categories":[{"category":k,**{r:v[r] for r in ("referenced","unreferenced","unknown")}} for k,v in sorted(counts.items())],
            "referenced_handles_after_declared_completion":sum(v["referenced"] for v in counts.values()) if ok and data["logical_work_completed"] else None,
            "inconclusive":bool(unknown or not ok or not data["logical_work_completed"])}

@register("hardware-counter-event-ratios", "Do compatible fully running hardware-counter receipts show a different instructions-per-cycle, branch miss or cache miss ratio?",
          "Explicit unscaled event counts and time_enabled/time_running. Do not divide multiplexed/partial hardware counts, infer CPU frequency, compare differently scoped counters, or claim statistical significance.")
def hardware(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("events",));obj(b,("events",))
    supported=("cycles","instructions","branches","branch_misses","cache_references","cache_misses")
    def parse(raw:Any)->dict[str,tuple[int,int,int]]:
        d={}
        for row in arr(raw,6):
            x=obj(row,("event","count","enabled_ns","running_ns"));name=choice(x["event"],supported);need(name not in d)
            c,e,r=(integer(x[k]) for k in ("count","enabled_ns","running_ns"))
            need(r<=e and (r>0 or c==0));d[name]=(c,e,r)
        return d
    x,y=parse(a["events"]),parse(b["events"])
    def pair(v:dict[str,tuple[int,int,int]],n:str,d:str)->Any:
        t,u=v.get(n),v.get(d)
        return ratio(t[0],u[0]) if t and u and t[1]==t[2]==u[1]==u[2] and t[1]>0 and (n=="instructions" or t[0]<=u[0]) else None
    views=[]
    for k,n,d in (("ipc","instructions","cycles"),("branch_miss_fraction","branch_misses","branches"),("cache_miss_fraction","cache_misses","cache_references")):
        old,new=pair(x,n,d),pair(y,n,d)
        views.append({"metric":k,"before":old,"after":new,"comparable":ok and old is not None and new is not None})
    return {"event_ratios":views,"inconclusive":not ok or any(not r["comparable"] for r in views)}
