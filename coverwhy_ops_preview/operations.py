"""Explicit operator change receipts and controlled cutover evidence."""
from ._core import boolean, choice, digest, distinct, index, integer, interval, nullable, overlap, pair_map, require, rows, shape, token


def effects(d,r):
    shape(d,"same_change_scope","planned","observed")
    plans=pair_map(rows(d["planned"],"resource","effect"),"resource","effect")
    receipts=pair_map(rows(d["observed"],"resource","effect","outcome"),"resource","effect")
    for _,row in receipts.values():choice(row["outcome"],"applied","failed","unknown","not-applied")
    if not boolean(d["same_change_scope"]):r.unknown("operation-plan-apply-scope-unconfirmed");return
    for key,(pos,_) in plans.items():
        result=receipts.get(key)
        if result is None or result[1]["outcome"]=="unknown":r.unknown("planned-effect-receipt-unverified",pos)
        elif result[1]["outcome"]!="applied":r.review("planned-effect-not-reported-applied",pos)
    for key,(pos,row) in receipts.items():
        if key not in plans and row["outcome"]=="applied":r.review("observed-applied-effect-outside-planned-set",pos)
        elif key not in plans:r.unknown("observed-effect-outside-plan-with-uncertain-or-failed-outcome",pos)


def compensation(d,r):
    shape(d,"applied_operations","compensation_receipts")
    applied=index(rows(d["applied_operations"],"id","compensation_required","prior_state_digest"))
    receipts=index(rows(d["compensation_receipts"],"id","outcome","restored_state_digest"))
    for _,row in applied.values():boolean(row["compensation_required"]);digest(row["prior_state_digest"])
    for _,row in receipts.values():choice(row["outcome"],"succeeded","failed","unknown");nullable(row["restored_state_digest"],digest)
    for key,(pos,row) in applied.items():
        if not row["compensation_required"]:continue
        item=receipts.get(key)
        if item is None:r.unknown("required-compensation-receipt-missing",pos);continue
        result=item[1]
        if result["outcome"]=="failed":r.review("required-compensation-reported-failed",pos)
        elif result["outcome"]!="succeeded" or result["restored_state_digest"] is None:r.unknown("compensation-state-restoration-unverified",pos)
        elif result["restored_state_digest"]!=row["prior_state_digest"]:r.review("compensation-restored-state-digest-differs",pos)


def read_handoff(d,r):
    shape(d,"start","end","accepted_endpoints","readiness_intervals")
    start,end=interval(d["start"],d["end"]);accepted=distinct(d["accepted_endpoints"]);require(accepted,"Declare accepted read endpoints.")
    spans=[];ready={};down=[]
    for pos,row in enumerate(rows(d["readiness_intervals"],"endpoint","start","end","ready"),1):
        endpoint=token(row["endpoint"]);a,b=interval(row["start"],row["end"])
        state=nullable(row["ready"],boolean)
        if endpoint not in accepted:continue
        clipped=max(a,start),min(b,end)
        if state is True and clipped[0]<clipped[1]:
            spans.append(clipped);ready.setdefault(endpoint,[]).append(clipped)
        elif state is False and clipped[0]<clipped[1]:down.append((pos,endpoint,clipped))
        elif state is None:r.unknown("read-cutover-endpoint-readiness-unverified",pos)
    for pos,endpoint,span in down:
        if any(overlap(span,other) for other in ready.get(endpoint,())):
            r.unknown("read-cutover-endpoint-readiness-contradictory",pos)
    cursor=start;gap=0
    for a,b in sorted(spans):
        if a>cursor:gap+=a-cursor
        cursor=max(cursor,b)
    gap+=end-cursor
    r.metrics["cutover_seconds_without_confirmed_ready_endpoint"]=gap
    if gap:r.review("read-cutover-window-has-uncovered-readiness-seconds",gap_seconds=gap)


def write_authority(d,r):
    shape(d,"start","end","authority_intervals")
    start,end=interval(d["start"],d["end"]);known=[]
    for pos,row in enumerate(rows(d["authority_intervals"],"writer","start","end","confirmed"),1):
        writer=token(row["writer"]);a,b=interval(row["start"],row["end"])
        confirmed=nullable(row["confirmed"],boolean)
        if not overlap((start,end),(a,b)):continue
        if confirmed is None:r.unknown("write-authority-interval-unconfirmed",pos)
        elif confirmed:
            span=max(a,start),min(b,end)
            for prev,other,prior in known:
                if other!=writer and overlap(span,prior):r.review("distinct-confirmed-write-authority-intervals-overlap",pos,other_row=prev)
            known.append((pos,writer,span))
    cursor=start;gap=0
    for a,b in sorted(span for _,_,span in known):
        if a>cursor:gap+=a-cursor
        cursor=max(cursor,b)
    gap+=end-cursor
    if gap:r.unknown("write-handoff-authority-coverage-unverified",gap_seconds=gap)
    r.metrics["uncovered_authority_seconds"]=gap


def fence(d,r):
    shape(d,"cutover_time","expected_writer","expected_epoch","commit_receipts")
    cut=integer(d["cutover_time"]);writer=token(d["expected_writer"]);epoch=token(d["expected_epoch"])
    for pos,row in enumerate(rows(d["commit_receipts"],"time","writer","epoch","outcome"),1):
        time=integer(row["time"]);w=nullable(row["writer"],token);e=nullable(row["epoch"],token)
        state=choice(row["outcome"],"committed","rejected","unknown")
        if time<cut:continue
        if state=="unknown" or state=="committed" and (w is None or e is None):
            r.unknown("post-fence-commit-identity-or-outcome-unverified",pos)
        elif state=="committed" and (w!=writer or e!=epoch):
            r.review("post-fence-committed-write-outside-declared-authority",pos)


def freeze_transactions(d,r):
    shape(d,"start","end","transactions")
    start,end=interval(d["start"],d["end"])
    for pos,row in index(rows(d["transactions"],"id","opened","closed","write_capable")).values():
        opened=integer(row["opened"]);closed=nullable(row["closed"],integer)
        require(closed is None or opened<=closed,"Transaction close precedes open.")
        writes=nullable(row["write_capable"],boolean)
        # A nonempty [opened,closed) that ends at the freeze start is outside.
        # Equal whole-second stamps are an instant, which can lie at the start.
        if opened>=end or closed is not None and (closed<start or opened<closed==start):continue
        if writes is None or closed is None:r.unknown("transaction-overlap-or-write-capability-unverified",pos)
        elif writes:
            r.review("recorded-write-capable-transaction-overlaps-freeze",pos)


def dualwrite(d,r):
    shape(d,"same_operation_identity","primary","secondary")
    a=index(rows(d["primary"],"id","outcome","durable_digest"))
    b=index(rows(d["secondary"],"id","outcome","durable_digest"))
    for group in (a,b):
        for _,row in group.values():choice(row["outcome"],"committed","failed","unknown");nullable(row["durable_digest"],digest)
    if not boolean(d["same_operation_identity"]):r.unknown("dual-write-operation-identity-unconfirmed");return
    for key,(pos,row) in a.items():
        item=b.get(key)
        if item is None or row["outcome"]=="unknown" or item[1]["outcome"]=="unknown":
            r.unknown("dual-write-peer-outcome-unverified",pos);continue
        other=item[1]
        if row["outcome"]!=other["outcome"]:r.review("dual-write-durable-outcomes-differ",pos)
        elif row["outcome"]=="committed":
            if row["durable_digest"] is None or other["durable_digest"] is None:r.unknown("dual-write-state-digest-unverified",pos)
            elif row["durable_digest"]!=other["durable_digest"]:r.review("dual-write-committed-state-digests-differ",pos)
    if b.keys()-a.keys():r.unknown("secondary-only-operations-unmapped",count=len(b.keys()-a.keys()))


def resume(d,r):
    shape(d,"paused_operation","resumed_operation","saved_position","resumed_position","saved_checkpoint","loaded_checkpoint")
    before=token(d["paused_operation"]);after=nullable(d["resumed_operation"],token)
    saved=integer(d["saved_position"]);loaded=nullable(d["resumed_position"],integer)
    check=digest(d["saved_checkpoint"]);got=nullable(d["loaded_checkpoint"],digest)
    if after!=before or got is None or loaded is None:r.unknown("resumed-operation-checkpoint-identity-unconfirmed");return
    if check!=got:r.review("resumed-operation-loaded-different-checkpoint")
    if saved!=loaded:r.review("resumed-operation-position-differs-from-saved",saved=saved,resumed=loaded)


def segregation(d,r):
    shape(d,"change_digest","separate_request_review_execute","receipts")
    desired=digest(d["change_digest"]);separate=boolean(d["separate_request_review_execute"])
    identities={}
    ambiguous=set()
    for pos,row in enumerate(rows(d["receipts"],"role","actor","change_digest"),1):
        role=choice(row["role"],"requester","reviewer","executor")
        actor=token(row["actor"]);revision=digest(row["change_digest"])
        if revision!=desired:r.unknown("role-receipt-for-different-change",pos);continue
        if role in identities or role in ambiguous:
            r.unknown("multiple-role-receipts-need-explicit-resolution",pos)
            ambiguous.add(role)
            identities.pop(role,None)
        else:identities[role]=actor
    if set(identities)!={"requester","reviewer","executor"}:r.unknown("exact-change-role-receipts-incomplete")
    if separate and len(set(identities.values()))<len(identities):r.review("recorded-change-roles-share-an-actor-against-policy")


def ownership(d,r):
    shape(d,"as_of","owner_inventory_complete","owners","resources")
    now=integer(d["as_of"]);complete=boolean(d["owner_inventory_complete"])
    owners=index(rows(d["owners"],"id","active_until"))
    for _,row in owners.values():nullable(row["active_until"],integer)
    for pos,row in index(rows(d["resources"],"id","owner","active")).values():
        owner=nullable(row["owner"],token);active=nullable(row["active"],boolean)
        if active is None:r.unknown("resource-activity-unverified",pos);continue
        if not active:continue
        if owner is None or owner not in owners:
            if complete:r.review("active-resource-has-no-recorded-current-owner",pos)
            else:r.unknown("active-resource-owner-unverified-in-partial-inventory",pos)
        elif owners[owner][1]["active_until"] is None:r.unknown("resource-owner-validity-unrecorded",pos)
        elif now>=owners[owner][1]["active_until"]:r.review("active-resource-owner-record-expired",pos)


WORKFLOWS={
 "operation-plan-effect-reconciliation":("Do observed applied effects match the exact declared operation plan scope and required effect set?",effects),
 "partial-change-compensation-receipts":("Do required per-operation compensation receipts report restoration to the declared prior state?",compensation),
 "read-cutover-readiness-handoff":("Which planned cutover seconds have no confirmed accepted read endpoint readiness?",read_handoff),
 "write-authority-handoff":("Do saved confirmed writer authority intervals overlap or leave an unverified cutover gap?",write_authority),
 "cutover-write-fence-receipts":("Did any saved post-fence commit occur under a different declared writer or epoch?",fence),
 "transaction-freeze-window-review":("Did recorded write-capable transaction intervals overlap a declared freeze window?",freeze_transactions),
 "dual-write-receipt-reconciliation":("Do exact same-operation durable outcome and state digest receipts agree across two sinks?",dualwrite),
 "paused-operation-resume-checkpoint":("Does the resumed operation report the same saved checkpoint identity and position?",resume),
 "operator-role-separation-receipts":("Do exact-change requester/reviewer/executor receipts meet the declared distinct-actor policy?",segregation),
 "active-resource-owner-inventory":("Do active resources have recorded currently valid owners in the declared inventory?",ownership),
}
