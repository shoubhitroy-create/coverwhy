"""Multi-shard test evidence and declared fixture lifecycles."""
from __future__ import annotations
from collections import Counter,defaultdict
from typing import Any
from .common import MAX_DETAIL,array,boolean,choice,detail,envelope,fields,identifier,ids,integer,require,result
OUTCOMES=("passed","failed","error","skipped","unknown")


def _counts(value:Any)->dict[str,int]:
    r=fields(value,OUTCOMES)
    return {k:integer(r[k],hi=10**7) for k in OUTCOMES}


def junit_shard_rollup(body:dict[str,Any])->dict[str,Any]:
    w="junit-shard-rollup";x=envelope(body,w,("expected_shards","shard_totals","aggregate_totals","nonoverlap_attested"))
    expected=ids(x["expected_shards"]);seen={};complete=True;total=Counter({k:0 for k in OUTCOMES})
    for raw in array(x["shard_totals"]):
        r=fields(raw,("shard","complete","counts"));n=identifier(r["shard"]);require(n not in seen,"duplicate shard total receipt")
        seen[n]=_counts(r["counts"]);complete &= boolean(r["complete"]);total.update(seen[n])
    aggregate=_counts(x["aggregate_totals"]);scope=boolean(x["nonoverlap_attested"])
    comparable=complete and scope and set(seen)==set(expected)
    delta={k:aggregate[k]-total[k] for k in OUTCOMES} if comparable else None
    return result(w,{"expected_shards":len(expected),"missing_shards":len(set(expected)-set(seen)),
                     "unexpected_shards":len(set(seen)-set(expected)),"aggregate_reconciled":not any(delta.values()) if delta is not None else None,
                     "aggregate_minus_child_counts":delta},["aggregate_test_totals_disagree_with_child_receipts"] if delta and any(delta.values()) else [],
                  [] if comparable else ["rollup_shard_completeness_or_nonoverlap_unverified"])


def test_shard_collision(body:dict[str,Any])->dict[str,Any]:
    w="test-shard-collision";x=envelope(body,w,("shards","identity_scope_comparable"))
    attested=boolean(x["identity_scope_comparable"]);seen=set();by:dict[str,list[tuple[int,str]]]=defaultdict(list);partial=0
    for slot,raw in enumerate(array(x["shards"]),1):
        r=fields(raw,("id","complete","outcomes"));n=identifier(r["id"]);require(n not in seen,"duplicate shard")
        seen.add(n);partial+=int(not boolean(r["complete"]));local=set()
        for entry in array(r["outcomes"]):
            o=fields(entry,("test","outcome"));key=identifier(o["test"]);require(key not in local,"duplicate test outcome inside shard")
            local.add(key);by[key].append((slot,choice(o["outcome"],OUTCOMES)))
    overlap=[xs for xs in by.values() if len(xs)>1] if attested else []
    conflicts=sum(len({s for _,s in xs if s!="unknown"})>1 for xs in overlap)
    uncertain_overlap=sum(any(s=="unknown" for _,s in xs) for xs in overlap)
    return result(w,{"shards":len(seen),"observed_test_identities":len(by),"cross_shard_collisions":len(overlap) if attested else None,
                     "collisions_with_disagreeing_outcomes":conflicts if attested else None,
                     "collisions_with_unverified_outcomes":uncertain_overlap if attested else None},
                  ["same_test_identity_reported_by_multiple_shards"] if overlap else [],
                  ["identity_scope_or_shard_evidence_unverified"] if not attested or partial or uncertain_overlap else [],
                  {"colliding_shard_slots":[sorted(slot for slot,_ in xs) for xs in overlap[:MAX_DETAIL]]})


def _units(value:Any)->tuple[set[str],set[str]]:
    r=fields(value,("measured","covered"));measured=set(ids(r["measured"]));covered=set(ids(r["covered"]))
    require(covered<=measured,"covered unit outside measured inventory");return measured,covered


def _coverage_receipts(value:Any)->tuple[list[str],dict[str,tuple[bool,set[str],set[str]]]]:
    names=[];rows={}
    for raw in array(value):
        r=fields(raw,("shard","complete","units"));n=identifier(r["shard"]);require(n not in rows,"duplicate coverage shard")
        names.append(n);m,c=_units(r["units"]);rows[n]=(boolean(r["complete"]),m,c)
    return names,rows


def coverage_shard_union(body:dict[str,Any])->dict[str,Any]:
    w="coverage-shard-union";x=envelope(body,w,("expected_shards","receipts","aggregate_units","same_unit_identity_scope"))
    expected=set(ids(x["expected_shards"]));names,rows=_coverage_receipts(x["receipts"]);scope=boolean(x["same_unit_identity_scope"])
    agg_m,agg_c=_units(x["aggregate_units"])
    complete=scope and set(rows)==expected and all(v[0] for v in rows.values())
    measured=set().union(*(m for _,m,_ in rows.values()));covered=set().union(*(c for _,_,c in rows.values()))
    delta={"measured_missing_in_aggregate":len(measured-agg_m),"measured_extra_in_aggregate":len(agg_m-measured),
           "covered_missing_in_aggregate":len(covered-agg_c),"covered_extra_in_aggregate":len(agg_c-covered)} if complete else None
    return result(w,{"receipts":len(names),"missing_shards":len(expected-set(rows)),
                     "observed_union_measured":len(measured) if scope else None,"observed_union_covered":len(covered) if scope else None,"verified_scope_difference_counts":delta},
                  ["coverage_aggregate_disagrees_with_shard_unit_union"] if delta and any(delta.values()) else [],
                  [] if complete else ["coverage_shard_scope_or_completion_unverified"])


def coverage_shard_contribution(body:dict[str,Any])->dict[str,Any]:
    w="coverage-shard-contribution";x=envelope(body,w,("expected_shards","receipts","same_unit_identity_scope"))
    expected=set(ids(x["expected_shards"]));names,rows=_coverage_receipts(x["receipts"]);scope=boolean(x["same_unit_identity_scope"])
    complete=scope and set(rows)==expected and all(v[0] for v in rows.values())
    hit_count:Counter[str]=Counter();measured_count:Counter[str]=Counter()
    for _,m,c in rows.values():hit_count.update(c);measured_count.update(m)
    contributions=[{"shard_slot":i,"uniquely_covered_units":sum(hit_count[t]==1 for t in rows[n][2]),
                    "uniquely_measured_units":sum(measured_count[t]==1 for t in rows[n][1])}
                   for i,n in enumerate(names,1)] if complete else []
    return result(w,{"receipts":len(rows),"complete_comparable_shard_population":complete,
                     "shards_with_uniquely_covered_units":sum(bool(r["uniquely_covered_units"]) for r in contributions) if complete else None},
                  [],[] if complete else ["unique_contribution_requires_complete_comparable_population"],
                  {"contributions":contributions[:MAX_DETAIL]})


def runner_exit_contract(body:dict[str,Any])->dict[str,Any]:
    w="runner-exit-contract";x=envelope(body,w,("runner_exit_code","test_outcomes","report_complete","zero_exit_requires_no_adverse"))
    code=integer(x["runner_exit_code"],0,255);counts=_counts(x["test_outcomes"]);complete=boolean(x["report_complete"])
    policy=boolean(x["zero_exit_requires_no_adverse"]);adverse=counts["failed"]+counts["error"]
    conflict=code==0 and policy and adverse>0
    return result(w,{"recorded_process_exit":code,"reported_adverse_test_outcomes":adverse,
                     "zero_exit_policy_conflict":conflict},["zero_process_exit_conflicts_with_declared_outcome_policy"] if conflict else [],
                  ["test_report_or_exit_policy_incomplete"] if not complete or not policy or counts["unknown"] else [])


def selected_execution_accounting(body:dict[str,Any])->dict[str,Any]:
    w="selected-execution-accounting";x=envelope(body,w,("selected_tests","test_outcomes","complete_execution_receipt"))
    selected=ids(x["selected_tests"]);seen={}
    for raw in array(x["test_outcomes"]):
        r=fields(raw,("test","outcome"));n=identifier(r["test"]);require(n not in seen,"duplicate execution outcome")
        seen[n]=choice(r["outcome"],OUTCOMES)
    complete=boolean(x["complete_execution_receipt"]);missing=set(selected)-set(seen);extras=set(seen)-set(selected)
    return result(w,{"selected_tests":len(selected),"selected_with_outcomes":len(set(selected)&set(seen)),
                     "selected_without_outcome":len(missing),"outcomes_outside_selection":len(extras),
                     "selected_skipped":sum(seen.get(n)=="skipped" for n in selected)},
                  ["collection_to_execution_identity_gap"] if extras or (missing and complete) else [],
                  ["execution_receipt_incomplete"] if not complete or missing else [],
                  {"selected_without_outcome_slots":detail(selected,missing)})


def shard_intervals(body:dict[str,Any])->dict[str,Any]:
    w="shard-intervals";x=envelope(body,w,("intervals","same_clock","complete"))
    events: list[tuple[int,int]]=[];seen=set();summed=0
    for raw in array(x["intervals"]):
        r=fields(raw,("shard","start_ms","end_ms"));n=identifier(r["shard"]);require(n not in seen,"duplicate shard interval")
        seen.add(n);start=integer(r["start_ms"]);end=integer(r["end_ms"]);require(end>=start,"negative shard interval")
        if end>start:events.extend(((start,1),(end,-1)))
        summed+=end-start
        require(summed <= 2**53-1, "summed interval duration exceeds exact JSON integer range")
    compare=boolean(x["same_clock"]) and boolean(x["complete"])
    active=peak=union=overlap=0;last=0
    if compare:
        for t,delta in sorted(events):
            gap=t-last
            if active:union+=gap
            if active>1:overlap+=gap
            active+=delta;peak=max(peak,active);last=t
    return result(w,{"recorded_shards":len(seen),"summed_shard_elapsed_ms":summed,
                     "observed_active_union_ms":union if compare else None,"observed_simultaneously_active_ms":overlap if compare else None,
                     "peak_simultaneous_shards":peak if compare else None},[],[] if compare else ["clock_or_interval_population_unverified"])


def fixture_cleanup(body:dict[str,Any])->dict[str,Any]:
    w="fixture-cleanup";x=envelope(body,w,("events","complete"))
    active: dict[str,int]={};unmatched=duplicate=0;names: list[str]=[]
    for raw in array(x["events"]): # explicitly ordered event stream
        r=fields(raw,("resource","event"));n=identifier(r["resource"]);event=choice(r["event"],("acquire","release"))
        if event=="acquire":
            if n in active:duplicate+=1
            else:names.append(n);active[n]=len(names)
        elif n not in active:unmatched+=1
        else:del active[n]
    complete=boolean(x["complete"])
    return result(w,{"acquisition_slots":len(names),"release_without_observed_acquisition":unmatched,
                     "duplicate_active_acquisition":duplicate,"resources_without_observed_release":len(active)},
                  ["resource_lifecycle_conflicting_records"] if duplicate or (complete and (active or unmatched)) else [],
                  ["resource_lifecycle_receipt_incomplete"] if not complete else [],
                  {"unreleased_acquisition_slots":sorted(active.values())[:MAX_DETAIL]})


def fixture_scope(body:dict[str,Any])->dict[str,Any]:
    w="fixture-scope";x=envelope(body,w,("fixture_policy","fixture_uses","complete"))
    policy={}
    for raw in array(x["fixture_policy"]):
        r=fields(raw,("fixture","scope"));n=identifier(r["fixture"]);require(n not in policy,"duplicate fixture policy")
        policy[n]=choice(r["scope"],("test","suite","session"))
    bindings:dict[tuple[str,str],set[tuple[str,...]]]=defaultdict(set);unknown=0
    for raw in array(x["fixture_uses"]):
        r=fields(raw,("fixture","instance","test","suite","session"));f=identifier(r["fixture"]);instance=identifier(r["instance"])
        context={key:identifier(r[key]) for key in ("test","suite","session")}
        if f not in policy:unknown+=1;continue
        # Scope names may be reused by independent suites/sessions. Retain
        # the entire declared enclosing context rather than collapsing to a
        # leaf name shared across invocations.
        scope_keys={"session":("session",),"suite":("session","suite"),"test":("session","suite","test")}
        bindings[f,instance].add(tuple(context[key] for key in scope_keys[policy[f]]))
    conflicts=sum(len(keys)>1 for keys in bindings.values());complete=boolean(x["complete"])
    return result(w,{"declared_fixture_types":len(policy),"observed_fixture_instances":len(bindings),
                     "instances_reused_across_declared_scope":conflicts,"uses_without_policy":unknown},
                  ["fixture_instance_reused_across_declared_scope"] if conflicts else [],
                  ["fixture_scope_evidence_incomplete"] if unknown or not complete else [])


def setup_teardown_outcomes(body:dict[str,Any])->dict[str,Any]:
    w="setup-teardown-outcomes";x=envelope(body,w,("phase_receipts","required_phases"))
    phases={choice(p,("setup","body","teardown")) for p in ids(x["required_phases"])}
    require(phases,"no required lifecycle phases");names=[];rows:dict[str,dict[str,str]]=defaultdict(dict)
    for raw in array(x["phase_receipts"]):
        r=fields(raw,("test","phase","outcome"));n=identifier(r["test"]);phase=choice(r["phase"],("setup","body","teardown"))
        if n not in rows:names.append(n)
        require(phase not in rows[n],"duplicate test phase receipt");rows[n][phase]=choice(r["outcome"],OUTCOMES)
    setup_fail={n for n,ph in rows.items() if ph.get("setup") in ("failed","error")}
    teardown_fail={n for n,ph in rows.items() if ph.get("teardown") in ("failed","error")}
    missing={n for n,ph in rows.items() if phases-set(ph)}
    body_pass_teardown_failure={n for n in teardown_fail if rows[n].get("body")=="passed"}
    return result(w,{"tests_with_phase_receipts":len(names),"setup_adverse":len(setup_fail),"teardown_adverse":len(teardown_fail),
                     "passed_body_with_adverse_teardown":len(body_pass_teardown_failure),"required_phases_missing":len(missing)},
                  ["test_lifecycle_phase_reported_adverse"] if setup_fail or teardown_fail else [],
                  ["required_lifecycle_phase_receipt_missing"] if missing else [],
                  {"passed_body_adverse_teardown_slots":detail(names,body_pass_teardown_failure)})

WORKFLOWS={
"junit-shard-rollup":junit_shard_rollup,"test-shard-collision":test_shard_collision,
"coverage-shard-union":coverage_shard_union,"coverage-shard-contribution":coverage_shard_contribution,
"runner-exit-contract":runner_exit_contract,"selected-execution-accounting":selected_execution_accounting,
"shard-intervals":shard_intervals,"fixture-cleanup":fixture_cleanup,"fixture-scope":fixture_scope,
"setup-teardown-outcomes":setup_teardown_outcomes}
