"""Stateful API receipt invariants, separate from live API/runtime diagnosis."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .core import Review, boolean, choice, digest, index, label, labels, need, num, obj, seq


def state_transitions(e:dict[str,Any],r:Review)->None:
    e=obj(e,"initial_states","terminal_states","transitions","traces")
    initial,terminal=labels(e["initial_states"]),labels(e["terminal_states"])
    permitted=set()
    for raw in seq(e["transitions"]):
        p=obj(raw,"from","event","to")
        edge=tuple(label(p[k]) for k in ("from","event","to"));need(edge not in permitted);permitted.add(edge)
    traces=seq(e["traces"]);r.metrics.update(allowed_transition_declarations=len(permitted),trace_receipts=len(traces))
    for slot,raw in enumerate(traces,1):
        p=obj(raw,"initial","steps","finished")
        state=label(p["initial"]);finished=boolean(p["finished"])
        if state not in initial:r.add("trace_initial_state_not_declared",slot,absent=True)
        for step in seq(p["steps"]):
            v=obj(step,"event","to")
            ev,nxt=label(v["event"]),label(v["to"])
            if (state,ev,nxt) not in permitted:r.add("recorded_transition_not_in_declared_state_machine",slot,absent=True)
            state=nxt
        if finished and state not in terminal:r.add("completed_trace_does_not_end_in_declared_terminal_state",slot,absent=True)


def optimistic_update(e:dict[str,Any],r:Review)->None:
    e=obj(e,"receipts")
    rows=seq(e["receipts"]);r.metrics["conditional_write_receipts"]=len(rows)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"expected_revision","observed_revision_before","recorded_disposition")
        expected=digest(p["expected_revision"]);before=digest(p["observed_revision_before"])
        action=choice(p["recorded_disposition"],("accepted","conflict-rejected","unknown"))
        if action=="unknown":r.add("conditional_write_outcome_unrecorded",slot,uncertain=True)
        elif expected!=before and action=="accepted":r.add("accepted_write_with_recorded_stale_precondition",slot)
        elif expected==before and action=="conflict-rejected":r.add("conflict_despite_matching_recorded_revision_review",slot,uncertain=True)


def redirect_method(e:dict[str,Any],r:Review)->None:
    e=obj(e,"receipts")
    rows=seq(e["receipts"]);r.metrics["redirect_receipts"]=len(rows)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"status","request_method","followed_method","policy")
        status=num(p["status"],300,399);need(status in (301,302,303,307,308))
        a=label(p["request_method"],limit=32);b=label(p["followed_method"],limit=32)
        need(all(v.isascii() and v.isupper() and v.isalpha() for v in (a,b)))
        policy=choice(p["policy"],("preserve","get","declared-unspecified"))
        if status in (307,308) and a!=b:r.add("recorded_method_changed_on_preserving_redirect",slot)
        elif policy=="preserve" and a!=b:r.add("recorded_method_differs_from_declared_preserve_policy",slot)
        elif policy=="get" and b!="GET":r.add("recorded_followup_differs_from_declared_get_policy",slot)
        elif policy=="declared-unspecified" and status not in (307,308):
            r.add("redirect_method_policy_unrecorded_for_status",slot,uncertain=True)


def error_handling(e:dict[str,Any],r:Review)->None:
    e=obj(e,"error_policies","observations")
    actions=("retry","stop","reauthenticate-locally","manual-review")
    def policy(raw:Any):
        p=obj(raw,"error_class","permitted_actions")
        values=labels(p["permitted_actions"],4);need(bool(values) and values<=set(actions))
        return label(p["error_class"]),values
    policies=index(e["error_policies"],policy)
    observations=seq(e["observations"]);r.metrics.update(error_policies=len(policies),handling_receipts=len(observations))
    for slot,raw in enumerate(observations,1):
        p=obj(raw,"error_class","observed_action");key=label(p["error_class"])
        action=choice(p["observed_action"],actions+("unknown",))
        if key not in policies:r.add("recorded_error_class_no_declared_handling_policy",slot,absent=True)
        elif action=="unknown":r.add("error_handling_action_unrecorded",slot,uncertain=True)
        elif action not in policies[key]:r.add("recorded_error_handling_not_permitted_by_declared_policy",slot)


def omitted_defaults(e:dict[str,Any],r:Review)->None:
    e=obj(e,"client_assumptions","server_defaults","omitted_parameters")
    def entry(raw:Any):
        p=obj(raw,"operation","parameter","fallback_fingerprint")
        return (label(p["operation"]),label(p["parameter"])),digest(p["fallback_fingerprint"])
    clients,servers=index(e["client_assumptions"],entry),index(e["server_defaults"],entry)
    omitted=[]
    for raw in seq(e["omitted_parameters"]):
        p=obj(raw,"operation","parameter")
        omitted.append((label(p["operation"]),label(p["parameter"])))
    r.metrics["omitted_parameter_receipts"]=len(omitted)
    for slot,key in enumerate(omitted,1):
        if key not in clients or key not in servers:r.add("omitted_parameter_fallback_evidence_unlisted",slot,absent=True)
        elif clients[key]!=servers[key]:r.add("client_assumed_fallback_differs_from_recorded_server_default",slot)


def page_entity_accounting(e:dict[str,Any],r:Review)->None:
    e=obj(e,"pages","declared_unique_total")
    expected=num(e["declared_unique_total"]) if e["declared_unique_total"] is not None else None
    seen:Counter[str]=Counter()
    pages=seq(e["pages"])
    for slot,raw in enumerate(pages,1):
        p=obj(raw,"entity_ids")
        ids=[label(v) for v in seq(p["entity_ids"])]
        within=Counter(ids)
        if any(v>1 for v in within.values()):r.add("same_entity_repeated_within_recorded_page",slot)
        if seen.keys()&within.keys():r.add("same_entity_repeated_on_distinct_recorded_pages",slot)
        seen.update(within)
    r.metrics.update(page_receipts=len(pages),listed_entity_occurrences=sum(seen.values()),unique_entity_ids=len(seen))
    if expected is None:r.add("pagination_unique_total_unrecorded",uncertain=True)
    elif len(seen)!=expected:r.add("declared_unique_total_differs_from_listed_unique_entities",uncertain=not r.complete)


def bulk_results(e:dict[str,Any],r:Review)->None:
    e=obj(e,"requested","item_results","declared_result_counts")
    requests=labels(e["requested"]); states=("applied","rejected","unknown")
    counts:Counter[str]=Counter();by_id:Counter[str]=Counter()
    for slot,raw in enumerate(seq(e["item_results"]),1):
        p=obj(raw,"id","status")
        key=label(p["id"]);status=choice(p["status"],states)
        by_id[key]+=1;counts[status]+=1
        if key not in requests:r.add("bulk_item_result_for_unrequested_identity",slot,absent=True)
        if by_id[key]>1:r.add("bulk_item_identity_multiple_result_records",slot)
    for slot,key in enumerate(sorted(requests),1):
        if not by_id[key]:r.add("requested_bulk_item_result_unlisted",slot,absent=True)
    declared=obj(e["declared_result_counts"],*states)
    if any(num(declared[s])!=counts[s] for s in states):
        r.add("bulk_declared_outcome_counts_disagree_with_recorded_rows")
    r.metrics.update(requested_items=len(requests),result_records=sum(by_id.values()),unknown_outcomes=counts["unknown"])
    if counts["unknown"]:r.add("bulk_item_outcome_unknown",uncertain=True)


def feature_handshake(e:dict[str,Any],r:Review)->None:
    e=obj(e,"receipts")
    rows=seq(e["receipts"]);r.metrics["multi_feature_handshakes"]=len(rows)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"client_offered","server_supported","required_features","negotiated_features")
        offered,supported,required,agreed=(labels(p[k],128) for k in ("client_offered","server_supported","required_features","negotiated_features"))
        if agreed-offered:r.add("negotiated_feature_unlisted_in_client_offer",slot,absent=True)
        if agreed-supported:r.add("negotiated_feature_unlisted_in_server_support",slot,absent=True)
        if required-agreed:r.add("required_feature_not_negotiated",slot,absent=True)


def atomicity_receipts(e:dict[str,Any],r:Review)->None:
    e=obj(e,"transactions")
    rows=seq(e["transactions"]);r.metrics["atomic_operation_receipts"]=len(rows)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"decision","required_effects","recorded_effects")
        decision=choice(p["decision"],("commit","rollback","unknown"))
        required,observed=labels(p["required_effects"]),labels(p["recorded_effects"])
        if decision=="unknown":r.add("transaction_decision_unrecorded",slot,uncertain=True)
        elif decision=="rollback" and required&observed:r.add("rollback_receipt_with_declared_effects_still_recorded",slot)
        elif decision=="commit" and required-observed:r.add("committed_receipt_missing_required_effect",slot,absent=True)
        if observed-required:r.add("recorded_effect_outside_declared_transaction_contract",slot,absent=True)


def vary_cache_key(e:dict[str,Any],r:Review)->None:
    e=obj(e,"observations")
    # Caller supplies non-sensitive aliases/digests of exact variation dimensions,
    # not URL, cookie, authorization, or header values.
    cache:dict[str,list[tuple[str,dict[str,str],str]]]=defaultdict(list)
    rows=seq(e["observations"])
    for raw in rows:
        p=obj(raw,"cache_key_alias","resource_alias","variation_dimensions","representation_fingerprint")
        def dim(raw:Any):
            d=obj(raw,"name","value_fingerprint")
            return label(d["name"]),digest(d["value_fingerprint"])
        dimensions=index(p["variation_dimensions"],dim,64)
        cache[label(p["cache_key_alias"])].append((label(p["resource_alias"]),dimensions,digest(p["representation_fingerprint"])))
    r.metrics.update(cache_key_aliases=len(cache),observation_receipts=len(rows))
    for slot,key in enumerate(sorted(cache),1):
        group=cache[key]
        # Same key but different resource/variation and different content
        # is a candidate collision, not proof a cached response was served.
        resource_variations={(resource,tuple(sorted(dims.items()))) for resource,dims,_ in group}
        representations={fp for _,_,fp in group}
        if len(resource_variations)>1 and len(representations)>1:
            r.add("same_cache_key_multiple_declared_variations_with_distinct_representations",slot)
        elif len(resource_variations)>1:
            r.add("same_cache_key_multiple_declared_variations_review",slot,uncertain=True)


WORKFLOWS={"state-transitions":state_transitions,"optimistic-update":optimistic_update,
           "redirect-method":redirect_method,"error-handling":error_handling,"omitted-defaults":omitted_defaults,
           "page-entity-accounting":page_entity_accounting,"bulk-results":bulk_results,"feature-handshake":feature_handshake,
           "atomicity-receipts":atomicity_receipts,"vary-cache-key":vary_cache_key}
