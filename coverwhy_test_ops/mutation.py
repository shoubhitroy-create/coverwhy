"""Mutation campaign evidence: explicit recorded mutant and test identities only."""
from __future__ import annotations
from collections import Counter, defaultdict
from datetime import date
from typing import Any
from .common import (MAX_DETAIL, array, boolean, choice, detail, envelope, fields,
                     identifier, ids, note, require, result)

STATES=("killed","survived","no_coverage","timeout","error","not_run","equivalent","excluded")
MEASURED=("killed","survived","no_coverage")
UNFINISHED=("timeout","error","not_run")

def _mutants(value: Any) -> tuple[list[str],dict[str,dict[str,str]]]:
    names=[]; rows={}
    for raw in array(value):
        r=fields(raw,("id","file","operator","status"))
        n=identifier(r["id"]); require(n not in rows,"duplicate mutant identity")
        names.append(n); rows[n]={"file":identifier(r["file"]),"operator":identifier(r["operator"]),"status":choice(r["status"],STATES)}
    return names,rows


def _campaign(value: Any) -> tuple[bool,list[str],dict[str,dict[str,str]]]:
    r=fields(value,("complete","mutants")); names,rows=_mutants(r["mutants"])
    return boolean(r["complete"]),names,rows


def mutation_score(body: dict[str, Any]) -> dict[str, Any]:
    w="mutation-score"; x=envelope(body,w,("campaign",)); complete,names,rows=_campaign(x["campaign"])
    counts=Counter(r["status"] for r in rows.values()); measured=sum(counts[k] for k in MEASURED)
    unfinished=sum(counts[k] for k in UNFINISHED)
    return result(w,{"listed_mutants":len(names),"killed":counts["killed"],"survived":counts["survived"],
                     "no_coverage":counts["no_coverage"],"excluded_or_equivalent":counts["excluded"]+counts["equivalent"],
                     "unfinished":unfinished,"recorded_score_numerator":counts["killed"],"recorded_score_denominator":measured,
                     "score_scope_complete":complete and not unfinished and measured>0},
                  ["measured_mutants_not_killed"] if counts["survived"]+counts["no_coverage"] else [],
                  ["campaign_incomplete_or_score_unavailable"] if not complete or unfinished or not measured else [])


def mutation_inventory_diff(body: dict[str, Any]) -> dict[str, Any]:
    w="mutation-inventory-diff"; x=envelope(body,w,("baseline","candidate","same_mutation_scope"))
    bc,bn,b=_campaign(x["baseline"]); ac,an,a=_campaign(x["candidate"]); scope=boolean(x["same_mutation_scope"])
    matched=set(b)&set(a); drift={n for n in matched if (b[n]["file"],b[n]["operator"])!=(a[n]["file"],a[n]["operator"])}
    gone=set(b)-set(a);added=set(a)-set(b)
    return result(w,{"baseline":len(b),"candidate":len(a),"baseline_only":len(gone),"candidate_only":len(added),
                     "matched_metadata_conflicts":len(drift)},["mutation_inventory_changed"] if bc and ac and scope and (gone or added) else [],
                  ["mutation_identity_or_scope_unverified"] if drift or not (bc and ac and scope) else [],
                  {"baseline_only_slots":detail(bn,gone),"candidate_only_slots":detail(an,added),"conflict_candidate_slots":detail(an,drift)})


def mutation_regression(body: dict[str, Any]) -> dict[str, Any]:
    w="mutation-regression";x=envelope(body,w,("baseline","candidate","same_mutation_scope"))
    bc,bn,b=_campaign(x["baseline"]);ac,an,a=_campaign(x["candidate"]);scope=boolean(x["same_mutation_scope"])
    reg=set(); recovered=set(); unverified=0; pairs=0
    for n in set(a)&set(b):
        if not scope or (a[n]["file"],a[n]["operator"])!=(b[n]["file"],b[n]["operator"]) or a[n]["status"] not in MEASURED or b[n]["status"] not in MEASURED:
            unverified+=1;continue
        pairs+=1
        if b[n]["status"]=="killed" and a[n]["status"] in ("survived","no_coverage"):reg.add(n)
        if a[n]["status"]=="killed" and b[n]["status"] in ("survived","no_coverage"):recovered.add(n)
    return result(w,{"comparable_mutants":pairs,"observed_killed_to_not_killed":len(reg),"observed_not_killed_to_killed":len(recovered),"unverified_matches":unverified},
                  ["matched_mutant_no_longer_killed"] if reg else [],["campaign_scope_or_pairs_incomplete"] if unverified or not(bc and ac and scope) or set(a)!=set(b) else [],
                  {"regression_candidate_slots":detail(an,reg),"recovered_candidate_slots":detail(an,recovered)})


def mutation_execution(body: dict[str, Any]) -> dict[str, Any]:
    w="mutation-execution";x=envelope(body,w,("planned_mutants","campaign"))
    planned=ids(x["planned_mutants"]);complete,names,rows=_campaign(x["campaign"])
    missing=set(planned)-set(rows);extra=set(rows)-set(planned)
    states=Counter(r["status"] for r in rows.values())
    review: list[str]=[];unknown: list[str]=[]
    note(review,states["error"] or states["timeout"],"mutation_execution_failed_or_timed_out")
    note(review,complete and missing,"complete_campaign_omitted_planned_mutant")
    note(review,extra,"mutation_outside_plan")
    note(unknown,not complete or missing or states["not_run"],"mutation_execution_evidence_incomplete")
    return result(w,{"planned":len(planned),"observed":len(rows),"missing":len(missing),"outside_plan":len(extra),
                     "timeouts":states["timeout"],"errors":states["error"],"not_run":states["not_run"]},review,unknown,
                  {"missing_plan_slots":detail(planned,missing),"outside_receipt_slots":detail(names,extra)})


def _day(value: Any) -> date:
    text=identifier(value)
    try: parsed=date.fromisoformat(text)
    except ValueError:
        from .common import InputError
        raise InputError("invalid explicit ISO calendar date") from None
    require(parsed.isoformat()==text,"expected exact YYYY-MM-DD date")
    return parsed


def mutation_waivers(body: dict[str, Any]) -> dict[str, Any]:
    w="mutation-waivers";x=envelope(body,w,("campaign","waivers","as_of"))
    complete,names,rows=_campaign(x["campaign"]);today=_day(x["as_of"]); approvals={}
    for raw in array(x["waivers"]):
        r=fields(raw,("id","kind","approved","expires")); n=identifier(r["id"]);require(n not in approvals,"duplicate mutation waiver")
        approvals[n]=(choice(r["kind"],("equivalent","excluded")),boolean(r["approved"]),_day(r["expires"]))
    waived={n for n,r in rows.items() if r["status"] in ("equivalent","excluded")}
    invalid={n for n in waived if n not in approvals or not approvals[n][1] or approvals[n][0]!=rows[n]["status"] or approvals[n][2]<today}
    expired={n for n in approvals if approvals[n][2]<today}
    stale=set(approvals)-waived
    return result(w,{"recorded_waived":len(waived),"missing_invalid_or_expired_approval":len(invalid),"expired_approval_records":len(expired),"waiver_without_matching_current_status":len(stale)},
                  ["waived_mutant_without_valid_approval"] if invalid else [],["campaign_incomplete"] if not complete else [],
                  {"invalid_waiver_mutant_slots":detail(names,invalid)})


def _kill_map(value: Any) -> tuple[list[str], dict[str,set[str]]]:
    names=[];mapping={}
    for raw in array(value):
        r=fields(raw,("mutant","tests"));n=identifier(r["mutant"]);require(n not in mapping,"duplicate killer receipt")
        names.append(n);mapping[n]=set(ids(r["tests"]))
    return names,mapping


def mutation_killer_evidence(body: dict[str, Any]) -> dict[str, Any]:
    w="mutation-killer-evidence";x=envelope(body,w,("campaign","executed_tests","killer_records","receipts_complete"))
    complete,names,rows=_campaign(x["campaign"]); executed=set(ids(x["executed_tests"]));_,kill=_kill_map(x["killer_records"])
    receipts=boolean(x["receipts_complete"])
    killed={n for n,r in rows.items() if r["status"]=="killed"}
    absent={n for n in killed if not kill.get(n)}
    contradiction={n for n,ts in kill.items() if ts and (n not in killed or bool(ts-executed))}
    return result(w,{"reported_killed":len(killed),"killed_without_killer_record":len(absent),
                      "contradictory_killer_records":len(contradiction)},["killer_evidence_contradiction"] if contradiction else [],
                  ["killer_evidence_incomplete"] if absent or not(complete and receipts) else [],
                  {"killed_without_record_slots":detail(names,absent)})


def mutation_changed_files(body: dict[str, Any]) -> dict[str, Any]:
    w="mutation-changed-files";x=envelope(body,w,("changed_files","captured_files","campaign","same_revision"))
    changed=ids(x["changed_files"]); captured=set(ids(x["captured_files"])); complete,names,rows=_campaign(x["campaign"]); same=boolean(x["same_revision"])
    counts=Counter(r["file"] for r in rows.values())
    missing=set(changed)-captured; no_mutants={n for n in set(changed)&captured if not counts[n]}
    unexpected=set(counts)-captured
    return result(w,{"changed_files":len(changed),"changed_files_not_captured":len(missing),
                      "captured_changed_files_without_listed_mutants":len(no_mutants),"mutants_outside_captured_files":len(unexpected)},
                  ["changed_file_mutation_capture_missing"] if missing and same and complete else [],
                  ["file_capture_or_revision_unverified"] if not (same and complete) or unexpected or missing else [],
                  {"missing_changed_file_slots":detail(changed,missing),"empty_capture_slots":detail(changed,no_mutants)})


def mutation_reproducibility(body: dict[str, Any]) -> dict[str, Any]:
    w="mutation-reproducibility";x=envelope(body,w,("campaigns","same_execution_context"))
    campaigns=array(x["campaigns"]);require(2<=len(campaigns)<=30,"expected two to thirty saved campaigns")
    same=boolean(x["same_execution_context"]);state=defaultdict(set); metadata=defaultdict(set); appearances: Counter[str]=Counter(); all_complete=True
    for raw in campaigns:
        complete,_,rows=_campaign(raw); all_complete &= complete
        for name,r in rows.items():
            appearances[name]+=1;state[name].add(r["status"]);metadata[name].add((r["file"],r["operator"]))
    eligible={n for n in appearances if appearances[n]==len(campaigns) and len(metadata[n])==1 and state[n]<=set(MEASURED)} if same else set()
    unstable={n for n in eligible if len(state[n])>1}
    return result(w,{"campaigns":len(campaigns),"eligible_repeated_mutants":len(eligible),"outcome_disagreements":len(unstable),
                     "unverified_identities":len(appearances)-len(eligible)},["repeated_mutant_outcome_disagreement"] if unstable else [],
                  ["repeated_scope_or_evidence_incomplete"] if not all_complete or len(eligible)!=len(appearances) or not same else [])


def mutation_sampling(body: dict[str, Any]) -> dict[str, Any]:
    w="mutation-sampling";x=envelope(body,w,("population","sampled_ids"))
    names,rows=_mutants(x["population"]); sample=set(ids(x["sampled_ids"]));outside=sample-set(rows)
    groups=defaultdict(list)
    for n,r in rows.items():groups[r["operator"]].append(n)
    records=[{"operator_slot":i,"eligible":len(ns),"sampled":len(set(ns)&sample)} for i,ns in enumerate(groups.values(),1)]
    empty=sum(r["sampled"]==0 for r in records)
    return result(w,{"declared_population":len(names),"sampled_known":len(sample&set(names)),
                      "outside_population":len(outside),"operator_groups":len(groups),"operator_groups_not_sampled":empty},
                  ["mutation_sample_omits_declared_operator_group"] if empty else [],
                  ["sample_outside_declared_population"] if outside else [],{"operator_groups":records[:MAX_DETAIL]})


def mutation_unique_kills(body: dict[str, Any]) -> dict[str, Any]:
    w="mutation-unique-kills";x=envelope(body,w,("tests","campaign","killer_records","complete_killer_evidence"))
    tests=ids(x["tests"]);complete,names,rows=_campaign(x["campaign"]);_,mapping=_kill_map(x["killer_records"])
    attest=boolean(x["complete_killer_evidence"]); killed={n for n,r in rows.items() if r["status"]=="killed"}
    test_set=set(tests)
    usable=complete and attest and mapping.keys()==killed and all(ts and ts<=test_set for ts in mapping.values())
    counts=Counter(t for ts in mapping.values() if len(ts)==1 for t in ts) if usable else Counter()
    return result(w,{"reported_tests":len(tests),"reported_killed_mutants":len(killed),
                      "tests_with_unique_recorded_kills":len(counts) if usable else None,
                      "mutants_with_single_recorded_killer":sum(counts.values()) if usable else None},
                  [],[] if usable else ["complete_killer_population_unverified"],
                  {"test_slots_with_unique_kill":detail(tests,set(counts))})

WORKFLOWS = {
    "mutation-score": mutation_score,
    "mutation-inventory-diff": mutation_inventory_diff,
    "mutation-regression": mutation_regression,
    "mutation-execution": mutation_execution,
    "mutation-waivers": mutation_waivers,
    "mutation-killer-evidence": mutation_killer_evidence,
    "mutation-changed-files": mutation_changed_files,
    "mutation-reproducibility": mutation_reproducibility,
    "mutation-sampling": mutation_sampling,
    "mutation-unique-kills": mutation_unique_kills,
}
