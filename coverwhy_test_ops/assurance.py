"""Explicit harness controls, failure review and probabilistic trial evidence."""
from __future__ import annotations
from collections import defaultdict
from typing import Any
from .common import array,boolean,choice,detail,envelope,fields,fingerprint,identifier,ids,integer,require,result


def harness_controls(body:dict[str,Any])->dict[str,Any]:
    w="harness-controls";x=envelope(body,w,("controls","receipts","same_harness_context"))
    names=[];expected={}
    for raw in array(x["controls"]):
        r=fields(raw,("id","expected"));n=identifier(r["id"]);require(n not in expected,"duplicate harness control")
        names.append(n);expected[n]=choice(r["expected"],("pass","fail"))
    observed={}
    for raw in array(x["receipts"]):
        r=fields(raw,("id","observed"));n=identifier(r["id"]);require(n not in observed,"duplicate harness control receipt")
        observed[n]=choice(r["observed"],("pass","fail","unknown","not_run"))
    scope=boolean(x["same_harness_context"]);missed={n for n in names if observed.get(n) not in ("pass","fail")}
    false_green={n for n in names if scope and expected[n]=="fail" and observed.get(n)=="pass"}
    false_red={n for n in names if scope and expected[n]=="pass" and observed.get(n)=="fail"}
    return result(w,{"declared_controls":len(names),"negative_controls_reported_pass":len(false_green) if scope else None,
                     "positive_controls_reported_fail":len(false_red) if scope else None,"controls_missing_or_unknown":len(missed)},
                  ["harness_control_outcome_conflict"] if false_green or false_red else [],
                  ["harness_control_evidence_unverified"] if missed or not scope or set(observed)-set(expected) else [],
                  {"false_green_control_slots":detail(names,false_green),"false_red_control_slots":detail(names,false_red)})


def fault_detection(body:dict[str,Any])->dict[str,Any]:
    w="fault-detection";x=envelope(body,w,("planned_fault_scenarios","fault_receipts"))
    names=[];required={}
    for raw in array(x["planned_fault_scenarios"]):
        r=fields(raw,("scenario","expected_detector"));n=identifier(r["scenario"]);require(n not in required,"duplicate fault scenario")
        names.append(n);required[n]=identifier(r["expected_detector"])
    seen={};missed=set();unknown=set();detected=set()
    for raw in array(x["fault_receipts"]):
        r=fields(raw,("scenario","injection_state","detector","detector_outcome"));n=identifier(r["scenario"]);require(n not in seen,"duplicate fault receipt")
        seen[n]=True;state=choice(r["injection_state"],("recorded_injected","not_injected","unknown"))
        detector=None if r["detector"] is None else identifier(r["detector"])
        outcome=choice(r["detector_outcome"],("detected","not_detected","unknown"))
        if n not in required or state!="recorded_injected" or detector!=required[n] or outcome=="unknown":unknown.add(n)
        elif outcome=="detected":detected.add(n)
        else:missed.add(n)
    absent=set(names)-set(seen)
    return result(w,{"planned_fault_scenarios":len(names),"recorded_injected_and_detected":len(detected),
                     "recorded_injected_but_not_detected":len(missed),"missing_fault_receipts":len(absent),
                     "unverified_fault_or_detector_receipts":len(unknown)},
                  ["injected_fault_not_detected_by_expected_detector"] if missed else [],
                  ["fault_injection_or_detector_evidence_unverified"] if absent or unknown else [],
                  {"undetected_scenario_slots":detail(names,missed)})


def fault_restoration(body:dict[str,Any])->dict[str,Any]:
    w="fault-restoration";x=envelope(body,w,("required_restorations","state_receipts","same_resource_scope"))
    names=[];expected={}
    for raw in array(x["required_restorations"]):
        r=fields(raw,("resource","baseline_sha256"));n=identifier(r["resource"]);require(n not in expected,"duplicate restoration resource")
        names.append(n);expected[n]=fingerprint(r["baseline_sha256"])
    seen={}
    for raw in array(x["state_receipts"]):
        r=fields(raw,("resource","after_fault_sha256","after_restore_sha256"));n=identifier(r["resource"]);require(n not in seen,"duplicate restoration receipt")
        seen[n]=(None if r["after_fault_sha256"] is None else fingerprint(r["after_fault_sha256"]),
                 None if r["after_restore_sha256"] is None else fingerprint(r["after_restore_sha256"]))
    scope=boolean(x["same_resource_scope"]);drift=set();restored=set();unknown=set();fault_effect_not_observed=set()
    for n,b in expected.items():
        a,z=seen.get(n,(None,None))
        if not scope or a is None or z is None:unknown.add(n);continue
        if a==b:fault_effect_not_observed.add(n);continue
        if z==b:restored.add(n)
        else:drift.add(n)
    return result(w,{"required_restoration_resources":len(names),"observed_restored_after_changed_digest":len(restored),
                     "observed_residual_digest_mismatch":len(drift),"fault_effect_not_observed":len(fault_effect_not_observed),
                     "unverified_restoration_receipts":len(unknown)},["resource_digest_not_restored_after_recorded_fault"] if drift else [],
                  ["fault_or_restoration_evidence_unverified"] if unknown or fault_effect_not_observed else [],
                  {"residual_mismatch_resource_slots":detail(names,drift)})


def metamorphic_relation(body:dict[str,Any])->dict[str,Any]:
    w="metamorphic-relation";x=envelope(body,w,("case_receipts","same_oracle_context"))
    scope=boolean(x["same_oracle_context"]);names=[];seen=set();violations=set();unknown=0
    for raw in array(x["case_receipts"]):
        r=fields(raw,("case","relation","original","transformed"),("required_delta",))
        n=identifier(r["case"]);require(n not in seen,"duplicate metamorphic case")
        seen.add(n);names.append(n);relation=choice(r["relation"],("equal","nondecreasing","nonincreasing","exact_delta"))
        require(("required_delta" in r)==(relation=="exact_delta"),"metamorphic delta expectation mismatch")
        delta=integer(r["required_delta"],-10**12,10**12) if relation=="exact_delta" else 0
        b=None if r["original"] is None else integer(r["original"],-10**12,10**12)
        a=None if r["transformed"] is None else integer(r["transformed"],-10**12,10**12)
        if not scope or b is None or a is None:unknown+=1;continue
        ok={"equal":a==b,"nondecreasing":a>=b,"nonincreasing":a<=b,"exact_delta":a-b==delta}[relation]
        if not ok:violations.add(n)
    return result(w,{"paired_metamorphic_cases":len(names),"observed_relation_violations":len(violations),
                     "unverified_relations":unknown},["declared_metamorphic_relation_violated"] if violations else [],
                  ["metamorphic_observation_scope_unverified"] if unknown else [],
                  {"violating_case_slots":detail(names,violations)})


def zero_failure_confidence(body:dict[str,Any])->dict[str,Any]:
    w="zero-failure-confidence";x=envelope(body,w,("trials","observed_failures","failure_probability_upper_ppm","confidence_ppm","iid_assumption_attested","complete"))
    n=integer(x["trials"],1,20_000);failures=integer(x["observed_failures"],0,n)
    bound=integer(x["failure_probability_upper_ppm"],1,999999);confidence=integer(x["confidence_ppm"],1,999999)
    usable=boolean(x["iid_assumption_attested"]) and boolean(x["complete"]) and failures==0
    # Exact integer comparison: P(no failures | p=bound) <= 1-confidence.
    # No rounded logarithm or floating-point boundary, and capped exponent.
    supports=(10**6-bound)**n * 10**6 <= (10**6-confidence)*(10**6)**n if usable else None
    return result(w,{"recorded_trials":n,"recorded_failures":failures,"explicit_upper_failure_probability_ppm":bound,
                     "explicit_one_sided_confidence_ppm":confidence,"zero_failure_bound_condition_met":supports},
                  ["observed_failures_prevent_zero_failure_bound"] if failures else [],
                  ["iid_complete_zero_failure_evidence_not_established"] if not usable else [],
                  {"interpretation":"Exact zero-failure Bernoulli condition under caller-attested IID assumption; not proven independence or safety."})


def reporter_consistency(body:dict[str,Any])->dict[str,Any]:
    w="reporter-consistency";x=envelope(body,w,("expected_reporters","reporter_receipts","same_invocation_scope"))
    expected=set(ids(x["expected_reporters"]));scope=boolean(x["same_invocation_scope"])
    seen=set();by:dict[str,dict[str,str]]=defaultdict(dict);complete=True
    for raw in array(x["reporter_receipts"]):
        r=fields(raw,("reporter","complete","outcomes"));n=identifier(r["reporter"]);require(n not in seen,"duplicate reporter")
        seen.add(n);complete &= boolean(r["complete"])
        for raw_item in array(r["outcomes"]):
            item=fields(raw_item,("test","outcome"));key=identifier(item["test"])
            require(n not in by[key],"duplicate reporter test record")
            by[key][n]=choice(item["outcome"],("passed","failed","error","skipped","unknown"))
    conflict=set();partial=0
    for test,records in by.items():
        if set(records)!=expected or "unknown" in records.values():partial+=1
        if scope and len(set(records.values())-{"unknown"})>1:conflict.add(test)
    names=list(by)
    return result(w,{"expected_reporters":len(expected),"missing_reporters":len(expected-seen),
                     "test_identities_with_disagreeing_reporters":len(conflict) if scope else None,"test_identities_with_partial_reporter_evidence":partial},
                  ["reporters_disagree_on_same_test_outcome"] if conflict else [],
                  ["reporter_invocation_or_completeness_unverified"] if not scope or not complete or seen!=expected or partial else [],
                  {"disagreement_test_slots":detail(names,conflict)})


def failure_artifact_completeness(body:dict[str,Any])->dict[str,Any]:
    w="failure-artifact-completeness";x=envelope(body,w,("failed_tests","required_evidence_kinds","artifact_receipts"))
    failed=ids(x["failed_tests"]);need=set(ids(x["required_evidence_kinds"]));require(need,"empty required failure artifact kinds")
    available:dict[str,set[str]]=defaultdict(set);seen=set();unknown=0
    for raw in array(x["artifact_receipts"]):
        r=fields(raw,("test","kind","status","artifact_id"));n=identifier(r["test"]);k=identifier(r["kind"]);a=identifier(r["artifact_id"])
        require(a not in seen,"duplicate failure artifact receipt");seen.add(a);s=choice(r["status"],("available","missing","unreadable"))
        if s=="available":available[n].add(k)
        else:unknown+=1
    missing={n for n in failed if len(need & available[n]) < len(need)}
    return result(w,{"failed_tests":len(failed),"failed_tests_without_all_required_evidence_kinds":len(missing),
                     "missing_evidence_kind_slots":sum(len(need)-len(need & available[n]) for n in failed),
                     "missing_or_unreadable_artifact_receipts":unknown},[],["failure_diagnostic_artifact_population_incomplete"] if missing or unknown else [],
                  {"failed_test_missing_evidence_slots":detail(failed,missing)})


def reproduction_recipe(body:dict[str,Any])->dict[str,Any]:
    w="reproduction-recipe";x=envelope(body,w,("required_fields","failed_tests","recipe_receipts"))
    required=set(ids(x["required_fields"]));require(required,"empty reproduction recipe contract")
    failed=ids(x["failed_tests"]);seen={};unknown=0
    for raw in array(x["recipe_receipts"]):
        r=fields(raw,("test","recorded_fields"));n=identifier(r["test"]);require(n not in seen,"duplicate recipe receipt")
        seen[n]=set(ids(r["recorded_fields"]))
    absent=set(failed)-set(seen);partial={n for n in failed if n in seen and len(required & seen[n])<len(required)}
    unknown=len(set(seen)-set(failed))
    return result(w,{"failed_tests":len(failed),"missing_reproduction_recipe":len(absent),
                     "incomplete_reproduction_recipe":len(partial),"unbound_recipe_receipts":unknown},
                  [],["reproduction_metadata_incomplete"] if absent or partial or unknown else [],
                  {"missing_recipe_test_slots":detail(failed,absent),"partial_recipe_test_slots":detail(failed,partial)})


def failure_owner_routes(body:dict[str,Any])->dict[str,Any]:
    w="failure-owner-routes";x=envelope(body,w,("failed_tests","ownership_bindings"))
    failed=ids(x["failed_tests"]);owners:dict[str,set[str]]=defaultdict(set);seen=set()
    for raw in array(x["ownership_bindings"]):
        r=fields(raw,("test","owner"));n=identifier(r["test"]);owner=identifier(r["owner"]);key=(n,owner)
        require(key not in seen,"duplicate failure ownership binding")
        seen.add(key);owners[n].add(owner)
    missing={n for n in failed if not owners[n]};ambiguous={n for n in failed if len(owners[n])>1}
    return result(w,{"failed_tests":len(failed),"unassigned_failures":len(missing),"multiple_declared_owners":len(ambiguous),
                     "exactly_one_declared_owner":len(failed)-len(missing)-len(ambiguous)},
                  [],["failure_owner_routing_incomplete_or_ambiguous"] if missing or ambiguous else [],
                  {"unassigned_failure_slots":detail(failed,missing),"ambiguous_owner_failure_slots":detail(failed,ambiguous)})


def known_failure_disposition(body:dict[str,Any])->dict[str,Any]:
    w="known-failure-disposition";x=envelope(body,w,("known_failure_bindings","issue_status_receipts","test_results","same_revision_scope"))
    names=[];bindings={}
    for raw in array(x["known_failure_bindings"]):
        r=fields(raw,("test","issue"));n=identifier(r["test"]);require(n not in bindings,"duplicate known failure test")
        names.append(n);bindings[n]=identifier(r["issue"])
    issues={};tests={}
    for raw in array(x["issue_status_receipts"]):
        r=fields(raw,("issue","state"));n=identifier(r["issue"]);require(n not in issues,"duplicate issue receipt")
        issues[n]=choice(r["state"],("open","closed","unknown"))
    for raw in array(x["test_results"]):
        r=fields(raw,("test","outcome"));n=identifier(r["test"]);require(n not in tests,"duplicate test result")
        tests[n]=choice(r["outcome"],("failed","error","passed","skipped","unknown"))
    scope=boolean(x["same_revision_scope"])
    closed_adverse={n for n in names if scope and issues.get(bindings[n])=="closed" and tests.get(n) in ("failed","error")}
    open_passed={n for n in names if scope and issues.get(bindings[n])=="open" and tests.get(n)=="passed"}
    unknown={n for n in names if issues.get(bindings[n]) in (None,"unknown") or tests.get(n) in (None,"skipped","unknown")}
    return result(w,{"known_failure_bindings":len(names),"closed_issue_with_recorded_adverse_test":len(closed_adverse) if scope else None,
                     "open_issue_with_recorded_passing_test":len(open_passed) if scope else None,"unknown_or_missing_bound_receipts":len(unknown)},
                  ["recorded_closed_issue_still_has_adverse_test"] if closed_adverse else [],
                  ["known_failure_issue_or_test_scope_unverified"] if unknown or not scope else [],
                  {"closed_issue_adverse_test_slots":detail(names,closed_adverse),"open_issue_passing_test_slots":detail(names,open_passed)})

WORKFLOWS={
"harness-controls":harness_controls,"fault-detection":fault_detection,"fault-restoration":fault_restoration,
"metamorphic-relation":metamorphic_relation,"zero-failure-confidence":zero_failure_confidence,
"reporter-consistency":reporter_consistency,"failure-artifact-completeness":failure_artifact_completeness,
"reproduction-recipe":reproduction_recipe,"failure-owner-routes":failure_owner_routes,
"known-failure-disposition":known_failure_disposition}
