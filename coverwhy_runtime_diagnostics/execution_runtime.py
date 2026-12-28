"""Batch 3: saved execution scheduling, memory, lock and process observations."""
from __future__ import annotations
from collections import Counter, defaultdict
from typing import Any
from .core import arr, choice, counter, ident, integer, interval, keyed, nat, need, obj, ratio, rawtext, register, slots
from .event_math import moment, peak, span, stats, union_length, window
from .linux_resources import native_kv, limit

@register("gc-pause-observed-time", "How much of a selected runtime window intersects recorded stop-the-world GC pause intervals?",
          "Only explicitly stop-the-world intervals count; concurrent GC work is separate, overlapping pauses not added to wall time. No inferred pause cause or impact on user requests.")
def gc_pause(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","events"));w=window(data["window"]);pauses=[];concurrent=[];seen=set();by=defaultdict(list);unknown=0
    for raw in arr(data["events"]):
        d=obj(raw,("id","start_ms","end_ms","phase","generation"))
        i=ident(d["id"]);need(i not in seen);seen.add(i)
        a,b=span(d["start_ms"],d["end_ms"],w)
        phase=choice(d["phase"],("stop_the_world","concurrent","unknown"))
        gen=choice(d["generation"],("young","old","full","other","unknown"))
        if phase=="stop_the_world":pauses.append((a,b));by[gen].append(b-a)
        elif phase=="concurrent":concurrent.append((a,b))
        else:unknown+=1
    wall=union_length(pauses) if ok else None
    return {"pause_count":len(pauses),"pause_duration_ms":stats([b-a for a,b in pauses]) if ok else None,
            "observed_pause_union_ms":wall,"observed_pause_wall_percent":ratio(wall,w[1]-w[0],100),
            "peak_overlapping_pauses":peak(pauses) if ok else None,
            "concurrent_gc_events":len(concurrent),"concurrent_gc_union_ms":union_length(concurrent) if ok else None,
            "by_generation":{k:stats(v) for k,v in sorted(by.items())} if ok else None,
            "unknown_phase_count":unknown,"inconclusive":bool(unknown or not ok)}

@register("post-gc-retention-trend", "Are comparable explicitly completed full-collection heap gauges retaining more bytes at successive captures?",
          "Post-GC live/used bytes are producer-reported gauges, not process RSS or leak proof. Compare only full completed cycles with matching declared capacity; no arbitrary allocation attribution.")
def gc_retained(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","collections"));w=window(data["window"]);last=None;groups=[];excluded=0;unknown_full=0
    for raw in arr(data["collections"]):
        d=obj(raw,("at_ms","kind","completed","used_after_bytes","capacity_bytes"))
        t=moment(d["at_ms"],w);need(last is None or t>last);last=t
        kind=choice(d["kind"],("full","young","other","unknown"))
        need(type(d["completed"]) is bool)
        used=None if d["used_after_bytes"] is None else integer(d["used_after_bytes"])
        cap=None if d["capacity_bytes"] is None else integer(d["capacity_bytes"],1)
        need(used is None or cap is None or used<=cap)
        if kind=="full" and d["completed"] and used is not None and cap is not None:groups.append((used,cap))
        else:
            excluded+=1
            unknown_full+=kind in ("full","unknown")
    same=len({c for _,c in groups})==1 and len(groups)>=2
    metrics=[n for n,_ in groups]
    return {"completed_full_captures":len(groups),"other_or_incomplete_captures":excluded,
            "observed_used_after_bytes":metrics,"capacity_same_for_full_captures":same,
            "first_to_last_used_byte_change":metrics[-1]-metrics[0] if ok and same else None,
            "consecutive_full_captures_increasing":sum(b>a for a,b in zip(metrics,metrics[1:])) if ok and same else None,
            "inconclusive":not(ok and same) or bool(unknown_full)}


@register("lock-wait-contention", "Which observed lock identities had waiting acquisitions, timed-out waiters or overlapping exclusive holders?",
          "Exact lock identity, explicit read of acquisition/finish intervals, declared exclusive lock semantics only. Waits do not identify the lock owner or deadlock root; missing intervals stay unverified.")
def locks(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","requests"));w=window(data["window"]);groups=defaultdict(list);seen=set()
    for raw in arr(data["requests"]):
        d=obj(raw,("id","lock","requested_ms","acquired_ms","finished_ms","outcome"))
        i=ident(d["id"]);need(i not in seen);seen.add(i)
        k=ident(d["lock"]);a,b=span(d["requested_ms"],d["finished_ms"],w,empty=True)
        s=choice(d["outcome"],("released","timeout","cancelled","unknown"))
        acquired=None if d["acquired_ms"] is None else moment(d["acquired_ms"],w)
        need(acquired is None or a<=acquired<=b)
        need(s!="released" or acquired is not None)
        need(s!="timeout" or acquired is None)
        groups[k].append((a,acquired,b,s))
    rows=[];unknown=0
    for slot,(_,g) in enumerate(sorted(groups.items()),1):
        waits=[x[1]-x[0] for x in g if x[1] is not None and x[3]=="released"]
        timeout=[b-a for a,_,b,s in g if s=="timeout"]
        held=[(ac,b) for _,ac,b,s in g if s=="released" and ac is not None]
        overlapping=peak(held)>1 if ok else None
        u=sum(s=="unknown" or s=="cancelled" and ac is not None for _,ac,_,s in g)
        unknown+=u+int(bool(overlapping))
        rows.append({"lock_slot":slot,"completed_wait_ms":stats(waits) if ok else None,"timeout_wait_ms":stats(timeout) if ok else None,
                     "exclusive_holder_overlap_observed":overlapping,"unknown_completion":u})
    return {"locks":rows,"inconclusive":bool(unknown or not ok or not rows)}

@register("thread-wait-state-drift", "Did recorded thread states shift between explicitly paired runtime snapshots, and which thread identities remain unmatched?",
          "Point samples of explicit producer-normalized states are not dwell time or CPU profiling. Threads must be exact stable IDs, not recycled PID assumptions; no causal attribution.")
def thread_state(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("threads",));obj(b,("threads",))
    states=("running","runnable","blocked","sleeping","waiting_io","parked","terminated","unknown")
    def parse(raw:Any)->tuple[str,str]:
        d=obj(raw,("id","state"));return ident(d["id"]),choice(d["state"],states)
    x,y=keyed(a["threads"],parse),keyed(b["threads"],parse)
    transitions=Counter((x[k],y[k]) for k in x.keys()&y.keys() if x[k]!=y[k]) if ok else Counter()
    unknown=any(v=="unknown" for v in list(x.values())+list(y.values()))
    return {"before_state_counts":dict(sorted(Counter(x.values()).items())),"after_state_counts":dict(sorted(Counter(y.values()).items())),
            "matched_threads":len(x.keys()&y.keys()),"older_only":len(x.keys()-y.keys()),"newer_only":len(y.keys()-x.keys()),
            "observed_transitions":[{"before":a,"after":b,"count":n} for (a,b),n in sorted(transitions.items())],
            "inconclusive":unknown or not ok or x.keys()!=y.keys() or not x}

@register("process-context-switch-mix", "How did one observed process's voluntary versus involuntary context-switch counts change?",
          "Saved process /proc/PID/status fields only; caller must attest stable process identity (not PID alone). Counters are switches, not wait time or scheduler causes.")
def context_switch(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data);obj(a,("status",));obj(b,("status",))
    names=("voluntary_ctxt_switches","nonvoluntary_ctxt_switches")
    def parse(raw:Any)->dict[str,int]:
        out={};seen=set()
        for line in rawtext(raw).splitlines():
            k,sep,v=line.partition(":")
            if not sep or k not in names:continue
            need(k not in seen);seen.add(k);out[k]=nat(v.strip())
        need(set(names)==set(out));return out
    x,y=parse(a["status"]),parse(b["status"]);d={k:counter(x[k],y[k],ok) for k in names}
    v,n=d[names[0]],d[names[1]]
    return {"elapsed_ms":ms,"voluntary_delta":v,"involuntary_delta":n,
            "switches_per_second":ratio(v+n,ms,1000) if v is not None and n is not None else None,
            "involuntary_share_percent":ratio(n,v+n,100) if v is not None and n is not None else None,
            "inconclusive":v is None or n is None}

@register("cgroup-task-limit-events", "Did cgroup PIDs accounting record denied task creation while the current task gauge remained within the configured limit?",
          "pids.current counts tasks, pids.events max counts limit hits. A max event is not an identified failed application fork or thread; a gauge snapshot misses transient saturation.")
def pids_limit(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data)
    def parse(d:dict[str,Any])->tuple[int,Any,int]:
        obj(d,("current_tasks","max_tasks","pids_events"))
        return integer(d["current_tasks"]),limit(d["max_tasks"]),native_kv(d["pids_events"],("max",))["max"]
    ac,am,ae=parse(a);bc,bm,be=parse(b)
    d=counter(ae,be,ok)
    return {"current_before":ac,"current_after":bc,"max_before":am,"max_after":bm,"limit_changed":am!=bm,
            "after_headroom":max(0,bm-bc) if bm is not None else None,
            "listed_limit_event_delta":d,"limit_events_per_second":ratio(d,ms,1000),
            "inconclusive":d is None}

@register("syscall-error-accounting", "Which recorded syscall families account for changed call/error proportions across comparable aggregate syscall reports?",
          "Explicit issuer-normalized syscall counts (not strace command execution). Error counts are reported returns, not application failures; equal syscall names and scope are caller assertions.")
def syscall(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data);obj(a,("syscalls",));obj(b,("syscalls",))
    def parse(raw:Any)->tuple[str,tuple[int,int]]:
        d=obj(raw,("name","calls","errors"))
        c,e=integer(d["calls"]),integer(d["errors"]);need(e<=c)
        return ident(d["name"]),(c,e)
    x,y=keyed(a["syscalls"],parse,4096),keyed(b["syscalls"],parse,4096)
    rows=[];changed=0
    for slot,k,state in slots(x,y):
        v,w=x.get(k),y.get(k)
        a_rate=ratio(v[1],v[0],100) if v is not None else None
        b_rate=ratio(w[1],w[0],100) if w is not None else None
        comp=ok and v is not None and w is not None and v[0]>0 and w[0]>0
        direction=None
        if comp and v is not None and w is not None:
            cross=w[1]*v[0]-v[1]*w[0];direction="higher" if cross>0 else "lower" if cross<0 else "same"
            changed+=cross!=0
        rows.append({"syscall_slot":slot,"presence":state,"before":v,"after":w,"before_error_percent":a_rate,
                     "after_error_percent":b_rate,"observed_error_share_direction":direction})
    return {"elapsed_ms":ms,"syscalls_with_changed_error_fraction":changed if ok else None,"syscalls":rows,
            "inconclusive":not ok or x.keys()!=y.keys() or any(c==0 for c,e in list(x.values())+list(y.values())) or not rows}

@register("process-memory-accounting", "Did one stable process's private resident bytes or proportional shared memory diverge from its total RSS?",
          "Saved Linux smaps_rollup selected kB counters. PSS is proportional accounting, private clean/dirty are observed private bytes; RSS includes shared pages. Shared resident bytes are not unique across processes, and a snapshot is not a leak.")
def rss(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("smaps_rollup",));obj(b,("smaps_rollup",))
    names=("Rss","Pss","Private_Clean","Private_Dirty","Swap")
    def parse(raw:Any)->dict[str,int]:
        out={}
        for line in rawtext(raw).splitlines():
            k,sep,v=line.partition(":")
            if k not in names:continue
            need(sep and k not in out);p=v.split();need(len(p)==2 and p[1]=="kB")
            out[k]=nat(p[0])*1024
        need(set(names)==set(out))
        need(out["Pss"]<=out["Rss"] and out["Private_Clean"]+out["Private_Dirty"]<=out["Rss"])
        return {"rss_bytes":out["Rss"],"pss_bytes":out["Pss"],"private_resident_bytes":out["Private_Clean"]+out["Private_Dirty"],"swap_bytes":out["Swap"]}
    x,y=parse(a["smaps_rollup"]),parse(b["smaps_rollup"])
    return {"before":x,"after":y,"observed_byte_changes":{k:y[k]-x[k] for k in x} if ok else None,"inconclusive":not ok}

@register("async-task-lifecycle", "Which explicitly tracked asynchronous tasks were still unfinished when their parent completed or when the observation ended?",
          "Only saved task identities and explicit parent/creation/completion records. A child continuing after parent may be intentional detached work; no cancellation or leak is inferred, missing links stay unknown.")
def tasks(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","tasks"));w=window(data["window"])
    def parse(raw:Any)->tuple[str,dict[str,Any]]:
        d=obj(raw,("id","parent","created_ms","finished_ms","outcome","detached"))
        k=ident(d["id"]);p=None if d["parent"] is None else ident(d["parent"])
        start=moment(d["created_ms"],w);end=None if d["finished_ms"] is None else moment(d["finished_ms"],w)
        need(end is None or end>=start)
        outcome=choice(d["outcome"],("success","failure","cancelled","unfinished","unknown"))
        need((outcome in ("success","failure","cancelled"))==(end is not None))
        need(type(d["detached"]) is bool)
        need(p!=k,"Task cannot parent itself.")
        return k,{"parent":p,"start":start,"end":end,"outcome":outcome,"detached":d["detached"]}
    rs=keyed(data["tasks"],parse,10000)
    # Validate cycles using linear three-color walk.
    visited=set();cycles=set()
    for k in rs:
        chain=[];seen=set();v=k
        while v in rs and v not in visited and v not in seen:
            chain.append(v);seen.add(v);v=rs[v]["parent"]
        if v in seen:cycles.update(chain[chain.index(v):])
        visited.update(chain)
    ongoing=0;missing=0;parent_done=0;detached=0;unknown=0;details=[]
    for slot,(k,v) in enumerate(sorted(rs.items()),1):
        p=v["parent"];end=v["end"];parent=rs.get(p)
        ongoing+=end is None and v["outcome"]=="unfinished"
        detached+=v["detached"]
        missing+=p is not None and parent is None
        unknown+=v["outcome"]=="unknown"
        remained=parent is not None and parent["end"] is not None and (v["outcome"]=="unfinished" if end is None else end>parent["end"])
        observed=bool(remained and not v["detached"] and k not in cycles)
        parent_done+=observed
        if observed or end is None or p is not None and parent is None or k in cycles:
            details.append({"task_slot":slot,"outcome":v["outcome"],"detached":v["detached"],"parent_finished_before_child":observed if ok and v["outcome"]!="unknown" else None,
                            "missing_parent":p is not None and parent is None,"cycle_member":k in cycles})
    return {"listed_tasks":len(rs),"explicit_unfinished_at_capture_end":ongoing if ok else None,
            "non_detached_child_outliving_parent":parent_done if ok else None,"explicit_detached":detached,"missing_parent_links":missing,
            "cycle_members":len(cycles),"unknown_outcomes":unknown,"details":details,
            "inconclusive":bool(missing or cycles or unknown or not rs or not ok)}
