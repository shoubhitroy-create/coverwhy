"""Saved service ownership, maintenance and operational exercise contracts."""
from ._core import boolean, choice, distinct, index, integer, interval, nullable, overlap, require, rows, shape, token


def oncall(d,r):
    shape(d,"start","end","coverage")
    start,end=interval(d["start"],d["end"])
    spans=[]
    for pos,row in enumerate(rows(d["coverage"],"start","end","confirmed"),1):
        span=interval(row["start"],row["end"])
        state=nullable(row["confirmed"],boolean)
        if state is True and overlap(span,(start,end)):spans.append((max(start,span[0]),min(end,span[1])))
        elif state is None and overlap(span,(start,end)):r.unknown("coverage-confirmation-missing",pos)
    cursor=start;gap=0
    for a,b in sorted(spans):
        if a>cursor:gap+=a-cursor
        cursor=max(cursor,b)
    gap+=end-cursor
    r.metrics["uncovered_by_confirmed_intervals_seconds"]=gap
    if gap:r.review("oncall-window-not-fully-covered",gap_seconds=gap)


def escalation(d,r):
    shape(d,"entrypoints","routes")
    starts=distinct(d["entrypoints"])
    require(starts,"Declare at least one alert escalation entrypoint.")
    routes=index(rows(d["routes"],"id","next","human_ack_route"))
    for _,row in routes.values():nullable(row["next"],token);boolean(row["human_ack_route"])
    for ordinal,start in enumerate(sorted(starts),1):
        seen=set();current=start
        while current not in seen:
            seen.add(current)
            if current not in routes:r.unknown("escalation-target-not-recorded",ordinal);break
            _,row=routes[current]
            if row["human_ack_route"]:break
            if row["next"] is None:r.review("escalation-ends-without-recorded-human-ack-route",ordinal);break
            current=row["next"]
        else:r.review("escalation-cycle-without-human-ack-route",ordinal)


def acknowledge(d,r):
    shape(d,"objective_seconds","as_of","incidents")
    objective=integer(d["objective_seconds"],1);now=integer(d["as_of"])
    incidents=index(rows(d["incidents"],"id","opened","acknowledged"))
    r.metrics["observed_incidents"]=len(incidents)
    for pos,row in incidents.values():
        opened=integer(row["opened"],high=now)
        ack=nullable(row["acknowledged"],lambda v, opened=opened:integer(v,opened,now))
        if ack is None:
            if now-opened>objective:r.review("recorded-unacknowledged-open-past-objective",pos,elapsed=now-opened)
            else:r.unknown("acknowledgement-not-yet-recorded",pos)
        elif ack-opened>objective:r.review("acknowledgement-objective-missed",pos,elapsed=ack-opened)


def action_items(d,r):
    shape(d,"as_of","actions")
    now=integer(d["as_of"])
    actions=index(rows(d["actions"],"id","due","state","completion_evidenced"))
    for pos,row in actions.values():
        due=integer(row["due"]);state=choice(row["state"],"open","closed","unknown")
        evidence=nullable(row["completion_evidenced"],boolean)
        if state=="closed":
            if evidence is not True:r.unknown("closed-action-without-completion-evidence",pos)
        elif state=="open" and now>due:r.review("open-action-past-due",pos,overdue_seconds=now-due)
        elif state=="unknown":r.unknown("action-closure-state-unverified",pos)


def alert_routes(d,r):
    shape(d,"required","routes")
    required=set()
    for row in rows(d["required"],"severity","role"):
        pair=choice(row["severity"],"critical","warning","notice"),token(row["role"])
        require(pair not in required,"Duplicate severity/role requirement.");required.add(pair)
    require(required,"Declare at least one severity/role requirement.")
    observed={}
    for row in rows(d["routes"],"severity","role","enabled"):
        key=choice(row["severity"],"critical","warning","notice"),token(row["role"])
        require(key not in observed,"Duplicate severity/role route.")
        observed[key]=nullable(row["enabled"],boolean)
    for pos,key in enumerate(sorted(required),1):
        state=observed.get(key)
        if state is False:r.review("required-alert-route-disabled",pos)
        elif state is None:r.unknown("required-alert-route-unverified",pos)


def silences(d,r):
    shape(d,"allowed","silences")
    allowed={}
    for row in rows(d["allowed"],"service","severity","start","end"):
        key=token(row["service"]),choice(row["severity"],"critical","warning","notice")
        allowed.setdefault(key,[]).append(interval(row["start"],row["end"]))
    for pos,row in enumerate(rows(d["silences"],"service","severity","start","end"),1):
        key=token(row["service"]),choice(row["severity"],"critical","warning","notice")
        a,b=interval(row["start"],row["end"])
        if not any(x<=a<b<=y for x,y in allowed.get(key,[])):
            r.review("alert-silence-not-covered-by-explicit-authorization-window",pos)


def domain_loss(d,r):
    shape(d,"min_ready_after_one_domain_loss","placements")
    minimum=integer(d["min_ready_after_one_domain_loss"],1)
    placements=index(rows(d["placements"],"id","domain","ready"))
    require(placements,"Record at least one placement.")
    by={};unknown=0
    for _,row in placements.values():
        domain=nullable(row["domain"],token);ready=nullable(row["ready"],boolean)
        if ready is None or ready is True and domain is None:unknown+=1
        elif ready is True:by[domain]=by.get(domain,0)+1
    if unknown:r.unknown("placement-readiness-or-domain-unverified",count=unknown)
    total=sum(by.values());loss=max(by.values(),default=0)
    r.metrics["known_ready_after_largest_known_domain_loss"]=total-loss
    if total-loss<minimum:r.review("known-ready-after-domain-loss-below-target",required=minimum,observed=total-loss)


def draining(d,r):
    shape(d,"removal_time","drain_deadline","observations")
    removed=integer(d["removal_time"]);deadline=integer(d["drain_deadline"])
    obs=rows(d["observations"],"time","active_connections")
    by_time={}
    for row in obs:
        t=integer(row["time"]);count=nullable(row["active_connections"],integer)
        require(t not in by_time,"Duplicate drain observation timestamp.")
        by_time[t]=count
    count=by_time.get(removed)
    if count is None:r.unknown("no-exact-removal-time-connection-count")
    elif count:r.review("connections-still-active-at-removal",observed=count)
    # A deadline is not a minimum grace period. Early removal with an exact
    # zero count is not inherently a breach. If removal occurred at or after
    # the deadline, inspect the recorded count exactly at the deadline.
    if removed>=deadline and removed!=deadline:
        at_deadline=by_time.get(deadline)
        if at_deadline is None:r.unknown("drain-deadline-connection-count-unrecorded")
        elif at_deadline:r.review("connections-still-active-at-declared-drain-deadline",observed=at_deadline)



def failover(d,r):
    shape(d,"planned_target","observed_target","failover_outcome","failback_required","failback_outcome")
    target=token(d["planned_target"]);observed=nullable(d["observed_target"],token)
    state=choice(d["failover_outcome"],"pass","fail","unknown")
    back=choice(d["failback_outcome"],"pass","fail","unknown")
    required=boolean(d["failback_required"])
    if observed is None:r.unknown("failover-target-unverified")
    elif observed!=target:r.review("failover-target-mismatch")
    if state=="fail":r.review("failover-rehearsal-failed")
    elif state=="unknown":r.unknown("failover-rehearsal-outcome-unverified")
    if required:
        if back=="fail":r.review("required-failback-rehearsal-failed")
        elif back=="unknown":r.unknown("required-failback-not-verified")


def concurrent_maintenance(d,r):
    shape(d,"resources","windows")
    limits=index(rows(d["resources"],"id","max_parallel_impact"))
    for _,row in limits.values():integer(row["max_parallel_impact"],1)
    events={}
    for pos,row in enumerate(rows(d["windows"],"resource","start","end","impact"),1):
        key=token(row["resource"]);span=interval(row["start"],row["end"]);impact=integer(row["impact"],1,1000000)
        if key not in limits:r.unknown("maintenance-resource-budget-missing",pos);continue
        events.setdefault(key,[]).extend([(span[0],impact),(span[1],-impact)])
    for key,points in events.items():
        now=0;peak=0
        # End events precede starts at equal instants for half-open windows.
        for _,delta in sorted(points):
            now+=delta;peak=max(peak,now)
        pos,row=limits[key]
        if peak>row["max_parallel_impact"]:r.review("overlapping-maintenance-impact-over-budget",pos,peak=peak,limit=row["max_parallel_impact"])


WORKFLOWS={
 "oncall-window-coverage":("Which required on-call seconds lack confirmed coverage intervals?",oncall),
 "escalation-chain":("Does each declared escalation path reach an acknowledged human route without cycle or gap?",escalation),
 "incident-acknowledgement":("Which saved incident acknowledgement durations missed their explicit objective?",acknowledge),
 "incident-action-closure":("Which remediation actions remain overdue or closed without completion evidence?",action_items),
 "severity-alert-routing":("Are required severity-to-responder-role routes explicitly enabled?",alert_routes),
 "alert-silence-windows":("Do declared silences stay inside their service/severity-specific approval windows?",silences),
 "service-domain-loss-capacity":("Would recorded ready placement capacity still meet the floor after losing its largest known domain?",domain_loss),
 "connection-drain-removal":("What do exact connection counts show at removal and the declared drain deadline?",draining),
 "failover-failback-rehearsal":("Did the saved failover select the planned target and required failback complete?",failover),
 "concurrent-maintenance-budget":("Does combined overlapping maintenance impact breach a declared resource budget?",concurrent_maintenance),
}
