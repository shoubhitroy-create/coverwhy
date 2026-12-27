"""Batch 5: native Linux kernel/protocol accounting subsets, no live reads."""
from __future__ import annotations
import re
from typing import Any
from .core import counter, ident, integer, interval, keyed, nat, need, obj, ratio, rawtext, register, slots
from .linux_resources import native_kv

@register("interrupt-cpu-concentration", "Did recorded interrupt work concentrate on a listed CPU despite an unchanged aggregate interrupt count?",
          "Linux /proc/interrupts per-CPU counters; IRQ number+descriptor identity must agree. Counts are interrupts, not CPU time or reason. Scalar ERR/MIS rows omitted.")
def irq(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("interrupts",));obj(b,("interrupts",))
    def parse(raw:Any)->tuple[list[str],dict[str,tuple[int,...]],int]:
        lines=[x for x in rawtext(raw).splitlines() if x.strip()];need(bool(lines))
        cpus=lines[0].split();need(0<len(cpus)<=4096 and len(cpus)==len(set(cpus)) and all(re.fullmatch(r"CPU[0-9]+",c) for c in cpus))
        out={};ignored=0
        for line in lines[1:]:
            irq_,sep,rest=line.partition(":");need(sep)
            idx=ident(irq_.strip());p=rest.split()
            if idx in ("ERR","MIS") and len(p)==1:nat(p[0]);ignored+=1;continue
            need(len(p)>=len(cpus))
            counts=tuple(nat(x) for x in p[:len(cpus)])
            desc=" ".join(p[len(cpus):])
            key=ident(idx+" "+desc) if desc else idx
            need(key not in out);out[key]=counts;need(len(out)<=4096)
        return cpus,out,ignored
    ca,x,ia=parse(a["interrupts"]);cb,y,ib=parse(b["interrupts"])
    same=ok and ca==cb;rows=[];unknown=not same
    for slot,k,presence in slots(x,y):
        ds=[counter(v,w,same) for v,w in zip(x[k],y[k])] if presence=="both" and ca==cb else []
        valid=bool(ds) and all(v is not None for v in ds);nums=[v for v in ds if v is not None] if valid else []
        unknown=unknown or not valid
        total=sum(nums)
        maximum=max(nums,default=0)
        tied=[i+1 for i,n in enumerate(nums) if n==maximum] if total else []
        rows.append({"interrupt_slot":slot,"presence":presence,"recorded_delta_count":total if valid else None,
                     "largest_cpu_slots":tied if valid else None,
                     "largest_cpu_slot":tied[0] if len(tied)==1 else None,
                     "largest_cpu_share_percent":ratio(maximum,total,100) if nums and total else None,
                     "cpu_deltas":nums if valid else None})
    return {"cpu_scope_same":ca==cb,"cpu_count_after":len(cb),"interrupts":rows,"scalar_rows_ignored_before":ia,"scalar_rows_ignored_after":ib,
            "inconclusive":unknown or not rows}

def paired_counters(raw:Any,prefix:str,fields:tuple[str,...],optional:tuple[str,...]=())->dict[str,int]:
    records=[]
    for line in rawtext(raw).splitlines():
        name,sep,rest=line.partition(":")
        if name==prefix and sep:records.append(rest.split())
    need(len(records)==2 and len(records[0])==len(records[1]) and len(records[0])==len(set(records[0])),"Invalid named counter header/value pair.")
    d={k:nat(v) for k,v in zip(*records) if k in fields+optional}
    need(set(fields)<=d.keys(),"Required protocol counters absent.")
    return d

@register("tcp-retransmission-observations", "Did the saved TCP stack accumulate retransmitted segments, receive errors or output resets in a comparable interval?",
          "/proc/net/snmp TCP counter subset. RetransSegs relative to recorded outbound segments is descriptive, not packet-loss probability, flow attribution or network root cause.")
def tcp(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data);obj(a,("snmp",));obj(b,("snmp",))
    names=("OutSegs","RetransSegs","InSegs","InErrs","OutRsts")
    x=paired_counters(a["snmp"],"Tcp",names);y=paired_counters(b["snmp"],"Tcp",names)
    d={k:counter(x[k],y[k],ok) for k in names}
    return {"elapsed_ms":ms,"counter_deltas":d,"retransmitted_per_recorded_out_segment_percent":ratio(d["RetransSegs"],d["OutSegs"],100),
            "retransmitted_segments_per_second":ratio(d["RetransSegs"],ms,1000),
            "inconclusive":any(v is None for v in d.values())}

@register("tcp-listen-queue-events", "Did the kernel's saved TCP listener counters record overflows or drops during connection admission?",
          "/proc/net/netstat TcpExt ListenOverflows/ListenDrops may overlap and are not summed as failed clients. Aggregate counters cannot name a listener or prove application backlog cause.")
def listen(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data);obj(a,("netstat",));obj(b,("netstat",))
    names=("ListenOverflows","ListenDrops");optional=("TCPReqQFullDoCookies","TCPReqQFullDrop")
    x=paired_counters(a["netstat"],"TcpExt",names,optional);y=paired_counters(b["netstat"],"TcpExt",names,optional)
    d={k:counter(x[k],y[k],ok) if k in x and k in y else None for k in names+optional}
    return {"elapsed_ms":ms,"counter_deltas":d,"listen_overflow_per_second":ratio(d["ListenOverflows"],ms,1000),
            "listen_drops_per_second":ratio(d["ListenDrops"],ms,1000),
            "inconclusive":any(d[k] is None for k in names) or x.keys()!=y.keys()}

@register("tcp-socket-state-accounting", "Did saved TCP socket allocation, orphan and TIME_WAIT gauges drift, separately from socket memory pages?",
          "/proc/net/sockstat TCP fields are gauges with kernel-specific accounting; alloc/inuse/orphan/tw are not disjoint and must not be summed as total sockets. No connection attribution or exhaustion verdict.")
def sockets(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data,extra=("page_size_bytes",));page=integer(data["page_size_bytes"],512,1<<20);need(page&(page-1)==0)
    obj(a,("sockstat",));obj(b,("sockstat",))
    fields=("inuse","orphan","tw","alloc","mem")
    def parse(raw:Any)->dict[str,int]:
        lines=[l.partition(":")[2].split() for l in rawtext(raw).splitlines() if l.startswith("TCP:")]
        need(len(lines)==1 and len(lines[0])%2==0)
        p=lines[0];keys=p[::2];need(len(set(keys))==len(keys))
        d={k:nat(v) for k,v in zip(keys,p[1::2]) if k in fields};need(set(fields)==d.keys());return d
    x,y=parse(a["sockstat"]),parse(b["sockstat"])
    return {"before":x,"after":y,"observed_gauge_changes":{k:y[k]-x[k] for k in fields} if ok else None,
            "socket_memory_before_bytes":x["mem"]*page,"socket_memory_after_bytes":y["mem"]*page,"inconclusive":not ok}

@register("kernel-slab-object-capacity", "Which saved kernel slab caches have allocated object capacity materially different from active object count?",
          "/proc/slabinfo v2.1 fields and explicit page size. Object payload bytes and slab backing pages are different; inactive slots are not proven reclaimable memory or leak.")
def slab(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data,extra=("page_size_bytes",));page=integer(data["page_size_bytes"],512,1<<20);need(page&(page-1)==0)
    obj(a,("slabinfo",));obj(b,("slabinfo",))
    def parse(raw:Any)->dict[str,dict[str,int]]:
        lines=rawtext(raw).splitlines();need(bool(lines) and lines[0]=="slabinfo - version: 2.1")
        d={}
        for line in lines[1:]:
            if not line or line.startswith("#"):continue
            parts=line.split();need(len(parts)==16 and parts[6:8]==[":","tunables"] and parts[11:13]==[":","slabdata"],"Unsupported slabinfo record.")
            k=ident(parts[0]);need(k not in d)
            active,num,size,per,pages=(nat(x) for x in parts[1:6]);active_slabs,slabs=(nat(x) for x in parts[13:15])
            need(active<=num and active_slabs<=slabs and size>0 and per>0 and pages>0)
            d[k]={"active_objects":active,"object_slots":num,"object_size_bytes":size,"objects_per_slab":per,
                  "slab_backing_bytes":slabs*pages*page,"active_payload_bytes":active*size,"object_slot_payload_bytes":num*size}
            need(len(d)<=4096)
        return d
    x,y=parse(a["slabinfo"]),parse(b["slabinfo"]);rows=[];unknown=False
    for slot,k,presence in slots(x,y):
        v,z=x.get(k),y.get(k);comp=ok and v is not None and z is not None and (v["object_size_bytes"],v["objects_per_slab"])==(z["object_size_bytes"],z["objects_per_slab"])
        bad=any(m and m["object_slot_payload_bytes"]>m["slab_backing_bytes"] for m in (v,z))
        unknown=unknown or not comp or bad
        rows.append({"cache_slot":slot,"presence":presence,"before":v,"after":z,
                     "backing_byte_change":z["slab_backing_bytes"]-v["slab_backing_bytes"] if comp and not bad and v and z else None,
                     "active_object_change":z["active_objects"]-v["active_objects"] if comp and not bad and v and z else None,
                     "after_inactive_object_slots":z["object_slots"]-z["active_objects"] if z else None,"inconsistent_backing_accounting":bad})
    return {"slab_caches":rows,"inconclusive":unknown or not rows}

@register("buddy-high-order-availability", "Do saved free-page block counts contain enough blocks at or above a caller-selected allocation order despite high total free pages?",
          "Linux /proc/buddyinfo free blocks by order, explicit page size. A listed higher-order block may be split; zone policies, reclaim and actual allocation success remain unknown.")
def buddy(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data,extra=("page_size_bytes","requested_order"));page=integer(data["page_size_bytes"],512,1<<20);need(page&(page-1)==0)
    order=integer(data["requested_order"],0,31);obj(a,("buddyinfo",));obj(b,("buddyinfo",))
    def parse(raw:Any)->dict[str,list[int]]:
        d={}
        for line in rawtext(raw).splitlines():
            if not line.strip():continue
            m=re.fullmatch(r"Node\s+([0-9]+),\s+zone\s+(\S+)\s+(.+)",line);need(m is not None)
            assert m is not None
            k=f"{nat(m[1])}:{ident(m[2])}";need(k not in d)
            v=[nat(x) for x in m[3].split()];need(1<=len(v)<=32)
            d[k]=v;need(len(d)<=4096)
        return d
    x,y=parse(a["buddyinfo"]),parse(b["buddyinfo"])
    def view(v:list[int])->dict[str,Any]:
        free=sum(n<<i for i,n in enumerate(v));high=sum(n<<i for i,n in enumerate(v) if i>=order)
        return {"free_bytes":free*page,"free_bytes_in_high_order_blocks":high*page if order<len(v) else None,
                "reported_blocks_at_or_above_order":sum(v[order:]) if order<len(v) else None,
                "high_order_fraction_percent":ratio(high,free,100) if order<len(v) else None}
    rows=[];unknown=False
    for slot,k,presence in slots(x,y):
        before=view(x[k]) if k in x else None;after=view(y[k]) if k in y else None
        comp=ok and k in x and k in y and len(x[k])==len(y[k]) and order<len(x[k])
        unknown=unknown or not comp
        rows.append({"zone_slot":slot,"presence":presence,"before":before,"after":after,
                     "high_order_free_byte_change":after["free_bytes_in_high_order_blocks"]-before["free_bytes_in_high_order_blocks"] if comp and before and after else None})
    return {"requested_order":order,"allocation_size_bytes":page<<order,"zones":rows,"inconclusive":unknown or not rows}

@register("numa-allocation-locality", "Did saved per-node NUMA counters shift toward allocation on a node other than the requesting CPU's node?",
          "Explicit node numastat counters local_node/other_node and hit/miss/foreign separate; these families may overlap. They measure allocation events/pages, not remote access latency or CPU topology.")
def numa(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("nodes",));obj(b,("nodes",))
    names=("numa_hit","numa_miss","numa_foreign","interleave_hit","local_node","other_node")
    def parse(raw:Any)->tuple[str,Any]:
        d=obj(raw,("id","numastat"));return ident(d["id"]),native_kv(d["numastat"],names)
    x,y=keyed(a["nodes"],parse,4096),keyed(b["nodes"],parse,4096);rows=[];unknown=False
    for slot,k,presence in slots(x,y):
        ds={n:counter(x[k][n],y[k][n],ok) for n in names} if presence=="both" else {}
        l,o=ds.get("local_node"),ds.get("other_node")
        unknown=unknown or presence!="both" or any(v is None for v in ds.values())
        rows.append({"node_slot":slot,"presence":presence,"counter_deltas":ds,
                     "other_node_share_percent":ratio(o,l+o,100) if o is not None and l is not None else None})
    return {"nodes":rows,"inconclusive":unknown or not rows}

@register("cgroup-io-limit-observations", "Did recorded cgroup device I/O rates exceed their explicitly saved, unchanged finite io.max limits over the selected window?",
          "Cgroup v2 io.stat counters and fully supplied io.max records. Rates may exceed configured limits in short windows or with changing/leaky scope; this is not enforcement or throttling proof.")
def cg_io(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data);obj(a,("io_stat","io_max"));obj(b,("io_stat","io_max"))
    fields=("rbytes","wbytes","rios","wios");lim=("rbps","wbps","riops","wiops")
    def parse(raw:Any,keys:tuple[str,...],limits:bool)->dict[str,dict[str,Any]]:
        d={}
        for line in rawtext(raw).splitlines():
            if not line.strip():continue
            p=line.split();need(re.fullmatch(r"[0-9]{1,10}:[0-9]{1,10}",p[0]) is not None)
            ident_=p[0];need(ident_ not in d)
            vals={};seen=set()
            for s in p[1:]:
                k,sep,v=s.partition("=");need(sep and k not in seen);seen.add(k)
                if k in keys:vals[k]=None if limits and v=="max" else nat(v)
            need(set(vals)==set(keys));d[ident_]=vals;need(len(d)<=4096)
        return d
    x,y=parse(a["io_stat"],fields,False),parse(b["io_stat"],fields,False)
    lx,ly=parse(a["io_max"],lim,True),parse(b["io_max"],lim,True)
    rows=[];unknown=False
    for slot,k,presence in slots(x,y):
        comparable=ok and presence=="both" and k in lx and k in ly and lx[k]==ly[k]
        ds={field:counter(x[k][field],y[k][field],ok) for field in fields} if presence=="both" else {}
        limits_now=ly.get(k,{})
        unknown=unknown or not comparable or any(v is None for v in ds.values())
        exceed={}
        for field,key in zip(fields,lim):
            delta=ds.get(field);limit_=limits_now.get(key)
            exceed[key]=delta*1000>limit_*ms if comparable and delta is not None and limit_ is not None else None
        rows.append({"device_slot":slot,"presence":presence,"recorded_deltas":ds,"finite_limits_after":limits_now,
                     "observed_rate_above_finite_limit":exceed})
    return {"elapsed_ms":ms,"devices":rows,"limits_only_devices":len((lx.keys()|ly.keys())-(x.keys()|y.keys())),
            "inconclusive":unknown or not rows}

@register("process-self-child-cpu", "Did saved same-process CPU ticks accumulate in the process itself or its waited-for children?",
          "Linux /proc/PID/stat fields and explicit clock ticks per second. CPU times can exceed wall interval on multicore and waited children accumulate on wait; never infer active concurrency or PID stability from ID alone.")
def process_cpu(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data,extra=("ticks_per_second",));hz=integer(data["ticks_per_second"],1,1000000);obj(a,("stat",));obj(b,("stat",))
    def parse(raw:Any)->tuple[int,int,list[int]]:
        s=rawtext(raw).strip();i=s.find("(");j=s.rfind(")")
        need(0<i<j<len(s)-1)
        pid=nat(s[:i].strip());p=s[j+1:].split()
        need(len(p)>=20 and len(p[0])==1)
        start=nat(p[19]);v=[nat(p[k]) for k in (11,12,13,14)]
        return pid,start,v
    ia,sa,x=parse(a["stat"]);ib,sb,y=parse(b["stat"]);same=ok and (ia,sa)==(ib,sb)
    d=[counter(v,n,same) for v,n in zip(x,y)]
    ss=sum(t for t in d[:2] if t is not None) if all(t is not None for t in d[:2]) else None
    cs=sum(t for t in d[2:] if t is not None) if all(t is not None for t in d[2:]) else None
    return {"same_recorded_process_start":(ia,sa)==(ib,sb),"self_cpu_milliseconds":ratio(ss,hz,1000),
            "waited_children_cpu_milliseconds":ratio(cs,hz,1000),"self_average_cpu_cores":ratio(ss*1000,ms*hz) if ss is not None else None,
            "self_user_ticks":d[0],"self_system_ticks":d[1],"waited_child_user_ticks":d[2],"waited_child_system_ticks":d[3],
            "inconclusive":any(v is None for v in d)}

@register("process-logical-storage-io", "Did an explicit process's logical read/write traffic differ from recorded backing-storage byte accounting?",
          "Linux /proc/PID/io fields: rchar/wchar are logical syscall bytes, read_bytes/write_bytes are storage accounting; cancelled_write_bytes may reflect removed dirty data. Ratios are not cache-hit rates or durable bytes.")
def process_io(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data);obj(a,("io",));obj(b,("io",));names=("rchar","wchar","syscr","syscw","read_bytes","write_bytes","cancelled_write_bytes")
    def parse(raw:Any)->dict[str,int]:
        d={}
        for line in rawtext(raw).splitlines():
            if not line.strip():continue
            k,sep,v=line.partition(":");need(sep and k not in d and k in names)
            d[k]=nat(v.strip())
        need(set(d)==set(names));return d
    x,y=parse(a["io"]),parse(b["io"]);d={n:counter(x[n],y[n],ok) for n in names}
    return {"elapsed_ms":ms,"counter_deltas":d,"storage_read_to_logical_read_percent":ratio(d["read_bytes"],d["rchar"],100),
            "storage_write_to_logical_write_percent":ratio(d["write_bytes"],d["wchar"],100),
            "logical_read_bytes_per_syscall":ratio(d["rchar"],d["syscr"]),
            "logical_write_bytes_per_syscall":ratio(d["wchar"],d["syscw"]),"inconclusive":any(v is None for v in d.values())}
