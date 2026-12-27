"""Explicit backup, replication and recovery receipts."""
from ._core import (boolean, choice, digest, distinct, index, integer, nullable,
                    pair_map, require, rows, shape, token)


def freshness(d,r):
    shape(d,"as_of","max_age","backups")
    now, max_age=integer(d["as_of"]),integer(d["max_age"])
    latest=None
    for pos,row in enumerate(rows(d["backups"],"completed","recovery_point","verified"),1):
        complete, point=integer(row["completed"]),integer(row["recovery_point"])
        require(point<=complete<=now,"Recovery point/completion must be ordered and not future.")
        valid=nullable(row["verified"],boolean)
        if valid is True:
            latest=point if latest is None else max(latest,point)
        elif valid is None:
            r.unknown("backup-verification-unrecorded",pos)
    if latest is None:
        r.unknown("no-verified-recovery-point")
    else:
        r.metrics["verified_recovery_point_age"]=now-latest
        if now-latest>max_age:r.review("verified-recovery-point-too-old",age=now-latest,max_age=max_age)


def backup_chain(d,r):
    shape(d,"target","members")
    target=token(d["target"])
    group=index(rows(d["members"],"id","parent","kind","dataset","position","verified"))
    for _,row in group.values():
        kind=choice(row["kind"],"full","incremental")
        parent=nullable(row["parent"],token)
        require((kind=="full")== (parent is None),"Full members have no parent; incrementals require one.")
        token(row["dataset"]);integer(row["position"]);nullable(row["verified"],boolean)
    if target not in group:
        r.unknown("target-backup-member-missing")
        return
    seen=set()
    while target in group:
        pos,row=group[target]
        if target in seen:
            r.review("backup-chain-cycle",pos);return
        seen.add(target)
        if row["verified"] is not True:r.unknown("backup-chain-member-unverified",pos)
        parent=row["parent"]
        if parent is None:break
        if parent not in group:
            r.unknown("backup-chain-parent-missing",pos);break
        prev=group[parent][1]
        if prev["dataset"]!=row["dataset"]:r.review("backup-chain-dataset-mismatch",pos)
        if prev["position"]>=row["position"]:r.review("backup-chain-position-not-increasing",pos)
        target=parent
    r.metrics["members_examined"]=len(seen)


def backup_scope(d,r):
    shape(d,"required_datasets","captured_datasets","inventory_complete")
    required=distinct(d["required_datasets"])
    captured=distinct(d["captured_datasets"])
    require(required,"Declare at least one expected backed-up dataset.")
    complete=boolean(d["inventory_complete"])
    missing=required-captured
    r.metrics.update({"required":len(required),"observed_required":len(required&captured),"unplanned":len(captured-required)})
    if missing:
        if complete:r.review("required-datasets-absent-from-complete-inventory",count=len(missing))
        else:r.unknown("required-datasets-not-observed-in-partial-inventory",count=len(missing))
    if not complete:r.unknown("backup-inventory-partial")


def restore_time(d,r):
    shape(d,"objective_seconds","start","finish","outcome")
    limit=integer(d["objective_seconds"],1)
    start=integer(d["start"])
    end=nullable(d["finish"],integer)
    state=choice(d["outcome"],"succeeded","failed","running","unknown")
    require(end is None or end>=start,"Restore finish precedes start.")
    if state=="failed":r.review("restore-exercise-failed")
    elif state!="succeeded" or end is None:r.unknown("restore-objective-not-measured")
    if end is not None:
        duration=end-start
        r.metrics["recorded_elapsed_seconds"]=duration
        if duration>limit:r.review("recorded-restore-duration-over-objective",elapsed=duration,objective=limit)


def restore_compatibility(d,r):
    shape(d,"source_format","destination_format","attestations","required_features","supported_features","features_complete")
    source,dest=token(d["source_format"]),token(d["destination_format"])
    pairs=pair_map(rows(d["attestations"],"source","destination","result"),"source","destination")
    for _,row in pairs.values():choice(row["result"],"compatible","incompatible","unknown")
    pair=pairs.get((source,dest))
    if pair is None or pair[1]["result"]=="unknown":r.unknown("restore-format-pair-unattested")
    elif pair[1]["result"]=="incompatible":r.review("restore-format-pair-reported-incompatible")
    need=distinct(d["required_features"])
    have=distinct(d["supported_features"])
    complete=boolean(d["features_complete"])
    if need-have:
        if complete:r.review("required-restore-feature-unsupported",count=len(need-have))
        else:r.unknown("required-restore-feature-unverified",count=len(need-have))


def failure_domains(d,r):
    shape(d,"minimum_healthy_copies","minimum_domains","copies")
    min_c=integer(d["minimum_healthy_copies"],1,256)
    min_d=integer(d["minimum_domains"],1,256)
    copies=index(rows(d["copies"],"id","domain","state"))
    healthy=0;domains=set();unknown=0
    for pos,row in copies.values():
        domain=nullable(row["domain"],token);state=choice(row["state"],"healthy","failed","unknown")
        if state=="healthy":
            healthy+=1
            if domain is None:r.unknown("healthy-copy-domain-unverified",pos)
            else:domains.add(domain)
        elif state=="unknown":unknown+=1
    r.metrics.update({"recorded_healthy_copies":healthy,"recorded_distinct_healthy_domains":len(domains)})
    if unknown:r.unknown("copy-health-unverified",count=unknown)
    if healthy<min_c:r.review("recorded-healthy-copy-count-below-target",required=min_c,observed=healthy)
    if len(domains)<min_d:r.review("recorded-healthy-domain-count-below-target",required=min_d,observed=len(domains))


def retention(d,r):
    shape(d,"as_of","minimum_age_seconds","records")
    now=integer(d["as_of"]);min_age=integer(d["minimum_age_seconds"])
    records=index(rows(d["records"],"id","created","deletion_planned","hold"))
    for pos,row in records.values():
        created=integer(row["created"],high=now)
        planned=boolean(row["deletion_planned"]);hold=choice(row["hold"],"active","none","unknown")
        if not planned:continue
        if hold=="active":r.review("planned-removal-under-active-hold",pos)
        elif hold=="unknown":r.unknown("planned-removal-hold-status-unknown",pos)
        if now-created<min_age:r.review("planned-removal-before-minimum-retention",pos,age=now-created,minimum=min_age)


def copy_digests(d,r):
    shape(d,"expected","copies")
    need=index(rows(d["expected"],"id","digest"))
    copies=index(rows(d["copies"],"id","verified_digest"))
    require(need,"Declare at least one expected backup object digest.")
    for _,row in need.values():digest(row["digest"])
    for _,row in copies.values():nullable(row["verified_digest"],digest)
    for key,(pos,row) in need.items():
        got=copies.get(key)
        if got is None or got[1]["verified_digest"] is None:r.unknown("backup-copy-digest-unverified",pos)
        elif got[1]["verified_digest"]!=row["digest"]:r.review("backup-copy-digest-contradicts-source-receipt",pos)


def replication(d,r):
    shape(d,"source_epoch","source_position","replica_epoch","replica_position","max_gap")
    source=token(d["source_epoch"]);replica=nullable(d["replica_epoch"],token)
    s=integer(d["source_position"]);t=nullable(d["replica_position"],integer);limit=integer(d["max_gap"])
    if replica!=source or t is None:r.unknown("replication-positions-not-comparable");return
    if t>s:r.unknown("replica-position-ahead-of-source-snapshot");return
    r.metrics["same_epoch_recorded_position_gap"]=s-t
    if s-t>limit:r.review("recorded-replication-gap-over-budget",gap=s-t,max_gap=limit)


def restored_inventory(d,r):
    shape(d,"expected","restored","same_count_definition")
    need=index(rows(d["expected"],"id","records","partitions"))
    obs=index(rows(d["restored"],"id","records","partitions"))
    require(need,"Declare at least one expected restored dataset.")
    same=boolean(d["same_count_definition"])
    for group in (need,obs):
        for _,row in group.values():
            integer(row["records"]);distinct(row["partitions"])
    if not same:r.unknown("restore-count-definition-unattested")
    for key,(pos,row) in need.items():
        if key not in obs:r.unknown("restored-dataset-receipt-missing",pos);continue
        got=obs[key][1]
        if same and got["records"]!=row["records"]:
            r.review("restored-record-count-differs",pos,expected=row["records"],observed=got["records"])
        missing=set(row["partitions"])-set(got["partitions"])
        extra=set(got["partitions"])-set(row["partitions"])
        if missing or extra:r.review("restored-partition-inventory-differs",pos,missing=len(missing),extra=len(extra))
    unexpected=obs.keys()-need.keys()
    if unexpected:r.unknown("restored-dataset-outside-expected-inventory",count=len(unexpected))


WORKFLOWS={
 "backup-freshness":("Is the latest verified recovery point within the declared age objective?",freshness),
 "incremental-backup-chain":("Can the chosen incremental backup be traced to a full member without scope/order/verification gaps?",backup_chain),
 "backup-dataset-scope":("Does the saved backup inventory cover every required dataset?",backup_scope),
 "restore-time-objective":("Did the measured restore exercise meet its stated elapsed-time objective?",restore_time),
 "restore-target-compatibility":("Is the exact restore format pair and required feature set attested for the target?",restore_compatibility),
 "backup-failure-domains":("Do recorded healthy copies span enough independent declared failure domains?",failure_domains),
 "backup-retention-review":("Does a planned backup removal conflict with an explicit active hold or minimum age?",retention),
 "backup-copy-digests":("Do supplied verification receipt digests match expected backup objects?",copy_digests),
 "replica-checkpoint-gap":("How far behind is the recorded same-epoch recovery checkpoint?",replication),
 "restore-reconciliation":("Did the restored inventory match explicit pre-restore record and partition counts?",restored_inventory),
}
