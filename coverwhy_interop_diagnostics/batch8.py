"""Explicit data-governance, calendar and concurrent interchange receipts."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import re
from typing import Any

from .core import MAX_NUM, InputError, Review, boolean, choice, digest, index, label, labels, need, num, obj, seq


def export_projection(e:dict[str,Any],r:Review)->None:
    e=obj(e,"field_policy","output_inventory")
    def expected(raw:Any):
        p=obj(raw,"field","permitted_disposition")
        return label(p["field"]),choice(p["permitted_disposition"],("retain","redact","omit"))
    def actual(raw:Any):
        p=obj(raw,"field","recorded_disposition")
        return label(p["field"]),choice(p["recorded_disposition"],("retain","redact","unknown"))
    policy=index(e["field_policy"],expected);output=index(e["output_inventory"],actual)
    r.metrics.update(declared_field_policy_entries=len(policy),output_inventory_fields=len(output))
    for slot,key in enumerate(sorted(output),1):
        if key not in policy:r.add("exported_field_has_no_declared_projection_policy",slot,absent=True)
        elif output[key]=="unknown":r.add("exported_field_disposition_unknown",slot,uncertain=True)
        elif policy[key]=="omit" or policy[key]=="redact" and output[key]=="retain":
            r.add("recorded_output_field_disposition_conflicts_with_projection_policy",slot)


def record_retention(e:dict[str,Any],r:Review)->None:
    e=obj(e,"as_of","records")
    instant=num(e["as_of"]);rows=seq(e["records"]);r.metrics["record_retention_receipts"]=len(rows)
    seen=set()
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"id","expires_at","hold","state")
        key=label(p["id"]);need(key not in seen);seen.add(key)
        expiry=num(p["expires_at"])
        hold=boolean(p["hold"]);state=choice(p["state"],("present","removed","unknown"))
        if state=="unknown":r.add("record_retention_state_unrecorded",slot,uncertain=True)
        elif state=="present" and expiry<=instant and not hold:r.add("record_still_present_after_declared_expiry_without_hold",slot)
        elif state=="removed" and hold:r.add("record_marked_removed_while_declared_hold_active",slot)


def tombstone_projection(e:dict[str,Any],r:Review)->None:
    e=obj(e,"source_tombstones","projections")
    tombstones=labels(e["source_tombstones"])
    def projection(raw:Any):
        p=obj(raw,"projection","visible_ids","observed_tombstones")
        return label(p["projection"]),(labels(p["visible_ids"]),labels(p["observed_tombstones"]))
    projections=index(e["projections"],projection,128)
    r.metrics.update(declared_source_tombstones=len(tombstones),selected_projections=len(projections))
    for slot,k in enumerate(sorted(projections),1):
        visible,observed=projections[k]
        if visible&tombstones:r.add("source_tombstoned_identity_still_visible_in_projection",slot)
        if tombstones-observed:r.add("source_tombstone_unlisted_in_projection_receipt",slot,absent=True)
        if observed&visible:r.add("same_identity_recorded_as_visible_and_tombstoned",slot)


def declared_purpose(e:dict[str,Any],r:Review)->None:
    e=obj(e,"policies","use_receipts")
    def policy(raw:Any):
        p=obj(raw,"data_class","allowed_purposes")
        return label(p["data_class"]),labels(p["allowed_purposes"],256)
    rules=index(e["policies"],policy)
    uses=seq(e["use_receipts"]);r.metrics.update(declared_class_policies=len(rules),recorded_class_use_receipts=len(uses))
    for slot,raw in enumerate(uses,1):
        p=obj(raw,"data_class","purpose")
        category=label(p["data_class"]);purpose=label(p["purpose"])
        if category not in rules:r.add("recorded_data_class_use_policy_unlisted",slot,absent=True)
        elif purpose not in rules[category]:r.add("recorded_use_purpose_not_in_declared_class_policy",slot)


def offset_schedule(e:dict[str,Any],r:Review)->None:
    e=obj(e,"utc_intervals","wall_time_receipts")
    intervals=[]
    for raw in seq(e["utc_intervals"],256):
        p=obj(raw,"utc_start","utc_end_exclusive","offset_seconds")
        a,b=num(p["utc_start"],-MAX_NUM,MAX_NUM),num(p["utc_end_exclusive"],-MAX_NUM,MAX_NUM)
        need(a<b);intervals.append((a,b,num(p["offset_seconds"],-86400,86400)))
    intervals.sort()
    need(all(b<=c for (_,b,_),(c,_,_) in zip(intervals,intervals[1:])))
    rows=seq(e["wall_time_receipts"]);need(len(rows)*len(intervals)<=200000)
    r.metrics.update(declared_offset_intervals=len(intervals),wall_time_receipts=len(rows))
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"wall_seconds","chosen_utc_seconds")
        wall=num(p["wall_seconds"],-MAX_NUM,MAX_NUM)
        chosen=num(p["chosen_utc_seconds"],-MAX_NUM,MAX_NUM) if p["chosen_utc_seconds"] is not None else None
        candidates=[wall-offset for a,b,offset in intervals if a<=wall-offset<b]
        if not candidates:r.add("wall_time_has_no_matching_utc_interval_in_schedule",slot,absent=True)
        elif len(candidates)>1 and chosen is None:r.add("wall_time_ambiguous_without_recorded_disambiguation",slot,uncertain=True)
        if chosen is not None and chosen not in candidates:r.add("chosen_utc_time_inconsistent_with_declared_offset_schedule",slot,absent=True)


def numeric_dialect(e:dict[str,Any],r:Review)->None:
    e=obj(e,"producer_dialect","consumer_dialect","tokens")
    def dialect(raw:Any):
        p=obj(raw,"decimal_separator","group_separator")
        decimal=choice(p["decimal_separator"],(".",","))
        group=choice(p["group_separator"],(".",",","space","none"))
        need(decimal!=group)
        return decimal," " if group=="space" else "" if group=="none" else group
    producer,consumer=dialect(e["producer_dialect"]),dialect(e["consumer_dialect"])
    def parse(token:str,dialect):
        point,group=dialect
        sign=""
        if token.startswith(("+","-")):sign,token=token[0],token[1:]
        pieces=token.split(point)
        if len(pieces)>2:return None
        whole=pieces[0];fraction=pieces[1] if len(pieces)==2 else None
        if not whole or fraction is not None and not re.fullmatch(r"[0-9]+",fraction):return None
        groups=whole.split(group) if group else [whole]
        if not all(re.fullmatch(r"[0-9]+",g) for g in groups):return None
        if len(groups)>1 and (len(groups[0])>3 or any(len(g)!=3 for g in groups[1:])):return None
        try:return Decimal(sign+"".join(groups)+("."+fraction if fraction is not None else ""))
        except InvalidOperation:return None
    tokens=seq(e["tokens"]);r.metrics["locale_numeric_tokens"]=len(tokens)
    for slot,raw in enumerate(tokens,1):
        v=label(raw,limit=80)
        a,b=parse(v,producer),parse(v,consumer)
        if a is None or b is None:r.add("numeric_token_incompatible_with_one_declared_dialect",slot)
        elif a!=b:r.add("locale_numeric_token_interpreted_as_different_exact_value",slot)


def calendar_offset(e:dict[str,Any],r:Review)->None:
    e=obj(e,"nonworking_weekdays","nonworking_dates","receipts")
    weekdays=set(num(v,0,6) for v in seq(e["nonworking_weekdays"],7));need(len(weekdays)<7)
    def day(value:Any)->date:
        s=label(value,limit=10)
        try:d=date.fromisoformat(s)
        except ValueError:raise InputError("invalid explicit calendar date") from None
        need(d.isoformat()==s);return d
    holidays={day(v) for v in seq(e["nonworking_dates"],1000)}
    rows=seq(e["receipts"],256);r.metrics["calendar_offset_receipts"]=len(rows)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"start","business_days","expected_result")
        start,expected=day(p["start"]),day(p["expected_result"])
        n=num(p["business_days"],0,366);work=0;cur=start
        try:
            while n:
                cur+=timedelta(days=1);work+=1;need(work<=4000)
                if cur.weekday() not in weekdays and cur not in holidays:n-=1
        except OverflowError:raise InputError("calendar date outside supported range") from None
        if cur!=expected:r.add("recorded_business_day_offset_differs_from_explicit_calendar",slot)


def relative_order(e:dict[str,Any],r:Review)->None:
    e=obj(e,"producer_order","consumer_order")
    a,b=([label(v) for v in seq(e[k])] for k in ("producer_order","consumer_order"))
    need(len(a)==len(set(a)) and len(b)==len(set(b)))
    common=set(a)&set(b)
    shared_a=[k for k in a if k in common];shared_b=[k for k in b if k in common]
    r.metrics.update(producer_ids=len(a),consumer_ids=len(b),common_ids=len(common))
    if set(a)!=set(b):r.add("ordered_inventory_scope_differs",uncertain=True)
    if shared_a!=shared_b:r.add("relative_order_of_common_identities_changed")


def sampling_quotas(e:dict[str,Any],r:Review)->None:
    e=obj(e,"quota_ranges","sample_counts")
    def quota(raw:Any):
        p=obj(raw,"stratum","min_count","max_count")
        a,b=num(p["min_count"]),num(p["max_count"]);need(a<=b)
        return label(p["stratum"]),(a,b)
    def observed(raw:Any):
        p=obj(raw,"stratum","count")
        return label(p["stratum"]),num(p["count"])
    declared,actual=index(e["quota_ranges"],quota),index(e["sample_counts"],observed)
    r.metrics.update(declared_strata=len(declared),observed_strata=len(actual))
    for slot,k in enumerate(sorted(declared.keys()|actual.keys()),1):
        if k not in declared or k not in actual:r.add("stratum_quota_or_observation_unlisted",slot,absent=True)
        elif not declared[k][0]<=actual[k]<=declared[k][1]:
            r.add("observed_sample_count_outside_explicit_stratum_quota",slot,uncertain=not r.complete)


def three_way_fields(e:dict[str,Any],r:Review)->None:
    e=obj(e,"base","left","right")
    def row(raw:Any):
        p=obj(raw,"key","fingerprint")
        return label(p["key"]),digest(p["fingerprint"])
    base,left,right=(index(e[k],row) for k in ("base","left","right"))
    r.metrics.update(base_fields=len(base),left_fields=len(left),right_fields=len(right))
    for slot,key in enumerate(sorted(base.keys()|left.keys()|right.keys()),1):
        a,b,c=base.get(key),left.get(key),right.get(key)
        if b!=a and c!=a and b!=c:
            r.add("both_sides_changed_same_field_to_different_recorded_states",slot,
                  uncertain=not r.complete and None in (a,b,c))


WORKFLOWS={"export-projection":export_projection,"record-retention":record_retention,
           "tombstone-projection":tombstone_projection,"declared-purpose":declared_purpose,
           "offset-schedule":offset_schedule,"numeric-dialect":numeric_dialect,"calendar-offset":calendar_offset,
           "relative-order":relative_order,"sampling-quotas":sampling_quotas,"three-way-fields":three_way_fields}
