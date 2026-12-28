"""Batch 9: saved transport and network stack observations, no active probing."""
from __future__ import annotations
from collections import Counter, defaultdict
import re
from typing import Any
from .core import arr, choice, counter, ident, integer, interval, keyed, need, obj, ratio, rawtext, register, slots
from .event_math import stats
from .kernel_detail import paired_counters

@register("tcp-flow-congestion-gauges", "Which explicitly matched saved TCP flow changed smoothed RTT, RTO, congestion window or cumulative retransmission events?",
          "Caller supplies stable transport-flow identity, not endpoint address guesses. RTT/RTO and congestion window are stack estimates/gauges, not application latency, throughput or causal network diagnosis.")
def flow(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("flows",));obj(b,("flows",))
    names=("srtt_usec","rto_usec","cwnd_segments","retransmitted_segments")
    def parse(raw:Any)->tuple[str,dict[str,int]]:
        d=obj(raw,("id",)+names);return ident(d["id"]),{k:integer(d[k]) for k in names}
    x,y=keyed(a["flows"],parse),keyed(b["flows"],parse);rows=[];unknown=False
    for slot,k,state in slots(x,y):
        d=counter(x[k]["retransmitted_segments"],y[k]["retransmitted_segments"],ok) if state=="both" else None
        unknown=unknown or d is None
        rows.append({"flow_slot":slot,"presence":state,"before":x.get(k),"after":y.get(k),"retransmitted_delta":d,
                     "srtt_change_usec":y[k]["srtt_usec"]-x[k]["srtt_usec"] if ok and state=="both" else None,
                     "cwnd_change_segments":y[k]["cwnd_segments"]-x[k]["cwnd_segments"] if ok and state=="both" else None})
    return {"flows":rows,"inconclusive":unknown or not rows}

@register("listener-accept-queue-headroom", "Which saved listening socket's current accept queue is close to its own recorded configured backlog?",
          "Explicit listener identity and pending completed-connection queue vs configured backlog (not SYN queue, pool capacity or aggregate ListenDrops). Point samples miss transient pressure.")
def listener(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("listeners",));obj(b,("listeners",))
    def parse(raw:Any)->tuple[str,dict[str,Any]]:
        d=obj(raw,("id","pending_accepts","configured_backlog"))
        n,c=integer(d["pending_accepts"]),integer(d["configured_backlog"])
        return ident(d["id"]),{"pending_accepts":n,"configured_backlog":c,"headroom":max(0,c-n),
                              "above_configured_backlog_observed":n>c,"backlog_utilization_percent":ratio(n,c,100)}
    x,y=keyed(a["listeners"],parse),keyed(b["listeners"],parse);rows=[]
    for slot,k,state in slots(x,y):
        rows.append({"listener_slot":slot,"presence":state,"before":x.get(k),"after":y.get(k),
                     "pending_accept_change":y[k]["pending_accepts"]-x[k]["pending_accepts"] if ok and state=="both" else None})
    return {"listeners":rows,"inconclusive":not ok or x.keys()!=y.keys() or not rows}

@register("udp-buffer-error-observations", "Did UDP's saved protocol counters record receive/send buffer errors, no-port datagrams or input errors?",
          "Linux /proc/net/snmp Udp counter subset. Buffer errors may be included in input errors; these fields overlap and are not summed as packet loss. No socket or destination attribution.")
def udp(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data);obj(a,("snmp",));obj(b,("snmp",))
    names=("InDatagrams","OutDatagrams","NoPorts","InErrors","RcvbufErrors","SndbufErrors")
    x=paired_counters(a["snmp"],"Udp",names);y=paired_counters(b["snmp"],"Udp",names);d={k:counter(x[k],y[k],ok) for k in names}
    return {"elapsed_ms":ms,"counter_deltas":d,"receive_buffer_errors_per_second":ratio(d["RcvbufErrors"],ms,1000),
            "send_buffer_errors_per_second":ratio(d["SndbufErrors"],ms,1000),"inconclusive":any(v is None for v in d.values())}

@register("softnet-receive-budget", "Which saved CPU softnet rows accumulated network receive-processing drops or time-squeeze events?",
          "Linux /proc/net/softnet_stat first three hexadecimal counters, explicit same row/CPU correspondence. Time-squeeze is a budget event, not measured stall duration; no interface attribution or wrap inference.")
def softnet(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("softnet_stat",));obj(b,("softnet_stat",))
    def parse(raw:Any)->list[tuple[int,int,int]]:
        rows=[]
        for line in rawtext(raw).splitlines():
            if not line.strip():continue
            p=line.split();need(3<=len(p)<=32 and all(re.fullmatch(r"[0-9a-fA-F]{1,8}",s) for s in p))
            rows.append((int(p[0],16),int(p[1],16),int(p[2],16)));need(len(rows)<=4096)
        return rows
    x,y=parse(a["softnet_stat"]),parse(b["softnet_stat"]);same=ok and len(x)==len(y);out=[];unknown=False
    for i,(before,after) in enumerate(zip(x,y),1):
        p,d,t=(counter(u,v,same) for u,v in zip(before,after))
        out.append({"cpu_row_slot":i,"processed_delta":p,"dropped_delta":d,"time_squeeze_delta":t})
        unknown=unknown or any(v is None for v in (p,d,t))
    return {"cpu_row_count_before":len(x),"cpu_row_count_after":len(y),"rows":out,"inconclusive":not same or unknown or not out}

@register("conntrack-insertion-pressure", "Did saved connection tracking table capacity appear tight while insertion failures or early evictions accumulated?",
          "Explicit same-scope aggregate nf_conntrack table gauges and event counts. Counters may overlap; a failure is recorded state-table evidence, not an attack, dropped connection cause or safe configuration change.")
def conntrack(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);names=("insert_failed","drop","early_drop","search_restart")
    def parse(d:dict[str,Any])->tuple[int,int,dict[str,int]]:
        obj(d,("count","max","events"));c,m=integer(d["count"]),integer(d["max"],1)
        e=obj(d["events"],names);return c,m,{k:integer(e[k]) for k in names}
    ac,am,x=parse(a);bc,bm,y=parse(b);d={k:counter(x[k],y[k],ok) for k in names}
    return {"before_count":ac,"before_max":am,"after_count":bc,"after_max":bm,"after_headroom":max(0,bm-bc),
            "after_occupancy_percent":ratio(bc,bm,100),"above_limit_observed":bc>bm,
            "event_deltas":d,"inconclusive":any(v is None for v in d.values())}

@register("ephemeral-port-observed-occupancy", "How many distinct observed local port numbers fall in the explicitly selected ephemeral range, separating the explicitly reserved port set?",
          "A selected namespace/address/protocol socket snapshot, not a port scan. Ports can be reused across remote tuples and reservation/binding rules; unobserved port numbers are not guaranteed allocatable.")
def ports(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("first_port","last_port","reserved_ports","observed_local_ports"))
    first,last=integer(data["first_port"],1,65535),integer(data["last_port"],1,65535);need(first<=last)
    reserved=[integer(p,1,65535) for p in arr(data["reserved_ports"],65535)];need(len(reserved)==len(set(reserved)))
    observed=[integer(p,1,65535) for p in arr(data["observed_local_ports"],65535)]
    r={p for p in reserved if first<=p<=last};inside={p for p in observed if first<=p<=last}
    occupied=inside-r;total=last-first+1-len(r)
    return {"range_port_count":last-first+1,"reserved_inside_count":len(r),"observed_distinct_inside_count":len(inside),
            "observed_distinct_unreserved_count":len(occupied),"observed_distinct_reserved_count":len(inside&r),
            "observed_binding_records":len(observed),"unreserved_range_port_count":total,
            "observed_unreserved_share_percent":ratio(len(occupied),total,100),
            "unobserved_unreserved_numbers":total-len(occupied) if ok else None,
            "inconclusive":not ok or total==0}

@register("ip-fragment-reassembly-events", "Did saved IP protocol counters record fragmentation creation/failure or datagram reassembly activity/failure?",
          "Linux /proc/net/snmp Ip counters. Fragment pieces, reassembly requests and completed datagrams are different units; no fabricated reassembly percentage or inferred MTU cause.")
def ipfrag(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,ms=interval(data);obj(a,("snmp",));obj(b,("snmp",))
    names=("ReasmReqds","ReasmOKs","ReasmFails","FragOKs","FragFails","FragCreates")
    x=paired_counters(a["snmp"],"Ip",names);y=paired_counters(b["snmp"],"Ip",names);d={k:counter(x[k],y[k],ok) for k in names}
    return {"elapsed_ms":ms,"counter_deltas":d,"created_fragment_pieces_per_second":ratio(d["FragCreates"],ms,1000),
            "recorded_reassembly_failures_per_second":ratio(d["ReasmFails"],ms,1000),"inconclusive":any(v is None for v in d.values())}

@register("link-carrier-transition-events", "Did a saved link accrue carrier up/down transitions or report changed link speed/duplex gauges?",
          "Carrier transition counters and link settings are explicit same-interface observations. Up/down events are not measured outage duration; no inference of cabling, switch or driver fault.")
def carrier(data:dict[str,Any],ok:bool)->dict[str,Any]:
    a,b,_=interval(data);obj(a,("links",));obj(b,("links",))
    def parse(raw:Any)->tuple[str,dict[str,Any]]:
        d=obj(raw,("id","carrier_up_count","carrier_down_count","speed_mbps","duplex"))
        speed=None if d["speed_mbps"] is None else integer(d["speed_mbps"],1)
        return ident(d["id"]),{"carrier_up_count":integer(d["carrier_up_count"]),"carrier_down_count":integer(d["carrier_down_count"]),
                              "speed_mbps":speed,"duplex":choice(d["duplex"],("full","half","unknown"))}
    x,y=keyed(a["links"],parse),keyed(b["links"],parse);rows=[];unknown=False
    for n,k,state in slots(x,y):
        u=counter(x[k]["carrier_up_count"],y[k]["carrier_up_count"],ok) if state=="both" else None
        d=counter(x[k]["carrier_down_count"],y[k]["carrier_down_count"],ok) if state=="both" else None
        unknown=unknown or u is None or d is None
        rows.append({"link_slot":n,"presence":state,"before":x.get(k),"after":y.get(k),"carrier_up_delta":u,"carrier_down_delta":d,
                     "speed_changed":x[k]["speed_mbps"]!=y[k]["speed_mbps"] if ok and state=="both" and x[k]["speed_mbps"] is not None and y[k]["speed_mbps"] is not None else None})
    return {"links":rows,"inconclusive":unknown or not rows}

@register("tls-resumption-observations", "Did saved TLS handshake attempts request session resumption, and which observed successful handshakes actually resumed?",
          "Explicit saved handshake outcomes, protocol category and measured duration; no session ID, key, certificate, hostname or handshake traffic. Duration distributions describe listed samples, not causality or security validity.")
def tls(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("handshakes",));seen=set();g=defaultdict(list);counts:Counter[str]=Counter();unknown=0
    for raw in arr(data["handshakes"]):
        d=obj(raw,("id","protocol","resumption_attempted","resumed","outcome","duration_usec"))
        i=ident(d["id"]);need(i not in seen);seen.add(i);p=choice(d["protocol"],("tls1_2","tls1_3","other","unknown"))
        at,rs=d["resumption_attempted"],d["resumed"]
        need(type(at) is bool and (rs is None or type(rs) is bool))
        outcome=choice(d["outcome"],("success","failure","unknown"));duration=None if d["duration_usec"] is None else integer(d["duration_usec"])
        need(rs is not True or at and outcome=="success")
        counts["attempted"]+=at
        if outcome=="success" and rs is not None:
            counts["resumed_success"]+=rs;counts["full_success"]+=not rs
            counts["known_attempted_success"]+=at
            if duration is not None:g[(p,"resumed" if rs else "full")].append(duration)
        elif outcome=="failure":counts["recorded_failures"]+=1
        else:unknown+=1
    return {"listed_handshakes":len(seen),"counts":dict(sorted(counts.items())),"unknown_outcomes_or_resumption":unknown,
            "resumed_share_of_known_successful_resumption_attempts_percent":ratio(counts["resumed_success"],counts["known_attempted_success"],100),
            "observed_duration_usec_by_protocol_and_mode":[{"protocol":p,"mode":m,**stats(v)} for (p,m),v in sorted(g.items())],
            "inconclusive":not ok or bool(unknown) or not seen}

@register("explicit-veth-peer-accounting", "Do explicitly mapped virtual link peer counters show different recorded transmit versus peer receive byte deltas?",
          "Exact caller-paired veth endpoints and counters; direction differs per side and overhead/capture windows can diverge. Difference is accounting evidence, not packet loss or proof of peer identity.")
def peer(data:dict[str,Any],ok:bool)->dict[str,Any]:
    obj(data,("pairs",));seen=set();endpoints: set[str]=set();rows=[];unknown=False
    def pair_value(d:Any)->tuple[str,int,int,int,int]:
        x=obj(d,("id","tx_before","tx_after","rx_before","rx_after"))
        a,b,c,e=(integer(x[k]) for k in ("tx_before","tx_after","rx_before","rx_after"))
        return ident(x["id"]),a,b,c,e
    for slot,raw in enumerate(arr(data["pairs"],4096),1):
        d=obj(raw,("first","second"));a,b=pair_value(d["first"]),pair_value(d["second"])
        pair=tuple(sorted((a[0],b[0])));need(a[0]!=b[0] and pair not in seen and not (set(pair)&endpoints));seen.add(pair);endpoints.update(pair)
        txa,rxa=counter(a[1],a[2],ok),counter(a[3],a[4],ok);txb,rxb=counter(b[1],b[2],ok),counter(b[3],b[4],ok)
        unknown=unknown or any(x is None for x in (txa,rxa,txb,rxb))
        rows.append({"peer_pair_slot":slot,"first_to_second_tx_bytes":txa,"first_to_second_peer_rx_bytes":rxb,
                     "first_to_second_accounting_difference":txa-rxb if txa is not None and rxb is not None else None,
                     "second_to_first_tx_bytes":txb,"second_to_first_peer_rx_bytes":rxa,
                     "second_to_first_accounting_difference":txb-rxa if txb is not None and rxa is not None else None})
    return {"peer_pairs":rows,"inconclusive":unknown or not rows}
