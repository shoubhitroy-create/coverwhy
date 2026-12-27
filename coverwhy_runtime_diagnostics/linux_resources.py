"""Batch 1: distinct Linux saved operating-system/cgroup accounting tasks."""
from __future__ import annotations
import re
from typing import Any, Optional
from .core import (counter, ident, integer, interval, keyed, nat, need, obj, ratio, rawtext,
                   register, slots)

def native_kv(raw: Any, wanted: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, int]:
    d: dict[str, int] = {}
    seen: set[str] = set()
    for line in rawtext(raw).splitlines():
        if not line.strip(): continue
        parts = line.split()
        need(len(parts) == 2 and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", parts[0]) is not None,
             "Invalid saved key/value counter line.")
        k, val = parts
        need(k not in seen, "Duplicate saved counter.")
        seen.add(k)
        n = nat(val)
        if k in wanted + optional: d[k] = n
    need(set(wanted) <= d.keys(), "Required saved counters are absent.")
    return d

def limit(value: Any) -> Optional[int]:
    return None if value == "max" else integer(value)

def deltas(old: dict[str, int], new: dict[str, int], names: tuple[str, ...], comparable: bool) -> dict[str, Optional[int]]:
    return {name: counter(old[name], new[name], comparable) for name in names}

@register("cgroup-cpu-throttling", "Did a cgroup spend more recorded periods CPU-throttled than expected?",
          "cpu.stat counters are elapsed-window observations, throttled_usec can aggregate concurrent throttles; never a percent of wall time. Quota is entitlement, not actual available CPU.")
def cpu_throttle(data: dict[str, Any], ok: bool) -> dict[str, Any]:
    old, new, ms = interval(data)
    names = ("usage_usec", "nr_periods", "nr_throttled", "throttled_usec")
    def parse(x: dict[str, Any]) -> tuple[dict[str,int], Optional[int], int]:
        obj(x, ("cpu_stat", "cpu_max"))
        parts = rawtext(x["cpu_max"]).split()
        need(len(parts) == 2, "Use saved cgroup v2 cpu.max quota/period.")
        return native_kv(x["cpu_stat"], names), None if parts[0] == "max" else integer(nat(parts[0]), 1), integer(nat(parts[1]), 1)
    a, aq, ap = parse(old); b, bq, bp = parse(new)
    same = ok and (aq, ap) == (bq, bp)
    d = deltas(a, b, names, same)
    periods, throttled = d["nr_periods"], d["nr_throttled"]
    valid = periods is not None and throttled is not None and throttled <= periods
    unknown = not valid or any(v is None for v in d.values())
    return {"quota_before_usec": aq, "quota_after_usec": bq, "period_before_usec": ap, "period_after_usec": bp,
            "quota_changed": (aq,ap)!=(bq,bp), "elapsed_ms": ms,
            "observed_deltas": d, "throttled_period_percent": ratio(throttled,periods,100) if valid else None,
            "average_cpu_cores_used": ratio(d["usage_usec"], ms*1000) if d["usage_usec"] is not None else None,
            "quota_cpu_cores": ratio(bq,bp) if bq is not None else None,
            "throttle_events_observed": throttled is not None and throttled > 0 if same else None,
            "inconclusive": unknown}

@register("cgroup-memory-events", "Did cgroup memory pressure escalate to limit/OOM events despite a similar current gauge?",
          "memory.events counts events (not process/task identity); memory.current is a point-in-time gauge; one recorded OOM kill does not establish application root cause.")
def mem_events(data: dict[str, Any], ok: bool) -> dict[str, Any]:
    old,new,ms=interval(data)
    names=("low","high","max","oom","oom_kill")
    def parse(x: dict[str,Any])->tuple[dict[str,int],int,Optional[int],Optional[int]]:
        obj(x,("memory_events","current_bytes","max_bytes","high_bytes"))
        return native_kv(x["memory_events"],names),integer(x["current_bytes"]),limit(x["max_bytes"]),limit(x["high_bytes"])
    a,ac,am,ah=parse(old); b,bc,bm,bh=parse(new)
    d=deltas(a,b,names,ok)
    return {"current_bytes_before":ac,"current_bytes_after":bc,"max_bytes_before":am,"max_bytes_after":bm,
            "high_bytes_before":ah,"high_bytes_after":bh,"limits_changed":(am,ah)!=(bm,bh),
            "headroom_to_max_after_bytes": max(0,bm-bc) if bm is not None else None,
            "recorded_above_max_after":bc>bm if bm is not None else None,
            "event_deltas":d,"oom_kills_observed": d["oom_kill"] is not None and d["oom_kill"]>0 if ok else None,
            "elapsed_ms":ms,"inconclusive":any(v is None for v in d.values())}

@register("linux-pressure-stall", "Which CPU, memory or I/O resource recorded time with tasks stalled?",
          "Linux PSI total is cumulative microseconds of 'some' or 'full' pressure. They overlap; neither totals nor resource families may be summed as exclusive wall time. avg10/60/300 rolling averages are not comparable intervals.")
def pressure(data: dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data)
    def parse(x:dict[str,Any])->dict[str,int]:
        obj(x,("cpu","memory","io"))
        vals={}
        for resource in ("cpu","memory","io"):
            seen=set()
            for line in rawtext(x[resource]).splitlines():
                if not line.strip():continue
                parts=line.split()
                need(len(parts)==5 and parts[0] in ("some","full") and parts[0] not in seen)
                seen.add(parts[0])
                fields={}
                for field in parts[1:]:
                    k,sep,v=field.partition("=");need(sep and k not in fields)
                    fields[k]=v
                need(set(fields)=={"avg10","avg60","avg300","total"})
                for v in (fields["avg10"],fields["avg60"],fields["avg300"]):
                    need(re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,6})?",v) is not None)
                    from decimal import Decimal
                    need(Decimal(v)<=100)
                vals[resource+"_"+parts[0]]=nat(fields["total"])
            need("some" in seen)
        return vals
    x,y=parse(a),parse(b)
    rows: list[dict[str,Any]]=[]
    unknown=False
    for k in sorted(x.keys()|y.keys()):
        delta=counter(x[k],y[k],ok) if k in x and k in y else None
        valid=delta is not None and delta<=ms*1000
        unknown=unknown or not valid
        rows.append({"resource_pressure":k,"recorded_stall_usec":delta,"stall_percent":ratio(delta,ms*1000,100) if valid else None})
    # full is a subset of some in a common elapsed scope.
    for resource in ("cpu","memory","io"):
        r={row["resource_pressure"]:row["recorded_stall_usec"] for row in rows}
        s,f=r.get(resource+"_some"),r.get(resource+"_full")
        if s is not None and f is not None and f>s:
            unknown=True
            for row in rows:
                if row["resource_pressure"].startswith(resource+"_"): row["stall_percent"]=None
    return {"elapsed_ms":ms,"pressure":rows,"inconclusive":unknown}

def disk_rows(raw:Any)->dict[str,tuple[int,...]]:
    d={}
    for line in rawtext(raw).splitlines():
        if not line.strip():continue
        p=line.split()
        need(len(p) in (14,18,20),"Unsupported Linux diskstats layout.")
        key=f"{nat(p[0])}:{nat(p[1])}:"+ident(p[2]);need(key not in d)
        v=tuple(nat(k) for k in p[3:]);d[key]=v
        need(len(d)<=4096)
    need(bool(d))
    return d

@register("linux-disk-activity", "Is the observed disk activity dominated by I/O wait, transfer volume or increased operation counts?",
          "Linux diskstats reports completed requests, 512-byte sectors and accumulated ticks. Mean read/write tick per operation is not a latency distribution; I/O ticks and weighted time are not exclusive wall time. Device aliases are exact major/minor/name.")
def disk_activity(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data);obj(a,("diskstats",));obj(b,("diskstats",))
    x,y=disk_rows(a["diskstats"]),disk_rows(b["diskstats"])
    rows=[];unknown=False
    for slot,k,state in slots(x,y):
        row:dict[str,Any]={"device_slot":slot,"presence":state}
        if state=="both":
            first,last=x[k],y[k]
            # Linux fields 1..11: reads, merges, sectors, ms, writes,...,
            # in-flight (gauge), I/O ms, weighted I/O ms.
            d={i:counter(first[i],last[i],ok) for i in (0,2,3,4,6,7,9,10)}
            if any(v is None for v in d.values()): unknown=True
            row.update({"read_ops":d[0],"write_ops":d[4],"read_bytes":d[2]*512 if d[2] is not None else None,
                        "write_bytes":d[6]*512 if d[6] is not None else None,
                        "mean_read_ms_per_completed":ratio(d[3],d[0]) if d[3] is not None and d[0] is not None else None,
                        "mean_write_ms_per_completed":ratio(d[7],d[4]) if d[7] is not None and d[4] is not None else None,
                        "recorded_io_busy_ms":d[9],"weighted_io_ms":d[10],"in_flight_after":last[8],
                        "io_busy_percent":ratio(d[9],ms,100) if d[9] is not None and d[9]<=ms else None})
            if d[9] is not None and d[9]>ms:unknown=True
        else:unknown=True
        rows.append(row)
    return {"elapsed_ms":ms,"devices":rows,"inconclusive":unknown}

def net_rows(raw:Any)->dict[str,tuple[int,...]]:
    d={}
    lines=rawtext(raw).splitlines()
    for line in lines:
        if "|" in line or not line.strip():
            need("|" not in line or line.lstrip().startswith(("Inter-","face")), "Unexpected network statistics header.")
            continue
        name,sep,rest=line.partition(":");need(sep)
        name=ident(name.strip());need(name not in d)
        values=tuple(nat(v) for v in rest.split());need(len(values)==16)
        d[name]=values;need(len(d)<=4096)
    need(bool(d))
    return d

@register("linux-network-interface-errors", "Which recorded interfaces accumulated dropped or errored receives/transmits, and did packet accounting change?",
          "Linux /proc/net/dev counters are interface observations, including possible local drops. Drops/errors can overlap and are not proven packet-loss rates; no destination, request or cause is inferred.")
def net_errors(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data);obj(a,("net_dev",));obj(b,("net_dev",))
    x,y=net_rows(a["net_dev"]),net_rows(b["net_dev"]);rows=[];unknown=False
    keys={"receive_bytes":0,"receive_packets":1,"receive_errors":2,"receive_drops":3,
          "transmit_bytes":8,"transmit_packets":9,"transmit_errors":10,"transmit_drops":11}
    for n,k,state in slots(x,y):
        d={name:counter(x[k][i],y[k][i],ok) for name,i in keys.items()} if state=="both" else {}
        unknown=unknown or state!="both" or any(v is None for v in d.values())
        rows.append({"interface_slot":n,"presence":state,"deltas":d,
                     "receive_drop_to_observed_packet_percent": ratio(d["receive_drops"],d["receive_packets"],100) if d.get("receive_drops") is not None and d.get("receive_packets") is not None else None,
                     "transmit_drop_to_observed_packet_percent": ratio(d["transmit_drops"],d["transmit_packets"],100) if d.get("transmit_drops") is not None and d.get("transmit_packets") is not None else None})
    return {"elapsed_ms":ms,"interfaces":rows,"inconclusive":unknown}

@register("process-fd-pressure", "Is a saved process file-descriptor count near its own recorded open-file soft limit, not the system limit?",
          "Open descriptors must be explicitly counted; /proc/PID/status FDSize is allocated slots and not accepted as open count. Point snapshots do not measure churn or descriptor leak.")
def fd_pressure(data:dict[str,Any],ok:bool)->dict[str,Any]:
    old,new,_=interval(data)
    def parse(d:dict[str,Any])->tuple[Optional[int],Optional[int],Optional[int]]:
        obj(d,("open_fd_count","soft_limit","hard_limit"))
        seen=None if d["open_fd_count"] is None else integer(d["open_fd_count"])
        soft=None if d["soft_limit"] in (None,"unlimited") else integer(d["soft_limit"])
        hard=None if d["hard_limit"] in (None,"unlimited") else integer(d["hard_limit"])
        need(soft is None or hard is None or soft<=hard,"Soft open-file limit exceeds hard limit.")
        return seen,soft,hard
    a,asf,ah=parse(old);b,bsf,bh=parse(new)
    return {"open_before":a,"open_after":b,"soft_before":asf,"soft_after":bsf,"hard_before":ah,"hard_after":bh,
            "soft_limit_state_before":"unlimited" if old["soft_limit"]=="unlimited" else "unavailable" if asf is None else "finite",
            "soft_limit_state_after":"unlimited" if new["soft_limit"]=="unlimited" else "unavailable" if bsf is None else "finite",
            "observed_open_change":b-a if ok and a is not None and b is not None else None,
            "after_headroom_to_soft":max(0,bsf-b) if bsf is not None and b is not None else None,
            "after_above_soft":b>bsf if bsf is not None and b is not None else None,
            "after_soft_utilization_percent":ratio(b,bsf,100) if bsf is not None and b is not None else None,
            "inconclusive":a is None or b is None or bsf is None}

def meminfo(raw:Any)->dict[str,int]:
    wanted=("MemTotal","MemAvailable","SwapTotal","SwapFree")
    out={};seen=set()
    for line in rawtext(raw).splitlines():
        if not line.strip():continue
        key,sep,rest=line.partition(":");need(sep and key not in seen);seen.add(key)
        parts=rest.split()
        if key in wanted:
            need(len(parts)==2 and parts[1]=="kB")
            out[key]=nat(parts[0])*1024
    need(set(wanted)<=out.keys())
    need(out["MemAvailable"]<=out["MemTotal"] and out["SwapFree"]<=out["SwapTotal"])
    return out

@register("linux-memory-headroom", "Did kernel-estimated available memory and swap occupancy move even if cached memory looked large?",
          "MemAvailable is the Linux kernel estimate, not guaranteed allocatable bytes. Swap occupancy is not swap traffic, and host memory differs from cgroup limits.")
def mem_headroom(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("meminfo",));obj(b,("meminfo",));x,y=meminfo(a["meminfo"]),meminfo(b["meminfo"])
    def view(m:dict[str,int])->dict[str,Any]:
        return {"total_bytes":m["MemTotal"],"available_bytes":m["MemAvailable"],
                "available_percent":ratio(m["MemAvailable"],m["MemTotal"],100),
                "swap_total_bytes":m["SwapTotal"],"swap_used_bytes":m["SwapTotal"]-m["SwapFree"],
                "swap_used_percent":ratio(m["SwapTotal"]-m["SwapFree"],m["SwapTotal"],100)}
    comparable=ok and x["MemTotal"]==y["MemTotal"] and x["SwapTotal"]==y["SwapTotal"]
    return {"before":view(x),"after":view(y),"capacity_changed":not (x["MemTotal"]==y["MemTotal"] and x["SwapTotal"]==y["SwapTotal"]),
            "available_byte_change":y["MemAvailable"]-x["MemAvailable"] if comparable else None,
            "swap_used_byte_change":(y["SwapTotal"]-y["SwapFree"])-(x["SwapTotal"]-x["SwapFree"]) if comparable else None,
            "inconclusive":not comparable}

@register("linux-vm-reclaim-paging", "Did the kernel record swap-in/out, major faults or page reclaim work in the selected interval?",
          "vmstat counters are kernel events/pages; major faults need not be swap. Scan/steal counters cover selected kswapd/direct reclaim only; page size must be explicitly supplied, no storage latency inferred.")
def vm_paging(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data,extra=("page_size_bytes",))
    page=integer(data["page_size_bytes"],512,1<<20);need(page & (page-1)==0)
    obj(a,("vmstat",));obj(b,("vmstat",))
    names=("pswpin","pswpout","pgmajfault","pgscan_kswapd","pgscan_direct","pgsteal_kswapd","pgsteal_direct")
    x=native_kv(a["vmstat"],names);y=native_kv(b["vmstat"],names)
    d=deltas(x,y,names,ok)
    sc1,sc2=d["pgscan_kswapd"],d["pgscan_direct"]
    st1,st2=d["pgsteal_kswapd"],d["pgsteal_direct"]
    scanning=sc1+sc2 if sc1 is not None and sc2 is not None else None
    stealing=st1+st2 if st1 is not None and st2 is not None else None
    return {"elapsed_ms":ms,"page_size_bytes":page,"event_deltas":d,
            "swap_in_observed_bytes":d["pswpin"]*page if d["pswpin"] is not None else None,
            "swap_out_observed_bytes":d["pswpout"]*page if d["pswpout"] is not None else None,
            "reclaim_scan_pages":scanning,"reclaim_steal_pages":stealing,
            "steal_to_scan_percent":ratio(stealing,scanning,100) if scanning is not None and stealing is not None and stealing<=scanning else None,
            "inconclusive":any(v is None for v in d.values()) or scanning is not None and stealing is not None and stealing>scanning}

def cpu_ticks(raw:Any)->dict[str,tuple[int,...]]:
    out={}
    for line in rawtext(raw).splitlines():
        parts=line.split()
        if not parts or not re.fullmatch(r"cpu[0-9]*",parts[0]):continue
        key=parts[0];need(key not in out)
        need(len(parts)==11,"Expected 10 Linux /proc/stat CPU tick fields.")
        out[key]=tuple(nat(v) for v in parts[1:])
        need(len(out)<=4097)
    need("cpu" in out)
    return out

@register("linux-cpu-tick-mix", "Did recorded execution mix shift to system, iowait or stolen CPU, or differ across listed cores?",
          "Guest and guest_nice are already included in user/nice; never add them to total. iowait may decrease or be unreliable on multicore Linux. Tick shares are not workload latency or CPU entitlement.")
def tick_mix(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("proc_stat",));obj(b,("proc_stat",));x,y=cpu_ticks(a["proc_stat"]),cpu_ticks(b["proc_stat"])
    rows=[];unknown=False
    for n,k,state in slots(x,y):
        row:dict[str,Any]={"cpu_slot":n,"aggregate":k=="cpu","presence":state}
        if state=="both":
            ds=[counter(i,j,ok) for i,j in zip(x[k],y[k])]
            good=all(v is not None for v in ds)
            if good:
                ticks=[v for v in ds if v is not None]
                user,nice,system,idle,iowait,irq,soft,steal,guest,gn=ticks
                good=guest<=user and gn<=nice
                denom=sum(ticks[:8])
                if good and denom:
                    row.update({"total_ticks":denom,"user_non_guest_percent":ratio(user+nice-guest-gn,denom,100),
                                "guest_percent":ratio(guest+gn,denom,100),"system_irq_percent":ratio(system+irq+soft,denom,100),
                                "idle_percent":ratio(idle,denom,100),"iowait_percent":ratio(iowait,denom,100),
                                "steal_percent":ratio(steal,denom,100)})
                else:good=False
            if not good:row["tick_mix"]="unavailable";unknown=True
        else:unknown=True
        rows.append(row)
    return {"cpus":rows,"listed_cpu_scope_changed":x.keys()!=y.keys(),"inconclusive":unknown}

@register("filesystem-block-inode-pressure", "Is a saved filesystem running out of inodes before usable blocks, or vice versa?",
          "Explicit statvfs-like values distinguish free and caller-available blocks/inodes; reserved space is not used space. A snapshot is not a quota guarantee, and no filesystem scan is performed.")
def fs_pressure(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("filesystems",));obj(b,("filesystems",))
    def parse(row:Any)->tuple[str,dict[str,int]]:
        d=obj(row,("id","fragment_size","blocks","blocks_free","blocks_available","inodes","inodes_free","inodes_available"))
        vals={k:integer(v,1 if k=="fragment_size" else 0) for k,v in d.items() if k!="id"}
        need(vals["blocks_available"]<=vals["blocks_free"]<=vals["blocks"] and
             vals["inodes_available"]<=vals["inodes_free"]<=vals["inodes"],"Impossible filesystem accounting.")
        return ident(d["id"]),vals
    x,y=keyed(a["filesystems"],parse,4096),keyed(b["filesystems"],parse,4096)
    def view(m:dict[str,int])->dict[str,Any]:
        f=m["fragment_size"];used=m["blocks"]-m["blocks_free"];iu=m["inodes"]-m["inodes_free"]
        ba=m["blocks_available"];ia=m["inodes_available"]
        block_usable=used+ba;inode_usable=iu+ia
        return {"used_bytes":used*f,"caller_available_bytes":ba*f,"free_not_available_bytes":(m["blocks_free"]-ba)*f,
                "caller_usable_block_percent":ratio(used,block_usable,100),
                "used_inodes":iu,"caller_available_inodes":ia,"caller_usable_inode_percent":ratio(iu,inode_usable,100)}
    rows=[];unknown=False
    for slot,name,state in slots(x,y):
        row={"filesystem_slot":slot,"presence":state,"before":view(x[name]) if name in x else None,
             "after":view(y[name]) if name in y else None}
        comp=ok and state=="both" and all(x[name][k]==y[name][k] for k in ("fragment_size","blocks","inodes"))
        unknown=unknown or not comp or state=="both" and (not x[name]["blocks"] or not y[name]["blocks"] or not x[name]["inodes"] or not y[name]["inodes"])
        row["available_byte_change"]=(y[name]["blocks_available"]-x[name]["blocks_available"])*x[name]["fragment_size"] if comp else None
        row["available_inode_change"]=y[name]["inodes_available"]-x[name]["inodes_available"] if comp else None
        rows.append(row)
    return {"filesystems":rows,"inconclusive":unknown or not rows}
