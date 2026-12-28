"""Final explicit data/API interoperability diagnostics; no execution of inputs."""
from __future__ import annotations

from collections import defaultdict, deque
import codecs
import copy
from fractions import Fraction
import inspect
import keyword
import re
from typing import Any
from xml.etree import ElementTree as ET

from coverwhy_pr_health import HealthInputError, parse_json
from .batch3 import _dec
from .batch5 import _bytes
from .core import MAX_NUM, Review, boolean, choice, index, label, labels, need, num, obj, scalar, seq


def payload_format(e:dict[str,Any],r:Review)->None:
    e=obj(e,"receipts")
    rows=seq(e["receipts"],128);r.metrics["payload_format_receipts"]=len(rows)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"expected_kind","base64_snippet")
        expected=choice(p["expected_kind"],("json-object","xml-document","html-document-prefix","zip-magic","gzip-magic"))
        data=_bytes(p["base64_snippet"])
        # Narrow actual object/XML parser and explicit magic checks. A prefix
        # match is deliberately not a complete archive or HTML validation.
        ok=False
        if expected=="json-object":
            try:parse_json(data);ok=True
            except (ValueError,HealthInputError):pass
        elif expected=="xml-document":
            try:
                body=data.decode("utf-8-sig")
                need("<!" not in body and not re.search(r"<\?(?!xml\s)",body))
                root=ET.fromstring(body)
                todo=[(root,1)];seen=0
                while todo:
                    node,depth=todo.pop();seen+=1
                    need(depth<=64 and seen<=20000)
                    todo.extend((child,depth+1) for child in node)
                ok=True
            except (ValueError,UnicodeError,ET.ParseError):pass
        elif expected=="html-document-prefix":ok=bool(re.match(rb"\s*(?:<!DOCTYPE\s+html\b|<html\b)",data,re.I))
        elif expected=="zip-magic":ok=data.startswith((b"PK\x03\x04",b"PK\x05\x06"))
        elif expected=="gzip-magic":ok=data.startswith(b"\x1f\x8b\x08")
        if not ok:r.add("saved_snippet_does_not_match_declared_payload_kind_subset",slot)


def json_patch_preconditions(e:dict[str,Any],r:Review)->None:
    e=obj(e,"document","operations")
    need(isinstance(e["document"],dict))
    root=copy.deepcopy(e["document"])
    ops=[]
    for raw in seq(e["operations"],512):
        p=obj(raw,"op","path",optional=("value",))
        op=choice(p["op"],("test","add","replace","remove"))
        path=label(p["path"],limit=1024)
        need(path.startswith("/"))
        parts=[v.replace("~1","/").replace("~0","~") for v in path.split("/")[1:]]
        need(len(parts)<=32 and all(not re.search(r"~(?![01])",v) for v in path.split("/")[1:]))
        need(("value" in p)==(op!="remove"))
        value=p.get("value")
        if op!="remove":scalar(value)
        ops.append((op,parts,value))
    r.metrics["declared_patch_operations"]=len(ops)
    completed=0
    for slot,(op,parts,value) in enumerate(ops,1):
        parent: dict[str, Any] | None = root
        for key in parts[:-1]:
            assert parent is not None
            kid=parent.get(key)
            if not isinstance(kid,dict):parent=None;break
            parent=kid
        if parent is None:
            r.add("patch_object_ancestor_unavailable",slot,absent=True);break
        key=parts[-1];present=key in parent
        if op in ("test","replace","remove") and not present:
            r.add("required_patch_member_unavailable",slot,absent=True);break
        if present and isinstance(parent[key],(list,dict)):
            r.add("patch_target_outside_supported_scalar_member_subset",slot,uncertain=True);break
        if op=="test":
            if scalar(parent[key])!=scalar(value):
                r.add("patch_scalar_precondition_disagrees_with_current_simulated_member",slot);break
        elif op=="remove":del parent[key]
        else:parent[key]=value
        completed+=1
    r.metrics["operations_simulated_before_first_issue"]=completed
    # No modified document is emitted or written. Unsupported nested arrays,
    # roots, move/copy and general RFC6902 semantics are not implemented.


def pivot_cells(e:dict[str,Any],r:Review)->None:
    e=obj(e,"wide_records","long_cells")
    expected:dict[tuple[str,str],tuple[str,Any]]={}
    seen=set()
    for raw in seq(e["wide_records"]):
        p=obj(raw,"row","cells")
        row=label(p["row"]);need(row not in seen);seen.add(row)
        need(isinstance(p["cells"],dict))
        for key,value in p["cells"].items():
            expected[row,label(key)]=scalar(value)
    observed:dict[tuple[str,str],tuple[str,Any]]={}
    for slot,raw in enumerate(seq(e["long_cells"]),1):
        p=obj(raw,"row","column","value")
        key=label(p["row"]),label(p["column"])
        value=scalar(p["value"])
        if key in observed:r.add("long_form_cell_identity_repeated",slot)
        else:observed[key]=value
    r.metrics.update(wide_cell_count=len(expected),unique_long_cells=len(observed))
    for slot,key in enumerate(sorted(expected.keys()|observed.keys()),1):
        if key not in expected or key not in observed:r.add("cell_identity_unlisted_on_one_representation",slot,absent=True)
        elif expected[key]!=observed[key]:r.add("same_cell_typed_scalar_differs_after_pivot",slot)


def weighted_rate(e:dict[str,Any],r:Review)->None:
    e=obj(e,"group_counts","reported_numerator","reported_denominator")
    numerator=denominator=0;groups=seq(e["group_counts"]);seen=set()
    for raw in groups:
        p=obj(raw,"group","numerator","denominator")
        key=label(p["group"]);need(key not in seen);seen.add(key)
        a,b=num(p["numerator"]),num(p["denominator"]);need(a<=b)
        numerator+=a;denominator+=b
        need(denominator<=MAX_NUM)
    x,y=num(e["reported_numerator"]),num(e["reported_denominator"]);need(x<=y)
    r.metrics.update(reported_group_count=len(groups),pooled_numerator=numerator,pooled_denominator=denominator,
                     recorded_numerator=x,recorded_denominator=y)
    if not denominator or not y:r.add("weighted_rate_denominator_unavailable",uncertain=True)
    elif Fraction(numerator,denominator)!=Fraction(x,y):
        r.add("reported_rate_differs_from_exact_pooled_group_fraction",uncertain=not r.complete)


def topk_membership(e:dict[str,Any],r:Review)->None:
    e=obj(e,"k","scores","selected")
    def score(raw:Any):
        p=obj(raw,"id","score")
        value,_,_=_dec(p["score"])
        return label(p["id"]),value
    scores=index(e["scores"],score);k=num(e["k"],1,5000)
    chosen=labels(e["selected"])
    r.metrics.update(candidate_scores=len(scores),requested_k=k,chosen_ids=len(chosen))
    if chosen-scores.keys():r.add("selected_rank_identity_unlisted_in_evidence",absent=True)
    if len(chosen)!=k:r.add("selected_identity_count_differs_from_requested_k")
    if len(scores)<k:r.add("fewer_score_records_than_requested_k",absent=True);return
    cutoff=sorted(scores.values(),reverse=True)[k-1]
    valid={key for key,val in scores.items() if val>=cutoff}
    necessary=valid if len(valid)==k else {key for key,val in scores.items() if val>cutoff}
    if necessary-chosen:r.add("higher_ranked_identity_not_selected",absent=True)
    if (chosen&scores.keys())-valid:r.add("selected_identity_below_recorded_rank_cutoff",uncertain=not r.complete)
    if len(valid)>k:r.add("rank_cutoff_has_equal_score_ties_no_tiebreak_declared",uncertain=True)


def call_binding(e:dict[str,Any],r:Review)->None:
    e=obj(e,"parameters","calls")
    defs={"positional-only":inspect.Parameter.POSITIONAL_ONLY,
          "positional-or-keyword":inspect.Parameter.POSITIONAL_OR_KEYWORD,
          "var-positional":inspect.Parameter.VAR_POSITIONAL,
          "keyword-only":inspect.Parameter.KEYWORD_ONLY,
          "var-keyword":inspect.Parameter.VAR_KEYWORD}
    parameters=[]
    def name(raw:Any)->str:
        value=label(raw)
        need(value.isascii() and value.isidentifier() and not keyword.iskeyword(value))
        return value
    try:
        for raw in seq(e["parameters"],128):
            p=obj(raw,"name","kind","has_default")
            key=name(p["name"]);kind=defs[choice(p["kind"],tuple(defs))]
            has_default=boolean(p["has_default"])
            parameters.append(inspect.Parameter(key,kind,default=object() if has_default else inspect.Parameter.empty))
        signature=inspect.Signature(parameters)
    except ValueError:
        need(False);return
    calls=seq(e["calls"],1024);r.metrics.update(declared_parameters=len(parameters),call_shapes=len(calls))
    for slot,raw in enumerate(calls,1):
        p=obj(raw,"positional_count","keyword_names")
        count=num(p["positional_count"],0,128)
        keys=[name(k) for k in seq(p["keyword_names"],128)]
        if len(set(keys))!=len(keys):r.add("same_keyword_argument_declared_multiple_times",slot);continue
        try:signature.bind(*[object() for _ in range(count)],**{k:object() for k in keys})
        except TypeError:r.add("recorded_call_shape_cannot_bind_to_declared_signature",slot)


def delete_impact(e:dict[str,Any],r:Review)->None:
    e=obj(e,"entities","references","proposed_targets")
    entities=labels(e["entities"]);targets=labels(e["proposed_targets"])
    if targets-entities:r.add("proposed_target_unlisted_in_selected_entity_inventory",absent=True)
    refs=[]
    incoming:dict[str,set[str]]=defaultdict(set)
    for raw in seq(e["references"]):
        p=obj(raw,"parent","child","policy")
        parent,child=label(p["parent"]),label(p["child"])
        policy=choice(p["policy"],("cascade","restrict","set-null","unknown"))
        if parent not in entities or child not in entities:
            r.add("relation_endpoint_unlisted_in_selected_entity_inventory",absent=True);continue
        refs.append((parent,child,policy))
        if policy=="cascade":incoming[parent].add(child)
    need(len({(a,b) for a,b,_ in refs})==len(refs))
    slated=targets&entities;queue=deque(slated)
    while queue:
        a=queue.popleft()
        for child in incoming[a]:
            if child not in slated:slated.add(child);queue.append(child)
    r.metrics.update(proposed_existing_targets=len(targets&entities),potential_cascade_entities=len(slated-targets))
    for slot,(parent,child,policy) in enumerate(sorted(refs),1):
        if parent in slated and child not in slated:
            if policy=="restrict":r.add("surviving_reference_declared_restrict",slot)
            elif policy=="set-null":r.add("surviving_reference_declared_set_null_review",slot)
            elif policy=="unknown":r.add("surviving_reference_deletion_policy_unrecorded",slot,uncertain=True)
    if slated-targets:r.add("declared_cascade_may_extend_proposed_entity_removal_set")
    # This is a static declared graph reachability review, not database locking,
    # constraint enforcement, isolation or actual deletion certification.


def vector_clock(e:dict[str,Any],r:Review)->None:
    e=obj(e,"pairs")
    rows=seq(e["pairs"]);r.metrics["vector_clock_receipts"]=len(rows)
    def clock(raw:Any):
        need(isinstance(raw,dict) and len(raw)<=256)
        return {label(k):num(v) for k,v in raw.items()}
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"left","right","recorded_relation")
        a,b=clock(p["left"]),clock(p["right"])
        asserted=choice(p["recorded_relation"],("before","after","equal","concurrent"))
        if not r.complete and a.keys()!=b.keys():
            r.add("vector_clock_actor_coverage_incomplete",slot,uncertain=True);continue
        less=any(a.get(k,0)<b.get(k,0) for k in a.keys()|b.keys())
        greater=any(a.get(k,0)>b.get(k,0) for k in a.keys()|b.keys())
        relation="concurrent" if less and greater else "before" if less else "after" if greater else "equal"
        if relation!=asserted:r.add("recorded_revision_relation_differs_from_explicit_vector_clock_order",slot,uncertain=not r.complete)


def chunked_utf8(e:dict[str,Any],r:Review)->None:
    e=obj(e,"chunks")
    chunks=[_bytes(x) for x in seq(e["chunks"],256)]
    r.metrics["recorded_chunk_count"]=len(chunks)
    decoder=codecs.getincrementaldecoder("utf-8")("strict")
    independent_invalid=0
    for chunk in chunks:
        try:chunk.decode("utf-8","strict")
        except UnicodeDecodeError:independent_invalid+=1
    r.metrics["chunks_invalid_if_decoded_independently"]=independent_invalid
    try:
        for chunk in chunks:decoder.decode(chunk,final=False)
        decoder.decode(b"",final=True)
    except UnicodeDecodeError:
        r.add("concatenated_chunk_stream_not_valid_utf8");return
    if independent_invalid:r.add("valid_utf8_stream_contains_chunk_boundary_split_codepoint")


def positional_columns(e:dict[str,Any],r:Review)->None:
    e=obj(e,"producer_columns","consumer_parameters")
    def columns(raw:Any):
        out=[]
        for row in seq(raw):
            p=obj(row,"name","type")
            out.append((label(p["name"]),label(p["type"])))
        need(len(out)==len({k for k,_ in out}))
        return out
    sent,expected=columns(e["producer_columns"]),columns(e["consumer_parameters"])
    r.metrics.update(producer_column_count=len(sent),consumer_parameter_count=len(expected))
    if len(sent)!=len(expected):r.add("positional_column_parameter_count_differs")
    for slot,((a,at),(b,bt)) in enumerate(zip(sent,expected),1):
        if a!=b:r.add("same_column_position_different_named_parameter_identity",slot)
        if at!=bt:r.add("same_column_position_different_declared_type",slot)


WORKFLOWS={"payload-format":payload_format,"json-patch-preconditions":json_patch_preconditions,
           "pivot-cells":pivot_cells,"weighted-rate":weighted_rate,"topk-membership":topk_membership,
           "call-binding":call_binding,"delete-impact":delete_impact,"vector-clock":vector_clock,
           "chunked-utf8":chunked_utf8,"positional-columns":positional_columns}
