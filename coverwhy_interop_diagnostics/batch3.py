"""Saved cross-record relationship and data interchange observations."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import re
from typing import Any
import unicodedata

from .core import MAX_NUM, InputError, Review, choice, index, label, labels, need, num, obj, scalar, seq


def foreign_references(e: dict[str, Any], r: Review) -> None:
    e=obj(e,"parent_ids","child_references","allow_null")
    parents=labels(e["parent_ids"]); nullable=e["allow_null"]
    need(type(nullable) is bool)
    refs=seq(e["child_references"]); r.metrics.update(parent_ids=len(parents),child_references=len(refs))
    for slot,ref in enumerate(refs,1):
        if ref is None:
            if not nullable:
                r.add("null_reference_disallowed",slot)
        elif label(ref) not in parents:
            r.add("referenced_parent_absent_from_selected_inventory",slot,absent=True)


def join_cardinality(e: dict[str, Any], r: Review) -> None:
    e=obj(e,"left","right","constraint","observed_inner_join_rows")
    constraint=choice(e["constraint"],("one_to_one","one_to_many","many_to_one","many_to_many"))
    def group(raw: Any):
        p=obj(raw,"key","rows")
        return label(p["key"]),num(p["rows"],1,10**7)
    left,right=index(e["left"],group),index(e["right"],group)
    keys=left.keys()|right.keys(); expected=0
    r.metrics.update(left_groups=len(left),right_groups=len(right))
    for slot,k in enumerate(sorted(keys),1):
        a,b=left.get(k,0),right.get(k,0)
        expected+=a*b
        need(expected<=MAX_NUM)
        if constraint in ("one_to_one","one_to_many") and a>1:
            r.add("left_group_exceeds_declared_unique_side",slot)
        if constraint in ("one_to_one","many_to_one") and b>1:
            r.add("right_group_exceeds_declared_unique_side",slot)
        if bool(a)!=bool(b):
            r.add("join_key_unpaired_in_selected_inventories",slot,absent=True)
    observed=num(e["observed_inner_join_rows"])
    r.metrics.update(expected_cartesian_inner_join_rows=expected,observed_inner_join_rows=observed)
    if expected!=observed:
        r.add("observed_join_rows_differ_from_declared_group_product",uncertain=not r.complete)


def key_crosswalk(e: dict[str,Any],r:Review)->None:
    e=obj(e,"source_ids","target_ids","mappings")
    source,target=labels(e["source_ids"]),labels(e["target_ids"])
    sm:dict[str,set[str]]=defaultdict(set); tm:dict[str,set[str]]=defaultdict(set)
    for slot,raw in enumerate(seq(e["mappings"]),1):
        p=obj(raw,"source","target")
        a,b=label(p["source"]),label(p["target"])
        if a not in source or b not in target:
            r.add("crosswalk_identity_unlisted_in_declared_inventory",slot,absent=True)
        sm[a].add(b);tm[b].add(a)
    r.metrics.update(source_identities=len(source),target_identities=len(target),mapped_source_identities=len(sm))
    for slot,a in enumerate(sorted(source),1):
        if not sm[a]:
            r.add("declared_source_identity_unmapped",slot,absent=True)
        if len(sm[a])>1:
            r.add("source_identity_maps_to_multiple_targets",slot)
    for slot,b in enumerate(sorted(target),1):
        if len(tm[b])>1:
            r.add("multiple_source_identities_map_to_one_target",slot)


def balances(e:dict[str,Any],r:Review)->None:
    e=obj(e,"ledgers")
    ledgers=seq(e["ledgers"]); r.metrics["ledger_receipts"]=len(ledgers)
    seen=set()
    for slot,raw in enumerate(ledgers,1):
        p=obj(raw,"identity","unit","opening","movements","closing")
        key=(label(p["identity"]),label(p["unit"])); need(key not in seen);seen.add(key)
        opening=num(p["opening"],-MAX_NUM,MAX_NUM);closing=num(p["closing"],-MAX_NUM,MAX_NUM)
        movements=[num(x,-MAX_NUM,MAX_NUM) for x in seq(p["movements"])]
        calculated=opening+sum(movements)
        if calculated!=closing:
            r.add("recorded_opening_plus_movements_differs_from_closing",slot,uncertain=not r.complete)


def array_layout(e: dict[str, Any], r: Review) -> None:
    e = obj(e, "source", "destination")
    def representation(raw: Any):
        p = obj(raw, "shape", "order", "values")
        shape = seq(p["shape"], 2)
        need(len(shape) == 2)
        rows, columns = (num(x, 1, 5000) for x in shape)
        need(rows * columns <= 5000)
        order = choice(p["order"], ("row-major", "column-major"))
        values = [scalar(x) for x in seq(p["values"])]
        need(len(values) == rows * columns)
        # Convert only flat explicit values into a logical row-major list
        # for comparison; no tensor framework, file reads, inferred reshape.
        logical = [values[row * columns + col if order == "row-major" else col * rows + row]
                   for row in range(rows) for col in range(columns)]
        return (rows, columns), logical
    a, left = representation(e["source"])
    b, right = representation(e["destination"])
    r.metrics.update(source_elements=len(left), destination_elements=len(right))
    if a != b:
        r.add("dense_array_shape_differs_no_reshape_inferred")
        return
    count = 0
    for slot, (x, y) in enumerate(zip(left, right), 1):
        if x != y:
            r.add("logical_dense_array_element_differs_under_declared_storage_order", slot)
            count += 1
    r.metrics["logical_element_mismatches"] = count


def acknowledgments(e:dict[str,Any],r:Review)->None:
    e=obj(e,"sent","acknowledged")
    sent=labels(e["sent"]);acks=Counter(label(x) for x in seq(e["acknowledged"]))
    r.metrics.update(sent_records=len(sent),ack_receipts=sum(acks.values()))
    for slot,key in enumerate(sorted(sent|acks.keys()),1):
        if key not in sent:
            r.add("acknowledgment_without_listed_send",slot,absent=True)
        elif not acks[key]:
            r.add("listed_send_without_acknowledgment",slot,absent=True)
        if acks[key]>1:
            r.add("multiple_recorded_acknowledgments",slot)


def time_bucket(e:dict[str,Any],r:Review)->None:
    e=obj(e,"buckets","assigned")
    def row(raw:Any):
        p=obj(raw,"id","start","end_exclusive")
        a,b=num(p["start"],-MAX_NUM,MAX_NUM),num(p["end_exclusive"],-MAX_NUM,MAX_NUM);need(a<b)
        return label(p["id"]),(a,b)
    buckets=index(e["buckets"],row)
    assigned=seq(e["assigned"])
    r.metrics.update(declared_buckets=len(buckets),assigned_records=len(assigned))
    end=None
    for slot,(a,b) in enumerate(sorted(buckets.values()),1):
        if end is not None and a<end:r.add("declared_time_buckets_overlap",slot)
        end=b if end is None else max(end,b)
    for slot,raw in enumerate(assigned,1):
        p=obj(raw,"bucket","timestamp")
        key,time=label(p["bucket"]),num(p["timestamp"],-MAX_NUM,MAX_NUM)
        if key not in buckets:r.add("assigned_time_bucket_unlisted",slot,absent=True)
        elif not buckets[key][0]<=time<buckets[key][1]:r.add("timestamp_outside_recorded_assigned_bucket",slot)


ISO=re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:0[0-9]|1[0-4]):[0-5][0-9])\Z",re.ASCII)


def _instant(value:Any)->datetime:
    s=label(value,limit=40)
    need(bool(ISO.fullmatch(s)) and not s.endswith("-00:00"))
    if not s.endswith("Z") and s[-5:-3] == "14":
        need(s.endswith("14:00"))
    try:
        stamp=datetime.fromisoformat(s[:-1]+"+00:00" if s.endswith("Z") else s)
        return stamp.astimezone(timezone.utc)
    except (ValueError,OverflowError):
        raise InputError("unsupported or malformed timestamp") from None


def timestamp_roundtrip(e:dict[str,Any],r:Review)->None:
    e=obj(e,"pairs");pairs=seq(e["pairs"]);r.metrics["timestamp_pairs"]=len(pairs)
    for slot,raw in enumerate(pairs,1):
        p=obj(raw,"sent","received")
        a,b=_instant(p["sent"]),_instant(p["received"])
        if a!=b:r.add("different_recorded_instant_after_offset_conversion",slot)


DECIMAL_TEXT=re.compile(r"[+-]?(?:0|[1-9][0-9]{0,39})(?:\.[0-9]{1,40})?\Z",re.ASCII)


def _dec(value:Any)->tuple[Decimal,int,int]:
    s=label(value,limit=84);need(bool(DECIMAL_TEXT.fullmatch(s)))
    try: amount=Decimal(s)
    except InvalidOperation: raise InputError("unsupported or malformed decimal") from None
    whole,_,fraction=s.lstrip("+-").partition(".")
    return amount,len(whole.lstrip("0")),len(fraction)


def decimal_roundtrip(e:dict[str,Any],r:Review)->None:
    e=obj(e,"max_integer_digits","max_fractional_digits","pairs")
    maxint,maxfrac=num(e["max_integer_digits"],1,40),num(e["max_fractional_digits"],0,40)
    pairs=seq(e["pairs"]);r.metrics["decimal_pairs"]=len(pairs)
    for slot,raw in enumerate(pairs,1):
        p=obj(raw,"sent","received")
        a,ai,af=_dec(p["sent"]);b,bi,bf=_dec(p["received"])
        if ai>maxint or af>maxfrac:r.add("sent_decimal_exceeds_declared_target_shape",slot)
        if bi>maxint or bf>maxfrac:r.add("received_decimal_exceeds_declared_target_shape",slot)
        if a!=b:r.add("exact_decimal_value_changed_in_roundtrip",slot)


def unicode_identity(e:dict[str,Any],r:Review)->None:
    e=obj(e,"identities","transform");names=labels(e["identities"])
    mode=choice(e["transform"],("NFC","NFKC","NFC-casefold"))
    groups:dict[str,int]=defaultdict(int)
    for name in names:
        normalized=unicodedata.normalize("NFKC" if mode=="NFKC" else "NFC",name)
        if mode=="NFC-casefold":normalized=unicodedata.normalize("NFC",normalized.casefold())
        groups[normalized]+=1
    r.metrics.update(observed_identities=len(names),transformed_identities=len(groups))
    for slot,key in enumerate(sorted(groups),1):
        if groups[key]>1:r.add("distinct_observed_identities_collide_under_declared_normalization",slot)


WORKFLOWS={"foreign-references":foreign_references,"join-cardinality":join_cardinality,
           "key-crosswalk":key_crosswalk,"balances":balances,"array-layout":array_layout,
           "acknowledgments":acknowledgments,"time-bucket":time_bucket,"timestamp-roundtrip":timestamp_roundtrip,
           "decimal-roundtrip":decimal_roundtrip,"unicode-identity":unicode_identity}
