"""Explicit test-data integrity, split leakage and fixture relationship evidence."""
from __future__ import annotations
from collections import Counter,defaultdict
from datetime import date
from typing import Any
from .common import MAX_DETAIL,array,boolean,choice,detail,envelope,fields,fingerprint,identifier,ids,integer,require,result


def _partitions(value:Any,key:str,validator)->tuple[list[str],dict[str,set[str]]]:
    names=[];groups={}
    for raw in array(value):
        r=fields(raw,("partition",key));n=identifier(r["partition"]);require(n not in groups,"duplicate partition")
        names.append(n);groups[n]={validator(v) for v in array(r[key])}
    return names,groups


def dataset_split_leakage(body:dict[str,Any])->dict[str,Any]:
    w="dataset-split-leakage";x=envelope(body,w,("partitions","same_digest_definition"))
    names,groups=_partitions(x["partitions"],"input_digests",fingerprint);scope=boolean(x["same_digest_definition"])
    memberships:dict[str,list[int]]=defaultdict(list)
    for i,n in enumerate(names,1):
        for d in groups[n]:memberships[d].append(i)
    overlaps=[slots for slots in memberships.values() if len(slots)>1] if scope else []
    return result(w,{"partitions":len(names),"distinct_input_digests":len(memberships),
                     "input_digests_in_multiple_partitions":len(overlaps) if scope else None},
                  ["same_input_digest_appears_in_multiple_partitions"] if overlaps else [],
                  [] if scope else ["input_digest_definition_unverified"],
                  {"overlap_partition_slots":[slots[:MAX_DETAIL] for slots in sorted(overlaps)[:MAX_DETAIL]]})


def group_split_leakage(body:dict[str,Any])->dict[str,Any]:
    w="group-split-leakage";x=envelope(body,w,("partition_records","group_identity_scope_confirmed"))
    by:dict[str,set[str]]=defaultdict(set);groups:dict[str,int]={};scope=boolean(x["group_identity_scope_confirmed"])
    for raw in array(x["partition_records"]):
        r=fields(raw,("partition","group"));p=identifier(r["partition"]);g=identifier(r["group"])
        if p not in groups:groups[p]=len(groups)+1
        by[g].add(p)
    overlaps=[sorted(groups[p] for p in partitions) for partitions in by.values() if len(partitions)>1] if scope else []
    return result(w,{"observed_groups":len(by),"observed_partitions":len(groups),
                     "group_ids_crossing_partition_boundaries":len(overlaps) if scope else None},
                  ["same_group_identity_spans_multiple_partitions"] if overlaps else [],
                  [] if scope else ["group_identity_definition_unverified"],{"cross_partition_group_slots":[slots[:MAX_DETAIL] for slots in sorted(overlaps)[:MAX_DETAIL]]})


def _date(value:Any)->date:
    text=identifier(value)
    try:d=date.fromisoformat(text)
    except ValueError:
        from .common import InputError
        raise InputError("expected explicit calendar date") from None
    require(d.isoformat()==text,"expected exact YYYY-MM-DD");return d


def temporal_split_leakage(body:dict[str,Any])->dict[str,Any]:
    w="temporal-split-leakage";x=envelope(body,w,("boundary_date","records","date_semantics_comparable"))
    boundary=_date(x["boundary_date"]);scope=boolean(x["date_semantics_comparable"]);late=[];early=[];unknown=0
    for i,raw in enumerate(array(x["records"]),1):
        r=fields(raw,("partition","event_date"));p=choice(r["partition"],("training","held_out"))
        if r["event_date"] is None:unknown+=1;continue
        d=_date(r["event_date"])
        if scope and p=="training" and d>=boundary:late.append(i)
        if scope and p=="held_out" and d<boundary:early.append(i)
    return result(w,{"training_on_or_after_holdout_boundary":len(late) if scope else None,
                     "holdout_before_boundary":len(early) if scope else None,"missing_event_dates":unknown},
                  ["recorded_temporal_partition_boundary_violation"] if late or early else [],
                  ["event_date_scope_or_value_unverified"] if not scope or unknown else [],
                  {"late_training_record_slots":late[:MAX_DETAIL],"early_holdout_record_slots":early[:MAX_DETAIL]})


def oracle_label_conflict(body:dict[str,Any])->dict[str,Any]:
    w="oracle-label-conflict";x=envelope(body,w,("labeled_inputs","same_label_definition"))
    by:dict[str,set[str]]=defaultdict(set);first={};scope=boolean(x["same_label_definition"])
    for i,raw in enumerate(array(x["labeled_inputs"]),1):
        r=fields(raw,("input_sha256","expected_label"));d=fingerprint(r["input_sha256"]);l=identifier(r["expected_label"])
        by[d].add(l)
        if d not in first:first[d]=i
    conflict={d for d,labels in by.items() if len(labels)>1} if scope else set()
    return result(w,{"distinct_inputs_with_expected_labels":len(by),"input_digests_with_contradictory_labels":len(conflict) if scope else None},
                  ["same_input_digest_has_contradictory_expected_labels"] if conflict else [],
                  [] if scope else ["expected_label_scope_unverified"],{"first_record_slots":sorted(first[d] for d in conflict)[:MAX_DETAIL]})


def fixture_references(body:dict[str,Any])->dict[str,Any]:
    w="fixture-references";x=envelope(body,w,("parent_keys","child_references","parent_inventory_complete"))
    parents=set(ids(x["parent_keys"]));seen=set();missing=[];nullable=0
    for i,raw in enumerate(array(x["child_references"]),1):
        r=fields(raw,("child","parent"));n=identifier(r["child"]);require(n not in seen,"duplicate child identity");seen.add(n)
        if r["parent"] is None:nullable+=1
        elif identifier(r["parent"]) not in parents:missing.append(i)
    scope=boolean(x["parent_inventory_complete"])
    return result(w,{"parent_keys":len(parents),"child_rows":len(seen),"null_references":nullable,
                     "references_without_listed_parent":len(missing)},["foreign_key_parent_not_in_complete_fixture_inventory"] if missing and scope else [],
                  [] if scope else ["parent_fixture_inventory_incomplete"],{"unbound_child_slots":missing[:MAX_DETAIL]})


def fixture_relationship_cardinality(body:dict[str,Any])->dict[str,Any]:
    w="fixture-relationship-cardinality";x=envelope(body,w,("parent_keys","child_references","minimum_children","maximum_children","complete"))
    names=ids(x["parent_keys"]);parents=set(names);lo=integer(x["minimum_children"],hi=10**7);hi=integer(x["maximum_children"],hi=10**7)
    require(lo<=hi,"invalid cardinality contract");counts:Counter[str]=Counter();seen=set();unknown=0
    for raw in array(x["child_references"]):
        r=fields(raw,("child","parent"));n=identifier(r["child"]);require(n not in seen,"duplicate relationship child");seen.add(n)
        p=identifier(r["parent"])
        if p not in parents:unknown+=1
        else:counts[p]+=1
    complete=boolean(x["complete"]);few={n for n in names if counts[n]<lo};many={n for n in names if counts[n]>hi}
    return result(w,{"parent_keys":len(names),"parents_above_maximum":len(many),"parents_below_minimum":len(few) if complete else None,
                     "references_outside_parent_inventory":unknown},["fixture_relationship_cardinality_conflict"] if many or (complete and few) else [],
                  ["relationship_inventory_incomplete"] if not complete or unknown else [],
                  {"above_maximum_parent_slots":detail(names,many),"below_minimum_parent_slots":detail(names,few) if complete else []})


def fixture_reconciliation(body:dict[str,Any])->dict[str,Any]:
    w="fixture-reconciliation";x=envelope(body,w,("group_totals","component_rows","complete"))
    names=[];totals={};actual:Counter[str]=Counter();unknown=0;seen=set()
    for raw in array(x["group_totals"]):
        r=fields(raw,("group","expected_minor_units"));n=identifier(r["group"]);require(n not in totals,"duplicate group control total")
        names.append(n);totals[n]=integer(r["expected_minor_units"],-10**12,10**12)
    for raw in array(x["component_rows"]):
        r=fields(raw,("row","group","minor_units"));rid=identifier(r["row"]);require(rid not in seen,"duplicate component row")
        seen.add(rid);n=identifier(r["group"]);v=integer(r["minor_units"],-10**12,10**12)
        if n in totals:actual[n]+=v
        else:unknown+=1
    complete=boolean(x["complete"]);mismatch={n for n in names if totals[n]!=actual[n]} if complete else set()
    return result(w,{"declared_group_totals":len(names),"groups_with_reconciliation_difference":len(mismatch) if complete else None,
                     "component_rows_outside_group_controls":unknown},["fixture_component_totals_do_not_reconcile"] if mismatch else [],
                  ["group_reconciliation_scope_incomplete"] if unknown or not complete else [],
                  {"mismatching_group_slots":detail(names,mismatch)})


def forbidden_fixture_fields(body:dict[str,Any])->dict[str,Any]:
    w="forbidden-fixture-fields";x=envelope(body,w,("forbidden_fields","fixture_schema_inventory","complete"))
    forbidden=set(ids(x["forbidden_fields"]));conflicts=[];seen=set()
    for slot,raw in enumerate(array(x["fixture_schema_inventory"]),1):
        r=fields(raw,("fixture","fields"));n=identifier(r["fixture"]);require(n not in seen,"duplicate fixture schema")
        seen.add(n);fields_seen=ids(r["fields"]);hit=set(fields_seen)&forbidden
        if hit:conflicts.append({"fixture_slot":slot,"forbidden_field_count":len(hit)})
    complete=boolean(x["complete"])
    return result(w,{"fixture_schemas":len(seen),"schemas_with_forbidden_field_names":len(conflicts)},
                  ["declared_forbidden_field_name_present_in_fixture_schema"] if conflicts else [],
                  [] if complete else ["fixture_schema_inventory_incomplete"],{"conflicts":conflicts[:MAX_DETAIL]})


def redaction_linkability(body:dict[str,Any])->dict[str,Any]:
    w="redaction-linkability";x=envelope(body,w,("sensitive_value_digests","exported_value_digests","same_digest_definition"))
    a={fingerprint(v) for v in array(x["sensitive_value_digests"])};b={fingerprint(v) for v in array(x["exported_value_digests"])}
    scope=boolean(x["same_digest_definition"]);shared=a&b if scope else set()
    return result(w,{"sensitive_digest_count":len(a),"exported_digest_count":len(b),"shared_exact_digests":len(shared) if scope else None},
                  ["sensitive_value_digest_reappears_in_test_export"] if shared else [],
                  [] if scope else ["redaction_digest_definition_unverified"])


def duplicate_test_templates(body:dict[str,Any])->dict[str,Any]:
    w="duplicate-test-templates";x=envelope(body,w,("test_templates","same_fingerprint_definition"))
    names=[];seen=set();groups:dict[str,list[int]]=defaultdict(list);scope=boolean(x["same_fingerprint_definition"])
    for slot,raw in enumerate(array(x["test_templates"]),1):
        r=fields(raw,("test","template_sha256"));n=identifier(r["test"]);require(n not in seen,"duplicate test identity")
        seen.add(n);names.append(n);groups[fingerprint(r["template_sha256"])].append(slot)
    repeats=[slots for slots in groups.values() if len(slots)>1] if scope else []
    return result(w,{"test_templates":len(names),"shared_exact_template_groups":len(repeats) if scope else None,
                     "test_ids_in_shared_template_groups":sum(map(len,repeats)) if scope else None},[],
                  [] if scope else ["template_fingerprint_definition_unverified"],{"shared_template_test_slots":[slots[:MAX_DETAIL] for slots in repeats[:MAX_DETAIL]]})

WORKFLOWS={
"dataset-split-leakage":dataset_split_leakage,"group-split-leakage":group_split_leakage,
"temporal-split-leakage":temporal_split_leakage,"oracle-label-conflict":oracle_label_conflict,
"fixture-references":fixture_references,"fixture-relationship-cardinality":fixture_relationship_cardinality,
"fixture-reconciliation":fixture_reconciliation,"forbidden-fixture-fields":forbidden_fixture_fields,
"redaction-linkability":redaction_linkability,"duplicate-test-templates":duplicate_test_templates}

# Cross-lane overlap: retained only in the private development checkpoint.
# Exclude these five generic data-integrity questions from the source preview
# public dispatcher and distinct capability count; another lane owns them.
QUARANTINED = frozenset({"dataset-split-leakage", "group-split-leakage", "fixture-references",
                         "fixture-relationship-cardinality", "fixture-reconciliation"})
PROPOSED_WORKFLOWS = {name: handler for name, handler in WORKFLOWS.items() if name not in QUARANTINED}
