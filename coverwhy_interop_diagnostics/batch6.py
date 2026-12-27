"""Warehouse and streaming data contract receipts, no data engine execution."""
from __future__ import annotations

from collections import Counter, defaultdict
from bisect import bisect_right
from typing import Any

from .core import MAX_NUM, Review, choice, digest, index, label, labels, need, num, obj, seq


def copartition_contract(e:dict[str,Any],r:Review)->None:
    e=obj(e,"pairs")
    pairs=seq(e["pairs"]);r.metrics["declared_copartition_pairs"]=len(pairs)
    def declaration(raw:Any):
        p=obj(raw,"key_schema","key_order","partition_count","partitioner")
        ordered=[label(v) for v in seq(p["key_order"],64)];need(bool(ordered) and len(ordered)==len(set(ordered)))
        return label(p["key_schema"]),tuple(ordered),num(p["partition_count"],1,10**7),label(p["partitioner"])
    for slot,raw in enumerate(pairs,1):
        p=obj(raw,"producer","consumer")
        a,b=declaration(p["producer"]),declaration(p["consumer"])
        if a[:2]!=b[:2]:r.add("copartition_key_schema_or_order_differs",slot)
        if a[2]!=b[2]:r.add("copartition_partition_count_differs",slot)
        if a[3]!=b[3]:r.add("copartition_algorithm_identity_differs",slot)


def transform_mapping(e:dict[str,Any],r:Review)->None:
    e=obj(e,"source_fields","destination_required","destination_optional","assignments")
    source=labels(e["source_fields"]);required=labels(e["destination_required"]);optional=labels(e["destination_optional"])
    need(not required&optional)
    written:Counter[str]=Counter()
    for slot,raw in enumerate(seq(e["assignments"]),1):
        p=obj(raw,"destination","form","source_fields")
        target=label(p["destination"]);form=choice(p["form"],("derived","explicit-constant"))
        fields=labels(p["source_fields"],128)
        need(bool(fields)==(form=="derived"))
        written[target]+=1
        if target not in required|optional:r.add("mapping_writes_unlisted_destination_field",slot,absent=True)
        if fields-source:r.add("mapping_references_unlisted_source_field",slot,absent=True)
    r.metrics.update(source_fields=len(source),destination_fields=len(required|optional),mapped_destination_fields=len(written))
    for slot,key in enumerate(sorted(required|optional|written.keys()),1):
        if key in required and not written[key]:r.add("required_destination_field_has_no_declared_assignment",slot,absent=True)
        if written[key]>1:r.add("destination_field_assigned_by_multiple_mapping_entries",slot)


def group_aggregation(e:dict[str,Any],r:Review)->None:
    e=obj(e,"input_groups","reported_groups")
    def rows(raw:Any):
        p=obj(raw,"group","values")
        vals=[num(x,-MAX_NUM,MAX_NUM) for x in seq(p["values"])]
        need(bool(vals))
        return label(p["group"]),(len(vals),sum(vals),min(vals),max(vals))
    def result(raw:Any):
        p=obj(raw,"group","count","sum","minimum","maximum")
        a,b=num(p["minimum"],-MAX_NUM,MAX_NUM),num(p["maximum"],-MAX_NUM,MAX_NUM)
        need(a<=b)
        return label(p["group"]),(num(p["count"],1),num(p["sum"],-MAX_NUM,MAX_NUM),a,b)
    actual=index(e["input_groups"],rows);reports=index(e["reported_groups"],result)
    r.metrics.update(input_groups=len(actual),reported_groups=len(reports))
    for slot,key in enumerate(sorted(actual.keys()|reports.keys()),1):
        if key not in actual or key not in reports:r.add("group_missing_from_one_selected_aggregate_inventory",slot,absent=True)
        elif actual[key]!=reports[key]:r.add("reported_group_count_sum_or_extrema_inconsistent",slot,uncertain=not r.complete)


def probability_receipt(e: dict[str, Any], r: Review) -> None:
    # Caller declares an exact normalized probability vector contract;
    # decimals are converted to rational numbers without rounding.
    from fractions import Fraction
    from .batch3 import _dec
    e = obj(e, "class_catalog", "probability_rows")
    expected = labels(e["class_catalog"])
    need(bool(expected))
    rows = seq(e["probability_rows"])
    seen: dict[str, Fraction] = {}
    total = Fraction(0)
    for slot, raw in enumerate(rows, 1):
        p = obj(raw, "class", "probability")
        name = label(p["class"])
        value, _, _ = _dec(p["probability"])
        exact = Fraction(value)
        if name in seen:
            r.add("same_class_probability_recorded_multiple_times", slot)
        else:
            seen[name] = exact
        if name not in expected:
            r.add("recorded_class_unlisted_in_declared_probability_catalog", slot, absent=True)
        if not 0 <= exact <= 1:
            r.add("recorded_probability_outside_zero_to_one", slot)
        total += exact
    if expected - seen.keys():
        r.add("declared_class_probability_unobserved", absent=True)
    if total != 1:
        r.add("recorded_class_probabilities_do_not_sum_to_exactly_one", uncertain=not r.complete)
    r.metrics.update(declared_classes=len(expected), observed_probability_rows=len(rows),
                     unique_recorded_classes=len(seen))


def effective_dated_join(e:dict[str,Any],r:Review)->None:
    e=obj(e,"versions","lookups")
    by_key:dict[str,list[tuple[int,int,str]]]=defaultdict(list)
    seen=set()
    for raw in seq(e["versions"]):
        p=obj(raw,"key","version","valid_from","valid_to_exclusive")
        key,v=label(p["key"]),label(p["version"]);a,b=num(p["valid_from"],-MAX_NUM,MAX_NUM),num(p["valid_to_exclusive"],-MAX_NUM,MAX_NUM)
        need(a<b and (key,v) not in seen);seen.add((key,v));by_key[key].append((a,b,v))
    indexed={}
    for slot,key in enumerate(sorted(by_key),1):
        intervals=sorted(by_key[key]);end=None;overlap=False
        for a,b,_ in intervals:
            if end is not None and a<end:overlap=True
            end=b if end is None else max(end,b)
        if overlap:r.add("effective_dated_identity_has_overlapping_versions",slot)
        indexed[key]=(intervals,[v[0] for v in intervals],overlap)
    lookups=seq(e["lookups"]);r.metrics.update(version_records=len(seen),lookup_receipts=len(lookups))
    for slot,raw in enumerate(lookups,1):
        p=obj(raw,"key","as_of","observed_version")
        key,time=label(p["key"]),num(p["as_of"],-MAX_NUM,MAX_NUM)
        observed=label(p["observed_version"]) if p["observed_version"] is not None else None
        if key not in indexed:r.add("lookup_key_version_history_unlisted",slot,absent=True);continue
        intervals,starts,overlap=indexed[key]
        if overlap:
            r.add("lookup_version_selection_inconclusive_overlapping_history",slot,uncertain=True);continue
        i=bisect_right(starts,time)-1
        expected=intervals[i][2] if i>=0 and time<intervals[i][1] else None
        if expected is None:r.add("no_listed_version_valid_at_lookup_time",slot,absent=True)
        elif observed!=expected:
            # A partially supplied version history cannot establish the
            # unique effective-dated version at the observation instant.
            r.add("observed_lookup_version_differs_from_effective_dated_contract",slot,uncertain=not r.complete)


def dedup_survivor(e:dict[str,Any],r:Review)->None:
    e=obj(e,"groups")
    groups=seq(e["groups"]);r.metrics["deduplication_groups"]=len(groups)
    for slot,raw in enumerate(groups,1):
        p=obj(raw,"records","chosen")
        def candidate(raw:Any):
            item=obj(raw,"id","order")
            return label(item["id"]),num(item["order"],-MAX_NUM,MAX_NUM)
        values=index(p["records"],candidate);need(bool(values))
        chosen=label(p["chosen"]) if p["chosen"] is not None else None
        max_order=max(values.values());top={k for k,v in values.items() if v==max_order}
        if len(top)>1:r.add("highest_order_survivor_tied_no_tiebreak_declared",slot,uncertain=True)
        if chosen is None:r.add("selected_survivor_unrecorded",slot,absent=True)
        elif chosen not in values:r.add("selected_survivor_unlisted_in_group",slot,absent=True)
        elif chosen not in top:r.add("selected_survivor_not_at_declared_latest_order",slot)


def quarantine_partition(e:dict[str,Any],r:Review)->None:
    e=obj(e,"source_ids","accepted_ids","quarantined_ids")
    source,accepted,quarantined=(labels(e[k]) for k in ("source_ids","accepted_ids","quarantined_ids"))
    r.metrics.update(source_ids=len(source),accepted_ids=len(accepted),quarantined_ids=len(quarantined))
    both,outputs=accepted&quarantined,accepted|quarantined
    for slot,key in enumerate(sorted(source|outputs),1):
        if key in both:r.add("same_record_in_accepted_and_quarantine_inventory",slot)
        if key not in source:r.add("output_record_unlisted_in_source_inventory",slot,absent=True)
        if key in source and key not in outputs:r.add("source_record_neither_accepted_nor_quarantined",slot,absent=True)


def retention_checkpoint(e:dict[str,Any],r:Review)->None:
    e=obj(e,"partitions")
    partitions=seq(e["partitions"]);r.metrics["partition_checkpoint_receipts"]=len(partitions)
    seen=set()
    for slot,raw in enumerate(partitions,1):
        p=obj(raw,"id","retained_from","available_end_exclusive","required_next")
        name=label(p["id"]);need(name not in seen);seen.add(name)
        lo,hi,next_offset=num(p["retained_from"]),num(p["available_end_exclusive"]),num(p["required_next"])
        need(lo<=hi)
        if next_offset<lo:r.add("required_checkpoint_precedes_earliest_retained_offset",slot)
        elif next_offset>hi:r.add("required_checkpoint_beyond_recorded_available_end",slot)


def evaluation_split(e:dict[str,Any],r:Review)->None:
    e=obj(e,"splits","disjoint_pairs")
    def split(raw:Any):
        p=obj(raw,"name","entity_ids")
        return label(p["name"]),labels(p["entity_ids"])
    groups=index(e["splits"],split,64)
    pairs=seq(e["disjoint_pairs"],64)
    r.metrics.update(declared_splits=len(groups),declared_disjoint_split_pairs=len(pairs))
    seen=set()
    for slot,raw in enumerate(pairs,1):
        vals=tuple(label(x) for x in seq(raw,2));need(len(vals)==2 and vals[0]!=vals[1])
        a,b=sorted(vals);need((a,b) not in seen);seen.add((a,b))
        if a not in groups or b not in groups:r.add("required_split_inventory_unlisted",slot,absent=True)
        elif groups[a]&groups[b]:r.add("same_recorded_entity_present_in_disjoint_required_splits",slot)


def tenant_identity_scope(e:dict[str,Any],r:Review)->None:
    e=obj(e,"records","observed_index")
    def record(raw:Any):
        p=obj(raw,"tenant","entity","fingerprint")
        return (label(p["tenant"]),label(p["entity"])),digest(p["fingerprint"])
    records=index(e["records"],record)
    def indexed(raw:Any):
        p=obj(raw,"lookup_tenant","lookup_entity","resolved_tenant","resolved_entity","resolved_fingerprint")
        key=label(p["lookup_tenant"]),label(p["lookup_entity"])
        target=label(p["resolved_tenant"]),label(p["resolved_entity"])
        return key,(target,digest(p["resolved_fingerprint"]))
    observed=index(e["observed_index"],indexed)
    r.metrics.update(recorded_scoped_entities=len(records),observed_scoped_lookups=len(observed))
    for slot,key in enumerate(sorted(observed),1):
        target,fingerprint=observed[key]
        if key!=target:r.add("recorded_lookup_resolves_to_different_scoped_identity",slot)
        if target not in records:r.add("resolved_scoped_entity_unlisted",slot,absent=True)
        elif records[target]!=fingerprint:r.add("resolved_entity_fingerprint_differs_from_recorded_inventory",slot)


WORKFLOWS={"copartition-contract":copartition_contract,"transform-mapping":transform_mapping,
           "group-aggregation":group_aggregation,"probability-receipt":probability_receipt,
           "effective-dated-join":effective_dated_join,"dedup-survivor":dedup_survivor,
           "quarantine-partition":quarantine_partition,"retention-checkpoint":retention_checkpoint,
           "evaluation-split":evaluation_split,"tenant-identity-scope":tenant_identity_scope}
