"""Normalized saved network-cutover facts; no network interaction."""
import ipaddress
import re

from ._core import boolean, choice, distinct, index, integer, nullable, require, rows, shape, token, InputError


def address(v):
    require(type(v) is str and len(v)<=45 and "%" not in v,"Expected a numeric IP address without zone.")
    try:return ipaddress.ip_address(v)
    except ValueError:raise InputError("Invalid numeric IP address.") from None


def network(v):
    require(type(v) is str and len(v)<=80 and "/" in v and "%" not in v,"Expected canonical CIDR notation.")
    try:return ipaddress.ip_network(v,strict=True)
    except ValueError:raise InputError("Invalid canonical CIDR.") from None


def dns(v):
    require(type(v) is str and 1<=len(v)<=254,"Expected a literal DNS name.")
    name=v.lower().removesuffix(".")
    require(all(1<=len(p)<=63 and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?",p) for p in name.split(".")),
            "Use literal ASCII DNS names; wildcard/encoded forms are unsupported.")
    return name


def certificate_window(d,r):
    shape(d,"cutover","minimum_overlap","old_not_before","old_not_after","new_not_before","new_not_after")
    cut=integer(d["cutover"]);old=integer(d["old_not_after"]);old_start=integer(d["old_not_before"]);start=integer(d["new_not_before"]);end=integer(d["new_not_after"])
    minimum=integer(d["minimum_overlap"])
    require(start<end and old_start<old,"Certificate validity starts must precede ends.")
    overlap=max(0,min(old,end)-max(start,old_start))
    r.metrics["declared_validity_overlap_seconds"]=overlap
    if overlap<minimum:r.review("certificate-validity-overlap-below-target",overlap=overlap,minimum=minimum)
    if not start<=cut<end:r.review("cutover-outside-new-certificate-validity")
    if not old_start<=cut<old:r.review("cutover-outside-old-certificate-validity")


def certificate_names(d,r):
    shape(d,"required_names","observed_literal_sans","inventory_complete")
    needed=distinct(d["required_names"],dns);names=distinct(d["observed_literal_sans"],dns)
    require(needed,"Declare at least one required literal DNS identity.")
    complete=boolean(d["inventory_complete"]);missing=len(needed-names)
    if missing:
        if complete:r.review("required-literal-dns-identities-absent",count=missing)
        else:r.unknown("required-literal-dns-identities-unverified",count=missing)
    if not complete:r.unknown("certificate-san-inventory-partial")


def dns_retire(d,r):
    shape(d,"last_old_publication","previous_ttl_seconds","planned_old_endpoint_retirement")
    last=integer(d["last_old_publication"]);ttl=integer(d["previous_ttl_seconds"]);retire=integer(d["planned_old_endpoint_retirement"])
    earliest=last+ttl;r.metrics["declared_ttl_floor_seconds"]=ttl
    if retire<earliest:r.review("planned-retirement-before-previous-ttl-floor",shortfall_seconds=earliest-retire)


def dns_views(d,r):
    shape(d,"expected","required_views","observations")
    target=distinct(d["expected"],address);views=distinct(d["required_views"])
    require(views and target,"Declare expected addresses and at least one view.")
    obs=index(rows(d["observations"],"id","addresses","status"))
    for _,row in obs.values():
        values=distinct(row["addresses"],address)
        state=choice(row["status"],"answer","negative","unknown")
        require(state=="unknown" or (state=="answer")==bool(values),
                "Resolver outcome and literal address inventory contradict.")
    for key,(pos,row) in obs.items():
        if key not in views:continue
        if row["status"]=="unknown":r.unknown("resolver-view-unverified",pos)
        elif row["status"]=="negative":r.review("resolver-view-negative-answer",pos)
        elif distinct(row["addresses"],address)!=target:r.review("resolver-view-address-set-differs",pos)
    if views-obs.keys():r.unknown("required-resolver-views-missing",count=len(views-obs.keys()))


def address_overlap(d,r):
    shape(d,"allocations")
    allocations=index(rows(d["allocations"],"id","realm","cidr"))
    parsed=[(pos,token(row["realm"]),network(row["cidr"])) for pos,row in allocations.values()]
    for i,(pos,realm,cidr) in enumerate(parsed):
        for other,other_realm,other_cidr in parsed[:i]:
            if realm==other_realm and cidr.version==other_cidr.version and cidr.overlaps(other_cidr):
                r.review("exclusive-address-allocations-overlap",pos,other_row=other)


def next_hop(d,r):
    shape(d,"routes","expectations")
    routes=[]
    for pos,row in enumerate(rows(d["routes"],"realm","cidr","next_hop"),1):
        routes.append((pos,token(row["realm"]),network(row["cidr"]),token(row["next_hop"])))
    for pos,row in enumerate(rows(d["expectations"],"realm","address","expected_next_hop"),1):
        realm=token(row["realm"]);ip=address(row["address"]);want=token(row["expected_next_hop"])
        eligible=[(net.prefixlen,hop) for _,rr,net,hop in routes if rr==realm and net.version==ip.version and ip in net]
        if not eligible:r.unknown("no-recorded-route-matches-destination",pos);continue
        prefix=max(x[0] for x in eligible);hops={hop for bits,hop in eligible if bits==prefix}
        if len(hops)>1:r.unknown("equal-longest-prefix-next-hop-ambiguous",pos)
        elif want not in hops:r.review("longest-prefix-choice-differs-from-expected",pos,prefix_length=prefix)


def bindings(d,r):
    shape(d,"bindings")
    parsed=[]
    for pos,row in enumerate(rows(d["bindings"],"host","address","port","protocol","dual_stack_wildcard"),1):
        ip=address(row["address"]);dual=boolean(row["dual_stack_wildcard"])
        require(not dual or ip.version==6 and ip.is_unspecified,"Dual-stack wildcard must be an unspecified IPv6 address.")
        parsed.append((pos,token(row["host"]),ip,integer(row["port"],1,65535),choice(row["protocol"],"tcp","udp"),dual))
    for i,(pos,host,ip,port,proto,dual) in enumerate(parsed):
        for other,hh,ii,pp,pr,dd in parsed[:i]:
            if (host,port,proto)!=(hh,pp,pr):continue
            if ip.version==ii.version and (ip==ii or ip.is_unspecified or ii.is_unspecified) or (ip.version!=ii.version and (dual or dd)):
                r.review("declared-exclusive-socket-bindings-overlap",pos,other_row=other)


def prefix(v):
    require(type(v) is str and 1<=len(v)<=256 and v.startswith("/") and all(32<ord(c)<127 for c in v),
            "Expected a literal ASCII path prefix.")
    return v


def route_shadow(d,r):
    shape(d,"ordered_routes")
    previous=[]
    for pos,row in enumerate(rows(d["ordered_routes"],"vhost","method","prefix","target"),1):
        host=token(row["vhost"]);method=choice(row["method"],"GET","POST","PUT","PATCH","DELETE","HEAD","OPTIONS","ANY")
        path=prefix(row["prefix"]);target=token(row["target"])
        for earlier,hh,mm,pref,tt in previous:
            if host==hh and (mm=="ANY" or mm==method) and path.startswith(pref):
                if target!=tt:r.review("later-prefix-rule-shadowed-by-different-target",pos,earlier_row=earlier)
                break
        previous.append((pos,host,method,path,target))


def pools(d,r):
    shape(d,"targets","clients")
    targets=index(rows(d["targets"],"id","connection_limit"))
    use={key:0 for key in targets}
    for _,row in targets.values():integer(row["connection_limit"])
    for pos,row in enumerate(rows(d["clients"],"target","replicas","pools_per_replica","maximum_per_pool"),1):
        target=token(row["target"])
        replicas=integer(row["replicas"],high=10000);pools=integer(row["pools_per_replica"],high=10000)
        cap=integer(row["maximum_per_pool"],high=10000)
        if target not in use:r.unknown("target-connection-limit-unrecorded",pos)
        else:use[target]+=replicas*pools*cap
    for target,total in use.items():
        pos,row=targets[target]
        if total>row["connection_limit"]:r.review("declared-pool-maxima-over-target-budget",pos,projected=total,limit=row["connection_limit"])


def delegation(d,r):
    shape(d,"expected_authoritative_names","parent_observed_names","child_observed_names")
    expected=distinct(d["expected_authoritative_names"],dns)
    require(expected,"Declare the intended authoritative server set.")
    parent=nullable(d["parent_observed_names"],lambda v:distinct(v,dns))
    child=nullable(d["child_observed_names"],lambda v:distinct(v,dns))
    for side,got in (("parent",parent),("child",child)):
        if got is None:r.unknown(f"{side}-delegation-unrecorded")
        elif got!=expected:r.review(f"{side}-delegation-set-differs",missing=len(expected-got),extra=len(got-expected))
    if parent is not None and child is not None and parent!=child:r.review("parent-child-authoritative-sets-disagree")


WORKFLOWS={
 "certificate-cutover-window":("Does the planned certificate cutover fit both recorded validity and minimum overlap?",certificate_window),
 "certificate-literal-name-coverage":("Does the explicit literal subject-name inventory contain every required DNS identity?",certificate_names),
 "dns-cutover-ttl":("Would planned retirement occur before the previous declared cache TTL floor?",dns_retire),
 "dns-view-consistency":("Do explicit observed resolver views return the intended address set?",dns_views),
 "exclusive-cidr-overlap":("Do declared exclusive address allocations overlap in one routing realm?",address_overlap),
 "longest-prefix-route-review":("Under explicit longest-prefix-only semantics, does the recorded next hop match expectation?",next_hop),
 "socket-binding-conflicts":("Do exclusive declared local bindings overlap at an exact host/transport/port?",bindings),
 "proxy-prefix-rule-shadow":("Under explicit first-match literal-prefix rules, does an earlier rule shadow a different target?",route_shadow),
 "connection-pool-budget":("Could declared maximum connection pools oversubscribe the recorded upstream limit?",pools),
 "dns-delegation-inventory":("Do saved parent and child authoritative DNS sets match the declared intended delegation?",delegation),
}
