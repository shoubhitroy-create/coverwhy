"""Explicit transport binding and representation interoperability evidence."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
import re
from typing import Any
from urllib.parse import parse_qsl, urljoin, urlsplit

from .batch5 import _bytes
from .core import MAX_NUM, InputError, Review, boolean, choice, digest, index, label, labels, need, num, obj, seq, text


def multipart_parts(e:dict[str,Any],r:Review)->None:
    e=obj(e,"declared_fields","observed_parts")
    def field(raw:Any):
        p=obj(raw,"name","kind","min_parts","max_parts","media_types")
        a,b=num(p["min_parts"],0,1024),num(p["max_parts"],0,1024);need(a<=b)
        return label(p["name"]),(choice(p["kind"],("text","file")),a,b,labels(p["media_types"],128))
    declared=index(e["declared_fields"],field)
    count:Counter[str]=Counter()
    rows=seq(e["observed_parts"])
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"name","kind","media_type")
        name=label(p["name"]);kind=choice(p["kind"],("text","file"))
        media=label(p["media_type"]) if p["media_type"] is not None else None
        count[name]+=1
        if name not in declared:r.add("multipart_part_name_unlisted_in_contract",slot,absent=True);continue
        required,_,_,types=declared[name]
        if kind!=required:r.add("multipart_part_kind_differs_from_contract",slot)
        if types and media not in types:
            r.add("multipart_part_media_type_not_recorded_allowed",slot,uncertain=media is None)
    for slot,name in enumerate(sorted(declared),1):
        _,low,high,_=declared[name]
        if count[name]<low:r.add("multipart_required_part_count_unobserved",slot,absent=True)
        if count[name]>high:r.add("multipart_part_cardinality_exceeds_contract",slot)
    r.metrics.update(declared_fields=len(declared),observed_parts=len(rows))


def query_multimap(e:dict[str,Any],r:Review)->None:
    e=obj(e,"encoded_query","expected_pairs","preserve_pair_order")
    query=text(e["encoded_query"],32768)
    order=boolean(e["preserve_pair_order"])
    need(not re.search(r"%(?![0-9A-Fa-f]{2})",query) and not query.startswith("?"))
    try:actual=parse_qsl(query,keep_blank_values=True,strict_parsing=True,encoding="utf-8",errors="strict",max_num_fields=5000)
    except (ValueError,UnicodeError):raise InputError("malformed bounded query component") from None
    expected=[]
    for row in seq(e["expected_pairs"]):
        pair=seq(row,2);need(len(pair)==2)
        expected.append((label(pair[0],empty=True),text(pair[1],4096)))
    r.metrics.update(observed_query_pairs=len(actual),expected_query_pairs=len(expected))
    if Counter(actual)!=Counter(expected):r.add("parsed_query_multimap_differs_from_expected_binding")
    elif order and actual!=expected:r.add("parsed_query_pair_order_differs_from_expected_binding")


def header_cardinality(e:dict[str,Any],r:Review)->None:
    e=obj(e,"singleton_headers","required_headers","observed")
    def header(raw:Any):
        s=label(raw).lower()
        need(bool(re.fullmatch(r"[a-z0-9!#$%&'*+.^_\x60|~-]+",s)))
        return s
    singletons={header(k) for k in seq(e["singleton_headers"])}
    required={header(k) for k in seq(e["required_headers"])}
    seen:dict[str,list[str]]=defaultdict(list)
    for raw in seq(e["observed"]):
        p=obj(raw,"name","value_fingerprint")
        seen[header(p["name"])].append(digest(p["value_fingerprint"]))
    r.metrics.update(observed_header_occurrences=sum(len(v) for v in seen.values()),required_headers=len(required))
    for slot,k in enumerate(sorted(required|singletons),1):
        if k in required and k not in seen:r.add("required_header_unobserved",slot,absent=True)
        if k in singletons and len(seen[k])>1:
            r.add("singleton_header_multiple_occurrences",slot)
            if len(set(seen[k]))>1:r.add("singleton_header_conflicting_recorded_values",slot)


def coding_stack(e:dict[str,Any],r:Review)->None:
    e=obj(e,"receipts")
    rows=seq(e["receipts"]);r.metrics["content_coding_receipts"]=len(rows)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"declared_encoding_order","recorded_decoding_order","source_fingerprint","decoded_fingerprint")
        encode=[label(x) for x in seq(p["declared_encoding_order"],32)]
        decode=[label(x) for x in seq(p["recorded_decoding_order"],32)]
        source=digest(p["source_fingerprint"])
        after=digest(p["decoded_fingerprint"]) if p["decoded_fingerprint"] is not None else None
        if decode!=list(reversed(encode)):r.add("recorded_decode_order_differs_from_reverse_declared_encoding_stack",slot)
        if after is None:r.add("decoded_content_identity_unrecorded",slot,uncertain=True)
        elif source!=after:r.add("recorded_decoded_content_fingerprint_differs_from_preencoding_source",slot)


def _uri(value:Any, absolute:bool)->str:
    s=label(value,limit=4096,empty=not absolute)
    need(not any(ch.isspace() for ch in s) and "\\" not in s)
    try:
        parts=urlsplit(s)
        need(parts.scheme in ("","http","https") and parts.username is None and parts.password is None)
        if absolute:need(parts.scheme in ("http","https") and parts.hostname is not None)
        _=parts.port
    except ValueError:raise InputError("unsupported local URI reference syntax") from None
    return s


def uri_reference(e:dict[str,Any],r:Review)->None:
    e=obj(e,"pairs")
    rows=seq(e["pairs"],256);r.metrics["uri_resolution_receipts"]=len(rows)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"base","reference","expected_absolute")
        base=_uri(p["base"],True);reference=_uri(p["reference"],False);expected=_uri(p["expected_absolute"],True)
        actual=_uri(urljoin(base,reference),True)
        if actual!=expected:r.add("resolved_reference_differs_from_expected_absolute_uri",slot)
        a,b=urlsplit(base),urlsplit(actual)
        # Only observed origin change; no web request, permission or security assertion.
        if (a.scheme,a.hostname,a.port)!=(b.scheme,b.hostname,b.port):
            r.add("reference_resolution_changes_recorded_origin",slot,uncertain=True)


def html_form_presence(e:dict[str,Any],r:Review)->None:
    e=obj(e,"controls","observed_names")
    expected:Counter[str]=Counter()
    rows=seq(e["controls"])
    for raw in rows:
        p=obj(raw,"name","kind","disabled","checked","selected_count","activated_submit")
        name=label(p["name"],empty=True)
        kind=choice(p["kind"],("text","hidden","checkbox","radio","select","submit"))
        disabled,checked,activated=(boolean(p[x]) for x in ("disabled","checked","activated_submit"))
        selected=num(p["selected_count"],0,1024)
        if disabled or not name:continue
        if kind in ("checkbox","radio") and not checked:continue
        if kind=="submit" and not activated:continue
        expected[name]+=selected if kind=="select" else 1
    observed=Counter(label(n) for n in seq(e["observed_names"]))
    r.metrics.update(control_records=len(rows),expected_successful_entries=sum(expected.values()),observed_entries=sum(observed.values()))
    for slot,k in enumerate(sorted(expected.keys()|observed.keys()),1):
        if expected[k]!=observed[k]:r.add("saved_form_entry_count_differs_from_declared_control_state",slot,uncertain=not r.complete)


def canonical_receipts(e:dict[str,Any],r:Review)->None:
    e=obj(e,"receipts")
    rows=seq(e["receipts"]);r.metrics["canonicalization_receipts"]=len(rows)
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"sender_input_fingerprint","receiver_input_fingerprint","sender_components","receiver_components","required_components")
        a,b=digest(p["sender_input_fingerprint"]),digest(p["receiver_input_fingerprint"])
        sent=[label(k) for k in seq(p["sender_components"],128)]
        got=[label(k) for k in seq(p["receiver_components"],128)]
        need(len(set(sent))==len(sent) and len(set(got))==len(got))
        required=labels(p["required_components"],128)
        if required-set(sent) or required-set(got):r.add("canonical_input_required_component_unlisted",slot,absent=True)
        if sent!=got:r.add("sender_receiver_canonical_component_order_or_membership_differs",slot)
        if a!=b:r.add("sender_receiver_canonical_input_fingerprints_differ",slot)


def recurrence_calendar(e:dict[str,Any],r:Review)->None:
    e=obj(e,"start","period","interval","count","recorded_dates")
    def day(value:Any)->date:
        s=label(value,limit=10)
        try:d=date.fromisoformat(s)
        except ValueError:raise InputError("invalid recurrence date") from None
        need(d.isoformat()==s);return d
    start=day(e["start"]);period=choice(e["period"],("daily","weekly"))
    delta=num(e["interval"],1,30)*(7 if period=="weekly" else 1)
    count=num(e["count"],1,366)
    try:expected=[start+timedelta(days=i*delta) for i in range(count)]
    except OverflowError:raise InputError("recurrence outside supported date range") from None
    observed=[day(x) for x in seq(e["recorded_dates"],366)]
    r.metrics.update(expected_occurrences=len(expected),recorded_occurrences=len(observed))
    if expected!=observed:r.add("saved_recurrence_dates_differ_from_declared_simple_schedule",uncertain=not r.complete)


def bit_flag_contract(e:dict[str,Any],r:Review)->None:
    e=obj(e,"flags","receipts")
    def flag(raw:Any):
        p=obj(raw,"name","bit")
        bit=num(p["bit"],1,2**52);need(bit&(bit-1)==0)
        return label(p["name"]),bit
    flags=index(e["flags"],flag,53)
    need(len(set(flags.values()))==len(flags))
    known=sum(flags.values())
    rows=seq(e["receipts"]);r.metrics.update(declared_flags=len(flags),mask_receipts=len(rows))
    for slot,raw in enumerate(rows,1):
        p=obj(raw,"mask","decoded_flags")
        mask=num(p["mask"],0,MAX_NUM)
        got=labels(p["decoded_flags"],53)
        expected={name for name,bit in flags.items() if mask&bit}
        if mask&~known:r.add("recorded_mask_has_bits_outside_declared_flag_catalog",slot)
        if expected!=got:r.add("decoded_flag_set_differs_from_declared_bit_mask",slot)


def tlv_frames(e:dict[str,Any],r:Review)->None:
    e=obj(e,"base64_bytes","required_tags","unique_tags")
    data=_bytes(e["base64_bytes"])
    required=set(num(k,0,255) for k in seq(e["required_tags"],256))
    unique=set(num(k,0,255) for k in seq(e["unique_tags"],256))
    counts:Counter[int]=Counter();pos=0;cut=False
    # Narrow canonical layout: one unsigned tag octet, unsigned 16-bit
    # big-endian payload length, exactly that many opaque bytes.
    while pos<len(data):
        if len(data)-pos<3:
            r.add("tlv_record_header_truncated");cut=True;break
        tag=data[pos];length=int.from_bytes(data[pos+1:pos+3],"big");pos+=3
        if pos+length>len(data):
            r.add("declared_tlv_payload_length_exceeds_available_bytes");cut=True;break
        counts[tag]+=1;pos+=length
    r.metrics["complete_tlv_records"]=sum(counts.values())
    for slot,tag in enumerate(sorted(required|unique),1):
        if tag in required and not counts[tag]:r.add("required_tlv_tag_not_observed",slot,absent=True,uncertain=cut)
        if tag in unique and counts[tag]>1:r.add("unique_tlv_tag_repeated",slot)


WORKFLOWS={"multipart-parts":multipart_parts,"query-multimap":query_multimap,
           "header-cardinality":header_cardinality,"coding-stack":coding_stack,"uri-reference":uri_reference,
           "html-form-presence":html_form_presence,"canonical-receipts":canonical_receipts,
           "recurrence-calendar":recurrence_calendar,"bit-flag-contract":bit_flag_contract,"tlv-frames":tlv_frames}
