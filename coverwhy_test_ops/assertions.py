"""Saved assertion, double, stub and isolation receipts; no instrumentation execution."""
from __future__ import annotations
from collections import Counter
from typing import Any
from .common import MAX_DETAIL,array,boolean,choice,detail,envelope,fields,identifier,ids,integer,fingerprint,require,result


def assertion_plan(body:dict[str,Any])->dict[str,Any]:
    w="assertion-plan";x=envelope(body,w,("expected_assertions","assertion_receipts","complete"))
    expected=set();ordered=[]
    for raw in array(x["expected_assertions"]):
        r=fields(raw,("test","assertion"));key=(identifier(r["test"]),identifier(r["assertion"]))
        require(key not in expected,"duplicate expected assertion");expected.add(key);ordered.append(key)
    observed=set();duplicates=0
    for raw in array(x["assertion_receipts"]):
        r=fields(raw,("test","assertion"));key=(identifier(r["test"]),identifier(r["assertion"]))
        duplicates+=int(key in observed);observed.add(key)
    missing=expected-observed;out=observed-expected;complete=boolean(x["complete"])
    return result(w,{"expected_assertions":len(expected),"observed_expected_assertions":len(expected&observed),
                     "unobserved_expected_assertions":len(missing),"unplanned_observed_assertions":len(out),"repeated_assertion_records":duplicates},
                  ["completed_test_assertion_plan_gap"] if complete and missing else [],
                  [] if complete else ["assertion_receipt_incomplete"],
                  {"unobserved_plan_slots":[i for i,key in enumerate(ordered,1) if key in missing][:MAX_DETAIL]})


def assertion_outcome_conflict(body:dict[str,Any])->dict[str,Any]:
    w="assertion-outcome-conflict";x=envelope(body,w,("test_results","assertion_results","failure_must_fail_test"))
    names=[];tests={};adverse=set()
    for raw in array(x["test_results"]):
        r=fields(raw,("test","outcome"));n=identifier(r["test"]);require(n not in tests,"duplicate test result")
        names.append(n);tests[n]=choice(r["outcome"],("passed","failed","error","skipped","unknown"))
    unknown=0;seen=set()
    for raw in array(x["assertion_results"]):
        r=fields(raw,("test","assertion","outcome"));n=identifier(r["test"]);key=(n,identifier(r["assertion"]))
        require(key not in seen,"duplicate assertion result");seen.add(key)
        s=choice(r["outcome"],("passed","failed","unknown"))
        if n not in tests or s=="unknown":unknown+=1
        elif s=="failed":adverse.add(n)
    policy=boolean(x["failure_must_fail_test"])
    contradictory={n for n in adverse if tests[n]=="passed"} if policy else set()
    return result(w,{"tests_with_failed_assertion_receipts":len(adverse),
                     "passing_tests_with_failed_assertion_policy_conflict":len(contradictory),"unbound_or_unknown_assertions":unknown},
                  ["passing_test_conflicts_with_assertion_policy"] if contradictory else [],
                  ["assertion_scope_or_policy_unverified"] if unknown or not policy else [],
                  {"conflicting_test_slots":detail(names,contradictory)})


def expected_exception(body:dict[str,Any])->dict[str,Any]:
    w="expected-exception";x=envelope(body,w,("expectations","receipts"))
    expected={};names=[]
    for raw in array(x["expectations"]):
        r=fields(raw,("case","exception_type"));n=identifier(r["case"]);require(n not in expected,"duplicate exception expectation")
        names.append(n);expected[n]=identifier(r["exception_type"])
    records={}
    for raw in array(x["receipts"]):
        r=fields(raw,("case","state","exception_type"));n=identifier(r["case"]);require(n not in records,"duplicate exception receipt")
        state=choice(r["state"],("thrown","not_thrown","unknown"))
        typ=None if r["exception_type"] is None else identifier(r["exception_type"])
        require((state=="thrown")==bool(typ),"exception state/type inconsistent");records[n]=(state,typ)
    wrong={n for n,t in expected.items() if n in records and records[n][0]=="thrown" and records[n][1]!=t}
    not_thrown={n for n in names if records.get(n,("unknown",None))[0]=="not_thrown"}
    unknown={n for n in names if records.get(n,("unknown",None))[0]=="unknown"}
    return result(w,{"expected_cases":len(names),"wrong_recorded_exception_type":len(wrong),"expected_exception_not_thrown":len(not_thrown),
                     "unknown_or_missing_receipts":len(unknown)},["exception_expectation_conflict"] if wrong or not_thrown else [],
                  ["exception_receipt_unverified"] if unknown or set(records)-set(expected) else [],
                  {"unexpected_type_case_slots":detail(names,wrong),"no_exception_case_slots":detail(names,not_thrown)})


def mock_call_counts(body:dict[str,Any])->dict[str,Any]:
    w="mock-call-counts";x=envelope(body,w,("expected_calls","observed_calls","complete"))
    names=[];limits={}
    for raw in array(x["expected_calls"]):
        r=fields(raw,("operation","minimum","maximum"));n=identifier(r["operation"]);require(n not in limits,"duplicate call policy")
        lo=integer(r["minimum"],hi=10**7);hi=integer(r["maximum"],hi=10**7);require(lo<=hi,"invalid call count policy")
        names.append(n);limits[n]=(lo,hi)
    observed:Counter[str]=Counter()
    for raw in array(x["observed_calls"]):observed[identifier(raw)]+=1
    complete=boolean(x["complete"]);below={n for n,(lo,_) in limits.items() if observed[n]<lo}
    above={n for n,(_,hi) in limits.items() if observed[n]>hi};other=set(observed)-set(limits)
    return result(w,{"declared_operations":len(names),"operations_below_minimum":len(below) if complete else None,
                     "operations_above_maximum":len(above),"undeclared_operations_observed":len(other)},
                  ["mock_call_count_policy_conflict"] if above or other or (complete and below) else [],
                  [] if complete else ["mock_call_receipt_incomplete"],
                  {"below_minimum_slots":detail(names,below) if complete else [],"above_maximum_slots":detail(names,above)})


def mock_call_sequence(body:dict[str,Any])->dict[str,Any]:
    w="mock-call-sequence";x=envelope(body,w,("required_order","observed_order","complete"))
    expected=ids(x["required_order"],unique=False);observed=ids(x["observed_order"],unique=False);complete=boolean(x["complete"])
    # Ordered subsequence, not exact-call count or adjacency; independent call contracts may include other operations.
    matched=0
    for value in observed:
        if matched<len(expected) and value==expected[matched]:matched+=1
    return result(w,{"required_sequence_length":len(expected),"observed_events":len(observed),"prefix_matched_as_subsequence":matched,
                     "required_order_observed":matched==len(expected) if complete else None},
                  ["required_mock_call_order_not_observed"] if complete and matched<len(expected) else [],
                  [] if complete else ["mock_call_sequence_incomplete"])


def stub_use(body:dict[str,Any])->dict[str,Any]:
    w="stub-use";x=envelope(body,w,("declared_stubs","response_receipts","complete"))
    declared=ids(x["declared_stubs"]);known=set(declared);used=set();fallback=0;unbound=0
    for raw in array(x["response_receipts"]):
        r=fields(raw,("stub","source"));n=identifier(r["stub"]);source=choice(r["source"],("declared_stub","fallback","unknown"))
        if n not in known:unbound+=1
        elif source=="declared_stub":used.add(n)
        elif source=="fallback":fallback+=1
        else:unbound+=1
    complete=boolean(x["complete"]);unused=known-used
    return result(w,{"declared_stubs":len(declared),"used_declared_stubs":len(used),"declared_stubs_not_observed":len(unused),
                     "fallback_response_receipts":fallback,"unbound_or_unknown_receipts":unbound},
                  ["stub_fallback_observed"] if fallback else [],
                  ["stub_use_evidence_incomplete"] if unbound or not complete else [],
                  {"unused_stub_slots":detail(declared,unused)})


def real_dependency_calls(body:dict[str,Any])->dict[str,Any]:
    w="real-dependency-calls";x=envelope(body,w,("isolated_tests","allowed_real_dependencies","call_receipts","complete"))
    isolated=set(ids(x["isolated_tests"]));allowed=set(ids(x["allowed_real_dependencies"]));complete=boolean(x["complete"])
    conflict=[];unknown=0
    for i,raw in enumerate(array(x["call_receipts"]),1):
        r=fields(raw,("test","dependency","kind"));n=identifier(r["test"]);dep=identifier(r["dependency"]);kind=choice(r["kind"],("real","double","unknown"))
        if n not in isolated:continue
        if kind=="real" and dep not in allowed:conflict.append(i)
        if kind=="unknown":unknown+=1
    return result(w,{"declared_isolated_tests":len(isolated),"unexpected_real_dependency_calls":len(conflict),
                     "unknown_call_kind_receipts":unknown},["isolated_test_used_unallowed_real_dependency"] if conflict else [],
                  ["dependency_call_capture_incomplete"] if unknown or not complete else [],{"conflicting_call_receipt_slots":conflict[:MAX_DETAIL]})


def side_effect_policy(body:dict[str,Any])->dict[str,Any]:
    w="side-effect-policy";x=envelope(body,w,("allowed_effects","recorded_effects","complete"))
    kinds=("filesystem_write","environment_write","process_spawn","network_request","database_write","clock_change")
    allowed=set()
    for raw in array(x["allowed_effects"]):
        r=fields(raw,("test","kind","target"));allowed.add((identifier(r["test"]),choice(r["kind"],kinds),identifier(r["target"])))
    conflicts=[];by_kind:Counter[str]=Counter()
    for i,raw in enumerate(array(x["recorded_effects"]),1):
        r=fields(raw,("test","kind","target"));key=(identifier(r["test"]),choice(r["kind"],kinds),identifier(r["target"]))
        if key not in allowed:conflicts.append(i);by_kind[key[1]]+=1
    complete=boolean(x["complete"])
    return result(w,{"recorded_unallowed_effects":len(conflicts),"unallowed_effect_counts":dict(sorted(by_kind.items()))},
                  ["observed_effect_outside_declared_test_policy"] if conflicts else [],
                  [] if complete else ["effect_capture_incomplete"],{"unallowed_effect_slots":conflicts[:MAX_DETAIL]})


def fixture_immutability(body:dict[str,Any])->dict[str,Any]:
    w="fixture-immutability";x=envelope(body,w,("declared_immutable_fixtures","digest_receipts","same_fixture_scope"))
    expected=ids(x["declared_immutable_fixtures"]);seen={};scope=boolean(x["same_fixture_scope"])
    for raw in array(x["digest_receipts"]):
        r=fields(raw,("fixture","before_sha256","after_sha256"));n=identifier(r["fixture"]);require(n not in seen,"duplicate fixture digest receipt")
        seen[n]=(fingerprint(r["before_sha256"]),fingerprint(r["after_sha256"]))
    changed={n for n in expected if n in seen and seen[n][0]!=seen[n][1]} if scope else set()
    missing=set(expected)-set(seen)
    return result(w,{"expected_immutable_fixtures":len(expected),"recorded_digest_changes":len(changed) if scope else None,
                     "missing_digest_receipts":len(missing)},["declared_immutable_fixture_digest_changed"] if changed else [],
                  ["fixture_identity_or_capture_unverified"] if missing or not scope else [],
                  {"changed_fixture_slots":detail(expected,changed)})


def snapshot_approval_receipts(body:dict[str,Any])->dict[str,Any]:
    w="snapshot-approval-receipts";x=envelope(body,w,("updated_snapshots","review_receipts"))
    names=[];updates={}
    for raw in array(x["updated_snapshots"]):
        r=fields(raw,("snapshot","old_sha256","new_sha256"));n=identifier(r["snapshot"]);require(n not in updates,"duplicate snapshot update")
        names.append(n);updates[n]=(fingerprint(r["old_sha256"]),fingerprint(r["new_sha256"]))
    receipts={}
    for raw in array(x["review_receipts"]):
        r=fields(raw,("snapshot","reviewed_sha256","decision"));n=identifier(r["snapshot"]);require(n not in receipts,"duplicate review receipt")
        receipts[n]=(fingerprint(r["reviewed_sha256"]),choice(r["decision"],("recorded_accepted","recorded_rejected","pending")))
    changed={n for n,v in updates.items() if v[0]!=v[1]}
    wrong={n for n in changed if n in receipts and receipts[n][0]!=updates[n][1]}
    rejected={n for n in changed if n in receipts and receipts[n]==(updates[n][1],"recorded_rejected")}
    not_recorded={n for n in changed if receipts.get(n)!=(updates[n][1],"recorded_accepted")}
    return result(w,{"updated_digests":len(changed),"new_digest_without_matching_acceptance_receipt":len(not_recorded),
                     "review_receipt_for_different_digest":len(wrong),"matching_rejected_update":len(rejected)},
                  ["snapshot_update_review_receipt_conflict"] if wrong or rejected else [],
                  ["snapshot_update_acceptance_evidence_missing"] if not_recorded else [],
                  {"unverified_snapshot_update_slots":detail(names,not_recorded)})

WORKFLOWS={
"assertion-plan":assertion_plan,"assertion-outcome-conflict":assertion_outcome_conflict,
"expected-exception":expected_exception,"mock-call-counts":mock_call_counts,"mock-call-sequence":mock_call_sequence,
"stub-use":stub_use,"real-dependency-calls":real_dependency_calls,"side-effect-policy":side_effect_policy,
"fixture-immutability":fixture_immutability,"snapshot-approval-receipts":snapshot_approval_receipts}
