"""Layered configuration interoperability: explicit declared facts only."""
from __future__ import annotations

from collections import defaultdict, deque
from fractions import Fraction
from typing import Any

from .core import Review, boolean, choice, digest, index, label, labels, need, num, obj, seq
from .batch3 import _dec


def layer_precedence(e:dict[str,Any],r:Review)->None:
    e=obj(e,"layers","effective")
    keys:dict[str,list[tuple[int,str,str]]]=defaultdict(list)
    layer_names=set()
    for raw in seq(e["layers"]):
        p=obj(raw,"layer","priority","assignments")
        name,priority=label(p["layer"]),num(p["priority"])
        need(name not in layer_names);layer_names.add(name)
        local=set()
        for rec in seq(p["assignments"]):
            a=obj(rec,"key","fingerprint")
            key=label(a["key"]);need(key not in local);local.add(key)
            keys[key].append((priority,name,digest(a["fingerprint"])))
    def effective(raw:Any):
        p=obj(raw,"key","layer","fingerprint")
        return label(p["key"]),(label(p["layer"]),digest(p["fingerprint"]))
    observed=index(e["effective"],effective)
    r.metrics.update(declared_layers=len(layer_names),assigned_keys=len(keys),effective_keys=len(observed))
    for slot,k in enumerate(sorted(keys.keys()|observed.keys()),1):
        if k not in keys:
            r.add("effective_key_without_declared_assignment",slot,absent=True);continue
        group=keys[k]
        highest=max(v[0] for v in group)
        top=[(layer,fp) for pri,layer,fp in group if pri==highest]
        if len(top)>1:
            r.add("multiple_top_priority_assignments_no_tiebreak_declared",slot,uncertain=True)
        # Check fingerprint evidence only when it follows a unique explicit winner.
        if len(top)==1:
            if k not in observed:r.add("declared_effective_assignment_unobserved",slot,absent=True)
            elif observed[k]!=top[0]:r.add("effective_assignment_differs_from_declared_precedence",slot)


def interpolation_graph(e:dict[str,Any],r:Review)->None:
    e=obj(e,"variables","external_names")
    external=labels(e["external_names"])
    def variable(raw:Any):
        p=obj(raw,"name","references")
        return label(p["name"]),labels(p["references"])
    refs=index(e["variables"],variable)
    need(not (refs.keys()&external))
    slots={k:i for i,k in enumerate(sorted(refs),1)}
    active={k:set(v)&refs.keys() for k,v in refs.items()}
    # Strip resolved leaf nodes, then remaining nodes are cycles or depend on a cycle.
    dependents:dict[str,set[str]]=defaultdict(set)
    for k,values in active.items():
        for target in values: dependents[target].add(k)
    queue=deque(k for k,v in active.items() if not v)
    resolved=set()
    while queue:
        k=queue.popleft();resolved.add(k)
        for parent in dependents[k]:
            active[parent].remove(k)
            if not active[parent]:queue.append(parent)
    for k in sorted(refs):
        if refs[k]-refs.keys()-external:r.add("configuration_reference_has_no_declared_definition",slots[k],absent=True)
        if k not in resolved:r.add("configuration_reference_cycle_or_dependency_on_cycle",slots[k])
    r.metrics.update(declared_variables=len(refs),declared_external_names=len(external),cycle_or_cycle_dependent_variables=len(refs)-len(resolved))


def overlay_membership(e:dict[str,Any],r:Review)->None:
    e=obj(e,"base_paths","overlay_paths","observed_paths","mode")
    mode=choice(e["mode"],("merge","replace_top_level"))
    def parse(raw:Any)->set[tuple[str,...]]:
        paths=[tuple(label(v) for v in seq(row,16)) for row in seq(raw)];need(all(paths) and len(set(paths))==len(paths))
        keys=set(paths)
        # Leaf inventory cannot declare a scalar at an ancestor of another leaf.
        need(not any(path[:i] in keys for path in paths for i in range(1,len(path))))
        return keys
    base,overlay,observed=(parse(e[key]) for key in ("base_paths","overlay_paths","observed_paths"))
    touched={p[0] for p in overlay}
    if mode=="merge":
        prefixes={p[:i] for p in overlay for i in range(1,len(p)+1)}
        expected={p for p in base if p not in prefixes and not any(p[:i] in overlay for i in range(1,len(p)))}
    else:expected={p for p in base if p[0] not in touched}
    expected|=overlay
    r.metrics.update(base_leaves=len(base),overlay_leaves=len(overlay),observed_leaves=len(observed))
    for slot,path in enumerate(sorted(expected|observed),1):
        if path not in observed:r.add("expected_leaf_unobserved_after_declared_overlay",slot,absent=True)
        elif path not in expected:r.add("observed_leaf_not_in_declared_overlay_result",slot,absent=True)


def flag_rule_overlap(e:dict[str,Any],r:Review)->None:
    e=obj(e,"rules")
    def rule(raw:Any):
        p=obj(raw,"id","priority","when","result")
        def cond(raw:Any):
            v=obj(raw,"key","values")
            accepted=labels(v["values"],128);need(bool(accepted))
            return label(v["key"]),accepted
        return label(p["id"]),(num(p["priority"]),index(p["when"],cond,32),label(p["result"]))
    rules=index(e["rules"],rule,150)
    pairs=list(sorted(rules.items()))
    r.metrics["declared_rules"]=len(pairs)
    for i,(_key,(priority,when,result)) in enumerate(pairs,1):
        for _,(other,cond,decision) in pairs[i:]:
            if priority==other and result!=decision and all(when[k]&cond[k] for k in when.keys()&cond.keys()):
                r.add("equal_priority_rules_can_match_same_declared_conditions_with_different_results",i)


def rollout_buckets(e:dict[str,Any],r:Review)->None:
    e=obj(e,"bucket_count","allocations","require_full_coverage")
    count=num(e["bucket_count"],1,10**9);full=boolean(e["require_full_coverage"])
    intervals=[]
    for slot,raw in enumerate(seq(e["allocations"]),1):
        p=obj(raw,"variant","from","to_exclusive")
        label(p["variant"]);a,b=num(p["from"]),num(p["to_exclusive"]);need(a<b)
        if b>count:r.add("variant_bucket_interval_outside_domain",slot)
        intervals.append((a,b,slot))
    end=covered=0
    for a,b,slot in sorted(intervals):
        if a<end:r.add("declared_rollout_intervals_overlap",slot)
        covered+=max(0,min(b,count)-max(a,end))
        end=max(end,b)
    if full and covered<count:r.add("required_rollout_buckets_unallocated",absent=True)
    r.metrics.update(declared_bucket_count=count,distinct_allocated_in_domain=covered,allocation_intervals=len(intervals))


def broadcast_shape(e:dict[str,Any],r:Review)->None:
    e=obj(e,"operations")
    rows=seq(e["operations"])
    r.metrics["broadcast_shape_receipts"]=len(rows)
    def shape(raw:Any)->tuple[int,...]:
        return tuple(num(x,0,10**9) for x in seq(raw,16))
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"left_shape","right_shape","recorded_result_shape")
        a,b=shape(p["left_shape"]),shape(p["right_shape"])
        claimed=shape(p["recorded_result_shape"]) if p["recorded_result_shape"] is not None else None
        # Right-align ordinary broadcasting. Extent zero paired with one
        # yields zero, not max(0,1). No tensor allocation or framework call.
        n=max(len(a),len(b))
        a=(1,)*(n-len(a))+a;b=(1,)*(n-len(b))+b
        result=[]
        for x,y in zip(a,b):
            if x==y:result.append(x)
            elif x==1:result.append(y)
            elif y==1:result.append(x)
            else:break
        if len(result)!=n:r.add("declared_array_shapes_not_broadcast_compatible",slot)
        elif claimed is None:r.add("broadcast_result_shape_unrecorded",slot,uncertain=True)
        elif tuple(result)!=claimed:r.add("recorded_result_shape_differs_from_declared_broadcast_contract",slot)


def quantity_contract(e:dict[str,Any],r:Review)->None:
    e=obj(e,"unit_definitions","pairs")
    def definition(raw:Any):
        p=obj(raw,"name","dimension","factor_numerator","factor_denominator")
        return label(p["name"]),(label(p["dimension"]),Fraction(num(p["factor_numerator"],1,10**9),num(p["factor_denominator"],1,10**9)))
    units=index(e["unit_definitions"],definition,256)
    pairs=seq(e["pairs"]);r.metrics["declared_quantity_pairs"]=len(pairs)
    for slot,raw in enumerate(pairs,1):
        p=obj(raw,"source_unit","source_value","target_unit","target_value")
        a,b=label(p["source_unit"]),label(p["target_unit"])
        x,_,_=_dec(p["source_value"]); y,_,_=_dec(p["target_value"])
        if a not in units or b not in units:
            r.add("quantity_conversion_unit_definition_unlisted",slot,absent=True);continue
        d,f=units[a];other,g=units[b]
        if d!=other:r.add("quantity_dimensions_differ",slot)
        elif Fraction(x)*f!=Fraction(y)*g:r.add("declared_unit_normalized_quantities_disagree",slot)


def switch_constraints(e:dict[str,Any],r:Review)->None:
    e=obj(e,"states","constraints")
    def state(raw:Any):
        p=obj(raw,"name","enabled")
        return label(p["name"]),boolean(p["enabled"])
    values=index(e["states"],state)
    constraints=seq(e["constraints"])
    r.metrics.update(declared_switches=len(values),constraint_count=len(constraints))
    for slot,raw in enumerate(constraints,1):
        p=obj(raw,"kind","names")
        kind=choice(p["kind"],("at-most-one","at-least-one","all-or-none"))
        keys=labels(p["names"],128);need(len(keys)>=2)
        known=sum(values[k] for k in keys if k in values)
        missing=keys-values.keys()
        if kind=="at-most-one" and known>1:
            r.add("mutually_exclusive_switches_enabled_together",slot)
        elif kind=="all-or-none" and 0<known<len(keys)-len(missing):
            # One known on and one known off break the group for any missing state.
            r.add("linked_switch_group_partially_enabled",slot)
        elif missing:
            r.add("constraint_switch_evidence_missing",slot,absent=True)
        elif kind=="at-least-one" and known==0:
            r.add("required_switch_group_has_none_enabled",slot)


def activation_expectation(e:dict[str,Any],r:Review)->None:
    e=obj(e,"change_contracts","activation_receipts")
    def rule(raw:Any):
        p=obj(raw,"key","required_action")
        return label(p["key"]),choice(p["required_action"],("reload","restart","none","unknown"))
    contracts=index(e["change_contracts"],rule)
    receipts=seq(e["activation_receipts"])
    r.metrics.update(activation_contracts=len(contracts),recorded_changes=len(receipts))
    for slot,raw in enumerate(receipts,1):
        p=obj(raw,"key","old_fingerprint","new_fingerprint","recorded_action")
        key=label(p["key"])
        before,after=digest(p["old_fingerprint"]),digest(p["new_fingerprint"])
        action=choice(p["recorded_action"],("reload","restart","none","unknown"))
        if before==after:continue
        req=contracts.get(key,"unknown")
        if req=="unknown" or action=="unknown":r.add("changed_setting_activation_evidence_unknown",slot,uncertain=True)
        elif req=="restart" and action!="restart" or req=="reload" and action=="none":
            r.add("recorded_activation_below_declared_requirement",slot)


def null_translation(e:dict[str,Any],r:Review)->None:
    e=obj(e,"state_mappings","pairs")
    options=("unset","explicit-null","empty","nonempty")
    def mapping(raw:Any):
        p=obj(raw,"source_state","target_state")
        return choice(p["source_state"],options),choice(p["target_state"],options)
    declared=index(e["state_mappings"],mapping,4)
    pairs=seq(e["pairs"]);r.metrics.update(declared_state_mappings=len(declared),translated_settings=len(pairs))
    for slot,raw in enumerate(pairs,1):
        p=obj(raw,"source_state","target_state")
        a,b=choice(p["source_state"],options),choice(p["target_state"],options)
        if a not in declared:r.add("source_setting_state_mapping_unlisted",slot,absent=True)
        elif declared[a]!=b:r.add("translated_setting_state_differs_from_declared_mapping",slot)


WORKFLOWS={"layer-precedence":layer_precedence,"interpolation-graph":interpolation_graph,
           "overlay-membership":overlay_membership,"flag-rule-overlap":flag_rule_overlap,
           "rollout-buckets":rollout_buckets,"broadcast-shape":broadcast_shape,
           "quantity-contract":quantity_contract,"switch-constraints":switch_constraints,
           "activation-expectation":activation_expectation,"null-translation":null_translation}
