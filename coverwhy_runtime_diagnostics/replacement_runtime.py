"""Audit replacement routes: actual runtime lifetimes, allocation and native OS evidence."""
from __future__ import annotations
from collections import Counter, defaultdict
from decimal import Decimal
import re
from typing import Any
from .core import arr, choice, counter, ident, integer, interval, keyed, nat, need, obj, ratio, rawtext, register, slots
from .event_math import span, window

@register("open-deleted-file-backing", "How much recorded storage is still attributed to open unlinked file identities, without double-counting descriptors for one inode?",
          "Explicit same-filesystem inode lifetime identities, link count and allocated 512-byte blocks. Open unlinked records can explain discrepancies but do not prove disk-space reclamation, actual blocks of sparse/shared files, or deletion safety.")
def unlinked(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("descriptors",));seen=set();groups=defaultdict(list)
    for raw in arr(data["descriptors"]):
        d=obj(raw,("descriptor_id","inode_identity","link_count","allocated_blocks_512"))
        k=ident(d["descriptor_id"]);need(k not in seen);seen.add(k)
        inode=ident(d["inode_identity"]);n=integer(d["link_count"]);blocks=None if d["allocated_blocks_512"] is None else integer(d["allocated_blocks_512"])
        groups[inode].append((n,blocks))
    rows=[];unknown=0;bytes_=0;inodes=0
    for slot,(_,g) in enumerate(sorted(groups.items()),1):
        links={n for n,_ in g};block_values={b for _,b in g}
        ambiguous=len(links)!=1 or None in block_values or len(block_values)!=1
        size=next(iter(block_values)) if not ambiguous else None
        is_open_deleted=(links=={0}) if len(links)==1 else None
        if ambiguous:unknown+=1
        if is_open_deleted and not ambiguous:
            assert size is not None
            bytes_+=size*512;inodes+=1
        if is_open_deleted or ambiguous:
            rows.append({"inode_slot":slot,"listed_descriptors":len(g),"matches_unlinked_inode_evidence":is_open_deleted if ok else None,
                         "deduplicated_allocated_bytes":size*512 if ok and is_open_deleted and size is not None else None,"conflicting_or_missing_inode_accounting":ambiguous})
    return {"listed_descriptors":len(seen),"literal_inode_key_groups":len(groups),"matching_open_unlinked_inodes":inodes if ok else None,
            "deduplicated_known_allocated_bytes":bytes_ if ok else None,"inconsistent_inode_groups":unknown,"details":rows if ok else None,
            "inconclusive":not ok or bool(unknown)}

@register("descriptor-lifetime-kind-retention", "Which explicitly stable descriptor lifetime identities remain listed, disappear or change target kind across two saved process inventories?",
          "Caller supplies descriptor lifetime identity, not a reusable fd number. Continued listing is not a leaked file; absent identities not proven closed. Kind counts refer to selected inventory only.")
def fd_lifetimes(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("process_epoch","descriptors"));obj(b,("process_epoch","descriptors"))
    same=ok and ident(a["process_epoch"])==ident(b["process_epoch"])
    kinds=("regular_file","directory","socket","pipe","event","device","other","unknown")
    def parse(raw:Any)->tuple[str,str]:
        d=obj(raw,("lifetime_id","kind"));return ident(d["lifetime_id"]),choice(d["kind"],kinds)
    x,y=keyed(a["descriptors"],parse),keyed(b["descriptors"],parse)
    persistent=x.keys()&y.keys();conflicts=sum(x[k]!=y[k] for k in persistent)
    return {"before_by_kind":dict(sorted(Counter(x.values()).items())),"after_by_kind":dict(sorted(Counter(y.values()).items())),
            "stable_lifetime_matches":len(persistent) if same else None,"unobserved_old_lifetimes":len(x.keys()-y.keys()) if same else None,
            "newly_listed_lifetimes":len(y.keys()-x.keys()) if same else None,
            "retained_same_kind":dict(sorted(Counter(y[k] for k in persistent if x[k]==y[k]).items())) if same else None,
            "matched_identity_kind_conflicts":conflicts if same else None,
            "inconclusive":not same or bool(conflicts) or "unknown" in x.values() or "unknown" in y.values()}

@register("runtime-wait-for-cycles", "Do explicitly observed actual runtime waiter→holder relationships contain a cycle in one saved wait-for snapshot?",
          "Only caller-attested simultaneously observed blocked dependency edges, not static source/dependency architecture, inferred lock ownership or events from different times. A graph cycle is a deadlock candidate, not confirmed progress impossibility.")
def wait_cycles(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("actors","wait_edges"))
    actors=[ident(k) for k in arr(data["actors"],10000,nonempty=True)];need(len(actors)==len(set(actors)))
    g: dict[str,list[str]]={k:[] for k in actors};rev: dict[str,list[str]]={k:[] for k in actors};seen=set();missing=0
    for raw in arr(data["wait_edges"]):
        d=obj(raw,("waiter","holder"));a,b=ident(d["waiter"]),ident(d["holder"])
        need((a,b) not in seen);seen.add((a,b))
        if a not in g or b not in g:missing+=1;continue
        g[a].append(b);rev[b].append(a)
    # Iterative Kosaraju, bounded by explicit observed nodes+edges.
    visited=set();order=[]
    for actor in sorted(g):
        if actor in visited:continue
        visited.add(actor);stack=[(actor,0)]
        while stack:
            k,i=stack[-1]
            if i<len(g[k]):
                n=g[k][i];stack[-1]=(k,i+1)
                if n not in visited:visited.add(n);stack.append((n,0))
            else:order.append(k);stack.pop()
    assigned=set();cycles=[];alias={k:i for i,k in enumerate(sorted(actors),1)}
    for actor in reversed(order):
        if actor in assigned:continue
        assigned.add(actor);stack2=[actor];group=[]
        while stack2:
            k=stack2.pop();group.append(k)
            for n in rev[k]:
                if n not in assigned:assigned.add(n);stack2.append(n)
        if len(group)>1 or actor in g[actor]:cycles.append(sorted(alias[v] for v in group))
    cycles.sort()
    return {"listed_actor_count":len(actors),"listed_wait_edge_count":len(seen),"edges_missing_recorded_actor":missing,
            "observed_wait_cycle_groups":cycles if ok else None,"actors_in_observed_wait_cycles":sum(len(c) for c in cycles) if ok else None,
            "inconclusive":not ok or bool(missing)}

@register("priority-inversion-observation", "Did an explicitly observed higher-priority waiter overlap a lower-effective-priority holder for the same recorded lock?",
          "Caller supplies exact recorded holder association, priority order (larger value means higher) and effective priority during the full interval. Overlap is a priority-inversion candidate, not scheduling causality or proof inheritance is disabled.")
def priority(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("window","waits"));w=window(data["window"]);seen=set();out=[];unknown=0
    for slot,raw in enumerate(arr(data["waits"]),1):
        d=obj(raw,("id","waiter","holder","lock","wait_start_ms","wait_end_ms","held_start_ms","held_end_ms",
                   "waiter_effective_priority","holder_effective_priority"))
        i=ident(d["id"]);need(i not in seen);seen.add(i)
        need(ident(d["waiter"])!=ident(d["holder"]));ident(d["lock"])
        a,b=span(d["wait_start_ms"],d["wait_end_ms"],w);c,e=span(d["held_start_ms"],d["held_end_ms"],w)
        p=None if d["waiter_effective_priority"] is None else integer(d["waiter_effective_priority"],-100000,100000)
        q=None if d["holder_effective_priority"] is None else integer(d["holder_effective_priority"],-100000,100000)
        overlap=max(0,min(b,e)-max(a,c))
        valid=ok and p is not None and q is not None
        unknown+=not valid
        out.append({"wait_slot":slot,"recorded_overlap_ms":overlap if ok else None,
                    "higher_priority_waiter_during_lower_priority_hold":bool(overlap and p>q) if valid and p is not None and q is not None else None})
    return {"waits":out,"inconclusive":not ok or bool(unknown) or not out}

@register("cpu-frequency-residency", "In which saved CPU frequency bins did observed residency-counter time accumulate, rather than relying on a single current frequency?",
          "Explicit per stable CPU/policy frequency residency counts in matching producer time units. Weighted frequency is over listed residency counts, not measured actual CPU cycles, CPU utilization or throttling cause.")
def residency(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("policies",));obj(b,("policies",))
    def parse(raw:Any)->tuple[str,dict[int,int]]:
        d=obj(raw,("id","time_in_state"));v={}
        for line in rawtext(d["time_in_state"]).splitlines():
            if not line.strip():continue
            p=line.split();need(len(p)==2)
            k=integer(nat(p[0]),1);need(k not in v);v[k]=nat(p[1]);need(len(v)<=4096)
        need(bool(v));return ident(d["id"]),v
    x,y=keyed(a["policies"],parse,4096),keyed(b["policies"],parse,4096);rows=[];unknown=False
    for slot,k,state in slots(x,y):
        same=ok and state=="both" and x[k].keys()==y[k].keys()
        ds={f:counter(x[k][f],y[k][f],same) for f in x[k]} if same else {}
        valid=bool(ds) and all(v is not None for v in ds.values())
        total=sum(v for v in ds.values() if v is not None)
        numerator=sum(f*v for f,v in ds.items() if v is not None)
        rows.append({"policy_slot":slot,"presence":state,"listed_frequency_bins":len(y[k]) if k in y else 0,
                     "residency_deltas":[{"frequency_khz":f,"residency_units":v} for f,v in sorted(ds.items())] if valid else None,
                     "weighted_recorded_frequency_khz":ratio(numerator,total) if valid else None})
        unknown=unknown or not valid or total==0
    return {"policies":rows,"inconclusive":unknown or not rows}

@register("process-numa-resident-placement", "How much explicitly saved resident mapping evidence lies on nodes outside a caller-declared preferred NUMA node set?",
          "Caller provides per-mapping page-size and exact node resident page counts from selected normalized evidence. These are observed mapped pages, not unique physical bytes, allocation counters, remote access latency or topology discovery.")
def numa_mapping(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data,extra=("preferred_nodes",));obj(a,("mappings",));obj(b,("mappings",))
    pref=[ident(k) for k in arr(data["preferred_nodes"],4096,nonempty=True)];need(len(pref)==len(set(pref)));p=set(pref)
    def parse(raw:Any)->tuple[str,tuple[int,dict[str,int]]]:
        d=obj(raw,("id","page_size_bytes","resident_pages_by_node"))
        page=integer(d["page_size_bytes"],512,1<<30);need(page&(page-1)==0)
        nodes=d["resident_pages_by_node"];need(isinstance(nodes,dict) and len(nodes)<=4096)
        return ident(d["id"]),(page,{ident(k):integer(v) for k,v in nodes.items()})
    x,y=keyed(a["mappings"],parse,4096),keyed(b["mappings"],parse,4096)
    def view(v:tuple[int,dict[str,int]])->dict[str,Any]:
        page,m=v;total=sum(m.values());nonpreferred=sum(n for k,n in m.items() if k not in p)
        return {"listed_resident_mapping_bytes":total*page,"outside_preferred_node_bytes":nonpreferred*page,
                "outside_preferred_node_percent":ratio(nonpreferred,total,100)}
    rows=[];unknown=False
    for slot,k,state in slots(x,y):
        v=view(x[k]) if k in x else None;z=view(y[k]) if k in y else None
        comp=ok and state=="both" and x[k][0]==y[k][0]
        unknown=unknown or not comp
        rows.append({"mapping_slot":slot,"presence":state,"before":v,"after":z,
                     "outside_preferred_byte_change":z["outside_preferred_node_bytes"]-v["outside_preferred_node_bytes"] if comp and v and z else None})
    return {"mappings":rows,"inconclusive":unknown or not rows}

@register("oom-victim-record-linkage", "Do explicitly saved kernel OOM victim records link to the caller-selected process lifetime receipt and its stated termination evidence?",
          "Kernel victim record and process receipt identities supplied by caller, no global process discovery. Exact linkage does not prove the OOM cause or validate exit-code folklore; unknown or contrary records remain explicit.")
def victims(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("oom_events","process_receipts"))
    def proc(raw:Any)->tuple[str,str]:
        d=obj(raw,("process_lifetime_id","terminal_evidence"))
        return ident(d["process_lifetime_id"]),choice(d["terminal_evidence"],("reported_oom_killed","other_exit","still_observed_alive","unknown"))
    processes=keyed(data["process_receipts"],proc);seen=set();groups:Counter[str]=Counter()
    for raw in arr(data["oom_events"]):
        d=obj(raw,("event_id","victim_lifetime_id","recorded_kill"));k=ident(d["event_id"]);need(k not in seen);seen.add(k)
        v=None if d["victim_lifetime_id"] is None else ident(d["victim_lifetime_id"]);need(type(d["recorded_kill"]) is bool)
        if v is None:groups["missing_victim_identity"]+=1
        elif v not in processes:groups["no_selected_process_receipt"]+=1
        elif not d["recorded_kill"]:groups["oom_event_not_recorded_kill"]+=1
        elif processes[v]=="reported_oom_killed":groups["linked_matching_termination_observation"]+=1
        elif processes[v] in ("other_exit","still_observed_alive"):groups["linked_contrary_termination_observation"]+=1
        else:groups["linked_unknown_terminal_evidence"]+=1
    return {"listed_oom_events":len(seen),"listed_process_receipts":len(processes),
            "victim_link_observations":dict(sorted(groups.items())) if ok else None,
            "inconclusive":not ok or not seen or any(groups[k] for k in ("missing_victim_identity","no_selected_process_receipt","linked_unknown_terminal_evidence","linked_contrary_termination_observation"))}

@register("cacheline-ownership-transfer-observations", "Which explicitly captured cacheline identity groups had recorded coherence/ownership-transfer samples across multiple distinct declared objects?",
          "Opaque cacheline and object IDs plus normalized recorded local/remote HITM sample counts. These are selected profiler observations, not proven false sharing, physical addresses, memory controller traffic or causal slowdown.")
def coherence(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("lines",));obj(b,("lines",))
    def parse(raw:Any)->tuple[str,dict[str,Any]]:
        d=obj(raw,("line_identity","object_identities","local_hitm_samples","remote_hitm_samples","samples"))
        ids=[ident(v) for v in arr(d["object_identities"],1024)];need(len(ids)==len(set(ids)))
        l,r,n=(integer(d[k]) for k in ("local_hitm_samples","remote_hitm_samples","samples"));need(l+r<=n)
        return ident(d["line_identity"]),{"distinct_declared_objects":len(ids),"local_hitm_samples":l,"remote_hitm_samples":r,"samples":n,
                                         "remote_hitm_sample_percent":ratio(r,n,100)}
    x,y=keyed(a["lines"],parse,4096),keyed(b["lines"],parse,4096);rows=[]
    for slot,k,state in slots(x,y):
        v=y.get(k)
        rows.append({"line_slot":slot,"presence":state,"before":x.get(k),"after":v,
                     "multiple_object_remote_hitm_observed_after":bool(v and v["distinct_declared_objects"]>1 and v["remote_hitm_samples"]>0) if v and ok else None})
    return {"cacheline_groups":rows,"inconclusive":not ok or x.keys()!=y.keys() or not rows}

@register("linux-load-pressure-interpretation", "How do saved Linux load averages, runnable/blocked task gauges and explicit eligible CPU count coexist?",
          "loadavg combines runnable and uninterruptible scheduling states and rolling averaging. Normalized load per eligible CPU is descriptive, not CPU utilization or proof CPU rather than I/O is saturated.")
def load(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data,extra=("eligible_cpu_count",));cpus=integer(data["eligible_cpu_count"],1,65536)
    def parse(d:dict[str,Any])->dict[str,Any]:
        obj(d,("loadavg","procs_running","procs_blocked"))
        p=rawtext(d["loadavg"]).split();need(len(p)==5)
        numbers=[]
        for v in p[:3]:
            need(re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,6})?",v) is not None)
            n=Decimal(v);numbers.append(int(n*1_000_000))
        run,sep,total=p[3].partition("/");need(sep)
        r,t=nat(run),nat(total);need(r<=t);nat(p[4])
        return {"load_average_1_per_cpu":ratio(numbers[0],1_000_000*cpus),
                "load_average_5_per_cpu":ratio(numbers[1],1_000_000*cpus),
                "load_average_15_per_cpu":ratio(numbers[2],1_000_000*cpus),
                "listed_runnable_from_loadavg":r,"listed_total_tasks":t,
                "recorded_procs_running":integer(d["procs_running"]),"recorded_procs_blocked":integer(d["procs_blocked"])}
    return {"eligible_cpu_count":cpus,"before":parse(a),"after":parse(b),"inconclusive":not ok}

@register("ksm-page-sharing-accounting", "How did saved kernel samepage-merging shared-page accounting and approximate additional nominal page bytes coalesced change?",
          "Explicit Linux KSM pages_shared, pages_sharing, pages_unshared, pages_volatile gauges and full_scans counter. pages_sharing represents additional pages sharing shared pages; nominal bytes exclude metadata overhead, not measured RSS savings or guarantee.")
def ksm(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data,extra=("page_size_bytes",));page=integer(data["page_size_bytes"],512,1<<20);need(page&(page-1)==0)
    names=("pages_shared","pages_sharing","pages_unshared","pages_volatile","full_scans")
    def parse(d:dict[str,Any])->dict[str,int]:
        obj(d,names);return {k:integer(d[k]) for k in names}
    x,y=parse(a),parse(b);scans=counter(x["full_scans"],y["full_scans"],ok)
    return {"before":x,"after":y,"nominal_additional_coalesced_page_bytes_before":x["pages_sharing"]*page,
            "nominal_additional_coalesced_page_bytes_after":y["pages_sharing"]*page,
            "nominal_byte_change":(y["pages_sharing"]-x["pages_sharing"])*page if ok else None,
            "full_scan_counter_delta":scans,"inconclusive":not ok or scans is None}
