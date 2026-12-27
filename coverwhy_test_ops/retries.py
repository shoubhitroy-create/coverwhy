"""Explicit same-invocation attempt and quarantine receipts, never reruns tests."""
from __future__ import annotations
from collections import Counter, defaultdict
from datetime import date
from typing import Any
from .common import MAX_DETAIL,array,boolean,choice,detail,envelope,fields,identifier,ids,integer,require,result
OUTCOMES=("passed","failed","error","skipped","cancelled","unknown")
FAILED={"failed","error"}


def _attempts(value: Any, *, allow_duplicates: bool=False) -> tuple[list[str],dict[str,list[tuple[int,str,int|None]]]]:
    rows: dict[str,list[tuple[int,str,int|None]]]=defaultdict(list);names=[];seen=set()
    for raw in array(value):
        r=fields(raw,("test","attempt","outcome","elapsed_ms"));n=identifier(r["test"]);i=integer(r["attempt"],1,100)
        if n not in rows:names.append(n)
        require(allow_duplicates or (n,i) not in seen,"duplicate test attempt receipt")
        seen.add((n,i));duration=None if r["elapsed_ms"] is None else integer(r["elapsed_ms"],hi=10**9)
        rows[n].append((i,choice(r["outcome"],OUTCOMES),duration))
    return names,{n:sorted(seq,key=lambda x:x[0]) for n,seq in rows.items()}


def _contiguous(seq: list[tuple[int,str,int|None]]) -> bool:
    return bool(seq) and [i for i,_,_ in seq]==list(range(1,len(seq)+1))


def retry_recovered(body:dict[str,Any])->dict[str,Any]:
    w="retry-recovered";x=envelope(body,w,("attempts","complete_invocation","same_test_scope"))
    names,rows=_attempts(x["attempts"]);complete=boolean(x["complete_invocation"]);scope=boolean(x["same_test_scope"])
    eligible={n for n in names if _contiguous(rows[n]) and complete and scope and all(s not in ("unknown","cancelled") for _,s,_ in rows[n])}
    masked={n for n in eligible if rows[n][0][1] in FAILED and rows[n][-1][1]=="passed"}
    return result(w,{"listed_test_identities":len(names),"eligible_complete_sequences":len(eligible),
                     "first_failure_then_terminal_pass":len(masked)},
                  ["terminal_pass_followed_initial_failure"] if masked else [],
                  ["attempt_sequence_or_scope_incomplete"] if len(eligible)!=len(names) or not(complete and scope) else [],
                  {"recovered_sequence_slots":detail(names,masked)})


def retry_limit(body:dict[str,Any])->dict[str,Any]:
    w="retry-limit";x=envelope(body,w,("attempts","maximum_attempts"))
    names,rows=_attempts(x["attempts"]);limit=integer(x["maximum_attempts"],1,100)
    beyond={n for n in names if any(i>limit for i,_,_ in rows[n])}
    return result(w,{"tests_with_attempts":len(names),"declared_maximum_attempts":limit,
                     "tests_exceeding_attempt_limit":len(beyond)},["attempt_number_beyond_declared_limit"] if beyond else [],
                  ["attempt_sequence_incomplete"] if any(not _contiguous(seq) for seq in rows.values()) else [],
                  {"test_slots_beyond_limit":detail(names,beyond)})


def retry_trigger(body:dict[str,Any])->dict[str,Any]:
    w="retry-trigger";x=envelope(body,w,("attempts","retryable_outcomes"))
    names,rows=_attempts(x["attempts"]);allow={choice(s,OUTCOMES) for s in ids(x["retryable_outcomes"])}
    violations=[];unknown=0
    for slot,n in enumerate(names,1):
        by={i:s for i,s,_ in rows[n]}
        for i,_s,_ in rows[n]:
            if i<=1:continue
            prev=by.get(i-1)
            if prev is None or prev in ("unknown","cancelled"):unknown+=1
            elif prev not in allow:violations.append({"test_slot":slot,"retry_attempt":i,"previous_outcome":prev})
    return result(w,{"retry_trigger_violations":len(violations),"retry_triggers_unverified":unknown},
                  ["retry_after_nonretryable_outcome"] if violations else [],["prior_attempt_outcome_unavailable"] if unknown else [],
                  {"violations":violations[:MAX_DETAIL]})


def retry_receipt_integrity(body:dict[str,Any])->dict[str,Any]:
    w="retry-receipt-integrity";x=envelope(body,w,("declared_attempt_counts","attempts"))
    declared={};names=[]
    for raw in array(x["declared_attempt_counts"]):
        r=fields(raw,("test","count"));n=identifier(r["test"]);require(n not in declared,"duplicate declared attempt count")
        names.append(n);declared[n]=integer(r["count"],0,100)
    _,rows=_attempts(x["attempts"],allow_duplicates=True)
    duplicates=missing=unexpected=0
    for n in set(rows)|set(declared):
        nums=Counter(i for i,_,_ in rows.get(n,[]))
        duplicates+=sum(v-1 for v in nums.values());expected=set(range(1,declared.get(n,0)+1))
        missing+=len(expected-set(nums));unexpected+=len(set(nums)-expected)
    return result(w,{"declared_tests":len(names),"duplicate_attempt_rows":duplicates,"missing_declared_attempts":missing,
                     "unexpected_attempt_numbers":unexpected},["attempt_receipt_integrity_conflict"] if duplicates or unexpected else [],
                  ["declared_attempt_receipt_missing"] if missing else [])


def retry_overhead(body:dict[str,Any])->dict[str,Any]:
    w="retry-overhead";x=envelope(body,w,("attempts","complete_invocation","same_duration_context"))
    names,rows=_attempts(x["attempts"]);complete=boolean(x["complete_invocation"]);scope=boolean(x["same_duration_context"])
    usable=complete and scope and all(_contiguous(seq) and all(ms is not None for _,_,ms in seq) for seq in rows.values())
    first=sum(ms or 0 for seq in rows.values() for i,_,ms in seq if i==1)
    retries=sum(ms or 0 for seq in rows.values() for i,_,ms in seq if i>1)
    return result(w,{"listed_tests":len(names),"recorded_first_attempt_duration_sum_ms":first if usable else None,
                     "recorded_retry_duration_sum_ms":retries if usable else None,
                     "recorded_retry_attempts":sum(i>1 for seq in rows.values() for i,_,_ in seq)},
                  [],[] if usable else ["duration_or_attempt_population_incomplete"])


def _date(value:Any)->date:
    text=identifier(value)
    try:d=date.fromisoformat(text)
    except ValueError:
        from .common import InputError
        raise InputError("expected explicit ISO date") from None
    require(d.isoformat()==text,"expected explicit YYYY-MM-DD date");return d


def _quarantine(value:Any)->tuple[list[str],dict[str,tuple[bool,date]]]:
    names=[];out={}
    for raw in array(value):
        r=fields(raw,("test","active","expires"));n=identifier(r["test"]);require(n not in out,"duplicate quarantine policy entry")
        names.append(n);out[n]=(boolean(r["active"]),_date(r["expires"]))
    return names,out


def quarantine_observations(body:dict[str,Any])->dict[str,Any]:
    w="quarantine-observations";x=envelope(body,w,("quarantine","observations","complete"))
    names,policy=_quarantine(x["quarantine"]);active={n for n,v in policy.items() if v[0]};seen={}
    for raw in array(x["observations"]):
        r=fields(raw,("test","outcome"));n=identifier(r["test"]);require(n not in seen,"duplicate quarantine observation")
        seen[n]=choice(r["outcome"],OUTCOMES)
    complete=boolean(x["complete"]);missing=active-set(seen);adverse={n for n in active if seen.get(n) in FAILED}
    return result(w,{"active_quarantines":len(active),"adverse_quarantine_observations":len(adverse),
                     "quarantines_not_observed":len(missing),"active_quarantines_skipped":sum(seen.get(n)=="skipped" for n in active)},
                  ["quarantined_test_still_reported_adverse"] if adverse else [],
                  ["quarantine_execution_evidence_incomplete"] if missing or not complete or any(seen.get(n) in ("unknown","cancelled") for n in active) else [],
                  {"adverse_quarantine_slots":detail(names,adverse)})


def quarantine_expiry(body:dict[str,Any])->dict[str,Any]:
    w="quarantine-expiry";x=envelope(body,w,("quarantine","as_of"))
    names,policy=_quarantine(x["quarantine"]);today=_date(x["as_of"])
    expired={n for n,(active,expires) in policy.items() if active and expires<today}
    due_today={n for n,(active,expires) in policy.items() if active and expires==today}
    return result(w,{"active_expired_quarantines":len(expired),"active_expiring_today":len(due_today)},
                  ["active_test_quarantine_past_expiry"] if expired else [],[],{"expired_policy_slots":detail(names,expired)})


def quarantine_exit(body:dict[str,Any])->dict[str,Any]:
    w="quarantine-exit";x=envelope(body,w,("quarantine","latest_runs","required_consecutive_passes","same_execution_scope"))
    names,policy=_quarantine(x["quarantine"]);active={n for n,v in policy.items() if v[0]}
    needed=integer(x["required_consecutive_passes"],1,30);scope=boolean(x["same_execution_scope"])
    runs=array(x["latest_runs"]);require(len(runs)<=30 and len(runs)*len(active)<=160_000,"run/quarantine work exceeds bounds")
    suffix: dict[str,int]=defaultdict(int);uncertain=set()
    for raw in runs: # oldest to newest
        r=fields(raw,("complete","outcomes"));complete=boolean(r["complete"]);records={}
        for entry in array(r["outcomes"]):
            o=fields(entry,("test","outcome"));n=identifier(o["test"]);require(n not in records,"duplicate test in run")
            records[n]=choice(o["outcome"],OUTCOMES)
        for n in active:
            state=records.get(n)
            if scope and complete and state=="passed": suffix[n]+=1
            else:
                suffix[n]=0
                if state in (None,"unknown","cancelled") or not(complete and scope):uncertain.add(n)
    ready={n for n in active if suffix[n]>=needed}
    return result(w,{"active_quarantines":len(active),"reported_consecutive_pass_condition_met":len(ready),
                     "not_met_or_unverified":len(active-ready),"runs_supplied":len(runs)},[],
                  ["quarantine_exit_evidence_unverified"] if not scope or uncertain or len(runs)<needed else [],
                  {"condition_met_slots":detail(names,ready)})


def quarantine_lane_overlap(body:dict[str,Any])->dict[str,Any]:
    w="quarantine-lane-overlap";x=envelope(body,w,("quarantine","required_normal_lane","diagnostic_lane"))
    names,policy=_quarantine(x["quarantine"]);active={n for n,v in policy.items() if v[0]}
    normal=set(ids(x["required_normal_lane"]));diagnostic=set(ids(x["diagnostic_lane"]))
    conflict=active&normal;not_diagnostic=active-diagnostic
    return result(w,{"active_quarantines":len(active),"active_quarantine_in_required_normal_lane":len(conflict),
                     "active_quarantine_missing_from_diagnostic_lane":len(not_diagnostic)},
                  ["quarantine_lane_assignment_conflict"] if conflict else [],["quarantine_diagnostic_assignment_missing"] if not_diagnostic else [],
                  {"normal_lane_conflict_slots":detail(names,conflict),"missing_diagnostic_slots":detail(names,not_diagnostic)})


def expected_failure_contract(body:dict[str,Any])->dict[str,Any]:
    w="expected-failure-contract";x=envelope(body,w,("expected_failures","outcomes","complete"))
    expected=ids(x["expected_failures"]);observed={}
    for raw in array(x["outcomes"]):
        r=fields(raw,("test","outcome"));n=identifier(r["test"]);require(n not in observed,"duplicate expected failure observation")
        observed[n]=choice(r["outcome"],("passed","failed","xfail","xpass","skipped","unknown"))
    complete=boolean(x["complete"]);unexpected_pass={n for n in expected if observed.get(n) in ("passed","xpass")}
    not_executed={n for n in expected if observed.get(n) in (None,"skipped","unknown")}
    undeclared={n for n,s in observed.items() if s in ("xfail","xpass") and n not in expected}
    return result(w,{"declared_expected_failures":len(expected),"declared_expected_failure_reported_pass":len(unexpected_pass),
                     "expected_failure_not_executed_or_unknown":len(not_executed),"undeclared_expected_failure_outcomes":len(undeclared)},
                  ["expected_failure_contract_outcome_conflict"] if unexpected_pass or undeclared else [],
                  ["expected_failure_execution_evidence_incomplete"] if not_executed or not complete else [],
                  {"unexpected_pass_policy_slots":detail(expected,unexpected_pass)})

WORKFLOWS={
"retry-recovered":retry_recovered,"retry-limit":retry_limit,"retry-trigger":retry_trigger,
"retry-receipt-integrity":retry_receipt_integrity,"retry-overhead":retry_overhead,
"quarantine-observations":quarantine_observations,"quarantine-expiry":quarantine_expiry,
"quarantine-exit":quarantine_exit,"quarantine-lane-overlap":quarantine_lane_overlap,
"expected-failure-contract":expected_failure_contract}
