"""Saved asynchronous processing and schedule receipts (no queue actions)."""
from ._core import boolean, choice, digest, distinct, index, integer, nullable, overlap, pair_map, require, rows, shape, token


def delivery_wait(d,r):
    shape(d,"as_of","objective_seconds","messages")
    now=integer(d["as_of"]);goal=integer(d["objective_seconds"],1)
    for pos,row in index(rows(d["messages"],"id","enqueued","first_delivery")).values():
        enqueue=integer(row["enqueued"],high=now)
        delivered=nullable(row["first_delivery"],integer)
        require(delivered is None or enqueue<=delivered<=now,"Delivery timestamps do not follow enqueue.")
        age=(now if delivered is None else delivered)-enqueue
        if age>goal:r.review("recorded-delivery-wait-over-objective",pos,seconds=age,objective=goal)
        elif delivered is None:r.unknown("first-delivery-not-yet-observed",pos)


def delivery_attempts(d,r):
    shape(d,"maximum_attempts","records")
    max_attempts=integer(d["maximum_attempts"],1,256);groups={}
    for pos,row in enumerate(rows(d["records"],"message","attempt","outcome"),1):
        key=token(row["message"]);number=integer(row["attempt"],1,256)
        state=choice(row["outcome"],"success","failed","unknown")
        attempts=groups.setdefault(key,{})
        require(number not in attempts,"Duplicate attempt for message.")
        attempts[number]=(pos,state)
    for group in groups.values():
        highest=max(group)
        if len(group)!=highest:r.unknown("delivery-attempt-history-gapped",group[highest][0])
        if highest>max_attempts:r.review("delivery-attempt-budget-exceeded",group[highest][0],attempts=highest)
        if group[highest][1]=="failed" and highest>=max_attempts:r.review("last-observed-attempt-failed-at-budget",group[highest][0])
        completed=False
        for number,(pos,state) in sorted(group.items()):
            if completed:r.review("delivery-attempt-observed-after-recorded-success",pos,attempt=number)
            if state=="success":completed=True
            elif state=="unknown":r.unknown("delivery-attempt-outcome-unverified",pos)


def partition_order(d,r):
    shape(d,"records")
    last={};seen=set()
    for pos,row in enumerate(rows(d["records"],"partition","epoch","sequence"),1):
        key=token(row["partition"]),token(row["epoch"]);seq=integer(row["sequence"])
        pair=(*key,seq)
        if pair in seen:r.unknown("duplicate-sequence-not-new-order-evidence",pos);continue
        seen.add(pair)
        if key in last and seq<last[key]:r.review("recorded-delivery-order-inversion-same-epoch",pos)
        last[key]=max(seq,last.get(key,seq))


def idempotency(d,r):
    shape(d,"deliveries")
    seen={}
    for pos,row in enumerate(rows(d["deliveries"],"message","payload_digest","committed_effect"),1):
        key=token(row["message"]);payload=digest(row["payload_digest"]);effect=nullable(row["committed_effect"],boolean)
        if key in seen:
            prior,old,commits=seen[key]
            if old!=payload:r.review("same-message-identity-different-payload-digest",pos,earlier_row=prior)
            if effect is True and commits:r.review("multiple-recorded-commits-for-message-identity",pos,earlier_row=prior)
            seen[key]=(prior,old,commits+(effect is True))
        else:seen[key]=(pos,payload,int(effect is True))
        if effect is None:r.unknown("recorded-commit-outcome-unverified",pos)


def dead_letter(d,r):
    shape(d,"expected_terminal_failures","dead_letters","inventory_complete")
    failures=index(rows(d["expected_terminal_failures"],"id","payload_digest"))
    dead=index(rows(d["dead_letters"],"id","payload_digest"))
    complete=boolean(d["inventory_complete"])
    for group in (failures,dead):
        for _,row in group.values():digest(row["payload_digest"])
    for key,(pos,row) in failures.items():
        if key not in dead:
            if complete:r.review("terminal-failure-missing-from-complete-dead-letter-inventory",pos)
            else:r.unknown("terminal-failure-unmatched-in-partial-dead-letter-inventory",pos)
        elif dead[key][1]["payload_digest"]!=row["payload_digest"]:r.review("dead-letter-payload-digest-mismatch",pos)
    for key,(pos,_) in dead.items():
        if key not in failures:r.unknown("dead-letter-original-terminal-failure-unattested",pos)


def queue_balance(d,r):
    shape(d,"same_scope","begin","enqueued","acknowledged","expired","dead_lettered","end")
    same=boolean(d["same_scope"])
    values={key:integer(d[key]) for key in ("begin","enqueued","acknowledged","expired","dead_lettered","end")}
    if not same:r.unknown("queue-accounting-scope-unconfirmed");return
    expected=values["begin"]+values["enqueued"]-values["acknowledged"]-values["expired"]-values["dead_lettered"]
    r.metrics["accounting_implied_depth"]=expected
    if expected<0:r.review("recorded-removals-exceed-inventory-and-enqueues")
    elif expected!=values["end"]:r.review("queue-depth-does-not-reconcile",implied=expected,observed=values["end"])


def visibility(d,r):
    shape(d,"attempts")
    grouped={}
    for pos,row in enumerate(rows(d["attempts"],"message","worker","received","visibility_until","finished"),1):
        key=token(row["message"]);worker=token(row["worker"]);start=integer(row["received"]);expiry=integer(row["visibility_until"])
        require(start<expiry,"Visibility window must be nonempty.")
        finish=nullable(row["finished"],integer)
        require(finish is None or finish>=start,"Processing finish precedes delivery.")
        if finish is None:r.unknown("attempt-finish-unrecorded",pos)
        elif finish>expiry:r.review("processing-finished-after-recorded-visibility",pos)
        for prev,other,span in grouped.get(key,[]):
            if worker!=other and finish is not None and span is not None and start<finish and overlap((start,finish),span):
                r.review("same-message-observed-processing-overlap-across-workers",pos,other_row=prev)
        grouped.setdefault(key,[]).append((pos,worker,None if finish is None else (start,finish)))


def scheduled_slots(d,r):
    shape(d,"expected_slots","observed","tolerance_seconds","as_of")
    expected=distinct(d["expected_slots"],integer);goal=integer(d["tolerance_seconds"]);now=integer(d["as_of"])
    seen={}
    for pos,row in enumerate(rows(d["observed"],"slot","started","status"),1):
        slot=integer(row["slot"]);start=nullable(row["started"],integer);state=choice(row["status"],"succeeded","failed","unknown")
        require(start is None or start<=now,"Observed start cannot be future.")
        if slot not in expected:r.unknown("run-receipt-does-not-map-to-declared-slot",pos);continue
        if slot in seen:r.review("multiple-run-receipts-for-same-declared-slot",pos)
        seen[slot]=True
        if start is None:r.unknown("mapped-slot-start-unrecorded",pos)
        elif abs(start-slot)>goal:r.review("recorded-run-start-outside-slot-tolerance",pos)
        if state=="failed":r.review("mapped-scheduled-run-failed",pos)
        elif state=="unknown":r.unknown("mapped-scheduled-run-outcome-unverified",pos)
    missing=sum(slot+goal<now and slot not in seen for slot in expected)
    if missing:r.unknown("elapsed-slots-have-no-observed-run-receipt",count=missing)


def consumer_checkpoint(d,r):
    shape(d,"epoch","checkpoint_epoch","committed_through","processed_ranges")
    epoch=token(d["epoch"]);saved=nullable(d["checkpoint_epoch"],token)
    through=integer(d["committed_through"])
    span=[]
    for row in rows(d["processed_ranges"],"start","end"):
        a=integer(row["start"]);b=integer(row["end"])
        require(a<=b,"Expected inclusive processed offset interval.")
        span.append((a,b))
    if epoch!=saved:r.unknown("consumer-checkpoint-epoch-unconfirmed");return
    # Contract explicitly uses offset origin 0. The commit claims all offsets
    # through N; reconcile exact inclusive recorded successfully processed ranges.
    cursor=0;missing=0
    for a,b in sorted(span):
        if a>through:break
        if a>cursor:missing+=a-cursor
        cursor=max(cursor,min(through,b)+1)
    missing+=max(0,through+1-cursor)
    r.metrics["committed_offsets_without_processing_receipt"]=missing
    if missing:r.unknown("consumer-commit-ahead-of-contiguous-processing-evidence",count=missing)


def subscriptions(d,r):
    shape(d,"expected","acknowledgements")
    required=pair_map(rows(d["expected"],"message","subscriber"),"message","subscriber")
    observed=pair_map(rows(d["acknowledgements"],"message","subscriber","state"),"message","subscriber")
    for _,row in observed.values():choice(row["state"],"acknowledged","failed","unknown")
    for key,(pos,_) in required.items():
        item=observed.get(key)
        if item is None or item[1]["state"]=="unknown":r.unknown("expected-subscriber-acknowledgement-unverified",pos)
        elif item[1]["state"]=="failed":r.review("expected-subscriber-processing-failed",pos)
    for key,(pos,_) in observed.items():
        if key not in required:r.unknown("acknowledgement-outside-declared-fanout",pos)


WORKFLOWS={
 "queue-delivery-wait":("Did recorded enqueue-to-first-delivery wait meet the stated objective?",delivery_wait),
 "delivery-attempt-budget":("Do saved per-message attempt sequences exceed the explicit retry budget or follow success?",delivery_attempts),
 "partition-delivery-order":("Are recorded deliveries inverted in a declared partition and epoch?",partition_order),
 "delivery-idempotency-receipts":("Does a repeated message identity carry different payload metadata or multiple recorded commits?",idempotency),
 "dead-letter-reconciliation":("Do explicitly expected terminal failures match saved dead-letter receipts?",dead_letter),
 "queue-depth-accounting":("Does same-scope begin/end depth reconcile declared enqueue and removal categories?",queue_balance),
 "message-visibility-overlap":("Were actual processing intervals after visibility expiry or overlapping across distinct workers?",visibility),
 "scheduled-run-slot-coverage":("Do observed runs match supplied expected slots, tolerance and outcome?",scheduled_slots),
 "consumer-checkpoint-receipts":("Does an explicitly same-epoch offset checkpoint have contiguous processing evidence?",consumer_checkpoint),
 "fanout-acknowledgement-coverage":("Are exact required subscriber/message acknowledgements evidenced?",subscriptions),
}
