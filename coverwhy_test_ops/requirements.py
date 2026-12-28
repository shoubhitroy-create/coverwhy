"""Explicit acceptance-requirement/test traceability, not certification."""
from __future__ import annotations
from collections import Counter,defaultdict
from typing import Any
from .common import array,boolean,choice,detail,envelope,fields,identifier,ids,require,result
OUTCOMES=("passed","failed","error","skipped","not_run","unknown")


def _edges(value: Any, left: str, right: str) -> set[tuple[str,str]]:
    out=set()
    for raw in array(value):
        r=fields(raw,(left,right));edge=(identifier(r[left]),identifier(r[right]))
        require(edge not in out,"duplicate traceability edge");out.add(edge)
    return out


def _index(edges: set[tuple[str,str]]) -> dict[str,set[str]]:
    index: dict[str,set[str]]=defaultdict(set)
    for left,right in edges:index[left].add(right)
    return index


def _outcomes(value: Any) -> dict[str,str]:
    rows={}
    for raw in array(value):
        r=fields(raw,("id","outcome"));n=identifier(r["id"]);require(n not in rows,"duplicate test outcome")
        rows[n]=choice(r["outcome"],OUTCOMES)
    return rows


def requirement_trace(body: dict[str,Any]) -> dict[str,Any]:
    w="requirement-trace";x=envelope(body,w,("requirements","tests","links"))
    req=ids(x["requirements"]);tests=set(ids(x["tests"]));edges=_edges(x["links"],"requirement","test")
    expected=set(req);valid={(a,b) for a,b in edges if a in expected and b in tests}
    bound={a for a,b in valid};gaps=expected-bound
    return result(w,{"requirements":len(req),"with_declared_test_link":len(bound),"unlinked_requirements":len(gaps),
                     "unbound_edges":len(edges-valid)},["requirement_without_declared_test_link"] if gaps else [],
                  ["unbound_traceability_edges"] if edges-valid else [],{"unlinked_requirement_slots":detail(req,gaps)})


def requirement_execution(body: dict[str,Any]) -> dict[str,Any]:
    w="requirement-execution";x=envelope(body,w,("requirements","required_test_links","outcomes","complete","same_revision"))
    req=ids(x["requirements"]);edges=_edges(x["required_test_links"],"requirement","test");index=_index(edges)
    records=_outcomes(x["outcomes"]); scope=boolean(x["same_revision"]); complete=boolean(x["complete"])
    adverse=set();incomplete=set();all_passed=set();unlinked=set();unbound_adverse=False
    for n in req:
        target=index.get(n,set())
        if not target:unlinked.add(n);continue
        states={records.get(t,"unknown") for t in target}
        if states & {"failed","error"}:
            if scope:adverse.add(n)
            else:unbound_adverse=True  # recorded, but not established for this revision
        if states-{"passed","failed","error"} or not(complete and scope):incomplete.add(n)
        if states=={"passed"} and complete and scope:all_passed.add(n)
    return result(w,{"requirements":len(req),"all_declared_tests_reported_passed":len(all_passed),
                     "linked_adverse_outcome":len(adverse) if scope else None,"requirements_with_incomplete_evidence":len(incomplete),
                     "requirements_without_test_links":len(unlinked)},["linked_required_test_reported_adverse_outcome"] if adverse else [],
                  (["requirements_not_fully_verified"] if incomplete or unlinked or set(index)-set(req) else [])
                  +(["adverse_outcome_recorded_for_unverified_revision"] if unbound_adverse else []),
                  {"adverse_requirement_slots":detail(req,adverse),"incomplete_requirement_slots":detail(req,incomplete)})


def unlinked_tests(body: dict[str,Any]) -> dict[str,Any]:
    w="unlinked-tests";x=envelope(body,w,("tests","requirements","links","explicit_unlinked_allowance"))
    tests=ids(x["tests"]);req=set(ids(x["requirements"]));allow=set(ids(x["explicit_unlinked_allowance"]))
    edges=_edges(x["links"],"requirement","test")
    test_set=set(tests)
    linked={b for a,b in edges if a in req and b in test_set}
    unexplained=set(tests)-linked-allow
    return result(w,{"tests":len(tests),"linked_tests":len(linked),"explicit_unlinked_allowances":len(allow&set(tests)),
                     "unexplained_unlinked_tests":len(unexplained)},["test_has_no_declared_requirement_or_allowance"] if unexplained else [],
                  ["allowance_outside_test_inventory"] if allow-set(tests) else [],{"unlinked_test_slots":detail(tests,unexplained)})


def requirement_change_plan(body: dict[str,Any]) -> dict[str,Any]:
    w="requirement-change-plan";x=envelope(body,w,("changed_requirements","links","planned_tests","same_revision"))
    changed=ids(x["changed_requirements"]);idx=_index(_edges(x["links"],"requirement","test"))
    planned=set(ids(x["planned_tests"]));scope=boolean(x["same_revision"])
    no_link={r for r in changed if not idx.get(r)};omitted={r for r in changed if idx.get(r,set())-planned}
    all_linked=set().union(*(idx.get(r,set()) for r in changed)) if changed else set()
    return result(w,{"changed_requirements":len(changed),"changed_requirements_without_links":len(no_link),
                     "requirements_with_linked_tests_omitted":len(omitted),"linked_tests_not_planned":len(all_linked-planned)},
                  ["changed_requirement_linked_test_not_planned"] if omitted and scope else [],
                  ["requirement_link_or_revision_unverified"] if no_link or not scope else [],
                  {"requirement_omission_slots":detail(changed,omitted)})


def acceptance_criteria(body: dict[str,Any]) -> dict[str,Any]:
    w="acceptance-criteria";x=envelope(body,w,("criteria","test_links","outcomes","same_revision"))
    criteria=[];owners={}
    for raw in array(x["criteria"]):
        r=fields(raw,("id","requirement"));n=identifier(r["id"]);require(n not in owners,"duplicate acceptance criterion")
        criteria.append(n);owners[n]=identifier(r["requirement"])
    idx=_index(_edges(x["test_links"],"criterion","test")); rec=_outcomes(x["outcomes"]);scope=boolean(x["same_revision"])
    missing={n for n in criteria if not idx.get(n)}
    uncertain=set();observed_adverse=set();passed=set();unbound_adverse=False
    for n in criteria:
        t=idx.get(n,set())
        if not t:continue
        states={rec.get(k,"unknown") for k in t}
        if states & {"failed","error"}:
            if scope:observed_adverse.add(n)
            else:unbound_adverse=True  # recorded, but not established for this revision
        if scope and states=={"passed"}:passed.add(n)
        if not scope or states-{"failed","error","passed"}:uncertain.add(n)
    return result(w,{"criteria":len(criteria),"criteria_without_test_links":len(missing),
                     "criteria_with_all_linked_tests_passed":len(passed),"criteria_with_adverse_observations":len(observed_adverse) if scope else None,
                     "criteria_with_unverified_outcomes":len(uncertain),"requirements_with_unlinked_criteria":len({owners[n] for n in missing})},
                  ["acceptance_criterion_missing_test_link_or_adverse_evidence"] if missing or observed_adverse else [],
                  (["acceptance_criterion_scope_or_execution_unverified"] if uncertain or set(idx)-set(criteria) else [])
                  +(["adverse_outcome_recorded_for_unverified_revision"] if unbound_adverse else []),
                  {"unlinked_criterion_slots":detail(criteria,missing),"adverse_criterion_slots":detail(criteria,observed_adverse)})


def verification_methods(body: dict[str,Any]) -> dict[str,Any]:
    w="verification-methods";x=envelope(body,w,("requirements","method_receipts"))
    req=[];methods={}
    for raw in array(x["requirements"]):
        r=fields(raw,("id","required_methods"));n=identifier(r["id"]);require(n not in methods,"duplicate requirement")
        req.append(n);methods[n]=set(ids(r["required_methods"]));require(methods[n],"empty required verification methods")
    observed: dict[str,set[str]]=defaultdict(set);adverse=0;unknown=0
    seen=set()
    for raw in array(x["method_receipts"]):
        r=fields(raw,("requirement","method","outcome"));n=identifier(r["requirement"]);method=identifier(r["method"]);key=(n,method)
        require(key not in seen,"duplicate method receipt");seen.add(key)
        state=choice(r["outcome"],("recorded_evidence","adverse","unavailable"))
        if n not in methods:unknown+=1;continue
        if state=="recorded_evidence":observed[n].add(method)
        elif state=="adverse":adverse+=1
        else:unknown+=1
    gaps={n for n in req if methods[n]-observed[n]}
    return result(w,{"requirements":len(req),"required_method_slots":sum(map(len,methods.values())),
                     "missing_required_method_slots":sum(len(methods[n]-observed[n]) for n in req),
                     "requirements_with_method_gaps":len(gaps),"adverse_method_receipts":adverse},
                  ["required_verification_method_reported_adverse"] if adverse else [],
                  ["required_verification_methods_unrecorded"] if gaps or unknown else [],{"requirement_gap_slots":detail(req,gaps)})


def risk_test_plan(body: dict[str,Any]) -> dict[str,Any]:
    w="risk-test-plan";x=envelope(body,w,("risks","links","planned_tests","minimum_distinct_tests"))
    risks=[];level={}
    for raw in array(x["risks"]):
        r=fields(raw,("id","severity"));n=identifier(r["id"]);require(n not in level,"duplicate risk identity")
        risks.append(n);level[n]=choice(r["severity"],("critical","high","medium","low"))
    thresholds=fields(x["minimum_distinct_tests"],("critical","high","medium","low"))
    from .common import integer
    minimum={key:integer(value,hi=1000) for key,value in thresholds.items()}
    idx=_index(_edges(x["links"],"risk","test"));planned=set(ids(x["planned_tests"]))
    short={n for n in risks if len(idx.get(n,set())&planned)<minimum[level[n]]}
    severity=Counter(level[n] for n in short)
    return result(w,{"declared_risks":len(risks),"risks_below_declared_distinct_planned_test_minimum":len(short),
                     "critical_gaps":severity["critical"],"high_gaps":severity["high"],"medium_gaps":severity["medium"],"low_gaps":severity["low"]},
                  ["declared_risk_test_minimum_not_met"] if short else [],["unbound_risk_links"] if set(idx)-set(risks) else [],
                  {"risk_gap_slots":detail(risks,short)})


def requirement_revision_receipts(body: dict[str,Any]) -> dict[str,Any]:
    w="requirement-revision-receipts";x=envelope(body,w,("required_versions","verification_receipts"))
    req=[];version={}
    for raw in array(x["required_versions"]):
        r=fields(raw,("id","revision"));n=identifier(r["id"]);require(n not in version,"duplicate requirement revision")
        req.append(n);version[n]=identifier(r["revision"])
    matching=set();stale=set();unknown=0;seen=set()
    for raw in array(x["verification_receipts"]):
        r=fields(raw,("requirement","revision","receipt_id"));n=identifier(r["requirement"]);rid=identifier(r["receipt_id"])
        require(rid not in seen,"duplicate receipt identity");seen.add(rid);rev=identifier(r["revision"])
        if n not in version:unknown+=1
        elif rev==version[n]:matching.add(n)
        else:stale.add(n)
    missing=set(req)-matching
    return result(w,{"required_versions":len(req),"matching_requirements":len(matching),"requirements_only_stale_or_missing":len(missing),
                     "requirements_with_stale_receipt":len(stale),"unbound_receipts":unknown},
                  ["recorded_verification_revision_mismatch"] if stale else [],
                  ["current_requirement_receipt_missing"] if missing or unknown else [],
                  {"missing_current_receipt_slots":detail(req,missing)})


def traceability_drift(body: dict[str,Any]) -> dict[str,Any]:
    w="traceability-drift";x=envelope(body,w,("baseline_links","candidate_links","same_traceability_scope"))
    old=_edges(x["baseline_links"],"requirement","test");new=_edges(x["candidate_links"],"requirement","test");
    scope=boolean(x["same_traceability_scope"]);gone=old-new;added=new-old
    lost_requirements={a for a,b in old}-{a for a,b in new}; simultaneous={a for a,b in gone}&{a for a,b in added}
    return result(w,{"baseline_links":len(old),"candidate_links":len(new),"removed_links":len(gone),"added_links":len(added),
                     "requirements_no_longer_linked":len(lost_requirements),"requirements_with_both_removed_and_added_links":len(simultaneous)},
                  ["traceability_links_removed"] if scope and gone else [],[] if scope else ["traceability_scope_unverified"])


def retired_requirement_links(body: dict[str,Any]) -> dict[str,Any]:
    w="retired-requirement-links";x=envelope(body,w,("requirements","tests","links"))
    req={};tests={}
    for raw in array(x["requirements"]):
        r=fields(raw,("id","state"));n=identifier(r["id"]);require(n not in req,"duplicate requirement")
        req[n]=choice(r["state"],("active","retired","draft"))
    for raw in array(x["tests"]):
        r=fields(raw,("id","state"));n=identifier(r["id"]);require(n not in tests,"duplicate test")
        tests[n]=choice(r["state"],("active","disabled","retired"))
    edges=_edges(x["links"],"requirement","test");lost=set();stale=set();unbound=0
    for a,b in edges:
        if a not in req or b not in tests:unbound+=1;continue
        if req[a]=="active" and tests[b]!="active":lost.add(a)
        if req[a]=="retired" and tests[b]=="active":stale.add(b)
    return result(w,{"active_requirements_linked_to_disabled_or_retired_tests":len(lost),
                     "active_tests_linked_to_retired_requirements":len(stale),"unbound_links":unbound},
                  ["active_requirement_link_has_inactive_test"] if lost else [],["retired_or_unbound_trace_requires_review"] if stale or unbound else [],
                  {"active_requirement_slots":detail(list(req),lost),"active_test_review_slots":detail(list(tests),stale)})


WORKFLOWS={
"requirement-trace":requirement_trace,"requirement-execution":requirement_execution,
"unlinked-tests":unlinked_tests,"requirement-change-plan":requirement_change_plan,
"acceptance-criteria":acceptance_criteria,"verification-methods":verification_methods,
"risk-test-plan":risk_test_plan,"requirement-revision-receipts":requirement_revision_receipts,
"traceability-drift":traceability_drift,"retired-requirement-links":retired_requirement_links}
