"""Explicit property/fuzz generation and counterexample evidence."""
from __future__ import annotations
from collections import Counter
from typing import Any
from .common import MAX_DETAIL,array,boolean,choice,detail,envelope,fields,identifier,integer,fingerprint,require,result


def property_trial_budget(body:dict[str,Any])->dict[str,Any]:
    w="property-trial-budget";x=envelope(body,w,("properties","receipts"))
    required={};names=[]
    for raw in array(x["properties"]):
        r=fields(raw,("id","minimum_valid_trials"));n=identifier(r["id"]);require(n not in required,"duplicate property")
        names.append(n);required[n]=integer(r["minimum_valid_trials"],1,10**7)
    receipts={}
    for raw in array(x["receipts"]):
        r=fields(raw,("property","complete","valid_trials","discarded_trials","failed_trials"));n=identifier(r["property"]);require(n not in receipts,"duplicate trial receipt")
        valid=integer(r["valid_trials"],hi=10**7);discard=integer(r["discarded_trials"],hi=10**7);fail=integer(r["failed_trials"],hi=10**7)
        require(fail<=valid,"failed trials exceed valid trials")
        receipts[n]=(boolean(r["complete"]),valid,discard,fail)
    short={n for n in names if n in receipts and receipts[n][0] and receipts[n][1]<required[n]}
    unknown={n for n in names if n not in receipts or not receipts[n][0]}
    return result(w,{"expected_properties":len(names),"complete_trial_budget_shortfalls":len(short),
                     "properties_without_complete_receipt":len(unknown),"reported_failed_trials":sum(v[3] for v in receipts.values())},
                  ["property_valid_trial_budget_not_met"] if short else [],["property_receipt_incomplete_or_unbound"] if unknown or set(receipts)-set(required) else [],
                  {"shortfall_property_slots":detail(names,short)})


def generator_discard(body:dict[str,Any])->dict[str,Any]:
    w="generator-discard";x=envelope(body,w,("baseline","candidate","same_generator_scope","maximum_discard_fraction_ppm"))
    threshold=integer(x["maximum_discard_fraction_ppm"],0,10**6)
    def sample(raw):
        r=fields(raw,("valid","discarded","complete"));v=integer(r["valid"],hi=10**9);d=integer(r["discarded"],hi=10**9)
        return v,d,boolean(r["complete"])
    b,bd,bc=sample(x["baseline"]);a,ad,ac=sample(x["candidate"])
    scope=boolean(x["same_generator_scope"]);usable=bc and ac and scope and b+bd>0 and a+ad>0
    increased=ad*(b+bd)>bd*(a+ad) if usable else None;over=ad*10**6>threshold*(a+ad) if usable else None
    return result(w,{"baseline_discard_fraction":{"numerator":bd,"denominator":b+bd},
                     "candidate_discard_fraction":{"numerator":ad,"denominator":a+ad},
                     "discard_fraction_increased":increased,"declared_candidate_discard_fraction_exceeded":over},
                  ["generator_discard_budget_exceeded"] if over else [],[] if usable else ["generator_sample_scope_or_denominator_unverified"])


def counterexample_minimization(body:dict[str,Any])->dict[str,Any]:
    w="counterexample-minimization";x=envelope(body,w,("original","minimized","same_oracle_context"))
    def sample(raw):
        r=fields(raw,("input_sha256","bytes","outcome","failure_fingerprint"))
        state=choice(r["outcome"],("failure","pass","unknown","timeout"))
        digest=fingerprint(r["input_sha256"]);f=None if r["failure_fingerprint"] is None else identifier(r["failure_fingerprint"])
        require(state!="failure" or f is not None,"failure receipt needs declared fingerprint")
        return digest,integer(r["bytes"],hi=2**40),state,f
    b=sample(x["original"]);a=sample(x["minimized"]);scope=boolean(x["same_oracle_context"])
    matched=scope and b[2]==a[2]=="failure" and b[3]==a[3]
    return result(w,{"original_bytes":b[1],"minimized_bytes":a[1],"bytes_removed":b[1]-a[1],
                     "same_failure_fingerprint_observed":matched if scope and b[2]==a[2]=="failure" else None,
                     "different_input_digest":b[0]!=a[0]},["minimized_input_failed_to_preserve_recorded_oracle"] if scope and b[2]=="failure" and a[2] not in ("unknown","timeout") and not matched else [],
                  [] if matched else ["counterexample_preservation_not_established"])


def seed_replay(body:dict[str,Any])->dict[str,Any]:
    w="seed-replay";x=envelope(body,w,("planned_seed","attempt_receipts","same_oracle_context"))
    planned=identifier(x["planned_seed"]);context=boolean(x["same_oracle_context"])
    outcomes=set();fingerprints=set();wrong=unknown=0;seen=set();matching=0
    for raw in array(x["attempt_receipts"]):
        r=fields(raw,("attempt_id","seed","outcome","failure_fingerprint"));n=identifier(r["attempt_id"]);require(n not in seen,"duplicate replay attempt")
        seen.add(n);seed=identifier(r["seed"]);state=choice(r["outcome"],("pass","failure","timeout","unknown"))
        key=None if r["failure_fingerprint"] is None else identifier(r["failure_fingerprint"])
        require(state!="failure" or key is not None,"failure receipt requires fingerprint")
        if seed!=planned:wrong+=1;continue
        matching+=1;outcomes.add(state)
        if key is not None and state=="failure":fingerprints.add(key)
        if state in ("unknown","timeout"):unknown+=1
    mixed=len(outcomes-{"unknown","timeout"})>1
    conflict=context and mixed
    # Recorded pass and failure stay visible; "none mixed" needs comparable, repeated replays.
    observed=mixed if mixed or (context and matching>=2 and not unknown) else None
    return result(w,{"matching_seed_replays":matching,"wrong_seed_receipts":wrong,
                     "mixed_pass_failure_observed":observed,"distinct_failure_fingerprints":len(fingerprints) if context else None},
                  ["same_seed_replay_outcome_disagrees"] if conflict or context and len(fingerprints)>1 else [],
                  ["seed_replay_scope_or_receipts_unverified"] if not context or matching<2 or unknown or wrong else [])


def label_coverage(body:dict[str,Any])->dict[str,Any]:
    w="label-coverage";x=envelope(body,w,("minimum_label_fraction_ppm","total_valid_trials","label_counts","complete"))
    total=integer(x["total_valid_trials"],hi=10**9);thresholds={};names=[]
    for raw in array(x["minimum_label_fraction_ppm"]):
        r=fields(raw,("label","fraction_ppm"));n=identifier(r["label"]);require(n not in thresholds,"duplicate label policy")
        names.append(n);thresholds[n]=integer(r["fraction_ppm"],0,10**6)
    counts={}
    for raw in array(x["label_counts"]):
        r=fields(raw,("label","count"));n=identifier(r["label"]);require(n not in counts,"duplicate label count")
        counts[n]=integer(r["count"],0,total)
    complete=boolean(x["complete"]);usable=complete and total>0
    gaps={n for n in names if n in counts and counts[n]*10**6<thresholds[n]*total} if usable else set()
    missing=set(names)-set(counts)
    return result(w,{"required_labels":len(names),"labels_with_threshold_shortfall":len(gaps) if usable else None,"labels_without_observed_count":len(missing)},
                  ["generated_trial_label_fraction_below_contract"] if gaps else [],["label_observation_scope_incomplete"] if not usable or missing else [],
                  {"shortfall_label_slots":detail(names,gaps)})


def seed_schedule(body:dict[str,Any])->dict[str,Any]:
    w="seed-schedule";x=envelope(body,w,("required_seeds","observed_seed_receipts"))
    required={}
    for raw in array(x["required_seeds"]):
        r=fields(raw,("seed","minimum_attempts"));n=identifier(r["seed"]);require(n not in required,"duplicate seed schedule")
        required[n]=integer(r["minimum_attempts"],1,1000)
    seen=set();counts:Counter[str]=Counter()
    for raw in array(x["observed_seed_receipts"]):
        r=fields(raw,("seed","attempt_id","completed"));n=identifier(r["seed"]);r_id=identifier(r["attempt_id"]);require(r_id not in seen,"duplicate seed attempt")
        seen.add(r_id);complete=boolean(r["completed"])
        if complete:counts[n]+=1
    gaps={n for n,v in required.items() if counts[n]<v}
    return result(w,{"scheduled_seeds":len(required),"seeds_without_completed_attempt_minimum":len(gaps),
                     "completed_attempts_outside_schedule":sum(counts[n] for n in counts if n not in required)},[],
                  ["scheduled_seed_completion_evidence_missing"] if gaps else [],{"seed_schedule_gap_slots":detail(list(required),gaps)})


def boundary_bins(body:dict[str,Any])->dict[str,Any]:
    w="boundary-bins";x=envelope(body,w,("declared_bins","observed_values","complete"))
    bins=[]
    for raw in array(x["declared_bins"]):
        r=fields(raw,("lower","upper","minimum"));lo=integer(r["lower"],-10**12,10**12);hi=integer(r["upper"],-10**12,10**12)
        require(lo<=hi,"invalid bin bounds");bins.append((lo,hi,integer(r["minimum"],hi=10**7)))
    require(bins and len(bins)<=100,"expected one to one hundred disjoint bins")
    sorted_bins=sorted(bins);require(all(sorted_bins[i-1][1]<b[0] for i,b in enumerate(sorted_bins) if i),"overlapping declared bins")
    values=[integer(v,-10**12,10**12) for v in array(x["observed_values"])]
    import bisect
    indexed=sorted((lo,hi,slot) for slot,(lo,hi,_) in enumerate(bins))
    starts=[r[0] for r in indexed];counts=[0]*len(bins);outside=0
    for value in values:
        i=bisect.bisect_right(starts,value)-1
        if i<0 or value>indexed[i][1]:outside+=1
        else:counts[indexed[i][2]]+=1
    complete=boolean(x["complete"]);short=[i+1 for i,(_,_,n) in enumerate(bins) if counts[i]<n]
    return result(w,{"observed_values":len(values),"values_outside_declared_bins":outside,
                     "bins_below_declared_minimum":len(short)},["generator_boundary_bin_shortfall"] if short and complete else [],
                  [] if complete else ["generator_sampling_incomplete"],{"shortfall_bin_slots":short[:MAX_DETAIL]})


def generated_input_diversity(body:dict[str,Any])->dict[str,Any]:
    w="generated-input-diversity";x=envelope(body,w,("entries","complete","minimum_distinct"))
    values=[fingerprint(v) for v in array(x["entries"])]
    complete=boolean(x["complete"]);minimum=integer(x["minimum_distinct"],0,10**7);counts=Counter(values);distinct=len(counts)
    return result(w,{"generated_entries":len(values),"distinct_input_digests":distinct,
                     "duplicate_digest_groups":sum(v>1 for v in counts.values()),"duplicate_excess_entries":len(values)-distinct},
                  ["distinct_generated_input_budget_shortfall"] if complete and distinct<minimum else [],
                  [] if complete else ["generated_input_population_incomplete"])


def _transition(value:Any)->tuple[str,str,str]:
    r=fields(value,("from","action","to"));return identifier(r["from"]),identifier(r["action"]),identifier(r["to"])


def model_transition_coverage(body:dict[str,Any])->dict[str,Any]:
    w="model-transition-coverage";x=envelope(body,w,("required_transitions","observed_transitions","complete"))
    req=[_transition(r) for r in array(x["required_transitions"])];require(len(req)==len(set(req)),"duplicate required transition")
    obs={_transition(r) for r in array(x["observed_transitions"])};missing=set(req)-obs;extra=obs-set(req)
    complete=boolean(x["complete"])
    return result(w,{"required_transitions":len(req),"matched_transitions":len(set(req)&obs),
                     "unobserved_required_transitions":len(missing),"observed_undeclared_transitions":len(extra)},
                  ["observed_undeclared_model_transition"] if extra else [],["model_transition_evidence_incomplete"] if missing or not complete else [],
                  {"unobserved_transition_slots":[i for i,v in enumerate(req,1) if v in missing][:MAX_DETAIL]})


def differential_oracle(body:dict[str,Any])->dict[str,Any]:
    w="differential-oracle";x=envelope(body,w,("case_receipts","same_oracle_scope"))
    seen=[];seen_ids=set();disagree=[];unknown=0
    scope=boolean(x["same_oracle_scope"])
    for raw in array(x["case_receipts"]):
        r=fields(raw,("case","reference","candidate"));n=identifier(r["case"]);require(n not in seen_ids,"duplicate oracle case")
        seen.append(n);seen_ids.add(n)
        vals=[]
        for side in ("reference","candidate"):
            o=fields(r[side],("state","result_fingerprint"));state=choice(o["state"],("completed","error","timeout","unknown"))
            fp=None if o["result_fingerprint"] is None else fingerprint(o["result_fingerprint"])
            require(state!="completed" or fp is not None,"completed oracle receipt lacks fingerprint")
            vals.append((state,fp))
        if not scope or any(v[0]!="completed" for v in vals):unknown+=1
        elif vals[0][1]!=vals[1][1]:disagree.append(n)
    return result(w,{"paired_cases":len(seen),"comparable_result_disagreements":len(disagree),"unverified_pairs":unknown},
                  ["differential_oracle_result_disagreement"] if disagree else [],["differential_oracle_scope_or_execution_unverified"] if unknown else [],
                  {"disagreement_case_slots":detail(seen,set(disagree))})

WORKFLOWS={
"property-trial-budget":property_trial_budget,"generator-discard":generator_discard,
"counterexample-minimization":counterexample_minimization,"seed-replay":seed_replay,
"label-coverage":label_coverage,"seed-schedule":seed_schedule,"boundary-bins":boundary_bins,
"generated-input-diversity":generated_input_diversity,"model-transition-coverage":model_transition_coverage,
"differential-oracle":differential_oracle}
