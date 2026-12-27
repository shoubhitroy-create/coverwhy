"""Explicit test-impact bindings, order and concurrency prerequisites."""
from __future__ import annotations
from collections import defaultdict
from typing import Any
from .common import MAX_DETAIL,array,boolean,choice,detail,envelope,fields,identifier,ids,integer,require,result


def _bindings(value:Any)->dict[str,set[str]]:
    edges:set[tuple[str,str]]=set();by:dict[str,set[str]]=defaultdict(set)
    for raw in array(value):
        r=fields(raw,("symbol","test"));key=(identifier(r["symbol"]),identifier(r["test"]))
        require(key not in edges,"duplicate test-to-symbol binding")
        edges.add(key);by[key[0]].add(key[1])
    return by


def changed_symbol_impact(body:dict[str,Any])->dict[str,Any]:
    w="changed-symbol-impact";x=envelope(body,w,("changed_symbols","test_bindings","same_mapping_revision"))
    changed=ids(x["changed_symbols"]);by=_bindings(x["test_bindings"]);scope=boolean(x["same_mapping_revision"])
    changed_set=set(changed)
    tests=set().union(*(by.get(s,set()) for s in changed)) if changed else set()
    return result(w,{"changed_symbols":len(changed),"symbols_with_declared_test_association":sum(bool(by.get(s)) for s in changed),
                     "possibly_impacted_distinct_test_ids":len(tests) if scope else None},
                  [],[] if scope else ["test_symbol_binding_revision_unverified"],
                  {"changed_symbol_slots_with_known_test_counts":[{"symbol_slot":i,"recorded_test_count":len(by[s])} for i,s in enumerate(changed,1) if by.get(s)][:MAX_DETAIL] if scope else [],
                   "matching_binding_input_slots":[i for i,row in enumerate(x["test_bindings"],1) if row["symbol"] in changed_set][:MAX_DETAIL] if scope else []})


def changed_symbol_selection_gaps(body:dict[str,Any])->dict[str,Any]:
    w="changed-symbol-selection-gaps";x=envelope(body,w,("changed_symbols","test_bindings","selected_tests","same_mapping_revision","selection_complete"))
    changed=ids(x["changed_symbols"]);by=_bindings(x["test_bindings"]);selected=set(ids(x["selected_tests"]))
    scope=boolean(x["same_mapping_revision"]);complete=boolean(x["selection_complete"])
    omitted=set();affected=set()
    for s in changed:
        missing=by.get(s,set())-selected
        if missing:omitted.update(missing);affected.add(s)
    usable=scope and complete
    return result(w,{"changed_symbols":len(changed),"omitted_linked_test_ids":len(omitted) if usable else None,
                     "changed_symbols_with_linked_tests_omitted":len(affected) if usable else None},
                  ["linked_impacted_test_not_selected"] if usable and omitted else [],
                  ["mapping_revision_or_selection_incomplete"] if not usable or any(s not in by for s in changed) else [],
                  {"symbol_slots_with_selection_gaps":detail(changed,affected) if usable else []})


def unmapped_changed_symbols(body:dict[str,Any])->dict[str,Any]:
    w="unmapped-changed-symbols";x=envelope(body,w,("changed_symbols","mapping_scope_symbols","test_bindings","mapping_complete"))
    changed=ids(x["changed_symbols"]);scope=set(ids(x["mapping_scope_symbols"]));by=_bindings(x["test_bindings"])
    complete=boolean(x["mapping_complete"]);outside=set(changed)-scope;unmapped={s for s in changed if s in scope and s not in by}
    invalid=set(by)-scope
    return result(w,{"changed_symbols_outside_mapping_scope":len(outside),
                     "in_scope_changed_symbols_without_declared_tests":len(unmapped),"binding_symbols_outside_declared_scope":len(invalid)},
                  ["complete_mapping_has_unbound_changed_symbols"] if complete and unmapped else [],
                  ["mapping_scope_or_completion_unverified"] if outside or invalid or not complete else [],
                  {"unmapped_changed_symbol_slots":detail(changed,unmapped),"outside_scope_symbol_slots":detail(changed,outside)})


def mapping_revision(body:dict[str,Any])->dict[str,Any]:
    w="mapping-revision";x=envelope(body,w,("required_source_revision","required_test_revision","mapping_receipts"))
    src=identifier(x["required_source_revision"]);test=identifier(x["required_test_revision"]);names=[];seen_ids=set();stale=set();unknown=set()
    for raw in array(x["mapping_receipts"]):
        r=fields(raw,("mapping","source_revision","test_revision"));n=identifier(r["mapping"]);require(n not in seen_ids,"duplicate mapping receipt")
        names.append(n);seen_ids.add(n);a=None if r["source_revision"] is None else identifier(r["source_revision"]);b=None if r["test_revision"] is None else identifier(r["test_revision"])
        if a is None or b is None:unknown.add(n)
        elif (a,b)!=(src,test):stale.add(n)
    return result(w,{"mapping_receipts":len(names),"exact_source_test_revision_matches":len(names)-len(stale)-len(unknown),
                     "different_recorded_revision":len(stale),"unverified_revision":len(unknown)},
                  ["impact_binding_revision_mismatch"] if stale else [],
                  ["mapping_revision_evidence_unavailable"] if unknown or not names else [],
                  {"mismatch_mapping_slots":detail(names,stale)})


def impact_witness_plan(body:dict[str,Any])->dict[str,Any]:
    w="impact-witness-plan";x=envelope(body,w,("changed_symbols","test_inventory","test_bindings","maximum_tests","same_mapping_revision"))
    symbols=ids(x["changed_symbols"]);inventory=ids(x["test_inventory"]);by=_bindings(x["test_bindings"])
    limit=integer(x["maximum_tests"],1,200);scope=boolean(x["same_mapping_revision"])
    target=set(symbols);eligible=set(inventory);reverse:dict[str,set[str]]=defaultdict(set)
    for s in target:
        for t in by.get(s,set())&eligible:reverse[t].add(s)
    # Greedy coverage witness under explicit cardinality budget, stable input tie-break.
    require(limit*sum(map(len,reverse.values()))<=2_000_000,"witness selection work exceeds bound")
    remaining=set(target);chosen:list[str]=[];chosen_set:set[str]=set();slots={n:i for i,n in enumerate(inventory,1)}
    if scope:
        for _ in range(limit):
            candidate=max((t for t in reverse if t not in chosen_set),key=lambda t:(len(reverse[t]&remaining),-slots[t]),default=None)
            if candidate is None or not (reverse[candidate]&remaining):break
            chosen.append(candidate);chosen_set.add(candidate);remaining-=reverse[candidate]
    return result(w,{"changed_symbols":len(target),"proposed_witness_tests":len(chosen) if scope else None,
                     "symbols_with_proposed_witness":len(target-remaining) if scope else None,
                     "symbols_without_proposed_witness":len(remaining) if scope else None},
                  [],["witness_mapping_scope_or_budget_incomplete"] if remaining or not scope else [],
                  {"proposed_test_inventory_slots":[slots[t] for t in chosen][:MAX_DETAIL],
                   "remaining_symbol_slots":detail(symbols,remaining) if scope else []})


def test_order_contract(body:dict[str,Any])->dict[str,Any]:
    w="test-order-contract";x=envelope(body,w,("precedence","observed_order","complete"))
    order=ids(x["observed_order"]);positions={n:i for i,n in enumerate(order,1)};seen=set();violations=missing=0
    for raw in array(x["precedence"]):
        r=fields(raw,("before","after"));a,b=identifier(r["before"]),identifier(r["after"])
        require(a!=b and (a,b) not in seen,"invalid duplicate precedence constraint");seen.add((a,b))
        if a not in positions or b not in positions:missing+=1
        elif positions[a]>positions[b]:violations+=1
    complete=boolean(x["complete"])
    return result(w,{"precedence_constraints":len(seen),"observed_order_violations":violations,
                     "constraints_without_both_tests_observed":missing},["declared_test_precedence_violated"] if violations else [],
                  ["execution_order_evidence_incomplete"] if missing or not complete else [])


def order_permutation_outcomes(body:dict[str,Any])->dict[str,Any]:
    w="order-permutation-outcomes";x=envelope(body,w,("baseline","candidate","same_execution_context"))
    def run(value):
        order=[];states={}
        for raw in array(value):
            r=fields(raw,("test","outcome"));n=identifier(r["test"]);require(n not in states,"duplicate test execution")
            order.append(n);states[n]=choice(r["outcome"],("passed","failed","error","skipped","unknown"))
        return order,states
    bo,b=run(x["baseline"]);ao,a=run(x["candidate"]);scope=boolean(x["same_execution_context"])
    permuted=scope and set(bo)==set(ao) and bo!=ao
    mismatches={n for n in set(b)&set(a) if a[n]!=b[n] and "unknown" not in (a[n],b[n])} if permuted else set()
    unknown=sum("unknown" in (a[n],b[n]) for n in set(b)&set(a))
    return result(w,{"same_test_identity_population":set(bo)==set(ao),"different_recorded_order":bo!=ao,
                     "outcomes_changed_under_recorded_permutation":len(mismatches) if permuted else None},
                  ["recorded_permutation_outcome_disagreement"] if mismatches else [],
                  ["permutation_or_context_unverified"] if not permuted or unknown else [],
                  {"candidate_outcome_disagreement_slots":detail(ao,mismatches)})


def prerequisite_readiness(body:dict[str,Any])->dict[str,Any]:
    w="prerequisite-readiness";x=envelope(body,w,("requirements","prerequisite_receipts","test_launches","same_clock"))
    req:dict[str,set[str]]=defaultdict(set);seen=set()
    for raw in array(x["requirements"]):
        r=fields(raw,("test","prerequisite"));a,b=identifier(r["test"]),identifier(r["prerequisite"])
        require((a,b) not in seen,"duplicate prerequisite edge");seen.add((a,b));req[a].add(b)
    receipts={}
    for raw in array(x["prerequisite_receipts"]):
        r=fields(raw,("id","state","completed_ms"));n=identifier(r["id"]);require(n not in receipts,"duplicate prerequisite receipt")
        t=None if r["completed_ms"] is None else integer(r["completed_ms"])
        receipts[n]=(choice(r["state"],("success","failed","unknown","cancelled")),t)
    launches=[]
    for raw in array(x["test_launches"]):
        r=fields(raw,("test","started_ms"));launches.append((identifier(r["test"]),integer(r["started_ms"])))
    require(sum(len(req.get(n,set())) for n,_ in launches)<=160_000,"prerequisite relation expansion exceeds bound")
    scope=boolean(x["same_clock"]);bad=late=missing=0
    for n,start in launches:
        for prereq in req.get(n,set()):
            rec=receipts.get(prereq)
            if rec is None or rec[0]=="unknown" or rec[1] is None:missing+=1;continue
            if scope and rec[1]>start:late+=1
            elif scope and rec[0]!="success":bad+=1
    return result(w,{"recorded_launches":len(launches),"launch_prerequisite_checks_unverified":missing,
                     "prerequisite_completed_after_launch":late if scope else None,
                     "launch_with_adverse_completed_prerequisite":bad if scope else None},
                  ["test_launched_before_successful_prerequisite"] if late or bad else [],
                  ["prerequisite_clock_or_receipt_unverified"] if missing or not scope else [])


def exclusive_resource_overlap(body:dict[str,Any])->dict[str,Any]:
    w="exclusive-resource-overlap";x=envelope(body,w,("exclusive_resources","interval_receipts","same_clock"))
    resources=set(ids(x["exclusive_resources"]));groups:dict[str,list[tuple[int,int,int]]]=defaultdict(list)
    for slot,raw in enumerate(array(x["interval_receipts"]),1):
        r=fields(raw,("resource","test","start_ms","end_ms"));resource=identifier(r["resource"]);identifier(r["test"])
        start=integer(r["start_ms"]);end=integer(r["end_ms"]);require(end>=start,"negative resource interval")
        if resource in resources and end>start:groups[resource].append((start,end,slot))
    scope=boolean(x["same_clock"]);conflicts: list[dict[str,Any]]=[];total=0
    if scope:
        for group in groups.values():
            end=-1;last_slot=0
            for a,b,slot in sorted(group):
                if a<end:
                    total+=1
                    if len(conflicts)<MAX_DETAIL:conflicts.append({"receipt_slots":[last_slot,slot],"overlap_ms":min(end,b)-a})
                if b>end:end=b;last_slot=slot
    return result(w,{"exclusive_resources_with_records":len(groups),"overlapping_receipts":total if scope else None},
                  ["exclusive_test_resource_intervals_overlap"] if total else [],[] if scope else ["resource_interval_clock_unverified"],
                  {"overlapping_interval_witnesses":conflicts})


def test_isolation_partition(body:dict[str,Any])->dict[str,Any]:
    w="test-isolation-partition";x=envelope(body,w,("concurrent_batches","incompatible_test_pairs"))
    groups:dict[str,set[int]]=defaultdict(set)
    for slot,raw in enumerate(array(x["concurrent_batches"]),1):
        for test in ids(raw):groups[test].add(slot)
    pairs=set();conflicts=[];work=0
    for raw in array(x["incompatible_test_pairs"]):
        pair=ids(raw);require(len(pair)==2,"expected distinct incompatible test pair");key=tuple(sorted(pair))
        require(key not in pairs,"duplicate incompatibility pair");pairs.add(key)
        work+=min(len(groups.get(pair[0],set())),len(groups.get(pair[1],set())))
        require(work<=160_000,"concurrent pair expansion exceeds bound")
        intersect=groups.get(pair[0],set())&groups.get(pair[1],set())
        if intersect:conflicts.append({"pair_slot":len(pairs),"overlapping_batch_slots":sorted(intersect)[:MAX_DETAIL]})
    return result(w,{"declared_incompatible_pairs":len(pairs),"pairs_assigned_concurrently":len(conflicts)},
                  ["incompatible_tests_assigned_same_concurrent_batch"] if conflicts else [],[],{"conflicts":conflicts[:MAX_DETAIL]})

WORKFLOWS={
"changed-symbol-impact":changed_symbol_impact,"changed-symbol-selection-gaps":changed_symbol_selection_gaps,
"unmapped-changed-symbols":unmapped_changed_symbols,"mapping-revision":mapping_revision,"impact-witness-plan":impact_witness_plan,
"test-order-contract":test_order_contract,"order-permutation-outcomes":order_permutation_outcomes,
"prerequisite-readiness":prerequisite_readiness,"exclusive-resource-overlap":exclusive_resource_overlap,
"test-isolation-partition":test_isolation_partition}
