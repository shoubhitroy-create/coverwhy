"""Recorded test synchronization, virtual-time, cancellation and polling evidence."""
from __future__ import annotations
from typing import Any
from .common import MAX_DETAIL,array,boolean,choice,detail,envelope,fields,identifier,ids,integer,require,result


def synchronization_barrier(body:dict[str,Any])->dict[str,Any]:
    w="synchronization-barrier"
    x=envelope(body,w,("expected_participants","arrival_receipts","release_ms","same_clock","complete"))
    expected=ids(x["expected_participants"]);seen={}
    for raw in array(x["arrival_receipts"]):
        r=fields(raw,("participant","arrived_ms"));n=identifier(r["participant"]);require(n not in seen,"duplicate barrier arrival")
        seen[n]=integer(r["arrived_ms"])
    release=None if x["release_ms"] is None else integer(x["release_ms"])
    scope=boolean(x["same_clock"]);complete=boolean(x["complete"]);known=scope and release is not None
    late={n for n in expected if n in seen and release is not None and known and seen[n]>release}
    missing=set(expected)-set(seen);outside=set(seen)-set(expected)
    early=bool(late or (known and complete and missing))
    release_before=early if known and (early or complete or not missing) else None
    return result(w,{"expected_participants":len(expected),"observed_arrivals":len(seen),
                     "required_arrivals_after_release":len(late) if known else None,
                     "required_arrivals_not_observed":len(missing),"unexpected_arrivals":len(outside),
                     "recorded_release_before_required_arrivals":release_before},
                  ["barrier_released_before_required_arrival_evidence"] if early else [],
                  ["barrier_clock_or_arrival_capture_incomplete"] if not known or not complete or missing or outside else [],
                  {"late_participant_slots":detail(expected,late),"missing_participant_slots":detail(expected,missing)})


def virtual_timer_schedule(body:dict[str,Any])->dict[str,Any]:
    w="virtual-timer-schedule"
    x=envelope(body,w,("scheduled_timers","timer_receipts","final_virtual_tick","same_virtual_clock","drain_due_attested","complete"))
    names=[];due={}
    for raw in array(x["scheduled_timers"]):
        r=fields(raw,("timer","due_tick"));n=identifier(r["timer"]);require(n not in due,"duplicate timer schedule")
        names.append(n);due[n]=integer(r["due_tick"])
    seen={};outside=0
    for raw in array(x["timer_receipts"]):
        r=fields(raw,("timer","fired_tick","cancelled_tick"));n=identifier(r["timer"]);require(n not in seen,"duplicate timer receipt")
        a=None if r["fired_tick"] is None else integer(r["fired_tick"])
        b=None if r["cancelled_tick"] is None else integer(r["cancelled_tick"])
        seen[n]=(a,b)
        if n not in due:outside+=1
    final=integer(x["final_virtual_tick"]);clock=boolean(x["same_virtual_clock"]);drain=boolean(x["drain_due_attested"]);complete=boolean(x["complete"])
    require(all(t is None or t<=final for pair in seen.values() for t in pair),"timer receipt after declared final virtual tick")
    early=set();after_cancel=set();unfired=set();missing=set()
    for n in names:
        if n not in seen:missing.add(n)
        fire,cancel=seen.get(n,(None,None))
        if clock and fire is not None and fire<due[n]:early.add(n)
        if clock and fire is not None and cancel is not None and fire>cancel:after_cancel.add(n)
        # A recorded cancellation at/before the horizon excuses an unfired timer.
        if clock and complete and drain and due[n]<=final and fire is None and cancel is None:unfired.add(n)
    return result(w,{"scheduled_timers":len(names),"recorded_early_fires":len(early) if clock else None,
                     "recorded_fires_after_cancellation":len(after_cancel) if clock else None,
                     "due_timers_without_fire_or_cancellation":len(unfired) if clock and complete and drain else None,
                     "timers_without_receipt":len(missing)},["virtual_timer_contract_conflict"] if early or after_cancel or unfired else [],
                  ["virtual_timer_clock_or_capture_unverified"] if not clock or not complete or outside or (missing and not drain) else [],
                  {"early_timer_slots":detail(names,early),"post_cancellation_slots":detail(names,after_cancel),"due_unfired_slots":detail(names,unfired)})


def cancellation_effects(body:dict[str,Any])->dict[str,Any]:
    w="cancellation-effects"
    x=envelope(body,w,("cancel_receipts","effect_receipts","permitted_cleanup_kinds","same_clock","complete"))
    names=[];cancel={}
    kinds=("cleanup","filesystem_write","network_request","database_write","process_spawn","callback","message")
    allow={choice(k,kinds) for k in ids(x["permitted_cleanup_kinds"])}
    for raw in array(x["cancel_receipts"]):
        r=fields(raw,("operation","cancelled_ms"));n=identifier(r["operation"]);require(n not in cancel,"duplicate cancellation receipt")
        names.append(n);cancel[n]=integer(r["cancelled_ms"])
    scope=boolean(x["same_clock"]);complete=boolean(x["complete"]);late=[];unknown=0;same_tick=0
    for i,raw in enumerate(array(x["effect_receipts"]),1):
        r=fields(raw,("operation","effect","observed_ms","cleanup"));n=identifier(r["operation"])
        event=choice(r["effect"],kinds);t=integer(r["observed_ms"]);cleanup=boolean(r["cleanup"])
        if n not in cancel:unknown+=1;continue
        if scope and t==cancel[n]:same_tick+=1
        if scope and t>cancel[n] and not (cleanup and event in allow):late.append(i)
    return result(w,{"cancelled_operations":len(names),"prohibited_effects_observed_after_cancellation":len(late) if scope else None,
                     "effects_at_same_tick_as_cancellation":same_tick if scope else None,"effect_receipts_without_cancellation":unknown},
                  ["non_cleanup_effect_observed_after_cancellation"] if late else [],
                  ["cancellation_clock_or_effect_evidence_unverified"] if not complete or not scope or unknown or same_tick else [],
                  {"post_cancel_effect_receipt_slots":late[:MAX_DETAIL]})


def teardown_finalization_order(body:dict[str,Any])->dict[str,Any]:
    w="teardown-finalization-order"
    x=envelope(body,w,("registration_order","finalization_receipts","complete"))
    order=ids(x["registration_order"]);expected=set(order);position={n:i for i,n in enumerate(order,1)}
    seen=set();out_of_order=[];unbound=[];failed=[];unknown=0;prior=len(order)+1
    # Explicit LIFO contract: finalizers should run in reverse registration order.
    for i,raw in enumerate(array(x["finalization_receipts"]),1):
        r=fields(raw,("resource","outcome"));n=identifier(r["resource"]);require(n not in seen,"duplicate finalization receipt")
        seen.add(n);state=choice(r["outcome"],("completed","failed","unknown"))
        if n not in expected:unbound.append(i);continue
        if position[n]>prior:out_of_order.append(i)
        prior=min(prior,position[n])
        if state=="failed":failed.append(i)
        if state=="unknown":unknown+=1
    complete=boolean(x["complete"]);missing=expected-seen
    return result(w,{"registered_finalizers":len(order),"recorded_finalization_order_violations":len(out_of_order),
                     "failed_finalizer_receipts":len(failed),"unbound_finalizer_receipts":len(unbound),
                     "registered_finalizers_without_receipt":len(missing),"unknown_finalizer_outcomes":unknown},
                  ["declared_lifo_finalization_contract_conflict"] if out_of_order or failed or unbound else [],
                  ["finalizer_capture_incomplete"] if missing or not complete or unknown else [],
                  {"out_of_order_receipt_slots":out_of_order[:MAX_DETAIL],"failed_finalizer_slots":failed[:MAX_DETAIL],
                   "missing_registration_slots":detail(order,missing)})


def polling_stability(body:dict[str,Any])->dict[str,Any]:
    w="polling-stability"
    x=envelope(body,w,("poll_receipts","deadline_ms","required_consecutive_satisfied","declared_completion","same_clock","complete"))
    deadline=integer(x["deadline_ms"]);needed=integer(x["required_consecutive_satisfied"],1,10_000)
    order=[];last=-1
    for raw in array(x["poll_receipts"]):
        r=fields(raw,("observed_ms","state"));t=integer(r["observed_ms"])
        require(t>last,"poll receipt times must strictly increase")
        last=t;state=choice(r["state"],("satisfied","unsatisfied","unknown"));order.append((t,state))
    conclusion=fields(x["declared_completion"],("state","completed_ms"))
    state=choice(conclusion["state"],("success","timeout","unknown"));finish=None if conclusion["completed_ms"] is None else integer(conclusion["completed_ms"])
    require(state=="unknown" or finish is not None,"known completion requires timestamp")
    scope=boolean(x["same_clock"]);complete=boolean(x["complete"])
    streak=0;at_success=0;unknown=0
    for t,s in order:
        if finish is not None and t>finish:continue
        if t>deadline:continue
        if s=="satisfied":streak+=1
        else:
            streak=0
            if s=="unknown":unknown+=1
        at_success=streak
    usable=scope and complete and unknown==0 and finish is not None
    # Stable condition is the consecutive suffix by completion, not an earlier transient streak.
    premature=usable and finish is not None and state=="success" and (at_success<needed or finish>deadline)
    false_timeout=usable and state=="timeout" and at_success>=needed
    return result(w,{"poll_samples":len(order),"required_consecutive_satisfied":needed,
                     "observed_consecutive_satisfied_at_completion":at_success if usable else None,
                     "declared_success_before_stability":premature if usable else None,
                     "declared_timeout_despite_observed_sustained_condition":false_timeout if usable else None},
                  ["recorded_poll_completion_conflicts_with_stability_contract"] if premature or false_timeout else [],
                  [] if usable else ["poll_capture_or_clock_unverified"])

WORKFLOWS={
"synchronization-barrier":synchronization_barrier,"virtual-timer-schedule":virtual_timer_schedule,
"cancellation-effects":cancellation_effects,"teardown-finalization-order":teardown_finalization_order,
"polling-stability":polling_stability}
