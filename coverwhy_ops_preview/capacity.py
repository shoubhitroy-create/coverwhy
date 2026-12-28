"""Explicit capacity and cost arithmetic scenarios, never a predictor or provisioner."""
import heapq

from ._core import boolean, index, integer, interval, nullable, require, rows, shape, token


def placement(d,r):
    shape(d,"nodes","placements")
    nodes=index(rows(d["nodes"],"id","cpu_millicores","memory_mib"))
    use={key:[0,0] for key in nodes}
    for _,row in nodes.values():integer(row["cpu_millicores"]);integer(row["memory_mib"])
    for pos,row in enumerate(rows(d["placements"],"node","cpu_millicores","memory_mib"),1):
        node=token(row["node"]);cpu=integer(row["cpu_millicores"]);mem=integer(row["memory_mib"])
        if node not in use:r.unknown("placement-node-capacity-unrecorded",pos)
        else:use[node][0]+=cpu;use[node][1]+=mem
    for node,(cpu,mem) in use.items():
        pos,row=nodes[node]
        if cpu>row["cpu_millicores"]:r.review("declared-node-cpu-placement-over-capacity",pos,requested=cpu,available=row["cpu_millicores"])
        if mem>row["memory_mib"]:r.review("declared-node-memory-placement-over-capacity",pos,requested=mem,available=row["memory_mib"])


def scale(d,r):
    shape(d,"required_rate","observed_per_replica_rate","max_replicas","headroom_bp","same_workload")
    demand=integer(d["required_rate"],high=100000000)
    per=nullable(d["observed_per_replica_rate"],lambda v:integer(v,1,100000000))
    cap=integer(d["max_replicas"],1);headroom=integer(d["headroom_bp"],high=10000)
    same=boolean(d["same_workload"])
    if per is None or not same:r.unknown("replica-throughput-not-comparable");return
    numerator=demand*(10000+headroom);denominator=per*10000
    required=(numerator+denominator-1)//denominator
    r.metrics["linear_scenario_required_replicas"]=required
    if required>cap:r.review("linear_replica_capacity_scenario_exceeds_maximum",required=required,maximum=cap)


def rate_bucket(d,r):
    shape(d,"capacity","initial_tokens","refill_per_second","initial_time","requests")
    cap=integer(d["capacity"],1);tokens=integer(d["initial_tokens"],high=cap);refill=integer(d["refill_per_second"]);last=integer(d["initial_time"])
    for pos,row in enumerate(rows(d["requests"],"time","cost"),1):
        now=integer(row["time"],low=last);cost=integer(row["cost"],1)
        tokens=min(cap,tokens+(now-last)*refill);last=now
        if cost>tokens:r.review("request-would-exceed-declared-token-bucket",pos,available=tokens,requested=cost)
        else:tokens-=cost
    r.metrics["remaining_scenario_tokens"]=tokens


def quotas(d,r):
    shape(d,"quotas","planned")
    limits=index(rows(d["quotas"],"id","unit","limit","used"))
    use={}
    for key,(_,row) in limits.items():
        token(row["unit"]);limit=integer(row["limit"]);used=integer(row["used"])
        use[key]=used
        require(limit>=0,"Expected nonnegative quota.")
    for pos,row in enumerate(rows(d["planned"],"quota","unit","additional"),1):
        key=token(row["quota"]);unit=token(row["unit"]);amount=integer(row["additional"])
        if key not in limits:r.unknown("planned-allocation-quota-unrecorded",pos)
        elif limits[key][1]["unit"]!=unit:r.unknown("planned-allocation-unit-incomparable",pos)
        else:use[key]+=amount
    for key,value in use.items():
        pos,row=limits[key]
        if value>row["limit"]:r.review("projected-declared-quota-exceeded",pos,projected=value,limit=row["limit"])


def spend(d,r):
    shape(d,"currency","budget_microunits","items")
    currency=token(d["currency"]);budget=integer(d["budget_microunits"])
    total=0
    for pos,row in enumerate(rows(d["items"],"currency","quantity","rate_microunits_per_unit"),1):
        unit=token(row["currency"]);quantity=integer(row["quantity"],high=1000000)
        rate=nullable(row["rate_microunits_per_unit"],lambda v:integer(v,high=1000000))
        if unit!=currency or rate is None:r.unknown("scenario-cost-rate-or-currency-incomparable",pos)
        else:total+=quantity*rate
    r.metrics["known_scenario_cost_microunits"]=total
    if total>budget:r.review("known-scenario-cost-over-stated-budget",known=total,budget=budget)


def reservation(d,r):
    shape(d,"start","end","required_units","reservations")
    start,end=interval(d["start"],d["end"]);needed=integer(d["required_units"],1)
    events={start:0,end:0}
    for _,row in index(rows(d["reservations"],"id","start","end","units")).values():
        a,b=interval(row["start"],row["end"]);units=integer(row["units"])
        a,b=max(a,start),min(b,end)
        if a<b:
            events[a]=events.get(a,0)+units
            events[b]=events.get(b,0)-units
    current=0;last=start;shortfall=0
    for t,delta in sorted(events.items()):
        if current<needed:shortfall+=t-last
        current+=delta;last=t
    r.metrics["seconds_below_recorded_reservation_floor"]=shortfall
    if shortfall:r.review("reservation-floor-not-covered-through-window",seconds=shortfall)


def makespan(d,r):
    shape(d,"workers","deadline_seconds","jobs")
    worker_count=integer(d["workers"],1,256);deadline=integer(d["deadline_seconds"],1)
    workers=[(0,i) for i in range(worker_count)]
    heapq.heapify(workers)
    tasks=rows(d["jobs"],"duration_seconds")
    for row in tasks:
        duration=integer(row["duration_seconds"])
        available,worker=heapq.heappop(workers)
        heapq.heappush(workers,(available+duration,worker))
    result=max(x[0] for x in workers)
    r.metrics["greedy_identical_worker_scenario_elapsed"]=result
    if result>deadline:r.review("declared-order-worker-scenario-misses-deadline",elapsed=result,deadline=deadline)


def transfer_window(d,r):
    shape(d,"bytes","available_seconds","usable_bits_per_second")
    num=integer(d["bytes"]);secs=integer(d["available_seconds"],1);bps=integer(d["usable_bits_per_second"],1)
    required=(num*8+secs-1)//secs
    r.metrics["minimum_average_bits_per_second_for_window"]=required
    if required>bps:r.review("transfer-window-throughput-scenario-over-capacity",required=required,available=bps)


def envelope(d,r):
    shape(d,"max_batch_bytes","max_records","per_record_overhead_bytes","records")
    max_bytes=integer(d["max_batch_bytes"],1);max_records=integer(d["max_records"],1)
    overhead=integer(d["per_record_overhead_bytes"]);total=0
    items=rows(d["records"],"encoded_bytes")
    for pos,row in enumerate(items,1):
        size=nullable(row["encoded_bytes"],integer)
        if size is None:r.unknown("encoded-record-size-unverified",pos)
        else:
            total+=size+overhead
            if size+overhead>max_bytes:r.review("one-record-over-batch-byte-limit",pos)
    r.metrics["known_encoded_batch_bytes"]=total
    if len(items)>max_records:r.review("batch-record-count-exceeds-declared-limit",count=len(items),limit=max_records)
    if total>max_bytes:r.review("known-encoded-batch-bytes-over-limit",known=total,limit=max_bytes)


def allocation(d,r):
    shape(d,"same_accounting_scope","total_microunits","allocations")
    same=boolean(d["same_accounting_scope"]);total=integer(d["total_microunits"])
    known=sum(integer(row["allocated_microunits"]) for _,row in index(rows(d["allocations"],"id","allocated_microunits")).values())
    if not same:r.unknown("cost-allocation-scope-unconfirmed");return
    r.metrics["recorded_unallocated_microunits"]=total-known
    if known>total:r.review("recorded-allocations-exceed-billed-total",allocated=known,total=total)
    elif known<total:r.unknown("cost-receipt-total-not-fully-allocated",unallocated=total-known)


WORKFLOWS={
 "node-placement-capacity":("Do explicitly assigned CPU/memory requests fit recorded node capacities?",placement),
 "replica-throughput-scenario":("Does a linear same-workload throughput scenario plus headroom fit the declared replica maximum?",scale),
 "rate-bucket-scenario":("Would a supplied chronological request sequence fit the explicit token bucket policy?",rate_bucket),
 "quota-reservation-headroom":("Will declared additional allocations fit matching unit-specific quota receipts?",quotas),
 "declared-cost-budget":("Does the known caller-priced quantity scenario exceed its supplied budget?",spend),
 "timed-capacity-reservation":("For how many seconds do recorded capacity reservations fall below the required floor?",reservation),
 "worker-deadline-scenario":("Does declared-order greedy scheduling on identical workers fit the supplied deadline?",makespan),
 "transfer-throughput-window":("Would the minimum average throughput needed for a planned transfer exceed supplied capacity?",transfer_window),
 "encoded-batch-envelope":("Do saved encoded sizes and overhead fit an explicit batch byte/count envelope?",envelope),
 "cost-allocation-reconciliation":("Do exact same-scope recorded allocations reconcile the supplied billed total?",allocation),
}
